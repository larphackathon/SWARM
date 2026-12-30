"""Claude Code as a provider: the owner's own signed-in command line program.

This is a program on this PC, not an API endpoint. SWARM starts the unmodified
`claude` in its documented non-interactive mode, sends the prompt on standard input
and reads the event stream. It never opens Claude's sign-in files, never passes a key
or token, and gives Claude no tools but a web search when a message needs one, so the answer is text and SWARM writes the files.

Requests count against the owner's Claude plan. SWARM stops before the plan's window
is full, and never continues on paid extra usage.

The owner may keep several sign-ins, each in its own folder (CLAUDE_CONFIG_DIR, as Claude
Code documents it). Only the one the owner put to use answers. SWARM never moves from one
to another by itself, not at a limit either.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

import auto_swarm_autonomy as autonomy
import auto_swarm_files as files
import auto_swarm_setup as setup
from auto_swarm_base import STATE_DIR, ProviderError, atomic_write_json, call_context, iso_now, read_json, redact, scrubbed_env

STATE_FILE = STATE_DIR / "claude.json"
WORK_DIR = STATE_DIR / "claude-cli"  # an empty folder, so that no project's own Claude settings apply
ACCOUNT_ID = "local:claude"
MODELS = {"opus": "Claude Opus", "sonnet": "Claude Sonnet", "haiku": "Claude Haiku"}
LEADS = ("opus", "sonnet")  # Haiku answers only when the owner chooses it or asks it by name
REFUSED_FOR = 86400  # how long SWARM believes that the plan does not include a model
LEAD_ROLES = ("mainlead", "lead", "connection-test")  # it leads, and as the lead it does the work itself
MAX_PER_MISSION = 8
STOP_AT = 0.95  # share of a plan window after which SWARM leaves the rest to the owner. From 0.9 on it warns and prepares the handover
CHECK_AGE = 600
MAX_OUTPUT = 8 * 1024 * 1024
_LOCK = threading.RLock()
_USING = threading.local()
_WINDOWS = {"five_hour": "5-hour window", "seven_day": "Weekly window", "seven_day_opus": "Weekly window, Opus", "seven_day_sonnet": "Weekly window, Sonnet"}


def find() -> str | None:
    """The real program. A .cmd wrapper would pass arguments through a shell, so use what it points to."""
    found = shutil.which("claude")
    if not found:
        return None
    path = Path(found)
    if os.name == "nt" and path.suffix.lower() != ".exe":
        for name in ("claude.exe", "cli.exe"):
            exe = path.parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / name
            if exe.is_file():
                return str(exe)
        return None
    return str(path)


def _environment() -> dict[str, str]:
    env = {k: v for k, v in scrubbed_env().items() if not k.upper().startswith(("ANTHROPIC", "CLAUDE"))}
    own = _login()["folder"]
    if own or os.environ.get("CLAUDE_CONFIG_DIR"):
        env["CLAUDE_CONFIG_DIR"] = own or os.environ["CLAUDE_CONFIG_DIR"]
    return env


# ---- the owner's sign-ins

def _saved() -> dict[str, Any]:
    data = read_json(STATE_FILE.with_name("claude-logins.json"), {})
    return data if isinstance(data, dict) else {}


def logins() -> list[dict[str, Any]]:
    """The one Claude Code itself uses, then those the owner added."""
    rows = [r for r in _saved().get("logins") or [] if isinstance(r, dict) and re.fullmatch(r"local:claude:\d{1,3}", str(r.get("id")))]
    return [{"id": ACCOUNT_ID, "name": "Claude Code", "folder": None}, *({**r, "folder": str(_folder(r["id"]))} for r in rows)]


def _folder(login_id: str) -> Path:
    return STATE_FILE.with_name("claude-logins") / login_id.rsplit(":", 1)[1]


def active_id() -> str:
    """The sign-in that is in use."""
    now = _saved().get("active")
    return now if now in [r["id"] for r in logins()] else ACCOUNT_ID


def account_id() -> str:
    return getattr(_USING, "id", None) or active_id()


def _login() -> dict[str, Any]:
    now = account_id()
    return next((r for r in logins() if r["id"] == now), logins()[0])


@contextmanager
def _as(login_id: str) -> Iterator[None]:
    """One sign-in for everything in this block, also when the owner switches meanwhile."""
    before = getattr(_USING, "id", None)
    _USING.id = login_id
    try:
        yield
    finally:
        _USING.id = before


def add_login(name: Any) -> dict[str, Any]:
    """Room for another sign-in. The owner signs in there with Claude's own command; it is not used until they choose it."""
    if not find():
        raise ValueError("Claude Code is not installed on this PC. Install it first.")
    title = re.sub(r"[\x00-\x1f]", " ", str(name or "")).strip()[:60]
    with _LOCK:
        data = _saved()
        rows = [r for r in data.get("logins") or [] if isinstance(r, dict)]
        if len(rows) >= 5:
            raise ValueError("That is enough sign-ins. Remove one first.")
        n = max([1, *(int(str(r["id"]).rsplit(":", 1)[1]) for r in rows)]) + 1
        while _folder(f"{ACCOUNT_ID}:{n}").exists():  # a removed one may have left files there
            n += 1
        row = {"id": f"{ACCOUNT_ID}:{n}", "name": title or f"Claude Code {n}", "added_at": iso_now()}
        _folder(row["id"]).mkdir(parents=True)
        atomic_write_json(STATE_FILE.with_name("claude-logins.json"), {**data, "logins": [*rows, row]})
    folder = str(_folder(row["id"])).replace("'", "''")
    return {"id": row["id"], "command": f"$env:CLAUDE_CONFIG_DIR='{folder}'; claude auth login"}


def use(login_id: str) -> None:
    """Only the owner's own choice comes here."""
    if login_id not in [r["id"] for r in logins()]:
        raise ValueError("That sign-in is not in your list.")
    with _LOCK:
        atomic_write_json(STATE_FILE.with_name("claude-logins.json"), {**_saved(), "active": login_id})


def remove(login_id: str) -> bool:
    """Signs out of an added sign-in with Claude's own command and takes it off the list. The first one is only no longer used."""
    if login_id == ACCOUNT_ID:
        setup.answer(ACCOUNT_ID, False)
        return True
    if login_id not in [r["id"] for r in logins()]:
        return False
    path = find()
    if path:
        with _as(login_id):
            try:
                _run([*_command(path), "auth", "logout"], 20)
            except (OSError, subprocess.SubprocessError):
                pass  # it stays signed in there, but SWARM no longer uses it
    with _LOCK:
        data = _saved()
        atomic_write_json(STATE_FILE.with_name("claude-logins.json"), {"active": None if data.get("active") == login_id else data.get("active"), "logins": [r for r in data.get("logins") or [] if r.get("id") != login_id]})
    return True


def _command(path: str) -> list[str]:
    return [path]


def _run(args: list[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout, env=_environment(),
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _file() -> Path:
    now = account_id()
    return STATE_FILE if now == ACCOUNT_ID else STATE_FILE.with_name(f"claude-{now.rsplit(':', 1)[1]}.json")


def _load() -> dict[str, Any]:
    data = read_json(_file(), {})
    return data if isinstance(data, dict) else {}


def _save(**fields: Any) -> dict[str, Any]:
    with _LOCK:
        data = {**_load(), **fields}
        atomic_write_json(_file(), data)
        return data


def check() -> dict[str, Any]:
    """Ask the program itself: is it there, which version, is someone signed in. Sends nothing to a model."""
    path = find()
    if not path:
        return _save(installed=False, signed_in=False, path=None, version=None, last_checked=iso_now(), last_error=None)
    fields: dict[str, Any] = {"installed": True, "path": path, "signed_in": False, "last_checked": iso_now(), "last_error": None}
    try:
        fields["version"] = _run([*_command(path), "--version"], 20).stdout.decode("utf-8", "replace").split(" ")[0].strip()[:40] or None
        info = json.loads(_run([*_command(path), "auth", "status"], 20).stdout or b"{}")
        # The answer also names the person and their organisation. SWARM keeps neither.
        fields.update(signed_in=info.get("loggedIn") is True, plan=info.get("subscriptionType"), auth_expires_at=info.get("loginExpiresAt"),
                      auth_method="Claude plan" if info.get("authMethod") == "claude.ai" else "other")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        fields["last_error"] = f"Claude Code did not answer: {type(exc).__name__}"
    return _save(**fields)


def _seconds_left(until: Any) -> int:
    try:
        return max(0, int((datetime.fromisoformat(until) - datetime.now(timezone.utc)).total_seconds()))
    except (TypeError, ValueError):
        return 0


def _full_window(data: dict[str, Any], model: str | None = None) -> dict[str, Any] | None:
    """The plan's own window that is used up, or with a model the one that counts only for that model."""
    own = {k: f", {k}" for k in MODELS}
    mine = lambda w: str(w["name"]).lower().endswith(own[model]) if model else not str(w["name"]).lower().endswith(tuple(own.values()))  # noqa: E731
    return next((w for w in data.get("limits") or [] if w["used"] is not None and w["used"] >= STOP_AT * 100 and _seconds_left(w["resets_at"]) > 0 and mine(w)), None)


def model_out(model: str) -> tuple[str | None, str | None]:
    """Why this one model cannot be used although the plan can, and until when."""
    data = _load()
    rest = (data.get("model_rest") or {}).get(model) or {}
    if _seconds_left(rest.get("until")):
        return f"{MODELS[model]} has reached its own limit in your plan.", rest["until"]
    full = _full_window(data, model)
    if full:
        return f"{full['name']} is {full['used']:.0f}% used. SWARM leaves the rest to you.", full["resets_at"]
    no = (data.get("refused") or {}).get(model) or {}
    if no and no.get("plan") == data.get("plan") and _seconds_left(no.get("until")):
        return f"Your Claude plan does not include {MODELS[model]}, or Claude Code does not offer it here.", None
    return None, None


def choices() -> list[dict[str, Any]]:
    """The models the owner can choose, for the sign-in that is in use in this block."""
    s, seen = status(), _load().get("resolved") or {}
    out = []
    for k, name in MODELS.items():
        why, until = model_out(k) if s["status"] == "ready" else (s.get("why"), s.get("resting_until"))
        out.append({"id": f"{account_id()}/{k}", "name": name, "model": seen.get(k), "can_answer": why is None and s["status"] == "ready", "why": why, "until": until})
    return out


def status(fresh: bool = False) -> dict[str, Any]:
    asked = setup.allowed(ACCOUNT_ID)
    data = _load() if asked else {}
    if asked and (fresh or not data.get("last_checked") or time.time() - datetime.fromisoformat(data["last_checked"]).timestamp() > CHECK_AGE):
        data = check()
    allowed, full, rest = autonomy.mode("claude_lead") == "auto", _full_window(data), _seconds_left(data.get("resting_until"))
    if not asked:  # not even looked at
        state, why = "off", "Not connected."
    elif not data.get("installed"):
        state, why = "not_installed", "Claude Code is not installed on this PC."
    elif not data.get("signed_in"):
        state, why = "signed_out", "Claude Code is not signed in. Run claude in a terminal and sign in, then check again."
    elif data.get("auth_method") != "Claude plan":
        state, why = "blocked", "Claude Code is set up to bill an API account. SWARM uses only a Claude plan sign-in."
    elif not allowed:
        state, why = "off", "Turned off by you."
    elif rest:
        state, why = "resting", data.get("resting_why") or "Claude asked SWARM to wait."
    elif full:
        state, why = "resting", f"{full['name']} is {full['used']:.0f}% used. SWARM leaves the rest to you."
    else:
        state, why = "ready", None
    limits = [w if _seconds_left(w["resets_at"]) else {**w, "used": None, "remaining": None} for w in data.get("limits") or []]
    until = data.get("resting_until") if rest else full["resets_at"] if full and state == "resting" else None
    return {"id": account_id(), "name": _login()["name"], "connected": asked, "status": state, "why": why, "resting_until": until, "enabled": allowed, "per_mission": MAX_PER_MISSION, "used_for": "Mainlead only",
            "models": [{"id": k, "name": v, "reported_as": (data.get("resolved") or {}).get(k)} for k, v in MODELS.items()], "limits": limits,
            **{k: data.get(k) for k in ("installed", "path", "version", "signed_in", "plan", "auth_expires_at", "last_checked", "last_ok", "last_error")},
            "capabilities": {"tools": False, "files": False, "streaming": True, "cancel": True}}


def accounts() -> list[dict[str, Any]]:
    """Every sign-in, for the Accounts page. Only the one with "active" answers."""
    out = []
    for r in logins():
        with _as(r["id"]):
            out.append(account())
    return [a for a in out if a]


def account() -> dict[str, Any] | None:
    """The same shape as the other accounts. None when the program is not installed, or the owner did not allow it."""
    s = status()
    if not s["installed"]:
        return None
    here = account_id() == active_id()
    return {"id": account_id(), "name": s["name"], "provider": "claude", "active": here, "kind": "cli", "auth_method": "own sign-in", "source": "local", "storage": "Claude Code keeps its own sign-in",
            "masked_key": "no key stored", "enabled": s["enabled"], "is_default": here, "removable": True, "free_plan": False, "base_url": None, "created_at": None,
            "status": {"ready": "connected", "resting": "cooldown", "signed_out": "signed_out"}.get(s["status"], "offline"), "own_limits": True, "limit_group": account_id(),
            "limits": s["limits"], "credit": None, "auth_expires_at": s["auth_expires_at"], "last_checked": s["last_checked"], "last_ok": s["last_ok"], "last_error": s["last_error"] or s["why"],
            "cooldown_s": _seconds_left(s["resting_until"]), "cooldown_until": s["resting_until"], "cooldown_reason": s["why"] if s["status"] == "resting" else None,
            "requests": int(_load().get("requests") or 0), "failures": int(_load().get("failures") or 0), "quota_note": "Uses your Claude plan.", "unreachable_s": 0}


def leads(only: str | None = None) -> list[dict[str, Any]]:
    """Opus first, then Sonnet, while the owner's own Claude Code can take work. With a name, just that model."""
    if status()["status"] != "ready":
        return []
    sizes = _load().get("context") or {}
    return [{"provider": "claude", "model": k, "key": f"claude:{k}", "tier": "your Claude plan", "free_verified": False, "context_length": sizes.get(k),
             "selection_reason": f"{name} is your chosen lead and is available"} for k, name in MODELS.items() if k in ((only,) if only else LEADS) and model_out(k)[0] is None]


def _rest(seconds: float, why: str) -> None:
    _save(resting_until=datetime.fromtimestamp(time.time() + max(30, seconds), timezone.utc).isoformat(), resting_why=why)


def _note_limits(info: dict[str, Any]) -> None:
    rows = []
    for key, w in (info.get("unifiedWindows") or {}).items():
        if isinstance(w, dict) and isinstance(w.get("utilization"), (int, float)):
            used = round(w["utilization"] * 100, 1)
            rows.append({"name": _WINDOWS.get(key, key.replace("_", " ")), "unit": "percent", "used": used, "limit": 100, "remaining": max(0, round(100 - used, 1)),
                         "resets_at": datetime.fromtimestamp(w["resetsAt"], timezone.utc).isoformat() if w.get("resetsAt") else None, "source": "Claude Code", "at": iso_now()})
    if rows:
        _save(limits=rows)


def _count(ok: bool, error: str | None = None) -> None:
    with _LOCK:
        data = _load()
        _save(requests=int(data.get("requests") or 0) + 1, failures=int(data.get("failures") or 0) + (not ok), last_error=error, **({"last_ok": iso_now()} if ok else {}))


def call(model: str, messages: list[dict[str, Any]], timeout: int = 150, on_delta: Callable[[str], None] | None = None) -> dict[str, Any]:
    with _as(account_id()):
        try:
            return _call(model, messages, timeout, on_delta)
        except ProviderError as exc:
            exc.account_id = account_id()
            raise


def _call(model: str, messages: list[dict[str, Any]], timeout: int, on_delta: Callable[[str], None] | None) -> dict[str, Any]:
    role = call_context().get("role")
    if model not in MODELS or role not in LEAD_ROLES:
        raise ProviderError("not_allowed", f"Claude is only used for the Mainlead, not for {role or 'this request'}.", 0)
    s = status()
    if s["status"] != "ready":
        raise ProviderError("unavailable", s["why"] or "Claude Code is not available.", 0)
    if model_out(model)[0]:
        raise ProviderError("unavailable", model_out(model)[0], 0)
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    said = [m["content"] for m in messages if m["role"] != "system"]
    pictures = [p for c in said if isinstance(c, list) for p in files.for_anthropic(c) if p["type"] == "image"]
    user = "\n\n".join(map(files.words, said))
    if len(system) > 12000:  # Windows limits the length of a command line
        system, user = "Follow the instructions at the start of the message.", f"{system}\n\n{user}"
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    tools = ["--tools", "WebSearch", "--allowedTools", "WebSearch"] if call_context().get("look_up") else ["--tools", ""]  # searching the web is the only tool it ever gets
    args = [*_command(s["path"]), "-p", "--model", model, *tools, "--strict-mcp-config", "--safe-mode", "--no-session-persistence",
            *(["--input-format", "stream-json"] if pictures else []), "--output-format", "stream-json", "--verbose", "--include-partial-messages", "--system-prompt", system]
    if pictures:  # the documented way to hand it a picture
        user = json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": user}, *pictures]}}) + "\n"
    started = time.monotonic()
    try:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_environment(), cwd=WORK_DIR,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        _count(False, "Claude Code could not be started")
        raise ProviderError("network", f"Claude Code could not be started: {type(exc).__name__}", 120) from None
    cancel = call_context().get("cancel")
    ended = threading.Event()
    stopped: list[str] = []

    def watch() -> None:
        while not ended.wait(0.2):
            if (cancel is not None and cancel.is_set()) or time.monotonic() - started > timeout:
                stopped.append("cancelled" if cancel is not None and cancel.is_set() else "timeout")
                proc.kill()
                return

    errors: list[bytes] = []
    helpers = [threading.Thread(target=watch, daemon=True), threading.Thread(target=lambda: errors.append(proc.stderr.read(65536)), daemon=True)]
    for t in helpers:
        t.start()

    def feed() -> None:
        try:
            proc.stdin.write(user.encode("utf-8"))
            proc.stdin.close()
        except OSError:
            pass  # it ended early; the exit code says why

    helpers.append(threading.Thread(target=feed, daemon=True))
    helpers[-1].start()
    result: dict[str, Any] = {}
    limit: dict[str, Any] = {}
    wrote = ""  # the model that wrote the answer; a web search uses a small one beside it
    size = 0
    try:
        for raw in proc.stdout:
            size += len(raw)
            if size > MAX_OUTPUT:
                proc.kill()
                raise ProviderError("response_too_large", "Claude's answer was too large.", 60)
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            kind = event.get("type")
            if kind == "stream_event" and on_delta:
                text = ((event.get("event") or {}).get("delta") or {}).get("text")
                if text:
                    on_delta(text)
            elif kind == "rate_limit_event":
                limit = event.get("rate_limit_info") or {}
            elif kind == "assistant" and (event.get("message") or {}).get("model"):
                wrote = str(event["message"]["model"])
            elif kind == "result":
                result = event
        code = proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        code = -1
    finally:
        ended.set()
        if proc.poll() is None:
            proc.kill()
        helpers[1].join(2)
        for pipe in (proc.stdout, proc.stderr):
            pipe.close()
    if limit:
        _note_limits(limit)
    if stopped:
        _count(False, "Stopped" if stopped[0] == "cancelled" else "Took too long")
        raise ProviderError(stopped[0], "Claude was stopped." if stopped[0] == "cancelled" else f"Claude took longer than {timeout}s.", 0 if stopped[0] == "cancelled" else 60)
    text = result.get("result") if isinstance(result.get("result"), str) else ""
    if limit.get("isUsingOverage"):
        _rest(_seconds_until(limit), "Your plan's window is used up and Claude moved to paid extra usage. SWARM does not use that.")
    alone = next((k for k in MODELS if str(limit.get("rateLimitType") or "").lower().endswith(f"_{k}")), None)
    if limit.get("status") == "rejected" and alone:  # this model has a window of its own; the others go on
        until = datetime.fromtimestamp(time.time() + _seconds_until(limit), timezone.utc).isoformat()
        with _LOCK:
            _save(model_rest={**(_load().get("model_rest") or {}), alone: {"until": until}})
        _count(False, "Model limit reached")
        raise ProviderError("rate_limited", f"{MODELS[alone]} has reached its own limit in your plan.", max(60, int(_seconds_until(limit))))
    if limit.get("status") == "rejected":
        _rest(_seconds_until(limit), "Your Claude plan has reached its limit.")
        _count(False, "Plan limit reached")
        raise ProviderError("rate_limited", "Your Claude plan has reached its limit.", max(60, int(_seconds_until(limit))))
    if code or result.get("is_error") or not text.strip():
        said = redact((text or (errors[0].decode("utf-8", "replace") if errors else "")).strip())[:200]
        if re.search(r"(?i)issue with the selected model|not (?:available|included) (?:on|in|with) your|(?:may|do) not have access to (?:it|this model)", said):
            until = datetime.fromtimestamp(time.time() + REFUSED_FOR, timezone.utc).isoformat()
            with _LOCK:
                data = _load()
                _save(refused={**(data.get("refused") or {}), model: {"until": until, "plan": data.get("plan")}})
            _count(False, f"{MODELS[model]} was refused")
            raise ProviderError("model_unavailable", model_out(model)[0] or f"{MODELS[model]} cannot be used.", 0)
        if any(w in said.lower() for w in ("log in", "login", "authenticat", "oauth", "401")):
            _save(signed_in=False)
            _count(False, "Sign-in has expired")
            raise ProviderError("auth_failed", "Claude Code is not signed in any more.", 600)
        _count(False, said or f"Exit code {code}")
        raise ProviderError("provider_error", f"Claude Code failed (exit code {code}): {said}", 300)
    usage = result.get("usage") or {}
    sent = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    name, detail = max((result.get("modelUsage") or {}).items(), key=lambda kv: (kv[0].split("[")[0] == wrote.split("[")[0], (kv[1] or {}).get("outputTokens") or 0), default=(None, {}))
    with _LOCK:
        data = _load()
        _save(resolved={**(data.get("resolved") or {}), **({model: name} if name else {})},
              context={**(data.get("context") or {}), **({model: detail["contextWindow"]} if isinstance(detail.get("contextWindow"), int) else {})})
    _count(True)
    # The program prints an estimate at API prices. On a plan nothing is billed per request, so no cost is recorded.
    return {"text": text, "model": name or model, "latency_ms": round((time.monotonic() - started) * 1000, 1), "account_id": account_id(),
            "usage": {"prompt_tokens": sent, "completion_tokens": usage.get("output_tokens"), "cost": None, "plan": True}}


def _seconds_until(limit: dict[str, Any]) -> float:
    return max(60.0, float(limit.get("resetsAt") or 0) - time.time())
