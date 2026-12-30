"""Shared primitives for the standalone SWARM engine.

Kept free of imports from the other auto_swarm modules so the engine can be
run as a script without loading two copies of the same exception classes.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import os
import re
import socket
import tempfile
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = ROOT / ".auto-swarm"

SECRET_RE = re.compile(
    r"(?:freellmapi-[A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9_-]{16,}|AIza[A-Za-z0-9_-]{20,}|gsk_[A-Za-z0-9_-]{16,}|"
    r"nvapi-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|Bearer\s+[A-Za-z0-9._~+/=-]{12,})",
    re.IGNORECASE,
)
SECRET_ENV_NAMES = ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY")
SECRET_ENV_RE = re.compile(r"(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH|COOKIE)", re.IGNORECASE)

_KNOWN_SECRETS: set[str] = set()
_SECRETS_LOCK = threading.Lock()


def register_secret(value: str | None) -> None:
    """Remember a decrypted credential so redact() masks it whatever its format."""
    if value and len(value) >= 8:
        with _SECRETS_LOCK:
            _KNOWN_SECRETS.add(value)


def port_open(port: int) -> bool:
    """Whether a local program listens there. Windows retries a refused loopback connection for about 2 s, so do not wait for that."""
    with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), timeout=0.25):
        return True
    return False


def redact(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    out = text
    with _SECRETS_LOCK:
        known = list(_KNOWN_SECRETS)
    known += [v for v in (os.environ.get(n) for n in SECRET_ENV_NAMES) if v and len(v) >= 8]
    for value in known:
        if value in out:
            out = out.replace(value, "[REDACTED]")
    return SECRET_RE.sub("[REDACTED]", out)


def holds_known_secret(text: str) -> bool:
    """Whether a key that SWARM knows stands in this text, whatever it looks like."""
    with _SECRETS_LOCK:
        known = list(_KNOWN_SECRETS)
    return any(v in text for v in [*known, *(v for v in (os.environ.get(n) for n in SECRET_ENV_NAMES) if v and len(v) >= 8)])


def scrubbed_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for child processes, without anything that looks like a credential."""
    env = {k: v for k, v in os.environ.items() if not SECRET_ENV_RE.search(k)}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra or {})
    return env


class ProviderError(RuntimeError):
    def __init__(self, category: str, message: str, cooldown_seconds: int = 120):
        super().__init__(redact(message))
        self.category = category
        self.cooldown_seconds = cooldown_seconds
        self.account_id: str | None = None
        self.whole_account = False  # the limit covers everything this account does, not one model
        self.resets_at: str | None = None  # only when the provider said when the limit ends
        self.try_other_account = False  # another account of the owner's can take the same request now


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat()


def parse_retry_after(headers: Any) -> int:
    if not headers:
        return 120
    raw = headers.get("Retry-After")
    if raw:
        try:
            return max(5, min(int(raw), 3600))
        except ValueError:
            try:
                return max(5, min(int((parsedate_to_datetime(raw) - utc_now()).total_seconds()), 3600))
            except (ValueError, TypeError):
                pass
    reset = headers.get("X-RateLimit-Reset")
    if reset:
        try:
            value = float(reset)
            dt = datetime.fromtimestamp(value / 1000.0 if value > 1e11 else value, timezone.utc)  # some send milliseconds, some seconds
            return max(5, min(int((dt - utc_now()).total_seconds()), 3600))
        except (ValueError, TypeError, OverflowError, OSError):
            pass
    return 180


def replace_with_retry(src: str | Path, dst: str | Path) -> None:
    """os.replace, tolerating the brief sharing violations Windows raises while a reader has dst open."""
    for attempt in range(8):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.02 * (attempt + 1))


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        replace_with_retry(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


_JSONL_LOCK = threading.Lock()


def append_jsonl(path: Path, row: dict[str, Any]) -> None:
    line = redact(json.dumps(row, ensure_ascii=False)) + "\n"
    with _JSONL_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)


def read_jsonl(path: Path, limit: int | None = None) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    rows: list[dict[str, Any]] = []
    for line in lines[-limit:] if limit else lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


# Attribution for every model request: which run, role and subtask asked for it.
_CALL_CONTEXT: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar("swarm_call_context", default={})


def call_context() -> dict[str, Any]:
    return dict(_CALL_CONTEXT.get())


@contextlib.contextmanager
def attributed(**fields: Any) -> Iterator[None]:
    token = _CALL_CONTEXT.set({**_CALL_CONTEXT.get(), **fields})
    try:
        yield
    finally:
        _CALL_CONTEXT.reset(token)
