"""Compose a supervised local engineering assignment and report its evidence."""
import re

from . import continuity, store, workflow


def submit(recipe, after=None):
    if not isinstance(recipe, dict) or set(recipe) != {"goal", "changes", "validations"}:
        raise ValueError("Recipe requires goal, changes and validations.")
    changes, validations = recipe["changes"], recipe["validations"]
    if (not isinstance(changes, list) or not changes or
            any(not isinstance(a, dict) or a.get("type") not in ("write", "read", "list") for a in changes)):
        raise ValueError("Changes must contain local file actions.")
    if (not isinstance(validations, list) or not validations or
            any(not isinstance(a, dict) or a.get("type") != "run" or
                not isinstance(a.get("argv"), list) or len(a["argv"]) < 3 or
                a["argv"][:2] != ["python", "-m"] or a["argv"][2] not in ("unittest", "pytest")
                for a in validations)):
        raise ValueError("Validations must contain Python unittest or pytest commands.")
    if after:
        parent = store.load(after)
        store.check_digest(parent)
        if parent["status"] not in ("failed", "interrupted", "correction_requested"):
            raise ValueError("A correction requires a failed or correction-requested task.")
    plan = {"version": 1, "kind": "terminal", "goal": recipe["goal"], "actions": changes + validations}
    record = workflow.submit(plan, parent_id=after)
    return {"id": record["id"], "sha256": record["sha256"], "status": record["status"],
            "executor": "local-terminal", "validation_start": len(changes)}


def test_count(result):
    if result.get("truncated"):
        return None
    output = result.get("stdout", "") + "\n" + result.get("stderr", "")
    if re.search(r"\b(?:skipped|expected failures|unexpected successes)=\d+|\b\d+ (?:skipped|xfailed|xpassed)\b", output):
        return None
    match = re.search(r"\bRan (\d+) tests? in\b", output)
    if match:
        return int(match.group(1))
    match = re.search(r"\b(\d+) passed\b", output)
    return int(match.group(1)) if match else None


def attempt_history(record):
    history, seen = [], set()
    while record:
        if record["id"] in seen or len(history) >= 50:
            raise ValueError("Task history is cyclic or exceeds the report limit.")
        seen.add(record["id"])
        store.check_digest(record)
        history.append({"id": record["id"], "status": record["status"],
                        "review": record.get("review", {}).get("decision"),
                        "actions_recorded": len(record.get("results", []))})
        parent = record.get("parent_id")
        record = store.load(parent) if parent else None
    return list(reversed(history))


def report(task_id):
    record = store.load(task_id)
    store.check_digest(record)
    plan = record["assignment"]
    if plan.get("kind") != "terminal":
        raise ValueError("Expected a local terminal assignment.")
    actions, results = plan["actions"], record.get("results", [])
    validations = []
    for index, action in enumerate(actions):
        if action.get("type") == "run" and action.get("argv", [])[:2] == ["python", "-m"] and action["argv"][2] in ("unittest", "pytest"):
            result = results[index] if index < len(results) else {}
            validations.append({"action": index + 1, "exit_code": result.get("exit_code"),
                                "tests_reported": test_count(result) if result else None})
    resumed = continuity.resume(task_id)
    progress = continuity.action_progress(record)
    review = record.get("review", {}).get("decision")
    complete = (len(results) == len(actions) and
                all(r.get("type") == a.get("type") and r.get("exit_code", 0) == 0
                    and ("path" not in a or r.get("path") == a["path"])
                    and (a.get("type") != "run" or r.get("argv") == a.get("argv"))
                    for a, r in zip(actions, results)))
    tested = bool(validations) and all(v["exit_code"] == 0 and (v["tests_reported"] or 0) > 0 for v in validations)
    verified = (record["status"] == "reviewed" and review == "accept" and complete and tested
                and progress["binding"] == "attempt-bound" and progress["confirmed_prefix"] == len(actions)
                and not progress["reconciliation_reason"]
                and not resumed["discrepancies"])
    return {"id": task_id, "status": record["status"], "review": review, "verified": verified,
            "executor": "local-terminal", "actions_recorded": len(results), "actions_planned": len(actions),
            "validations": validations, "checkpoint_revision": resumed["revision"],
            "discrepancies": resumed["discrepancies"], "parent_id": record.get("parent_id"),
            "action_progress": progress,
            "attempt_history": attempt_history(record),
            "automatic_replay": False}
