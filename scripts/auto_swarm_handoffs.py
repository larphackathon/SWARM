"""The history of every handoff: who stopped, who continued, why, and what went along.

Missions record their own handoffs. This module only reads those records, so the
history cannot disagree with the missions it describes.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import auto_swarm as engine

KINDS = ("account", "model", "provider", "location", "specialist")
LOCAL = {"ollama", "local"}
REASONS = {
    "rate_limited": "reached its limit", "timeout": "took too long", "network": "could not be reached", "auth_failed": "its sign-in was refused", "auth_missing": "no account was available",
    "overloaded": "was too busy", "http_error": "answered with an error", "provider_error": "answered with an error", "model_unavailable": "is no longer offered", "credit_limit": "has no credit left",
    "empty_response": "gave no answer", "reasoning_only": "gave no answer", "truncated": "stopped halfway", "invalid_json": "sent something unreadable", "answer rejected": "its answer did not pass",
    "unavailable": "was not available", "not_allowed": "may not do this kind of step", "cooldown": "needs a pause", "checks failed": "the checks failed", "review found faults": "the review found faults", "nonzero_cost": "reported a price",
}
_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_LOCK = threading.Lock()


def _name(key: str | None) -> str:
    return (key or "").split(":", 1)[-1] or "nobody"


def plain(code: Any) -> str:
    """What went wrong, for someone who does not know the codes."""
    return REASONS.get(str(code), "could not do it")


def kind_of(s: dict[str, Any]) -> str:
    if s.get("kind") in KINDS:
        return s["kind"]
    a, b = str(s.get("from") or "").split(":", 1)[0], str(s.get("to") or "").split(":", 1)[0]
    if not a or not b or a == b:
        return "model"
    return "location" if (a in LOCAL) != (b in LOCAL) else "provider"


def describe(s: dict[str, Any], accounts: dict[str, str] | None = None) -> str:
    """One plain sentence. It says only what the record holds."""
    names = accounts or {}
    why = REASONS.get(str(s.get("reason")), str(s.get("reason") or "no reason was recorded"))
    if s["kind"] == "specialist":
        return f"The {s['from']} step handed over to {s['to']}: {why}."
    if not s.get("to"):
        return f"{_name(s.get('from'))} stopped: {why}. Nobody took over."
    if s["kind"] == "account":
        return f"{_name(s['from'])} moved from {names.get(s.get('from_account'), 'one account')} to {names.get(s.get('to_account'), 'another account')}: {why}."
    return f"{_name(s['to'])} took over from {_name(s['from'])}: {why}." if s.get("from") else f"{_name(s['to'])} took over: {why}."


def of_record(record: dict[str, Any]) -> list[dict[str, Any]]:
    agents = record.get("agents") if isinstance(record.get("agents"), dict) else {}
    rows = []
    for i, s in enumerate(record.get("switches") or [], 1):
        if not isinstance(s, dict):
            continue
        agent = s.get("agent")
        rows.append({"id": s.get("id") or f"{record.get('id')}-{i}", "at": s.get("at"), "mission_id": record.get("id"), "goal": str(record.get("goal") or "")[:160], "agent": agent,
                     "task_id": s.get("task_id"), "role": s.get("role") or (agents.get(agent) or {}).get("role"), "kind": kind_of(s), "from": s.get("from"), "to": s.get("to"),
                     "from_account": s.get("from_account"), "to_account": s.get("to_account"), "reason": s.get("reason"), "outcome": s.get("outcome"), "carried": s.get("carried")})
    return rows


def _all(live: dict[str, Any] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in engine.RUNS_DIR.glob("*.json") if engine.RUNS_DIR.exists() else []:
        if live and path.stem == live.get("id"):
            continue
        try:
            changed = path.stat().st_mtime
            with _LOCK:
                known = _CACHE.get(str(path))
            if not known or known[0] != changed:
                known = (changed, of_record(json.loads(path.read_text(encoding="utf-8"))))
                with _LOCK:
                    _CACHE[str(path)] = known
            rows += known[1]
        except (OSError, ValueError, AttributeError):
            continue
    return rows + (of_record(live) if live else [])


def search(query: str = "", kind: str = "", mission: str = "", offset: int = 0, limit: int = 50, *, live: dict[str, Any] | None = None,
           accounts: dict[str, str] | None = None) -> dict[str, Any]:
    if kind and kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}.")
    words = query.lower().split()
    found = []
    for row in _all(live):
        if (kind and row["kind"] != kind) or (mission and row["mission_id"] != mission):
            continue
        full = {**row, "detail": describe(row, accounts)}
        text = " ".join(str(full.get(k) or "") for k in ("goal", "agent", "role", "from", "to", "reason", "detail", "mission_id")).lower()
        if all(w in text for w in words):
            found.append(full)
    found.sort(key=lambda r: r["at"] or "", reverse=True)
    offset, limit = max(0, offset), max(1, min(limit, 200))
    return {"total": len(found), "offset": offset, "items": found[offset:offset + limit]}
