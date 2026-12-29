"""Deterministic, read-only SWARM prototype workflow using the real task ledger."""
from datetime import datetime
from . import engineering, muse, specialists, store
from .terminal import redact
from .providers import registry


WORKFLOW = "local-readiness"
VALIDATIONS = [
    {"type": "run", "argv": ["python", "-m", "unittest", "discover", "-s", "tests",
                               "-p", "test_muse_provider.py", "-v"], "timeout": 60},
    {"type": "run", "argv": ["python", "-m", "unittest", "discover", "-s", "tests",
                               "-p", "test_local_completion.py", "-v"], "timeout": 60},
]


def eligible_specialists():
    routes = registry()
    return specialists.candidates("python", routes)


def prepare(task):
    """Create an exact, approval-pending task; user text cannot change actions."""
    if not isinstance(task, str) or not 8 <= len(task.strip()) <= 240:
        raise ValueError("Describe the readiness task in 8 to 240 characters.")
    task = redact(" ".join(task.split()))
    candidates = eligible_specialists()
    recipe = {"goal": "DETERMINISTIC DEMO — " + task,
              "changes": [
                  {"type": "read", "path": "docs/REVISION-29-MUSE-IMPLEMENTATION-REPORT.md"},
                  {"type": "list", "path": "tests"}],
              "validations": [dict(item, argv=list(item["argv"])) for item in VALIDATIONS]}
    submitted = engineering.submit(recipe)
    return {"mode": "deterministic-demo", "provider": None, "model": None,
            "eligible_python_specialists": candidates,
            "provider_decision": ("No verified qualified specialist is available; this task uses the fixed local demo workflow."
                                  if not candidates else
                                  "A qualified specialist exists, but this demo deliberately remains local and model-free."),
            **submitted}


def report(task_id):
    record = store.load(task_id)
    evidence = engineering.report(task_id)
    runtime = muse.status()
    candidates = eligible_specialists()
    events = record.get("events", [])
    started = next((e.get("at") for e in events if e.get("event") == "started"), None)
    finished = next((e.get("at") for e in reversed(events)
                     if e.get("event") in ("execution_succeeded", "execution_failed")), None)
    elapsed_ms = None
    try:
        if started and finished:
            elapsed_ms = max(0, round((datetime.fromisoformat(finished) -
                                       datetime.fromisoformat(started)).total_seconds() * 1000))
    except (TypeError, ValueError):
        elapsed_ms = None
    validations = evidence.get("validations", [])
    validation_status = ("passed" if validations and all(v.get("exit_code") == 0 and
                        type(v.get("tests_reported")) is int and v["tests_reported"] > 0
                        for v in validations) else
                        "failed" if any(v.get("exit_code") not in (None, 0) for v in validations)
                        else "pending")
    return {"mode": "deterministic-demo", "provider": None, "model": None,
            "eligible_python_specialists": candidates, "muse_runtime": runtime,
            "goal": record["assignment"]["goal"], "status": record["status"],
            "result": evidence, "validation_status": validation_status,
            "elapsed_ms": elapsed_ms, "error": record.get("error"),
            "limitations": ["No model inference was performed.",
                            "Final verification requires the standard human review."]}
