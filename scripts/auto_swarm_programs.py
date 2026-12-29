"""The AI programs with their own sign-in that SWARM can work with, and what is still missing for each on this PC.

Looking uses nothing: a program is only asked for its version and whether someone is signed in. Nothing is installed
here. The page shows the maker's own steps and the owner does them.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import auto_swarm_antigravity as antigravity
import auto_swarm_claude as claude
import auto_swarm_codex as codex
import auto_swarm_copilot as copilot
import auto_swarm_setup as setup

PROGRAMS: dict[str, dict[str, Any]] = {
    "claude": {"tool": claude, "name": "Claude Code", "get": "https://code.claude.com/docs/en/setup", "install": "irm https://claude.ai/install.ps1 | iex", "sign_in": "claude", "with": "your Claude plan"},
    "codex": {"tool": codex, "name": "Codex", "get": codex.INSTALL_URL, "install": "npm install -g @openai/codex", "sign_in": "codex login", "with": "your ChatGPT account"},
    "copilot": {"tool": copilot, "name": "GitHub Copilot", "get": copilot.INSTALL_URL, "install": "npm install -g @github/copilot", "sign_in": "copilot login", "with": "your GitHub account"},
    "antigravity": {"tool": antigravity, "name": "Google Antigravity", "get": antigravity.INSTALL_URL, "install": None, "sign_in": "agy", "with": "your Google account"},
}
KEEP_SECONDS = 20
_LOCK = threading.Lock()
_SEEN: dict[str, Any] = {"at": 0.0, "rows": {}}


def _look(pid: str) -> dict[str, Any]:
    """Whether it is there and signed in. None for the sign-in means that the program does not tell."""
    tool = PROGRAMS[pid]["tool"]
    if not tool.find():
        return {"path": None, "version": None, "signed_in": None}
    if pid == "copilot":
        tool.status(fresh=True)  # after "not signed in" the owner may have signed in, which the next message shows
    seen = tool.check(sign_in=True) if pid == "antigravity" else tool.check()
    on = seen.get("signed_in")
    return {"path": seen.get("path") or tool.find(), "version": seen.get("version"), "signed_in": None if pid == "copilot" and on is not False else on if pid == "antigravity" else on or False}


def connected(pid: str) -> bool:
    return setup.allowed(claude.ACCOUNT_ID) if pid == "claude" else bool(PROGRAMS[pid]["tool"].status()["connected"])


def _steps(p: dict[str, Any], state: str) -> list[dict[str, Any]]:
    steps = []
    if state == "missing":
        steps.append({"text": f"Install {p['name']}. Its own page shows how." if not p["install"] else f"Install {p['name']} with this command, or as its own page shows.", "command": p["install"], "url": p["get"]})
    if state in ("missing", "signed_out"):
        steps += [{"text": f"Open a terminal, run this and sign in with {p['with']}.", "command": p["sign_in"], "url": None}, {"text": "Come back here and press Look again.", "command": None, "url": None}]
    return steps


def rows(fresh: bool = False) -> list[dict[str, Any]]:
    with _LOCK:
        if fresh or not _SEEN["rows"] or time.monotonic() - _SEEN["at"] > KEEP_SECONDS:
            with ThreadPoolExecutor(len(PROGRAMS)) as pool:
                _SEEN.update(rows=dict(zip(PROGRAMS, pool.map(_look, PROGRAMS))), at=time.monotonic())
        seen = dict(_SEEN["rows"])
    out = []
    for pid, p in PROGRAMS.items():
        tool, here, why = p["tool"], seen[pid], None
        on = connected(pid)
        now = tool.status() if on else None
        if not here["path"]:
            state, why = "missing", "It is not installed on this PC."
        elif now and now["status"] in ("ready", "resting"):
            state, why = "ready", now["why"]
        elif now:
            state, why = "signed_out", now["why"]
        elif here["signed_in"] is False:
            state, why = "signed_out", "It is installed, but nobody is signed in."
        elif setup.answer_of(tool.ACCOUNT_ID) == "no":
            state, why = "off", "You said no to it. SWARM does not use it."
        else:
            state, why = "found", "SWARM uses it only after your yes." if here["signed_in"] else "Its first answer shows whether somebody is signed in."
        out.append({"id": pid, "name": p["name"], "state": state, "path": here["path"], "version": here["version"], "why": why, "steps": _steps(p, state), "account_id": tool.ACCOUNT_ID,
                    "note": f"It answers only messages you send to it. {tool.NOTE}" if pid in ("copilot", "antigravity") else None})
    return out
