"""Analytics from what was actually recorded. Missing values stay missing.

Every number comes from the request ledger, run records or the operator audit
log. Token counts are what providers reported; cost is null when a provider
did not report one.
"""
from __future__ import annotations

import json
from typing import Any

import auto_swarm as engine
import auto_swarm_providers as providers

MIN_SAMPLE = 3


def _pct(values: list[float], q: float) -> float | None:
    values = sorted(values)
    return round(values[min(len(values) - 1, int(len(values) * q))], 1) if values else None


def _group(rows: list[dict[str, Any]], key: Any) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(str(key(row)), []).append(row)
    out = []
    for name, items in groups.items():
        ok = [r for r in items if r.get("ok")]
        costs = [r["cost"] for r in ok if r.get("cost") is not None and r.get("provider") != "gemini"]  # older rows recorded an assumed 0
        out.append({
            "name": name, "requests": len(items), "ok": len(ok), "success_rate": round(len(ok) / len(items), 3),
            "p50_ms": _pct([r["latency_ms"] for r in ok if r.get("latency_ms")], 0.5), "p95_ms": _pct([r["latency_ms"] for r in ok if r.get("latency_ms")], 0.95),
            "tokens": sum((r.get("prompt_tokens") or 0) + (r.get("completion_tokens") or 0) for r in ok),
            "reported_cost": round(sum(costs), 6) if costs else None, "cost_unreported": len(ok) - len(costs), "last_used": max(r.get("at") or "" for r in items),
        })
    return sorted(out, key=lambda g: -g["requests"])


def leaderboard(state: dict[str, Any], role: str | None = None) -> list[dict[str, Any]]:
    """Models by proven results. The same statistics order the router's candidates."""
    rows = []
    for key, s in (state.get("stats") or {}).items():
        source = (s.get("roles") or {}).get(role, {}) if role else {"attempts": s.get("task_attempts", 0), "passed": s.get("task_passed", 0)}
        attempts, passed = source.get("attempts", 0), source.get("passed", 0)
        if not s.get("calls"):
            continue
        rows.append({"key": key, "calls": s["calls"], "call_success": round(s.get("call_ok", 0) / s["calls"], 3), "attempts": attempts, "passed": passed,
                     "score": round((passed + 0.5) / (attempts + 1), 3), "enough_data": attempts >= MIN_SAMPLE, "avg_latency_ms": s.get("avg_latency_ms"),
                     "roles": s.get("roles") or {}, "last_error": s.get("last_error")})
    return sorted(rows, key=lambda r: (r["enough_data"], r["score"], r["call_success"]), reverse=True)


def build() -> dict[str, Any]:
    rows = providers.read_ledger()
    runs, failures, repairs, reviewed = {}, {}, 0, {"pass": 0, "needs_fix": 0, "skipped": 0}
    for path in sorted(engine.RUNS_DIR.glob("*.json"), reverse=True)[:200] if engine.RUNS_DIR.exists() else []:
        try:
            r = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        runs[r.get("status") or "unknown"] = runs.get(r.get("status") or "unknown", 0) + 1
        repairs += len(r.get("repairs") or [])
        verdict = (r.get("review") or {}).get("verdict")
        if verdict in reviewed:
            reviewed[verdict] += 1
        if r.get("failure_classification"):
            failures[r["failure_classification"]] = failures.get(r["failure_classification"], 0) + 1
    errors: dict[str, int] = {}
    days: dict[str, dict[str, int]] = {}
    for r in rows:
        if r.get("error"):
            errors[r["error"]] = errors.get(r["error"], 0) + 1
        day = days.setdefault((r.get("at") or "")[:10], {"requests": 0, "failed": 0, "tokens": 0})
        day["requests"] += 1
        day["failed"] += int(not r.get("ok"))
        day["tokens"] += (r.get("prompt_tokens") or 0) + (r.get("completion_tokens") or 0)
    return {
        "totals": _group(rows, lambda r: "all")[0] if rows else None,
        "by_provider": _group(rows, lambda r: r.get("provider")),
        "by_model": _group(rows, lambda r: r.get("routed_via") or f"{r.get('provider')}/{r.get('actual_model') or r.get('requested_model')}")[:40],
        "by_role": _group(rows, lambda r: r.get("role") or "unattributed"),
        "by_account": _group(rows, lambda r: r.get("account_id") or "none"),
        "errors": sorted(errors.items(), key=lambda e: -e[1]), "days": sorted(days.items())[-30:],
        "runs": runs, "repairs": repairs, "reviews": reviewed, "test_failures": failures,
        "leaderboard": leaderboard(engine.load_state())[:30], "min_sample": MIN_SAMPLE,
        "recent": list(reversed(rows[-60:])),
    }
