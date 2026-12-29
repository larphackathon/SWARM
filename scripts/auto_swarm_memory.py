"""Persistent project memory: small, traceable notes retrieved by relevance.

Each project has one JSON file. Every entry says which run and agent produced
it. Agents only ever see the few entries that match their task, and entries
written by the owner cannot be replaced by a model.
"""
from __future__ import annotations

import hashlib
import math
import re
import threading
import uuid
from pathlib import Path
from typing import Any

from auto_swarm_base import ROOT, STATE_DIR, atomic_write_json, iso_now, read_json, redact

MEMORY_DIR = STATE_DIR / "memory"
KINDS = ("goal", "architecture", "decision", "convention", "command", "outcome", "error_fix", "failed_approach", "preference", "note")
MAX_ENTRIES = 400
_LOCK = threading.RLock()
_STOP = set("the a an and or of to in for with on is are be by it this that from as at was were not no use used using".split())


def _file(workspace: Path) -> Path:
    path = Path(workspace).resolve()
    try:
        key = path.relative_to(ROOT).as_posix().lower()
    except ValueError:
        key = path.as_posix().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", path.name.lower()).strip("-")[:40] or "project"
    return MEMORY_DIR / f"{slug}-{hashlib.sha256(key.encode()).hexdigest()[:8]}.json"


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9_]{2,}", text.lower()) if w not in _STOP}


def entries(workspace: Path, include_retired: bool = False) -> list[dict[str, Any]]:
    data = read_json(_file(workspace), {})
    rows = data.get("entries") if isinstance(data, dict) else None
    return [e for e in rows or [] if include_retired or e.get("status") == "active"]


def _save(workspace: Path, rows: list[dict[str, Any]]) -> None:
    atomic_write_json(_file(workspace), {"version": 1, "workspace": str(workspace), "entries": rows[-MAX_ENTRIES:]})


def remember(workspace: Path, kind: str, text: str, *, run_id: str | None = None, agent: str | None = None, by: str = "agent") -> dict[str, Any] | None:
    text = re.sub(r"\s+", " ", redact(str(text))).strip()[:600]
    if kind not in KINDS or len(text) < 8:
        return None
    words = _words(text)
    source = {"run_id": run_id, "agent": agent, "by": by}
    with _LOCK:
        rows = entries(workspace, include_retired=True)
        for row in rows:
            other = _words(row["text"])
            if row["status"] == "active" and row["kind"] == kind and words and len(words & other) / max(1, len(words | other)) >= 0.75:
                if row["source"]["by"] != "owner" or by == "owner":  # refresh instead of storing a near copy
                    row.update(text=text, source=source, updated_at=iso_now())
                    _save(workspace, rows)
                return row
        row = {"id": uuid.uuid4().hex[:10], "kind": kind, "text": text, "status": "active", "source": source,
               "created_at": iso_now(), "updated_at": iso_now(), "uses": 0}
        rows.append(row)
        _save(workspace, rows)
        return row


def update(workspace: Path, entry_id: str, *, text: str | None = None, retired: bool | None = None) -> dict[str, Any]:
    """Owner edit. Retired entries stay on file for traceability but are never retrieved."""
    with _LOCK:
        rows = entries(workspace, include_retired=True)
        row = next((e for e in rows if e["id"] == entry_id), None)
        if not row:
            raise KeyError("Memory entry not found.")
        if text and text.strip():
            row["text"] = redact(text.strip())[:600]
            row["source"] = {**row["source"], "by": "owner"}
        if retired is not None:
            row["status"] = "retired" if retired else "active"
        row["updated_at"] = iso_now()
        _save(workspace, rows)
        return row


def retrieve(workspace: Path, query: str, limit: int = 8) -> list[dict[str, Any]]:
    """Rank by shared rare words; standing notes (preferences, conventions) get a head start."""
    with _LOCK:
        rows = entries(workspace)
        if not rows:
            return []
        wanted = _words(query)
        bags = {e["id"]: _words(e["text"]) for e in rows}
        seen: dict[str, int] = {}
        for bag in bags.values():
            for w in bag:
                seen[w] = seen.get(w, 0) + 1
        scored = []
        for age, e in enumerate(sorted(rows, key=lambda r: r["updated_at"], reverse=True)):
            score = sum(math.log(1 + len(rows) / seen[w]) for w in wanted & bags[e["id"]])
            score += {"preference": 2.0, "convention": 1.0, "architecture": 1.0, "command": 0.8}.get(e["kind"], 0)
            if score > 0.7:
                scored.append((score - age * 0.01, e))
        picked = [e for _, e in sorted(scored, key=lambda t: t[0], reverse=True)[:limit]]
        ids = {e["id"] for e in picked}
        everything = entries(workspace, include_retired=True)
        for e in everything:
            if e["id"] in ids:
                e["uses"] = int(e.get("uses") or 0) + 1
        if ids:
            _save(workspace, everything)
        return picked


def as_prompt(rows: list[dict[str, Any]]) -> str:
    return "\n".join(f"- [{e['kind']}] {e['text']}" for e in rows)
