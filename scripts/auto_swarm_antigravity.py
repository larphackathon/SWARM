"""The owner's own Google Antigravity program, signed in with their Google account.

SWARM starts the official `agy` command in its documented headless mode and reads its
event stream. It never reads, copies or stores the sign-in, and it uses one account only.
Google's terms do not allow pooling accounts, so nothing here is ever used by itself:
Antigravity answers only a message that the owner sent to it. It runs in an empty
folder, every tool is refused by its own permission rules, its paid credits stay off,
and the run is stopped if it begins to use a tool anyway.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import auto_swarm_files as files
from auto_swarm_base import STATE_DIR, ProviderError, atomic_write_json, call_context, iso_now, read_json, redact, scrubbed_env

STATE_FILE = STATE_DIR / "antigravity.json"
WORK_DIR = STATE_DIR / "antigravity-cli"  # empty on purpose
ACCOUNT_ID = "local:antigravity"
NAME = "Antigravity"
INSTALL_URL = "https://antigravity.google/docs/cli"
NOTE = "Google may use what you send to improve its products, and people there may read it, unless you change that in Antigravity's settings. Do not send confidential things."
QUIET = {"user_input", "agent_response", "checkpoint"}  # everything else means that it is doing something on its own
SETTINGS = {"agentMode": "", "toolPermission": "request-review", "allowNonWorkspaceAccess": False, "enableTerminalSandbox": True, "useG1Credits": False, "disableSlashCommands": True,
            "permissions": {"allow": [], "ask": [], "deny": [f"{a}(*)" for a in ("read_file", "write_file", "read_url", "execute_url", "download_url", "command", "mcp")]}}
CHECK_AGE = 600
SIGN_IN = re.compile(r"(?i)authentication required|log ?in\b|sign ?in\b|unauthori[sz]ed|\b401\b")
MAX_OUTPUT = 8 * 1024 * 1024
_LOCK = threading.RLock()


def find() -> str | None:
    """The real program, on the path or where its installer puts it. A .cmd wrapper would pass arguments through a shell, so it is not used."""
    found = shutil.which("agy")
    if found and (os.name != "nt" or Path(found).suffix.lower() == ".exe"):
        return found
    own = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "agy" / "bin" / "agy.exe"
    return str(own) if own.is_file() else None


def _environment() -> dict[str, str]:
    return {k: v for k, v in scrubbed_env().items() if not k.upper().startswith(("GOOGLE", "GEMINI", "AGY", "ANTIGRAVITY"))}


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


def check(sign_in: bool = False) -> dict[str, Any]:
    """Is it there, which version, and is someone signed in. Its command for the usage of the plan tells that without asking a model, but takes some seconds."""
    path = find()
    if not path:
        return _save(installed=False, path=None, version=None, last_checked=iso_now())
    fields: dict[str, Any] = {"installed": True, "path": path, "last_checked": iso_now()}
    try:
        version = re.search(r"\d+\.\d+[\w.-]*", _run([*_command(path), "--version"], 20))
        fields["version"] = version and version[0]
        if sign_in and version and tuple(map(int, re.findall(r"\d+", version[0])[:3])) >= (1, 5, 22):  # older ones do not know the command
            told = _run([*_command(path), "usage", "--json"], 30)
            fields["signed_in"] = False if SIGN_IN.search(told) else True if told.lstrip().startswith(("{", "[")) else None
    except (OSError, subprocess.SubprocessError) as exc:
        fields["last_error"] = f"Antigravity did not answer: {type(exc).__name__}"
    return _save(**fields)


def _seconds_left(until: Any) -> int:
    try:
        return max(0, int((datetime.fromisoformat(until) - datetime.now(timezone.utc)).total_seconds()))
    except (TypeError, ValueError):
        return 0


def connect(on: bool) -> None:
    if on and not check()["installed"]:
        raise ValueError("Antigravity is not installed on this PC. Install its command line program, sign in with your Google account, then connect it here.")
    _save(connected=on, signed_in=None)


def status(fresh: bool = False) -> dict[str, Any]:
    data = _load()
    if data.get("connected") and (fresh or not data.get("last_checked") or time.time() - datetime.fromisoformat(data["last_checked"]).timestamp() > CHECK_AGE):
        data = check(sign_in=fresh)
    rest = _seconds_left(data.get("resting_until"))
    if not data.get("connected"):
        state, why = "off", "Not connected."
    elif not data.get("installed"):
        state, why = "not_installed", "Antigravity is not installed on this PC."
    elif data.get("signed_in") is False:
        state, why = "signed_out", "Antigravity is not signed in. Run agy in a terminal and sign in, then check again."
    elif rest:
        state, why = "resting", data.get("resting_why") or "Your Antigravity plan has reached its limit."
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
    return {"id": ACCOUNT_ID, "name": NAME, "provider": "antigravity", "kind": "cli", "auth_method": "own sign-in", "source": "local", "storage": "Antigravity keeps its own sign-in", "masked_key": "no key stored",
            "enabled": True, "is_default": True, "removable": True, "free_plan": False, "base_url": None, "created_at": None, "own_limits": True, "limit_group": ACCOUNT_ID, "limits": [], "credit": None,
            "status": {"ready": "connected" if s["signed_in"] else "untested", "resting": "cooldown", "signed_out": "signed_out"}.get(s["status"], "offline"), "auth_expires_at": None, "last_checked": s["last_checked"], "last_ok": s["last_ok"],
            "last_error": s["last_error"] or s["why"], "cooldown_s": _seconds_left(s["resting_until"]), "cooldown_until": s["resting_until"], "cooldown_reason": s["why"] if s["status"] == "resting" else None,
            "requests": int(data.get("requests") or 0), "failures": int(data.get("failures") or 0), "quota_note": "Uses your Google account's Antigravity plan, and only for messages you send to it.", "note": NOTE, "unreachable_s": 0}


def account_id() -> str:
    return ACCOUNT_ID


def leads() -> list[dict[str, Any]]:
    """For a message the owner sent to it. Nothing else may ask for this list."""
    if status()["status"] != "ready":
        return []
    return [{"provider": "antigravity", "model": "default", "key": "antigravity:default", "tier": "your Google account", "free_verified": False, "context_length": None, "selection_reason": "You chose Antigravity for this message"}]


def _count(ok: bool, error: str | None = None) -> None:
    with _LOCK:
        data = _load()
        _save(requests=int(data.get("requests") or 0) + 1, failures=int(data.get("failures") or 0) + (not ok), last_error=error, **({"last_ok": iso_now()} if ok else {}))


def _reset_in(said: str) -> float | None:
    """Seconds until the limit ends, only when Antigravity says how long: "try again in 2 days 3 hours 5 minutes"."""
    m = re.search(r"(?i)(?:try again|resets?) in ((?:\d+\s*(?:days?|hours?|minutes?|seconds?|[dhms])\b[\s,and]*)+)", said)
    if not m:
        return None
    return sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u[0].lower()] for n, u in re.findall(r"(?i)(\d+)\s*(d|h|m|s)", m[1])) or None


def call(messages: list[dict[str, Any]], timeout: int = 150) -> dict[str, Any]:
    if "antigravity" not in (call_context().get("owner_chose") or ()):
        raise ProviderError("not_allowed", "Antigravity answers only messages that you send to it yourself.", 0)
    s = status()
    if s["status"] != "ready":
        raise ProviderError("unavailable", s["why"] or "Antigravity is not available.", 0)
    prompt = "Answer in words only. Do not use any tool, run any command or read any file.\n\n" + "\n\n".join(files.words(m["content"]) for m in messages)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    args = [*_command(s["path"]), "--input-format", "stream-json", "--output-format", "stream-json", "--disable-slash-commands", "--sandbox",
            "--print-timeout", f"{max(30, timeout - 5)}s", "--settings", json.dumps(SETTINGS)]
    started = time.monotonic()
    try:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_environment(), cwd=WORK_DIR, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        _count(False, "Antigravity could not be started")
        raise ProviderError("network", f"Antigravity could not be started: {type(exc).__name__}", 120) from None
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
            proc.stdin.write(json.dumps({"event": "user", "message": {"content": prompt}}).encode("utf-8") + b"\n")
            proc.stdin.close()
        except OSError:
            pass  # it ended early; the exit code says why

    reader = threading.Thread(target=lambda: errors.append(proc.stderr.read(65536)), daemon=True)
    for t in (threading.Thread(target=watch, daemon=True), threading.Thread(target=feed, daemon=True), reader):
        t.start()
    text, said, usage, size, tool, parts = "", "", {}, 0, None, []
    try:
        for raw in proc.stdout:
            size += len(raw)
            if size > MAX_OUTPUT:
                proc.kill()
                raise ProviderError("response_too_large", "Antigravity's answer was too large.", 60)
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            step = event.get("step_update") if isinstance(event.get("step_update"), dict) else {}
            mode = (event.get("init") or {}).get("permission_mode") if event.get("event") == "init" else None
            if step and step.get("step_type") not in QUIET or mode not in (None, "request-review"):
                tool = str(step.get("tool_name") or step.get("step_type") or f"mode {mode}")[:40]
                proc.kill()
                break
            if step.get("step_type") == "agent_response":
                parts.append(str(step.get("text_delta") or ""))
            elif event.get("event") == "result":
                result = event.get("result") if isinstance(event.get("result"), dict) else event
                usage = result.get("usage") or {}
                text = str(result.get("response") or "") or "".join(parts)
                if result.get("status") not in (None, "SUCCESS", "OK", "COMPLETED"):
                    said = str(result.get("error") or result.get("status"))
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
        _count(False, "Antigravity tried to use a tool")
        raise ProviderError("provider_error", f"Antigravity was stopped because it began to use a tool ({tool}). SWARM only takes its words.", 600)
    if stopped:
        _count(False, "Stopped" if stopped[0] == "cancelled" else "Took too long")
        raise ProviderError(stopped[0], "Antigravity was stopped." if stopped[0] == "cancelled" else f"Antigravity took longer than {timeout}s.", 0 if stopped[0] == "cancelled" else 60)
    if code or not text.strip() or said:
        said = redact((said or (errors[0].decode("utf-8", "replace") if errors else "")).strip())[:300]
        if re.search(r"(?i)quota|usage limit|rate limit|resource.exhausted|hit your .*limit|\b429\b", said):
            left = _reset_in(said)
            _save(resting_until=datetime.fromtimestamp(time.time() + (left or 3600), timezone.utc).isoformat(), until_known=bool(left), resting_why="Your Antigravity plan has reached its limit.")
            _count(False, "Plan limit reached")
            out = ProviderError("rate_limited", "Your Antigravity plan has reached its limit.", int(left or 3600))
            out.resets_at = _load()["resting_until"] if left else None
            raise out
        if SIGN_IN.search(said):
            _save(signed_in=False)
            _count(False, "Sign-in has expired")
            raise ProviderError("auth_failed", "Antigravity is not signed in any more.", 600)
        _count(False, said or f"Exit code {code}")
        raise ProviderError("provider_error", f"Antigravity failed (exit code {code}): {said}", 300)
    _count(True)
    _save(signed_in=True)
    return {"text": text, "model": NAME, "latency_ms": round((time.monotonic() - started) * 1000, 1), "account_id": ACCOUNT_ID,
            "usage": {"prompt_tokens": usage.get("input_tokens"), "completion_tokens": usage.get("output_tokens"), "cost": None, "plan": True}}
