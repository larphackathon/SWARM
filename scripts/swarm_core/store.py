"""Atomic task records and a process-wide, crash-released execution lock."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
import re
import tempfile
import uuid
from .paths import RUNTIME
from .contracts import digest


def now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextmanager
def execution_lock():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    with (RUNTIME / "execution.lock").open("a+b") as stream:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError("Another SWARM operation is active.") from exc
        else:
            import fcntl
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError("Another SWARM operation is active.") from exc
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def task_path(task_id):
    if not isinstance(task_id, str) or not re.fullmatch("[0-9a-f]{32}", task_id):
        raise ValueError("Invalid task ID.")
    return RUNTIME / "tasks" / (task_id + ".json")


def load(task_id):
    return json.loads(task_path(task_id).read_text(encoding="utf-8"))


class TaskVersionConflict(ValueError):
    """The task changed after this copy was loaded."""


def save(record):
    from contextlib import closing
    from . import continuity
    path = task_path(record["id"])
    # Creation and saves share the same cross-process SQLite writer lock.
    with closing(continuity.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        current = json.loads(path.read_text(encoding="utf-8"))
        version = current.get("record_version")
        expected = record.get("record_version")
        if version is None:
            stamp = current.get("updated_at") or current.get("created_at")
            supplied = record.get("updated_at") or record.get("created_at")
            if expected is not None or not stamp or supplied != stamp:
                raise TaskVersionConflict("Task changed since it was loaded.")
            next_version = 1
        else:
            if type(version) is not int or version < 1 or type(expected) is not int or expected != version:
                raise TaskVersionConflict("Task changed since it was loaded.")
            next_version = version + 1
        updated = {**record, "record_version": next_version, "updated_at": now()}
        atomic_json(path, updated)
    record.update(record_version=next_version, updated_at=updated["updated_at"])
    export_continuity(record)


def export_continuity(record):
    # Approval records remain authoritative. A failed continuity export must
    # never turn an unapproved assignment into an approved one.
    if record.get("sha256") == digest(record["assignment"]):
        from . import continuity
        import sys
        import sqlite3
        try:
            continuity.checkpoint(record)
            continuity.handoff(record["id"])
        except (OSError, ValueError, sqlite3.Error) as exc:
            print("SWARM continuity export needs attention: " + type(exc).__name__, file=sys.stderr)


def create(plan):
    record = {"id": uuid.uuid4().hex, "assignment": plan, "sha256": digest(plan), "record_version": 1,
              "status": "awaiting_approval", "created_at": now(), "events": []}
    event(record, "submitted")
    # Serialize submissions across processes, including records predating the ledger.
    from . import continuity
    from contextlib import closing
    with closing(continuity.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        folder = RUNTIME / "tasks"
        for path in folder.glob("*.json"):
            existing = json.loads(path.read_text(encoding="utf-8"))
            if (existing.get("sha256") == record["sha256"] and existing.get("status")
                    in ("awaiting_approval", "approved", "running")):
                raise ValueError("An identical assignment is already active: " + existing["id"])
        record["updated_at"] = now()
        atomic_json(task_path(record["id"]), record)
    # Do not rewrite the record after releasing the submission transaction.
    # Another process may already have advanced its state.
    export_continuity(record)
    return record


def event(record, name):
    record["events"].append({"at": now(), "event": name})


def check_digest(record):
    if record["sha256"] != digest(record["assignment"]):
        raise PermissionError("Assignment changed after submission.")
