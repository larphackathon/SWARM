"""What a new copy of SWARM found on this PC, and what the owner said about it.

A new copy uses nothing it finds: no key from a Windows variable, no program that is
signed in, no model that runs here. It shows what is there and waits for a yes. The
answers are kept in this copy's own folder, so another copy asks again.

A copy that was already in use before this file existed keeps what it used.
"""
from __future__ import annotations

import os
import threading
from typing import Any

from auto_swarm_base import STATE_DIR, atomic_write_json, iso_now, read_json

FILE = STATE_DIR / "setup.json"
USED_BEFORE = ("env:openrouter", "env:gemini", "env:groq", "local:claude", "pc:qwen", "pc:muse", "pc:ollama")  # what older versions used without asking
SIGNS = ("accounts.json", "state.json", "requests.jsonl", "chat", "runs")  # any of these means that this copy has been in use
KEYS = {"openrouter": ("OPENROUTER_API_KEY",), "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "groq": ("GROQ_API_KEY",)}
_LOCK = threading.RLock()


def load() -> dict[str, Any]:
    with _LOCK:
        data = read_json(FILE, None)
        if isinstance(data, dict) and isinstance(data.get("answers"), dict):
            return data
        if FILE.exists():  # it cannot be read, so nothing counts as allowed until the owner answers again
            return {"done": False, "answers": {}}
        used = any((FILE.parent / name).exists() for name in SIGNS)
        data = {"version": 1, "done": used, "since": iso_now(), "answers": dict.fromkeys(USED_BEFORE, "yes") if used else {}}
        atomic_write_json(FILE, data)
        return data


def answer_of(item: str) -> str | None:
    said = load()["answers"].get(item)
    return said if said in ("yes", "no") else None


def allowed(item: str) -> bool:
    return answer_of(item) == "yes"


def answer(item: str, use: bool) -> None:
    with _LOCK:
        data = load()
        data["answers"][item] = "yes" if use else "no"
        atomic_write_json(FILE, data)


def done() -> None:
    with _LOCK:
        atomic_write_json(FILE, {**load(), "done": True})


def key_variable(provider: str) -> str | None:
    """The name of the Windows variable that holds a key for this provider. Only the name: whether it may be used is another question."""
    return next((name for name in KEYS.get(provider, ()) if os.environ.get(name)), None)


def key_from_windows(provider: str) -> str | None:
    """The key itself, and only after the owner's yes."""
    name = key_variable(provider)
    return os.environ[name] if name and allowed(f"env:{provider}") else None
