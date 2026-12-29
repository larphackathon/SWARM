"""Approval, execution, evidence and recovery for individual assignments."""
from datetime import datetime, timedelta, timezone
import json
import sys
import time
import sqlite3
import uuid
from . import store, terminal
from .contracts import assignment, digest
from .providers import registry, consult, select


def submit(data, parent_id=None):
    providers = registry()
    if isinstance(data, dict) and data.get("kind") == "cloud" and data.get("provider") == "auto":
        capabilities = data.get("capabilities")
        if not isinstance(capabilities, list) or not all(isinstance(c, str) for c in capabilities):
            raise ValueError("Cloud assignment requires capability tags.")
        data = {**data, "provider": select(providers, "specialist", capabilities, free_only=data.get("free_only") is True)}
    plan = assignment(data, providers)
    for dependency in plan.get("dependencies", []):
        store.check_digest(store.load(dependency))
    if parent_id is None:
        return store.create(plan)
    with store.execution_lock():
        parent = store.load(parent_id)
        if parent["status"] not in ("reviewed", "correction_requested", "failed", "interrupted", "succeeded"):
            raise ValueError("Parent must have execution evidence.")
        record = store.create(plan)
        record["parent_id"] = parent_id
        store.save(record)
        parent.setdefault("children", []).append(record["id"])
        store.event(parent, "followup_submitted")
        store.save(parent)
        return record


def approve(task_id):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise PermissionError("Approval requires a human interactive terminal.")
    with store.execution_lock():
        record = store.load(task_id)
        store.check_digest(record)
        assignment(record["assignment"], registry())
        if record["status"] != "awaiting_approval":
            raise ValueError("Task is not awaiting approval.")
        print(json.dumps(record["assignment"], indent=2, ensure_ascii=False))
        print("SHA-256:", record["sha256"])
        if input("Type APPROVE followed by the full SHA-256: ").strip() != "APPROVE " + record["sha256"]:
            raise PermissionError("Approval declined.")
        record["approved_sha256"] = record["sha256"]
        record["approved_until"] = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat()
        record["status"] = "approved"
        store.event(record, "human_approved")
        store.save(record)
        return record


def execute(task_id):
    with store.execution_lock():
        record = store.load(task_id)
        store.check_digest(record)
        plan = assignment(record["assignment"], registry())
        for dependency in plan.get("dependencies", []):
            required = store.load(dependency)
            store.check_digest(required)
            if required["status"] != "reviewed" or required.get("review", {}).get("decision") != "accept":
                raise PermissionError("A dependency has not been accepted.")
        if plan["kind"] == "cloud":
            from .quota import ordinary_allowed
            if not ordinary_allowed(plan["provider"]):
                raise PermissionError("Provider quota policy requires a checkpoint or fallback; submit a new assignment.")
        if (record["status"] != "approved" or record.get("approved_sha256") != digest(plan)
                or datetime.fromisoformat(record["approved_until"]) < datetime.now(timezone.utc)):
            raise PermissionError("A current approval for this exact assignment is required.")
        record["status"] = "running"
        record["results"] = []
        record["execution_attempt_id"] = uuid.uuid4().hex
        store.event(record, "started")
        store.save(record)

        def begin_action(index, action):
            binding = {"attempt_id": record["execution_attempt_id"], "assignment_sha256": record["sha256"],
                       "action_index": index, "action_sha256": digest(action)}
            record["inflight_action"] = {**binding, "started_at": store.now()}
            store.save(record)
            return binding

        def finish_action(result, binding):
            record["results"].append({**result, **binding})
            record.pop("inflight_action", None)
            store.save(record)

        try:
            if plan["kind"] == "cloud":
                from . import quota
                binding = begin_action(0, plan)
                started = time.monotonic()
                result = None
                try:
                    result = consult(registry()[plan["provider"]], plan["prompt"], plan["capabilities"],
                                     provider_name=plan["provider"])
                    if (not isinstance(result, dict) or not isinstance(result.get("text"), str)
                            or not result["text"].strip()):
                        result = None
                        raise RuntimeError("Provider returned no usable completion.")
                    result["text"] = terminal.redact(result["text"])
                except Exception as exc:
                    from .openrouter import OpenRouterError, record_failure
                    if isinstance(exc, OpenRouterError):
                        try:
                            record_failure(plan["provider"], exc)
                        except (OSError, ValueError, sqlite3.Error):
                            print("SWARM quota observation could not be saved.", file=sys.stderr)
                    raise
                finally:
                    try:
                        quota.record_request(plan["provider"], result.get("models", []) if result else [],
                                             (time.monotonic() - started) * 1000, result is not None,
                                             result.get("usage") if result else None)
                    except (OSError, sqlite3.Error):
                        print("SWARM request telemetry could not be saved.", file=sys.stderr)
                finish_action(result, binding)
            else:
                for index, action in enumerate(plan["actions"]):
                    binding = begin_action(index, action)
                    if action["type"] == "write":
                        from . import rollback
                        rollback.backup(action)
                    result = terminal.perform(action)
                    finish_action(result, binding)
                    if result.get("exit_code", 0) != 0:
                        raise RuntimeError("A validation command failed.")
            record["status"] = "succeeded"
            store.event(record, "execution_succeeded")
        except Exception as exc:
            record["status"] = "failed"
            record["error"] = type(exc).__name__ + ": " + terminal.redact(str(exc))[:500]
            store.event(record, "execution_failed")
        finally:
            store.save(record)
        return record


def recover(task_id):
    with store.execution_lock():
        record = store.load(task_id)
        if record["status"] != "running":
            raise ValueError("Only an interrupted running task can be recovered.")
        record["status"] = "interrupted"
        store.event(record, "marked_interrupted")
        store.save(record)
        return record


def cancel(task_id):
    with store.execution_lock():
        record = store.load(task_id)
        if record["status"] not in ("awaiting_approval", "approved"):
            raise ValueError("Only unexecuted tasks can be cancelled.")
        record["status"] = "cancelled"
        store.event(record, "cancelled")
        store.save(record)
        return record


def review(task_id, decision, note):
    if decision not in ("accept", "correct") or not note or len(note) > 2000:
        raise ValueError("Review requires an accept/correct decision and a short note.")
    with store.execution_lock():
        record = store.load(task_id)
        store.check_digest(record)
        if record["status"] not in ("succeeded", "failed", "interrupted"):
            raise ValueError("Only completed or interrupted execution can be reviewed.")
        if record["status"] != "succeeded" and decision != "correct":
            raise ValueError("Failed execution requires correction.")
        record["review"] = {"decision": decision, "note": note, "at": store.now()}
        record["status"] = "reviewed" if decision == "accept" else "correction_requested"
        store.event(record, "lead_review_recorded")
        store.save(record)
        return record
