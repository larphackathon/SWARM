"""Summarize observed local request outcomes without probing providers."""
from datetime import datetime, timezone


def summarize(rows, at=None, stale_seconds=3600, sample_limit=20):
    from .quota import timestamp
    at = at or datetime.now(timezone.utc)
    if stale_seconds < 1 or sample_limit < 1:
        raise ValueError("Health limits must be positive.")
    usable = []
    for row in rows:
        try:
            when = timestamp(row["at"])
            if when <= at and type(row.get("success")) is bool:
                usable.append((when, row))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    usable.sort(key=lambda pair: pair[0])
    recent = usable[-sample_limit:]
    if not recent:
        return {"state": "unknown", "source": "local-log", "sample_size": 0,
                "success_percent": None, "average_latency_ms": None,
                "last_request_at": None, "last_success_at": None}
    last = recent[-1][0]
    fresh = [(t, r) for t, r in recent if (at - t).total_seconds() <= stale_seconds]
    samples = fresh or recent
    successes = sum(r["success"] for _, r in samples)
    latencies = [r["latency_ms"] for _, r in samples
                 if type(r.get("latency_ms")) in (int, float) and r["latency_ms"] >= 0]
    if not fresh:
        state = "stale"
    elif not fresh[-1][1]["success"] or successes * 2 < len(samples):
        state = "degraded"
    else:
        state = "observed healthy"
    return {"state": state, "source": "local-log", "sample_size": len(samples),
            "success_percent": round(100 * successes / len(samples), 1),
            "average_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
            "last_request_at": last.isoformat(),
            "last_success_at": next((t.isoformat() for t, r in reversed(usable) if r["success"]), None)}
