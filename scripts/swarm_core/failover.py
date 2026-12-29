"""Propose a bounded, separately approved successor for a failed cloud task."""
from . import health, providers, quota, specialists, store, workflow

MAX_ROUTES = 3


def propose(task_id):
    record = store.load(task_id)
    store.check_digest(record)
    plan = record["assignment"]
    if record["status"] != "failed" or plan.get("kind") != "cloud":
        raise ValueError("Select a failed cloud assignment.")
    attempted = []
    current = record
    seen_ids = set()
    while current:
        if current["id"] in seen_ids:
            raise ValueError("Task ancestry contains a cycle.")
        seen_ids.add(current["id"])
        store.check_digest(current)
        assignment = current["assignment"]
        if (assignment.get("kind") != "cloud" or assignment.get("prompt") != plan.get("prompt")
                or assignment.get("capabilities") != plan.get("capabilities")):
            break
        attempted.append(assignment["provider"])
        parent = current.get("parent_id")
        current = store.load(parent) if parent else None
    if len(attempted) >= MAX_ROUTES:
        raise ValueError("The bounded failover limit has been reached.")
    routes = providers.registry()
    roles = [c[5:] for c in plan["capabilities"] if c.startswith("role-")]
    if len(roles) != 1 or roles[0] not in specialists.ROLES:
        raise ValueError("Failover requires one explicitly qualified specialist role.")
    qualified = set(specialists.candidates(roles[0], routes))
    chain = providers.rank({name: route for name, route in routes.items() if name in qualified},
                           "specialist", plan["capabilities"], free_only=plan.get("free_only", False))
    rows = quota.requests()
    available = [name for name in chain if name not in attempted and
                 health.summarize([r for r in rows if r["provider"] == name])["state"] != "degraded"]
    if not available:
        raise ValueError("No untried qualified route is available.")
    successor = workflow.submit({**plan, "provider": available[0]}, parent_id=task_id)
    return {"id": successor["id"], "sha256": successor["sha256"], "status": successor["status"],
            "provider": available[0], "attempted": attempted, "requires_approval": True}
