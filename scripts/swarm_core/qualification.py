"""Assess existing provider evidence locally. Never contacts a provider."""
import re
import uuid
import json

from . import providers, quota, specialists, store

RUNTIMES = {"claude", "opencode", "openrouter", "local-qwen"}


def latest_probe(name, route, tag):
    attempts = []
    for path in (store.RUNTIME / "probes").glob("*/evidence.json"):
        try:
            proof = json.loads(path.read_text(encoding="utf-8"))
            if (isinstance(proof, dict) and proof.get("provider") == name and
                    proof.get("model") == route.get("model") and proof.get("runtime") == route.get("runtime")
                    and proof.get("capability") == tag):
                attempts.append(proof)
        except (OSError, ValueError):
            continue
    if not attempts:
        return None
    last = max(attempts, key=lambda p: str(p.get("at", "")))
    return {"at": last.get("at"), "passed": last.get("verified") is True,
            "structured_response": ("passed" if last.get("answer_verified") is True and last.get("marker_returned") is True
                                    else "failed" if last.get("answer_verified") is False else "unknown"),
            "failure_category": last.get("failure_category") if last.get("failure_category") in
            ("rate limited", "authentication unavailable", "credit limit reached", "model unavailable",
             "provider error", "transport failed or timed out", "invalid response") else None}


def inventory(routes=None):
    routes = providers.registry() if routes is None else routes
    rows = [{"provider": name, "runtime": route.get("runtime"), "model": route.get("model"),
             "enabled": bool(route.get("enabled")), "kind": "local" if route.get("runtime") == "local-qwen" else "cloud"}
            for name, route in routes.items()]
    from . import bridge
    if "qwen" not in routes:
        rows.append({"provider": "qwen", "runtime": "local-qwen", "model": bridge.MODEL,
                     "enabled": False, "kind": "local-candidate"})
    return rows


def assess(name, role="python", routes=None):
    if role not in specialists.ROLES:
        raise ValueError("Unknown specialist role.")
    routes = providers.registry() if routes is None else routes
    item = next((r for r in inventory(routes) if r["provider"] == name), None)
    if item is None:
        raise ValueError("Unknown provider.")
    if item["kind"] == "local-candidate":
        from .local_qualification import history
        attempts = history(1)
        return {**item, "role": role, "qualified": False, "routing_eligible": False,
                "authentication": "unknown", "availability": "unknown", "quota": "unknown",
                "latest_local_evaluation": attempts[0] if attempts else None,
                "blockers": ["No current passing local specialist qualification is registered."]}
    route = routes[name]
    tag = "role-" + role
    skills = specialists.ROLES[role][2]
    benchmark = route.get("specialist_evaluations", {}).get(role, {})
    last_probe = latest_probe(name, route, tag)
    models = benchmark.get("observed_models", [])
    models = [m for m in models if isinstance(m, str) and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", m)] if isinstance(models, list) else []
    blockers = []
    valid_config = (route.get("runtime") in RUNTIMES and isinstance(route.get("model"), str)
                    and bool(route["model"]))
    if not valid_config:
        blockers.append("Invalid or unsupported route configuration.")
    if not route.get("enabled") or not route.get("verified"):
        blockers.append("Route is disabled or lacks stored verification.")
    missing = sorted(set([*skills, tag]) - set(route.get("capabilities", [])))
    if missing:
        blockers.append("Missing capabilities: " + ", ".join(missing))
    if tag not in route.get("qualification_evidence", {}):
        blockers.append("No current role evidence is activated.")
    current_score = (role in specialists.CORE_CASES and benchmark.get("benchmark_sha256") == specialists.fingerprint(role)
                     and specialists.passing_score(role, benchmark.get("score")))
    if not current_score:
        blockers.append("Complete passing current multi-case benchmark evidence is missing.")
    if last_probe and not last_probe["passed"] and str(last_probe.get("at", "")) >= str(benchmark.get("at", "")):
        blockers.append("The latest recorded role probe failed.")
    if not models:
        blockers.append("Runtime-reported model identity is missing.")
    elapsed = benchmark.get("elapsed_ms")
    if type(elapsed) is not int or elapsed < 0:
        blockers.append("Benchmark latency is missing.")
    if route.get("runtime") == "openrouter" and not route.get("free_only_verified"):
        blockers.append("Free-only evidence is missing.")
    # The existing selector remains authoritative for activation and quota policy.
    eligible = name in specialists.candidates(role, routes)
    if not eligible:
        blockers.append("Existing specialist routing does not currently admit this route.")
    qualified = not blockers
    return {**item, "role": role, "configuration_valid": valid_config,
            "authentication": "unknown", "availability": "unknown", "quota": quota.scheduling_state(name)
            if (store.RUNTIME / "continuity.sqlite3").exists() else "unknown",
            "observed_models": models, "benchmark_elapsed_ms": elapsed,
            "last_role_probe": last_probe,
            "benchmark_score": benchmark.get("score") if current_score else None,
            "structured_response": last_probe["structured_response"] if last_probe else "unknown",
            "cost_policy": ("free-only evidence recorded" if route.get("free_only_verified") else "free-only unverified")
            if route.get("runtime") == "openrouter" else "unknown",
            "free_only_verified": bool(route.get("free_only_verified")) if route.get("runtime") == "openrouter" else None,
            "qualified": qualified, "routing_eligible": qualified and eligible,
            "blockers": blockers, "assessment": "local evidence only"}


def run(name, role="python"):
    result = assess(name, role)
    report = {"id": uuid.uuid4().hex, "at": store.now(), "mode": "offline", "result": result}
    path = store.RUNTIME / "qualification-reports" / (report["id"] + ".json")
    store.atomic_json(path, report)
    return {**report, "path": str(path)}


def saved(report_id):
    if not isinstance(report_id, str) or not re.fullmatch(r"[0-9a-f]{32}", report_id):
        raise ValueError("Invalid qualification report ID.")
    path = store.RUNTIME / "qualification-reports" / (report_id + ".json")
    return json.loads(path.read_text(encoding="utf-8"))


def report(provider=None, role="python"):
    routes = providers.registry()
    names = [provider] if provider else [r["provider"] for r in inventory(routes)]
    return {"mode": "offline", "role": role, "providers": [assess(n, role, routes) for n in names]}


def route(role="python"):
    routes = providers.registry()
    return [name for name in specialists.candidates(role, routes) if assess(name, role, routes)["routing_eligible"]]


def explain_route(role="python"):
    """Explain the current offline selection without sending a request."""
    routes = providers.registry()
    ordered = [name for name in specialists.candidates(role, routes)
               if assess(name, role, routes)["routing_eligible"]]
    assessments = [assess(row["provider"], role, routes) for row in inventory(routes)]
    return {"role": role, "mode": "offline", "selected": ordered[0] if ordered else None,
            "eligible_order": ordered,
            "ranking_basis": "Current passing role evidence, measured benchmark latency, then provider rank.",
            "providers": [{k: r.get(k) for k in ("provider", "routing_eligible", "benchmark_elapsed_ms", "blockers")}
                          for r in assessments]}
