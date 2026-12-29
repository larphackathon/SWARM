"""Quota evidence and local request telemetry. Refresh never calls a model."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import math
import sqlite3
import sys
from .paths import ROOT

from . import continuity, store

SOURCES = ("official-api", "provider-response", "local-log", "user-entry", "estimate", "unavailable")
CONFIDENCE = ("verified", "observed", "estimated", "unavailable")
WINDOWS = ("rate", "rolling", "daily", "weekly", "monthly", "subscription", "unknown")


def policy():
    defaults = {"warning": 20, "checkpoint": 10, "reserve": 5, "stale_seconds": 3600}
    path = ROOT / "config" / "quota-policy.local.json"
    if not path.exists():
        return defaults
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) - set(defaults):
        raise ValueError("Invalid quota policy.")
    result = {**defaults, **data}
    if (not all(type(v) is int for v in result.values()) or not
            0 <= result["reserve"] < result["checkpoint"] < result["warning"] <= 100 or result["stale_seconds"] < 60):
        raise ValueError("Invalid quota thresholds.")
    return result


def timestamp(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timestamp must include a timezone.")
    return parsed.astimezone(timezone.utc)


def observe(provider, data):
    if not isinstance(provider, str) or not provider or len(provider) > 100 or not isinstance(data, dict):
        raise ValueError("Invalid usage observation.")
    allowed = {"observed_at", "window", "source", "confidence", "remaining_percent", "reset_at", "hard_limit",
               "input_tokens", "output_tokens", "cached_tokens", "cost", "currency", "model", "latency_ms", "success",
               "quota_limit", "quota_remaining"}
    if set(data) - allowed:
        raise ValueError("Unknown usage fields.")
    value = dict(data)
    value.setdefault("observed_at", store.now())
    value.setdefault("window", "unknown")
    value.setdefault("source", "user-entry")
    value.setdefault("confidence", "estimated" if value["source"] == "estimate" else "observed")
    if value["window"] not in WINDOWS or value["source"] not in SOURCES or value["confidence"] not in CONFIDENCE:
        raise ValueError("Invalid usage provenance.")
    if value["confidence"] == "verified" and value["source"] not in ("official-api", "provider-response"):
        raise ValueError("Only official or provider-reported evidence can be verified.")
    if value["source"] in ("estimate", "unavailable") and value["confidence"] not in ("estimated", "unavailable"):
        raise ValueError("Invalid confidence for source.")
    observed = timestamp(value["observed_at"])
    if (observed - datetime.now(timezone.utc)).total_seconds() > 60:
        raise ValueError("Observation time is in the future.")
    if value.get("reset_at"):
        timestamp(value["reset_at"])
    for key in ("remaining_percent", "input_tokens", "output_tokens", "cached_tokens", "cost", "latency_ms", "quota_limit", "quota_remaining"):
        n = value.get(key)
        if n is not None and (type(n) not in (int, float) or not math.isfinite(n) or n < 0):
            raise ValueError("Invalid numeric usage value.")
    if value.get("remaining_percent") is not None and value["remaining_percent"] > 100:
        raise ValueError("Remaining percentage must be between 0 and 100.")
    if "hard_limit" in value and type(value["hard_limit"]) is not bool:
        raise ValueError("Invalid hard-limit flag.")
    if "success" in value and type(value["success"]) is not bool:
        raise ValueError("Invalid success flag.")
    for key in ("currency", "model"):
        if key in value and (not isinstance(value[key], str) or len(value[key]) > 100):
            raise ValueError("Invalid usage label.")
    with closing(continuity.connect()) as db, db:
        db.execute("INSERT INTO usage(provider,observed,body) VALUES (?,?,?)",
                   (provider, value["observed_at"], continuity.encode(value)))
    if state(value) in ("warning", "checkpoint", "blocked"):
        prepare_handoffs(provider)
    return value


def state(snapshot, at=None, stale_seconds=None):
    at = at or datetime.now(timezone.utc)
    limits = policy()
    stale_seconds = stale_seconds if stale_seconds is not None else limits["stale_seconds"]
    if not snapshot:
        return "unknown"
    reset = snapshot.get("reset_at")
    if reset and timestamp(reset) <= at:
        return "unknown"
    if snapshot.get("hard_limit"):
        return "blocked"
    age = (at - timestamp(snapshot["observed_at"])).total_seconds()
    if age < 0 or age > stale_seconds:
        return "stale"
    remaining = snapshot.get("remaining_percent")
    if remaining is None or snapshot.get("confidence") not in ("verified", "observed"):
        return "unknown"
    if remaining <= limits["reserve"]:
        return "blocked"
    if remaining <= limits["checkpoint"]:
        return "checkpoint"
    if remaining <= limits["warning"]:
        return "warning"
    return "normal"


def prepare_handoffs(provider):
    folder = store.RUNTIME / "tasks"
    records = []
    for path in folder.glob("*.json"):
        try:
            record = store.load(path.stem)
            if record["assignment"].get("provider") == provider and record["status"] in ("running", "approved", "awaiting_approval"):
                store.check_digest(record)
                records.append(record)
        except (OSError, ValueError, KeyError, PermissionError):
            continue
    for record in sorted(records, key=lambda r: r["status"] == "running"):
        try:
            continuity.checkpoint(record)
            continuity.handoff(record["id"])
        except (OSError, ValueError, sqlite3.Error):
            print("SWARM quota handoff export needs attention.", file=sys.stderr)


def history(provider=None):
    with closing(continuity.connect()) as db:
        if provider:
            rows = db.execute("SELECT provider,body FROM usage WHERE provider=? ORDER BY id", (provider,)).fetchall()
        else:
            rows = db.execute("SELECT provider,body FROM usage ORDER BY id").fetchall()
    return [{"provider": name, **json.loads(body)} for name, body in rows]


def windows(provider):
    latest = {}
    now = datetime.now(timezone.utc)
    for item in history(provider):
        if timestamp(item["observed_at"]) > now:
            continue
        window = item["window"]
        if window not in latest or timestamp(item["observed_at"]) >= timestamp(latest[window]["observed_at"]):
            latest[window] = item
    return {window: {**item, "state": state(item)} for window, item in latest.items()}


def scheduling_state(provider):
    values = []
    limits = policy()
    # Estimates and empty observations must not replace a measured low balance.
    trusted = {}
    now = datetime.now(timezone.utc)
    for item in history(provider):
        if timestamp(item["observed_at"]) > now:
            continue
        if item.get("confidence") not in ("verified", "observed") and not item.get("hard_limit"):
            continue
        if item.get("remaining_percent") is None and not item.get("hard_limit"):
            continue
        window = item["window"]
        if window not in trusted or timestamp(item["observed_at"]) >= timestamp(trusted[window]["observed_at"]):
            trusted[window] = item
    for observation in trusted.values():
        status = state(observation)
        remaining = observation.get("remaining_percent")
        # Staleness does not establish a reset. Retain a known low balance
        # until a replacement observation or the recorded reset supersedes it.
        if status == "stale" and observation.get("confidence") in ("verified", "observed") and remaining is not None:
            if remaining <= limits["reserve"]:
                status = "blocked"
            elif remaining <= limits["checkpoint"]:
                status = "checkpoint"
        values.append(status)
    return next((s for s in ("blocked", "checkpoint", "warning", "normal", "stale") if s in values), "unknown")


def record_request(provider, models, elapsed_ms, success, usage=None):
    # No prompts, results, credentials or guessed token counts are persisted.
    import re
    identities = [m for m in models if isinstance(m, str) and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", m)]
    body = {"models": identities, "latency_ms": round(elapsed_ms), "success": bool(success),
            "source": "local-log", "confidence": "observed"}
    for key in ("input_tokens", "output_tokens", "cached_tokens", "estimated_cost_usd"):
        value = (usage or {}).get(key)
        if type(value) in (int, float) and math.isfinite(value) and value >= 0:
            body[key] = value
    with closing(continuity.connect()) as db, db:
        db.execute("INSERT INTO requests(provider,at,body) VALUES (?,?,?)", (provider, store.now(), continuity.encode(body)))


def requests():
    with closing(continuity.connect()) as db:
        rows = db.execute("SELECT provider,at,body FROM requests ORDER BY id").fetchall()
    return [{"provider": p, "at": at, **json.loads(body)} for p, at, body in rows]


def provider_metrics(provider):
    rows = [r for r in requests() if r["provider"] == provider] if (store.RUNTIME / "continuity.sqlite3").exists() else []
    recent = rows[-50:]
    return {"recorded_requests": len(rows), "sample_size": len(recent),
            "success_percent": round(100 * sum(r["success"] for r in recent) / len(recent), 1) if recent else None,
            "average_latency_ms": round(sum(r["latency_ms"] for r in recent) / len(recent), 1) if recent else None,
            "last_request_at": rows[-1]["at"] if rows else None}


def aggregates(rows, period="daily"):
    if period not in ("daily", "weekly", "monthly"):
        raise ValueError("Unsupported history period.")
    result = {}
    for row in rows:
        date = timestamp(row["at"])
        label = (date.strftime("%Y-%m-%d") if period == "daily" else
                 (date - timedelta(days=date.weekday())).strftime("%Y-%m-%d") if period == "weekly" else date.strftime("%Y-%m"))
        key = (row["provider"], label)
        item = result.setdefault(key, {"provider": key[0], "period": key[1], "requests": 0, "errors": 0,
                                       "input_tokens": None, "output_tokens": None, "cached_tokens": None, "estimated_cost_usd": None})
        item["requests"] += 1
        item["errors"] += int(not row["success"])
        for field in ("input_tokens", "output_tokens", "cached_tokens", "estimated_cost_usd"):
            if field in row:
                item[field] = (item[field] or 0) + row[field]
    return sorted(result.values(), key=lambda r: (r["period"], r["provider"]))


def ordinary_allowed(provider):
    # Avoid creating state during a read-only route selection on a fresh install.
    if not (store.RUNTIME / "continuity.sqlite3").exists():
        return True
    return scheduling_state(provider) not in ("blocked", "checkpoint")


def forecast(provider, window, at=None):
    """Linear estimate from two comparable observed percentages, with no invented quota."""
    at = at or datetime.now(timezone.utc)
    if window == "unknown":
        return {"confidence": "unavailable", "exhausted_at": None}
    rows = [r for r in history(provider) if r["window"] == window and r.get("remaining_percent") is not None
            and r["confidence"] in ("verified", "observed") and timestamp(r["observed_at"]) <= at]
    rows.sort(key=lambda r: timestamp(r["observed_at"]))
    if len(rows) < 2 or state(rows[-1], at) in ("stale", "unknown"):
        return {"confidence": "unavailable", "exhausted_at": None}
    last = rows[-1]
    previous = next((r for r in reversed(rows[:-1]) if r.get("reset_at") == last.get("reset_at")
                     and r.get("source") == last.get("source")
                     and timestamp(r["observed_at"]) < timestamp(last["observed_at"])), None)
    if not previous or previous["remaining_percent"] <= last["remaining_percent"]:
        return {"confidence": "unavailable", "exhausted_at": None}
    elapsed = timestamp(last["observed_at"]) - timestamp(previous["observed_at"])
    try:
        duration = elapsed * (last["remaining_percent"] / (previous["remaining_percent"] - last["remaining_percent"]))
        end = timestamp(last["observed_at"]) + duration
    except OverflowError:
        return {"confidence": "unavailable", "exhausted_at": None}
    if last.get("reset_at") and end >= timestamp(last["reset_at"]):
        return {"confidence": "unavailable", "exhausted_at": None}
    return {"confidence": "estimated", "exhausted_at": end.isoformat()}
