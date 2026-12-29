"""The owner's own Codex program, signed in with their ChatGPT plan.

SWARM starts the official `codex exec` command and reads its JSON events. It never
reads, copies or stores the sign-in. Codex runs in an empty folder with its tools
switched off, a read-only sandbox and none of its own settings, because SWARM needs
an answer in words and not a second agent on this PC. If Codex starts a tool anyway,
the run is stopped. A sign-in with an API key bills for each use, so it is refused.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import auto_swarm_files as files
from auto_swarm_base import STATE_DIR, ProviderError, atomic_write_json, call_context, iso_now, read_json, redact, scrubbed_env

STATE_FILE = STATE_DIR / "codex.json"
WORK_DIR = STATE_DIR / "codex-cli"  # empty on purpose
ACCOUNT_ID = "local:codex"
NAME = "Codex"
INSTALL_URL = "https://learn.chatgpt.com/docs/codex/cli"
OFF = ("shell_tool", "unified_exec", "apps", "multi_agent", "hooks", "goals", "memories", "view_image")
QUIET = {"agent_message", "reasoning", "error"}  # everything else means that Codex is doing something on its own
CHECK_AGE = 600
MAX_OUTPUT = 8 * 1024 * 1024
_LOCK = threading.RLock()


def find() -> str | None:
    """The real program. A .cmd wrapper would pass arguments through a shell, so it is not used."""
    found = shutil.which("codex")
    if not found:
        return None
    path = Path(found)
    if os.name == "nt" and path.suffix.lower() != ".exe":
        inside = path.parent / "node_modules" / "@openai"
        return next((str(p) for p in sorted(inside.glob("**/codex.exe"))), None) if inside.is_dir() else None
    return str(path)


def _environment() -> dict[str, str]:
    env = {k: v for k, v in scrubbed_env().items() if not k.upper().startswith(("OPENAI", "CODEX"))}
    if os.environ.get("CODEX_HOME"):
        env["CODEX_HOME"] = os.environ["CODEX_HOME"]
    return env


def _command(path: str) -> list[str]:
    return [path]


def _run(args: list[str], timeout: float) -> str:
    done = subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout, env=_environment(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return (done.stdout + b"\n" + done.stderr).decode("utf-8", "replace")


def _load() -> dict[str, Any]:
    data = read_json(STATE_FILE, {})
    return data if isinstance(data, dict) else {}


def _save(**fields: Any) -> dict[str, Any]:
    with _LOCK:
        data = {**_load(), **fields}
        atomic_write_json(STATE_FILE, data)
        return data


def check() -> dict[str, Any]:
    """Ask the program itself: is it there, which version, how is someone signed in. Sends nothing to a model."""
    path = find()
    if not path:
        return _save(installed=False, signed_in=None, path=None, version=None, last_checked=iso_now())
    fields: dict[str, Any] = {"installed": True, "path": path, "signed_in": None, "last_checked": iso_now(), "last_error": None}
    try:
        version = re.search(r"\d+\.\d+[\w.-]*", _run([*_command(path), "--version"], 20))
        said = _run([*_command(path), "login", "status"], 20).lower()
        fields.update(version=version and version[0], signed_in="plan" if "using chatgpt" in said else "key" if "api key" in said else None)
    except (OSError, subprocess.SubprocessError) as exc:
        fields["last_error"] = f"Codex did not answer: {type(exc).__name__}"
    return _save(**fields)


def _seconds_left(until: Any) -> int:
    try:
        return max(0, int((datetime.fromisoformat(until) - datetime.now(timezone.utc)).total_seconds()))
    except (TypeError, ValueError):
        return 0


def connect(on: bool) -> None:
    if on and not check()["installed"]:
        raise ValueError("Codex is not installed on this PC. Install it, sign in with your ChatGPT account, then connect it here.")
    _save(connected=on)


def status(fresh: bool = False) -> dict[str, Any]:
    data = _load()
    if data.get("connected") and (fresh or not data.get("last_checked") or time.time() - datetime.fromisoformat(data["last_checked"]).timestamp() > CHECK_AGE):
        data = check()
    rest = _seconds_left(data.get("resting_until"))
    if not data.get("connected"):
        state, why = "off", "Not connected."
    elif not data.get("installed"):
        state, why = "not_installed", "Codex is not installed on this PC."
    elif data.get("signed_in") == "key":
        state, why = "blocked", "Codex is signed in with an API key, which bills for each use. Sign in with your ChatGPT plan instead: run codex login in a terminal."
    elif not data.get("signed_in"):
        state, why = "signed_out", "Codex is not signed in. Run codex login in a terminal, then check again."
    elif rest:
        state, why = "resting", data.get("resting_why") or "Your ChatGPT plan has reached its Codex limit."
    else:
        state, why = "ready", None
    return {"id": ACCOUNT_ID, "status": state, "why": why, "resting_until": data.get("resting_until") if rest else None, "until_known": bool(data.get("until_known")) if rest else False,
            **{k: data.get(k) for k in ("connected", "installed", "path", "version", "signed_in", "last_checked", "last_ok", "last_error")}}


def account() -> dict[str, Any] | None:
    """The same shape as the other accounts. None until the owner connects it."""
    s = status()
    if not s["connected"]:
        return None
    data = _load()
    return {"id": ACCOUNT_ID, "name": NAME, "provider": "codex", "kind": "cli", "auth_method": "own sign-in", "source": "local", "storage": "Codex keeps its own sign-in", "masked_key": "no key stored",
            "enabled": True, "is_default": True, "removable": True, "free_plan": False, "base_url": None, "created_at": None, "own_limits": True, "limit_group": ACCOUNT_ID, "limits": [], "credit": None,
            "status": {"ready": "connected", "resting": "cooldown", "signed_out": "signed_out"}.get(s["status"], "offline"), "auth_expires_at": None, "last_checked": s["last_checked"], "last_ok": s["last_ok"],
            "last_error": s["last_error"] or s["why"], "cooldown_s": _seconds_left(s["resting_until"]), "cooldown_until": s["resting_until"], "cooldown_reason": s["why"] if s["status"] == "resting" else None,
            "requests": int(data.get("requests") or 0), "failures": int(data.get("failures") or 0), "quota_note": "Uses your ChatGPT plan. Codex does not report how much is left.", "unreachable_s": 0}


def account_id() -> str:
    return ACCOUNT_ID


def leads() -> list[dict[str, Any]]:
    if status()["status"] != "ready":
        return []
    return [{"provider": "codex", "model": "default", "key": "codex:default", "tier": "your ChatGPT plan", "free_verified": False, "context_length": None, "selection_reason": "Codex is connected and available"}]


def _count(ok: bool, error: str | None = None) -> None:
    with _LOCK:
        data = _load()
        _save(requests=int(data.get("requests") or 0) + 1, failures=int(data.get("failures") or 0) + (not ok), last_error=error, **({"last_ok": iso_now()} if ok else {}))


def _reset_in(said: str) -> float | None:
    """Seconds until the limit ends, only when Codex says how long: "try again in 2 days 3 hours 5 minutes"."""
    m = re.search(r"(?i)(?:try again|resets?) in ((?:\d+\s*(?:days?|hours?|minutes?|seconds?|[dhms])\b[\s,and]*)+)", said)
    if not m:
        return None
    return sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u[0].lower()] for n, u in re.findall(r"(?i)(\d+)\s*(d|h|m|s)", m[1])) or None


def call(messages: list[dict[str, str]], timeout: int = 150) -> dict[str, Any]:
    s = status()
    if s["status"] != "ready":
        raise ProviderError("unavailable", s["why"] or "Codex is not available.", 0)
    prompt = "Answer in words only. Do not use any tool, run any command or read any file.\n\n" + "\n\n".join(files.words(m["content"]) for m in messages)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pictures-", dir=WORK_DIR.parent, ignore_cleanup_errors=True) as near:  # it takes pictures as files, which are gone afterwards
        shown = []
        for i, (ending, data) in enumerate(p for m in messages if isinstance(m["content"], list) for p in files.pictures(m["content"])):
            shown.append(Path(near) / f"{i}{ending}")
            shown[-1].write_bytes(data)
        return _run_it(s["path"], prompt, shown, timeout)


def _run_it(path: str, prompt: str, shown: list[Path], timeout: int) -> dict[str, Any]:
    args = [*_command(path), "exec", *(x for p in shown for x in ("--image", str(p))), "--json", "--ephemeral", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never",
            *(x for name in OFF for x in ("--disable", name)), "-c", 'web_search="disabled"', "-C", str(WORK_DIR), "-"]
    started = time.monotonic()
    try:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_environment(), cwd=WORK_DIR, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        _count(False, "Codex could not be started")
        raise ProviderError("network", f"Codex could not be started: {type(exc).__name__}", 120) from None
    cancel, ended, stopped, errors = call_context().get("cancel"), threading.Event(), [], []

    def watch() -> None:
        while not ended.wait(0.2):
            asked = cancel is not None and cancel.is_set()
            if asked or time.monotonic() - started > timeout:
                stopped.append("cancelled" if asked else "timeout")
                proc.kill()
                return

    def feed() -> None:
        try:
            proc.stdin.write(prompt.encode("utf-8"))
            proc.stdin.close()
        except OSError:
            pass  # it ended early; the exit code says why

    reader = threading.Thread(target=lambda: errors.append(proc.stderr.read(65536)), daemon=True)
    for t in (threading.Thread(target=watch, daemon=True), threading.Thread(target=feed, daemon=True), reader):
        t.start()
    text, said, usage, size, tool = "", "", {}, 0, None
    try:
        for raw in proc.stdout:
            size += len(raw)
            if size > MAX_OUTPUT:
                proc.kill()
                raise ProviderError("response_too_large", "Codex's answer was too large.", 60)
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            item = event.get("item") if isinstance(event.get("item"), dict) else {}
            if item and item.get("type") not in QUIET:
                tool = str(item.get("type"))[:40]
                proc.kill()
                break
            if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                text = str(item.get("text") or "")
            elif event.get("type") == "turn.completed":
                usage = event.get("usage") or {}
            elif event.get("type") in ("turn.failed", "error"):
                error = event.get("error")
                said = str((error.get("message") if isinstance(error, dict) else error) or event.get("message") or "")
        code = proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        code = -1
    finally:
        ended.set()
        if proc.poll() is None:
            proc.kill()
        reader.join(2)
        for pipe in (proc.stdout, proc.stderr):
            pipe.close()
    if tool:
        _count(False, "Codex tried to use a tool")
        raise ProviderError("provider_error", f"Codex was stopped because it began to use a tool ({tool}). SWARM only takes its words.", 600)
    if stopped:
        _count(False, "Stopped" if stopped[0] == "cancelled" else "Took too long")
        raise ProviderError(stopped[0], "Codex was stopped." if stopped[0] == "cancelled" else f"Codex took longer than {timeout}s.", 0 if stopped[0] == "cancelled" else 60)
    if code or not text.strip() or said:
        said = redact((said or (errors[0].decode("utf-8", "replace") if errors else "")).strip())[:300]
        if re.search(r"(?i)usage limit|rate limit|hit your .*limit|\b429\b", said):
            left = _reset_in(said)
            _save(resting_until=datetime.fromtimestamp(time.time() + (left or 3600), timezone.utc).isoformat(), until_known=bool(left), resting_why="Your ChatGPT plan has reached its Codex limit.")
            _count(False, "Plan limit reached")
            out = ProviderError("rate_limited", "Your ChatGPT plan has reached its Codex limit.", int(left or 3600))
            out.resets_at = _load()["resting_until"] if left else None
            raise out
        if re.search(r"(?i)log ?in|sign ?in|unauthori[sz]ed|\b401\b", said):
            _save(signed_in=None)
            _count(False, "Sign-in has expired")
            raise ProviderError("auth_failed", "Codex is not signed in any more.", 600)
        _count(False, said or f"Exit code {code}")
        raise ProviderError("provider_error", f"Codex failed (exit code {code}): {said}", 300)
    _count(True)
    return {"text": text, "model": NAME, "latency_ms": round((time.monotonic() - started) * 1000, 1), "account_id": ACCOUNT_ID,
            "usage": {"prompt_tokens": usage.get("input_tokens"), "completion_tokens": usage.get("output_tokens"), "cost": None, "plan": True}}
