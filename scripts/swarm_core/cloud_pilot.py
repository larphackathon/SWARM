"""Prepare and summarize a bounded cloud assignment without sending on inspection."""
import json
import re

from . import health, providers, quota, specialists, store, workflow

PROMPT = ('Return only a JSON object with exactly these fields: '
          '{"task":"addition-check","result":5}. Compute 2 + 3. '
          'Do not use tools or include commentary.')
CAPABILITIES = ["coding", "debugging", "role-python"]


def readiness():
    routes = providers.registry()
    rows = quota.requests() if (store.RUNTIME / "continuity.sqlite3").exists() else []
    qualified = set(specialists.candidates("python", routes))
    result = []
    for name, route in routes.items():
        observed = route.get("specialist_evaluations", {}).get("python", {}).get("observed_models", [])
        result.append({"provider": name, "runtime": route.get("runtime"), "requested_model": route.get("model"),
                       "locally_enabled": bool(route.get("enabled")), "stored_verified": bool(route.get("verified")),
                       "python_qualified": name in qualified, "free_only_verified": bool(route.get("free_only_verified")),
                       "authentication_live": "unknown", "availability_live": "unknown",
                       "observed_benchmark_models": observed,
                       "health": health.summarize([r for r in rows if r["provider"] == name]),
                       "quota_schedule": quota.scheduling_state(name) if rows or
                       (store.RUNTIME / "continuity.sqlite3").exists() else "unknown"})
    return result


def prepare(provider=None, after=None):
    routes = providers.registry()
    eligible = specialists.candidates("python", routes)
    candidates = [name for name in eligible if routes[name].get("free_only_verified")]
    if provider is not None:
        candidates = [name for name in candidates if name == provider]
    if not candidates:
        raise ValueError("No locally qualified free-only Python route is available. No request was sent.")
    if after:
        parent = store.load(after)
        store.check_digest(parent)
        plan = parent["assignment"]
        if (parent["status"] not in ("failed", "interrupted", "correction_requested") or
                plan.get("kind") != "cloud" or plan.get("prompt") != PROMPT or not parent.get("pilot")):
            raise ValueError("Recovery requires a failed or correction-requested pilot.")
    name = candidates[0]
    record = workflow.submit({"version": 1, "kind": "cloud", "goal": "Bounded addition-check pilot",
                              "provider": name, "capabilities": CAPABILITIES, "prompt": PROMPT,
                              "free_only": True}, parent_id=after)
    record["pilot"] = {"requested_model": routes[name]["model"], "runtime": routes[name]["runtime"]}
    store.save(record)
    return {"id": record["id"], "sha256": record["sha256"], "status": record["status"],
            "owner": name, "request_sent": False}


def report(task_id):
    record = store.load(task_id)
    store.check_digest(record)
    plan = record["assignment"]
    if (plan.get("kind") != "cloud" or plan.get("prompt") != PROMPT or not plan.get("free_only")
            or not record.get("pilot")):
        raise ValueError("Expected a bounded free-only pilot assignment.")
    results = record.get("results", [])
    response = results[0] if results and isinstance(results[0], dict) else {}
    try:
        parsed = json.loads(response.get("text", ""))
    except (TypeError, ValueError):
        parsed = None
    valid = (isinstance(parsed, dict) and set(parsed) == {"task", "result"}
             and parsed["task"] == "addition-check" and type(parsed["result"]) is int and parsed["result"] == 5)
    models = response.get("models", [])
    models = [m for m in models if isinstance(m, str) and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", m)] if isinstance(models, list) else []
    review = record.get("review", {}).get("decision")
    requested = record["pilot"].get("requested_model")
    identity_match = bool(requested and models == [requested])
    verified = record["status"] == "reviewed" and review == "accept" and valid and identity_match
    from . import continuity
    resumed = continuity.resume(task_id)
    return {"id": task_id, "owner": plan["provider"], "status": record["status"], "review": review,
            "response_recorded": bool(response), "response_valid": valid, "observed_models": models,
            "requested_model": requested, "runtime": record["pilot"].get("runtime"), "exact_identity_match": identity_match,
            "identity_source": "runtime response" if models else "unknown", "verified": verified,
            "checkpoint_revision": resumed["revision"], "parent_id": record.get("parent_id"),
            "automatic_retry": False}
