"""The owner's own GitHub Copilot program, signed in with their GitHub account.

SWARM starts the official `copilot` command in its documented mode for scripts and takes
the words it prints. It never reads, copies or stores the sign-in, and it uses one account
only. Each message uses AI credits of the owner's Copilot plan, and GitHub can bill more
than the plan if the owner allowed that there. So nothing here is ever used by itself:
Copilot answers only a message that the owner sent to it, with a ceiling for that message.
It runs in an empty folder without any tool, and it may not start other programs.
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
from typing import Any

import auto_swarm_files as files
from auto_swarm_base import STATE_DIR, ProviderError, atomic_write_json, call_context, iso_now, read_json, redact, scrubbed_env

STATE_FILE = STATE_DIR / "copilot.json"
WORK_DIR = STATE_DIR / "copilot-cli"  # empty on purpose
ACCOUNT_ID = "local:copilot"
NAME = "Copilot"
INSTALL_URL = "https://docs.github.com/en/copilot/how-tos/set-up/install-copilot-cli"
NOTE = "Each message uses AI credits of your Copilot plan. To rule out extra costs, set the budget for extra use to 0 in your GitHub billing settings. On a personal plan, GitHub may use what you send to train AI unless you turn that off in your Copilot settings."
MOST_CREDITS = 30  # for one message; GitHub counts one credit as one US cent
REFUSED = ("shell", "write", "read", "url", "memory")
CHECK_AGE = 600
MAX_OUTPUT = 2 * 1024 * 1024
SIGNED_OUT = re.compile(r"(?i)no authentication|not (?:logged|signed) in|authenticat\w+ (?:required|failed)|copilot login|please (?:log|sign) in|unauthori[sz]ed|\b401\b")
AT_LIMIT = re.compile(r"(?i)quota|rate.?limit|usage limit|credits? (?:limit|exhausted|used up)|out of (?:ai )?credits|(?:monthly|budget) limit|\b402\b|\b429\b")
_LOCK = threading.RLock()


def find() -> str | None:
    """The real program. A .cmd wrapper would pass arguments through a shell, so the program behind it is used."""
    found = shutil.which("copilot")
    if not found:
        return None
    path = Path(found)
    if os.name == "nt" and path.suffix.lower() != ".exe":
        inside = path.parent / "node_modules" / "@github" / "copilot"
        return next((str(p) for p in sorted(inside.glob("node_modules/@github/copilot-win32-*/copilot.exe"))), None) if inside.is_dir() else None
    return str(path)


def _environment() -> dict[str, str]:
    """Its own sign-in only: no token, no other provider and no allowance from a Windows variable."""
    env = {k: v for k, v in scrubbed_env().items() if not k.upper().startswith(("COPILOT", "GITHUB", "GH_"))}
    if os.environ.get("COPILOT_HOME"):
        env["COPILOT_HOME"] = os.environ["COPILOT_HOME"]
    env.update(COPILOT_ALLOW_PROCESS_SPAWN="0", COPILOT_PLUGIN_DIR_ONLY="true", COPILOT_AUTO_UPDATE="false", COPILOT_DISABLE_DESKTOP_NOTIFICATIONS="1")
    return env


def _command(path: str) -> list[str]:
    return [path]


def _load() -> dict[str, Any]:
    data = read_json(STATE_FILE, {})
    return data if isinstance(data, dict) else {}


def _save(**fields: Any) -> dict[str, Any]:
    with _LOCK:
        data = {**_load(), **fields}
        atomic_write_json(STATE_FILE, data)
        return data


def check() -> dict[str, Any]:
    """Is it there, and which version. It has no command that tells who is signed in, so the first message shows that."""
    path = find()
    if not path:
        return _save(installed=False, path=None, version=None, last_checked=iso_now())
    fields: dict[str, Any] = {"installed": True, "path": path, "last_checked": iso_now()}
    try:
        done = subprocess.run([*_command(path), "--version"], capture_output=True, stdin=subprocess.DEVNULL, timeout=20, env=_environment(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        version = re.search(r"\d+\.\d+(?:\.\d+)?", done.stdout.decode("utf-8", "replace"))
        fields["version"] = version and version[0]
    except (OSError, subprocess.SubprocessError) as exc:
        fields["last_error"] = f"Copilot did not answer: {type(exc).__name__}"
    return _save(**fields)


def _seconds_left(until: Any) -> int:
    try:
        return max(0, int((datetime.fromisoformat(until) - datetime.now(timezone.utc)).total_seconds()))
    except (TypeError, ValueError):
        return 0


def connect(on: bool) -> None:
    if on and not check()["installed"]:
        raise ValueError("GitHub Copilot is not installed on this PC. Install its command line program, sign in with your GitHub account, then connect it here.")
    _save(connected=on, signed_in=None)


def status(fresh: bool = False) -> dict[str, Any]:
    data = _load()
    if data.get("connected") and (fresh or not data.get("last_checked") or time.time() - datetime.fromisoformat(data["last_checked"]).timestamp() > CHECK_AGE):
        data = check()
    if fresh and data.get("signed_in") is False:
        data = _save(signed_in=None)  # the owner may have signed in since; the next message shows it
    rest = _seconds_left(data.get("resting_until"))
    if not data.get("connected"):
        state, why = "off", "Not connected."
    elif not data.get("installed"):
        state, why = "not_installed", "GitHub Copilot is not installed on this PC."
    elif data.get("signed_in") is False:
        state, why = "signed_out", "Copilot is not signed in. Run copilot login in a terminal, then check again."
    elif rest:
        state, why = "resting", data.get("resting_why") or "Your Copilot plan has reached its limit."
    else:
        state, why = "ready", None
    return {"id": ACCOUNT_ID, "status": state, "why": why, "resting_until": data.get("resting_until") if rest else None, "until_known": False,
            **{k: data.get(k) for k in ("connected", "installed", "path", "version", "signed_in", "last_checked", "last_ok", "last_error")}}


def account() -> dict[str, Any] | None:
    """The same shape as the other accounts. None until the owner connects it."""
    s = status()
    if not s["connected"]:
        return None
    data = _load()
    return {"id": ACCOUNT_ID, "name": NAME, "provider": "copilot", "kind": "cli", "auth_method": "own sign-in", "source": "local", "storage": "Copilot keeps its own sign-in", "masked_key": "no key stored",
            "enabled": True, "is_default": True, "removable": True, "free_plan": False, "base_url": None, "created_at": None, "own_limits": True, "limit_group": ACCOUNT_ID, "limits": [], "credit": None,
            "status": {"ready": "connected" if s["signed_in"] else "untested", "resting": "cooldown", "signed_out": "signed_out"}.get(s["status"], "offline"), "auth_expires_at": None, "last_checked": s["last_checked"], "last_ok": s["last_ok"],
            "last_error": s["last_error"] or s["why"], "cooldown_s": _seconds_left(s["resting_until"]), "cooldown_until": s["resting_until"], "cooldown_reason": s["why"] if s["status"] == "resting" else None,
            "requests": int(data.get("requests") or 0), "failures": int(data.get("failures") or 0), "quota_note": "Uses your Copilot plan, and only for messages you send to it. How many credits are left is unknown here.", "note": NOTE, "unreachable_s": 0}


def account_id() -> str:
    return ACCOUNT_ID


def leads() -> list[dict[str, Any]]:
    """For a message the owner sent to it. Nothing else may ask for this list."""
    if status()["status"] != "ready":
        return []
    return [{"provider": "copilot", "model": "default", "key": "copilot:default", "tier": "your Copilot plan", "free_verified": False, "context_length": None, "selection_reason": "You chose Copilot for this message"}]


def _count(ok: bool, error: str | None = None) -> None:
    with _LOCK:
        data = _load()
        _save(requests=int(data.get("requests") or 0) + 1, failures=int(data.get("failures") or 0) + (not ok), last_error=error, **({"last_ok": iso_now()} if ok else {}))


def _used(report: Path) -> dict[str, Any]:
    """The model that answered, its tokens and the credits, from Copilot's own report. Empty when it says nothing usable."""
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
        model, row = max(data["modelMetrics"].items(), key=lambda kv: kv[1]["usage"]["outputTokens"])
        return {"model": str(model)[:80], "prompt_tokens": int(row["usage"]["inputTokens"]), "completion_tokens": int(row["usage"]["outputTokens"]), "credits": round(data["totalNanoAiu"] / 1e9, 4)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def call(messages: list[dict[str, Any]], timeout: int = 150) -> dict[str, Any]:
    if "copilot" not in (call_context().get("owner_chose") or ()):
        raise ProviderError("not_allowed", "Copilot answers only messages that you send to it yourself.", 0)
    s = status()
    if s["status"] != "ready":
        raise ProviderError("unavailable", s["why"] or "Copilot is not available.", 0)
    prompt = "Answer in words only. Do not use any tool, run any command or read any file.\n\n" + "\n\n".join(files.words(m["content"]) for m in messages)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="copilot-", dir=STATE_FILE.parent, ignore_cleanup_errors=True) as near:
        return _run_it(s["path"], prompt, Path(near) / "usage.json", timeout)


def _run_it(path: str, prompt: str, report: Path, timeout: int) -> dict[str, Any]:
    # The prompt goes in through stdin, so it never shows in the list of running programs. No option that allows anything is ever given.
    args = [*_command(path), "--silent", "--no-color", "--stream", "off", "--available-tools=none", *(f"--deny-tool={t}" for t in REFUSED), "--disable-builtin-mcps", "--no-custom-instructions",
            "--no-ask-user", "--disallow-temp-dir", "--no-auto-update", f"--max-ai-credits={MOST_CREDITS}", f"--usage-output-file={report}"]
    started = time.monotonic()
    try:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_environment(), cwd=WORK_DIR, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        _count(False, "Copilot could not be started")
        raise ProviderError("network", f"Copilot could not be started: {type(exc).__name__}", 120) from None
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
    try:
        raw = proc.stdout.read(MAX_OUTPUT + 1)
        if len(raw) > MAX_OUTPUT:
            raise ProviderError("response_too_large", "Copilot's answer was too large.", 60)
        code = proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        code = -1
    finally:
        ended.set()
        if proc.poll() is None:
            proc.kill()
        reader.join(2)
        for pipe in (proc.stdout, proc.stderr):
            pipe.close()
    text, said = raw.decode("utf-8", "replace").strip(), (errors[0].decode("utf-8", "replace") if errors else "").strip()
    if stopped:
        _count(False, "Stopped" if stopped[0] == "cancelled" else "Took too long")
        raise ProviderError(stopped[0], "Copilot was stopped." if stopped[0] == "cancelled" else f"Copilot took longer than {timeout}s.", 0 if stopped[0] == "cancelled" else 60)
    if code or not text:
        said = redact(said or text)[:300]
        if SIGNED_OUT.search(said):
            _save(signed_in=False)
            _count(False, "Not signed in")
            raise ProviderError("auth_failed", "Copilot is not signed in. Run copilot login in a terminal, then check again under AI accounts.", 600)
        if AT_LIMIT.search(said):
            _save(resting_until=datetime.fromtimestamp(time.time() + 3600, timezone.utc).isoformat(), resting_why="Your Copilot plan has reached its limit.")
            _count(False, "Plan limit reached")
            raise ProviderError("rate_limited", "Your Copilot plan has reached its limit.", 3600)
        _count(False, said or f"Exit code {code}")
        raise ProviderError("provider_error", f"Copilot failed (exit code {code}): {said}", 300)
    used = _used(report)
    _count(True)
    _save(signed_in=True)
    return {"text": text, "model": used.get("model") or NAME, "latency_ms": round((time.monotonic() - started) * 1000, 1), "account_id": ACCOUNT_ID, "usage": {"prompt_tokens": used.get("prompt_tokens"), "completion_tokens": used.get("completion_tokens"), "cost": None, "credits": used.get("credits"), "plan": True}}
