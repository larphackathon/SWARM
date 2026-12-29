"""Local, versioned continuity records. No provider calls are made here."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

from . import store
from .contracts import digest
from .paths import ROOT

FIELDS = ("completed", "evidence", "outstanding", "modified_files", "relevant_files",
          "decisions", "failed_approaches", "known_bugs", "dependencies", "pending_actions",
          "security_restrictions", "required_approvals", "next_action")
_schema_lock = threading.Lock()


def connect():
    store.RUNTIME.mkdir(parents=True, exist_ok=True)
    schema = """
        CREATE TABLE IF NOT EXISTS snapshots (
          task_id TEXT NOT NULL, revision INTEGER NOT NULL, at TEXT NOT NULL,
          digest TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(task_id, revision));
        CREATE TABLE IF NOT EXISTS usage (
          id INTEGER PRIMARY KEY, provider TEXT NOT NULL, observed TEXT NOT NULL,
          body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS handoffs (
          id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, revision INTEGER NOT NULL,
          at TEXT NOT NULL, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS requests (
          id INTEGER PRIMARY KEY, provider TEXT NOT NULL, at TEXT NOT NULL, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS project_versions (
          revision INTEGER PRIMARY KEY, at TEXT NOT NULL, body TEXT NOT NULL);
    """
    # Changing journal mode can return SQLITE_BUSY immediately even with a
    # busy timeout. Serialize local initialization and retry other processes.
    with _schema_lock:
        deadline = time.monotonic() + 15
        while True:
            db = sqlite3.connect(store.RUNTIME / "continuity.sqlite3", timeout=15)
            try:
                if db.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
                    db.execute("PRAGMA journal_mode=WAL")
                db.executescript(schema)
                return db
            except sqlite3.OperationalError as exc:
                db.close()
                code = getattr(exc, "sqlite_errorcode", 0) & 0xff
                if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or time.monotonic() >= deadline:
                    raise
                time.sleep(.025)
            except Exception:
                db.close()
                raise


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def clean(value):
    from .terminal import redact
    text = redact(str(value))
    text = re.sub(r'(?i)(["\x27]?(?:password|token|api[_-]?key|secret|cookie|authorization)["\x27]?\s*[:=]\s*)["\x27]?[^\s,;"}\x27]+', r"\1[REDACTED]", text)
    text = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+", "Bearer [REDACTED]", text)
    text = re.sub(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", "[REDACTED]", text)
    return text[:2000]


def action_progress(record):
    """Describe the confirmed prefix without assuming an unrecorded action did not run."""
    attempt = record.get("execution_attempt_id")
    def bound(result, index, action):
        return (not attempt or (isinstance(result, dict) and result.get("attempt_id") == attempt
                and result.get("assignment_sha256") == record.get("sha256")
                and type(result.get("action_index")) is int and result["action_index"] == index
                and result.get("action_sha256") == digest(action)))
    if record["assignment"].get("kind") == "cloud":
        results = record.get("results", [])
        captured = (len(results) == 1 and isinstance(results[0], dict)
                    and bound(results[0], 0, record["assignment"])
                    and isinstance(results[0].get("text"), str) and bool(results[0]["text"].strip()))
        return {"planned": 1, "recorded": len(results), "confirmed_prefix": int(captured),
                "first_unconfirmed_action": None if captured else 1,
                "reconciliation_reason": ("completion not confirmed; inspect task state" if not captured
                    and record.get("status") in ("running", "interrupted", "failed", "succeeded", "reviewed") else None),
                "binding": "attempt-bound" if attempt else "legacy-unbound",
                "inflight_action": record.get("inflight_action"),
                "automatic_replay": False}
    actions = record["assignment"].get("actions", [])
    results = record.get("results", [])
    completed = 0
    reason = None
    for index, (action, result) in enumerate(zip(actions, results)):
        if (not isinstance(result, dict) or result.get("type") != action.get("type")
                or not bound(result, index, action)
                or ("path" in action and result.get("path") != action["path"])
                or (action.get("type") == "run" and result.get("argv") != action.get("argv"))):
            reason = "recorded result does not match the planned action"
            break
        if (action.get("type") == "run" and type(result.get("exit_code")) is not int
                or result.get("exit_code", 0) != 0):
            reason = "recorded action failed"
            break
        if attempt and action.get("type") == "write":
            expected = hashlib.sha256(action["content"].encode("utf-8")).hexdigest()
            if result.get("after_sha256") != expected:
                reason = "recorded write content does not match the assignment"
                break
        completed += 1
    if len(results) > len(actions) and actions:
        reason = "more results than planned actions"
    unfinished = completed < len(actions)
    if not reason and unfinished and record.get("status") in ("running", "interrupted", "failed"):
        reason = "next action has no confirmed result; inspect partial effects"
    if not reason and unfinished and record.get("status") in ("succeeded", "reviewed"):
        reason = "completed status conflicts with incomplete action evidence"
    if not reason and actions and not unfinished and record.get("status") == "running":
        reason = "all actions recorded; final task status not confirmed"
    if record.get("inflight_action") and not reason:
        reason = "in-flight action requires reconciliation"
    return {"planned": len(actions), "recorded": len(results), "confirmed_prefix": completed,
            "first_unconfirmed_action": completed + 1 if unfinished else None,
            "reconciliation_reason": reason, "binding": "attempt-bound" if attempt else "legacy-unbound",
            "inflight_action": record.get("inflight_action"), "automatic_replay": False}


def summarize(record):
    plan = record["assignment"]
    actions = plan.get("actions", [])
    results = record.get("results", [])
    # A recorded command failure does not complete its corresponding action.
    progress = action_progress(record)
    completed_count = progress["confirmed_prefix"]
    paths = sorted({a["path"] for a in actions if "path" in a})
    evidence = []
    modified = []
    for result in results:
        if not isinstance(result, dict):
            continue
        if result.get("type") == "write" and result.get("after_sha256"):
            modified.append(result["path"])
        evidence.append({k: result[k] for k in ("type", "path", "before_sha256", "after_sha256", "sha256", "exit_code")
                         if k in result})
        if result.get("type") == "run":
            evidence[-1]["argv"] = result.get("argv", [])
    return {"id": record["id"], "objective": clean(plan["goal"]),
            "owner": clean(plan.get("provider", "local-terminal")), "status": record["status"],
            "created_at": record["created_at"], "record_updated_at": record.get("updated_at", record["created_at"]),
            "record_version": record.get("record_version"),
            "assignment_sha256": record["sha256"],
            "completed": ["Action " + str(i + 1) for i in range(completed_count)],
              "evidence": evidence, "modified_files": modified, "relevant_files": paths,
              "action_progress": progress,
              "recovery": recovery_summary(record, progress),
              "outstanding": ["Action " + str(i + 1) for i in range(completed_count, progress["planned"])],
            "dependencies": plan.get("dependencies", []),
            "security_restrictions": ["Exact assignment approval required", "Workspace path restrictions apply"],
            "required_approvals": ["Owner approval"] if record["status"] == "awaiting_approval" else [],
            "next_action": {"awaiting_approval": "Owner reviews and approves the exact assignment",
                            "approved": "Execute the approved assignment before expiry",
                            "running": "Inspect process and partial effects before recovery",
                            "succeeded": "Review execution evidence", "failed": "Inspect failure and partial effects",
                            "interrupted": "Inspect partial effects; submit a new assignment if needed"}.get(record["status"], "Inspect task record"),
            "review": {k: clean(v) for k, v in record.get("review", {}).items() if k in ("decision", "note")},
            "parent_id": record.get("parent_id")}


def recovery_summary(record, progress=None):
    """Describe persisted evidence and uncertainty without replaying work."""
    progress = progress or action_progress(record)
    status = record.get("status")
    inflight = progress.get("inflight_action") is not None
    if inflight and status in ("running", "interrupted", "failed"):
        outcome = "unknown"
    elif status in ("succeeded", "reviewed") and not progress["reconciliation_reason"]:
        outcome = "completed"
    elif status in ("awaiting_approval", "approved", "cancelled"):
        outcome = "not-started"
    elif status == "failed":
        outcome = "failed"
    else:
        outcome = "interrupted-or-unconfirmed"
    return {"owner": record["assignment"].get("provider", "local-terminal"),
            "outcome": outcome, "last_confirmed_action": progress["confirmed_prefix"] or None,
            "last_persisted_at": record.get("updated_at", record.get("created_at")),
            "result_count": progress["recorded"], "automatic_retry": False,
            "requires_reconciliation": outcome == "unknown" or bool(progress["reconciliation_reason"]),
            "next_step": "Inspect actual effects before submitting a new assignment" if
                outcome in ("unknown", "failed", "interrupted-or-unconfirmed") else
                "Review recorded results" if outcome == "completed" else "Follow the existing task workflow"}


def checkpoint(record, notes=None):
    body = summarize(record)
    if notes is not None:
        if not isinstance(notes, dict) or set(notes) - set(FIELDS):
            raise ValueError("Unknown checkpoint fields.")
        for key, value in notes.items():
            if key == "next_action":
                if not isinstance(value, str) or len(value) > 500:
                    raise ValueError("Invalid next action.")
                body[key] = clean(value)
            else:
                if not isinstance(value, list) or len(value) > 50 or not all(isinstance(x, str) and len(x) <= 500 for x in value):
                    raise ValueError("Checkpoint fields must be short lists of text.")
                body[key] = [clean(x) for x in value]
        body["notes"] = {k: body.pop(k) for k in notes}
        # Keep machine-observed fields separate from unverified operator notes.
        base = summarize(record)
        body.update({k: base[k] for k in notes if k in base})
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT revision, body FROM snapshots WHERE task_id=? ORDER BY revision DESC LIMIT 1", (record["id"],)).fetchone()
        previous_body = json.loads(row[1]) if row else {}
        previous_version = previous_body.get("record_version")
        incoming_version = body.get("record_version")
        stale = (type(previous_version) is int and
                 (type(incoming_version) is not int or incoming_version < previous_version))
        if previous_version is None and incoming_version is None:
            stale = previous_body.get("record_updated_at", "") > body["record_updated_at"]
        if row and stale:
            if notes is not None:
                raise ValueError("Task changed since the checkpoint was read.")
            return row[0]
        if row and notes is None:
            previous = json.loads(row[1]).get("notes", {})
            if previous:
                body["notes"] = previous
        encoded = encode(body)
        if row and row[1] == encoded:
            return row[0]
        revision = row[0] + 1 if row else 1
        db.execute("INSERT INTO snapshots VALUES (?,?,?,?,?)", (record["id"], revision, store.now(),
                   hashlib.sha256(encoded.encode()).hexdigest(), encoded))
    return revision


def latest(task_id):
    store.task_path(task_id)  # validate ID
    with closing(connect()) as db:
        row = db.execute("SELECT revision, body FROM snapshots WHERE task_id=? ORDER BY revision DESC LIMIT 1", (task_id,)).fetchone()
    if not row:
        raise ValueError("No checkpoint for this task; import its current record first.")
    return row[0], json.loads(row[1])


def handoff_detail(handoff_id):
    """Return a recorded handoff by its local ledger ID."""
    if type(handoff_id) is not int or handoff_id < 1:
        return None
    with closing(connect()) as db:
        row = db.execute("SELECT id,task_id,revision,at,body FROM handoffs WHERE id=?", (handoff_id,)).fetchone()
    if not row:
        return None
    return dict(zip(("id", "task_id", "revision", "at", "body"), row))


def atomic_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def render_task(task_id, context_tokens=32000):
    """Render locally within a conservative UTF-8 byte budget."""
    if type(context_tokens) is not int or context_tokens < 2048:
        raise ValueError("Usable context must be at least 2048 tokens.")
    revision, body = latest(task_id)
    budget = context_tokens // 10
    # One character per estimated token deliberately leaves room for unusual text.
    lines = ["# SWARM continuation", "", f"Task: {task_id} | Revision: {revision}",
             f"Status: {body['status']} | Owner: {body['owner']}",
             f"Objective: {body['objective']}", f"Assignment SHA-256: {body['assignment_sha256']}",
             "", "## Next action", body["next_action"], "", "## Verify before resuming",
             "Inspect the task record and referenced files. Check evidence before continuing. Never replay an interrupted action automatically.",
             f"Task record: .agent-runtime/swarm-v3/tasks/{task_id}.json"]
    for field in FIELDS:
        if field == "next_action" or not body.get(field):
            continue
        lines.extend(["", "## " + field.replace("_", " ").title()])
        for value in body[field]:
            lines.append("- " + (encode(value) if isinstance(value, dict) else clean(value)))
    if body.get("notes"):
        lines.extend(["", "## Unverified checkpoint notes", encode(body["notes"])])
    text = "\n".join(lines) + "\n"
    if len(text.encode("utf-8")) > budget:
        # Preserve the exact next action and references in the structured ledger.
        lines = lines[:lines.index("## Verify before resuming") + 3]
        text = "\n".join(lines) + "\n\nAdditional details: swarm.py continuity show " + task_id + "\n"
        if len(text.encode("utf-8")) > budget:
            raise ValueError("Essential handoff exceeds the context budget.")
    return revision, text, budget


def handoff(task_id, context_tokens=32000):
    revision, text, budget = render_task(task_id, context_tokens)
    target = ROOT / "model-handoff-continue.md" if store.RUNTIME == ROOT / ".agent-runtime" / "swarm-v3" else store.RUNTIME / "model-handoff-continue.md"
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_target(db, target)
        db.execute("INSERT INTO handoffs(task_id,revision,at,body) VALUES (?,?,?,?)", (task_id, revision, store.now(), text))
    publish_latest(target)
    return {"task_id": task_id, "revision": revision, "path": str(target),
            "estimated_tokens_upper_bound": len(text.encode("utf-8")), "budget": budget}


def check_target(db, target):
    if target.exists():
        current = target.read_text(encoding="utf-8")
        if not db.execute("SELECT 1 FROM handoffs WHERE body=? LIMIT 1", (current,)).fetchone():
            raise PermissionError("Handoff file has external edits; preserve them before regenerating.")


def publish_latest(target):
    # The durable row is committed first. After a crash, an older generated
    # file is recognized and can be replaced with the latest committed row.
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_target(db, target)
        row = db.execute("SELECT body FROM handoffs ORDER BY id DESC LIMIT 1").fetchone()
        if row:
            atomic_text(target, row[0])


def project_checkpoint(data, context_tokens=32000):
    """Record a project-level brief supplied by the operator, with provenance."""
    required = {"objective", "architecture", "active_assignment", "completed", "outstanding",
                "decisions", "constraints", "files", "evidence", "next_action"}
    if not isinstance(data, dict) or set(data) != required:
        raise ValueError("Project checkpoint requires all documented fields.")
    for key, value in data.items():
        if key in ("completed", "outstanding", "decisions", "constraints", "files", "evidence"):
            if not isinstance(value, list) or len(value) > 50 or not all(isinstance(x, str) and len(x) <= 500 for x in value):
                raise ValueError("Invalid project checkpoint list.")
        elif not isinstance(value, str) or len(value) > 500:
            raise ValueError("Invalid project checkpoint text.")
    if type(context_tokens) is not int or context_tokens < 2048:
        raise ValueError("Invalid context budget.")
    safe = {k: [clean(x) for x in v] if isinstance(v, list) else clean(v) for k, v in data.items()}
    target = ROOT / "model-handoff-continue.md" if store.RUNTIME == ROOT / ".agent-runtime" / "swarm-v3" else store.RUNTIME / "model-handoff-continue.md"
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_target(db, target)
        rev = db.execute("INSERT INTO project_versions(at,body) VALUES (?,?)", (store.now(), encode(safe))).lastrowid
        lines = ["# SWARM continuation", "", f"Project revision: {rev}", "", "## Next action", safe["next_action"]]
        for key in ("objective", "architecture", "active_assignment", "completed", "outstanding", "decisions", "constraints", "files", "evidence"):
            value = safe[key]
            lines += ["", "## " + key.replace("_", " ").title()]
            lines += ["- " + x for x in value] if isinstance(value, list) else [value]
        lines += ["", "Verify referenced evidence and current files before resuming. Operator notes are unverified until checked."]
        text = "\n".join(lines) + "\n"
        if len(text.encode()) > context_tokens // 10:
            text = (f"# SWARM continuation\n\nProject revision: {rev}\n\n## Next action\n" + safe["next_action"] +
                    "\n\nRetrieve the project checkpoint from the local ledger before resuming.\n")
            if len(text.encode()) > context_tokens // 10:
                raise ValueError("Essential handoff exceeds the context budget.")
        db.execute("INSERT INTO handoffs(task_id,revision,at,body) VALUES (?,?,?,?)", ("project", rev, store.now(), text))
    publish_latest(target)
    return {"revision": rev, "path": str(target), "estimated_tokens_upper_bound": len(text.encode())}


def project_latest():
    with closing(connect()) as db:
        row = db.execute("SELECT revision,body FROM project_versions ORDER BY revision DESC LIMIT 1").fetchone()
    if not row:
        raise ValueError("No project checkpoint exists.")
    return {"revision": row[0], "checkpoint": json.loads(row[1])}


def resume(task_id):
    record = store.load(task_id)
    store.check_digest(record)
    revision = checkpoint(record)
    _, body = latest(task_id)
    from .paths import project_path
    discrepancies = []
    latest_hashes = {}
    for evidence in body["evidence"]:
        expected = evidence.get("after_sha256") or evidence.get("sha256")
        if expected and evidence.get("path"):
            latest_hashes[evidence["path"]] = expected
    for name, expected in latest_hashes.items():
        try:
            path = project_path(name)
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(65536), b""):
                    digest.update(chunk)
            if digest.hexdigest() != expected:
                discrepancies.append(name + " changed")
        except (OSError, ValueError):
            discrepancies.append(name + " unavailable")
    return {"task_id": task_id, "revision": revision, "status": record["status"],
            "next_action": body["next_action"], "unverified_notes": body.get("notes", {}),
            "completed_actions": body["completed"], "outstanding_actions": body["outstanding"],
              "action_progress": action_progress(record),
              "recovery": recovery_summary(record),
            "requires_owner_review": record["status"] in ("running", "interrupted", "failed"),
            "discrepancies": discrepancies, "automatic_replay": False}
