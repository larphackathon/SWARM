"""Who ran out, who took over, and when the first one is back.

One entry is written when an account reached its limit, lost its key or failed,
and another account carried on. Only what really happened is recorded: a reset
time that the provider did not give stays unknown.
"""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import auto_swarm_accounts as accounts
from auto_swarm_base import STATE_DIR, atomic_write_json, iso_now, read_json, redact

CHANGES_FILE = STATE_DIR / "changes.json"
PLANS = {"local:claude": "Claude", "local:codex": "Codex", "local:antigravity": "Antigravity", "local:copilot": "Copilot"}
KEEP = 60
KINDS = {"rate_limited": "limit", "credit_limit": "limit", "auth_failed": "key", "network": "offline", "timeout": "failed", "overloaded": "failed",
         "provider_error": "failed", "http_error": "failed", "model_unavailable": "failed", "empty_response": "failed", "reasoning_only": "failed"}
WHY = {"limit": "it reached its limit", "low": "less than 10% of its limit is left", "key": "it refused your key", "offline": "it could not be reached", "failed": "it did not answer properly"}
_LOCK = threading.RLock()
_WAITING: dict[str, list[dict[str, Any]]] = {}  # one piece of work -> what failed in it and has no successor yet


def name_of(account_id: str) -> str:
    if account_id in PLANS:
        return PLANS[account_id]
    if account_id.startswith("local:claude:"):
        import auto_swarm_claude as claude
        return next((r["name"] for r in claude.logins() if r["id"] == account_id), "Claude")
    if account_id.startswith("pc:"):
        import auto_swarm_local as local
        return (local.get(account_id[3:]) or {}).get("name") or "A model on this PC"
    if account_id.startswith("local:"):
        return "Qwen on this PC" if account_id == "local:qwen" else "A model on this PC"
    row = next((a for a in accounts.list_accounts(include_local=False) if a["id"] == account_id), None)
    if not row:
        return accounts.SUPPORTED_PROVIDERS.get(account_id.split("-", 1)[0].removeprefix("env:"), {}).get("label", "An account")
    return row["name"] if row["source"] == "vault" else accounts.SUPPORTED_PROVIDERS[row["provider"]]["label"]


def _load() -> list[dict[str, Any]]:
    data = read_json(CHANGES_FILE, [])
    return [r for r in data if isinstance(r, dict) and r.get("id")] if isinstance(data, list) else []


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {k: row.get(k) for k in ("id", "at", "from", "to", "reason", "until", "kind", "warn")}


def recent(limit: int = 30) -> list[dict[str, Any]]:
    with _LOCK:
        return [_public(r) for r in _load()[:limit]]


def _still(row: dict[str, Any], account_id: str, kind: str) -> bool:
    """The same trouble as before, so the owner has been told already."""
    if row["from"]["id"] != account_id or row["kind"] != kind:
        return False
    now = datetime.now(timezone.utc)
    if row.get("until"):
        return datetime.fromisoformat(row["until"]) > now
    return datetime.fromisoformat(row["at"]) + timedelta(hours=6 if row["warn"] else 1) > now


def _write(account_id: str, kind: str, reason: str, until: str | None, to: str | None) -> dict[str, Any] | None:
    """The new entry, or None when the owner has seen this one."""
    rows = _load()
    old = next((r for r in rows if _still(r, account_id, kind)), None)
    if old:
        if to and not old.get("to"):
            old["to"] = {"id": to, "name": name_of(to)}
            atomic_write_json(CHANGES_FILE, rows)
            return _public(old)
        return None
    row = {"id": f"c-{uuid.uuid4().hex[:10]}", "at": iso_now(), "from": {"id": account_id, "name": name_of(account_id)}, "to": {"id": to, "name": name_of(to)} if to else None,
           "reason": redact(reason)[:200], "until": until, "kind": kind, "warn": kind in ("limit", "key", "low")}
    atomic_write_json(CHANGES_FILE, [row, *rows][:KEEP])
    return _public(row)


def ran_out(account_id: str, category: str, *, scope: str | None, until: str | None = None, whole: bool = False, reason: str | None = None) -> None:
    """Something stopped here. It is shown at once when the whole account is out, otherwise when another account carries on."""
    kind = KINDS.get(category)
    if not kind:
        return
    with _LOCK:
        if whole or kind == "key":
            _write(account_id, kind, reason or WHY[kind], until, None)
        if scope:
            _WAITING.setdefault(scope, []).append({"account": account_id, "kind": kind, "reason": reason or WHY[kind], "until": until})
            while len(_WAITING) > 200:  # work that ended without an answer
                _WAITING.pop(next(iter(_WAITING)))


def low(account_id: str, *, until: str | None, reason: str, next_up: Callable[[], str | None]) -> dict[str, Any] | None:
    """Less than a tenth is left, so the owner is warned once and the next AI is named. None when that was said already."""
    with _LOCK:
        if any(_still(r, account_id, "low") for r in _load()):
            return None
    to = next_up()
    with _LOCK:
        return _write(account_id, "low", reason, until, to)


def answered(account_id: str, *, scope: str | None) -> list[dict[str, Any]]:
    """This account gave the answer. What had stopped before it in the same work now has a successor."""
    out: list[dict[str, Any]] = []
    with _LOCK:
        for w in _WAITING.pop(scope, []) if scope else []:
            if w["account"] != account_id:  # another model of the same account is no change of account
                row = _write(w["account"], w["kind"], w["reason"], w["until"], account_id)
                if row:
                    out.append(row)
        # Claude and Codex stop before a request is made, so their successor is whoever answers next.
        rows, found = _load(), False
        for r in rows:
            if (r["from"]["id"] in PLANS or r["from"]["id"].startswith("local:claude:")) and r["from"]["id"] != account_id and not r.get("to") and r["kind"] != "low" and _still(r, r["from"]["id"], r["kind"]):
                r["to"], found = {"id": account_id, "name": name_of(account_id)}, True
                out.append(_public(r))
        if found:
            atomic_write_json(CHANGES_FILE, rows)
    return list({r["id"]: r for r in out}.values())
