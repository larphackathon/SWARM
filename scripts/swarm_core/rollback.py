"""Create supervised restoration proposals for existing text files."""
import base64
import hashlib
import json

from . import store
from .contracts import MAX_TEXT
from .paths import project_path


def backup(action):
    if action["expected_sha256"] is None:
        return
    path = project_path(action["path"])
    with path.open("rb") as stream:
        data = stream.read(MAX_TEXT + 1)
    digest = hashlib.sha256(data).hexdigest()
    if digest != action["expected_sha256"]:
        raise PermissionError("File changed before backup.")
    if len(data) > MAX_TEXT:
        raise ValueError("Existing file is too large for a recoverable write.")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("Only UTF-8 files support recoverable writes.") from None
    destination = store.RUNTIME / "backups" / (digest + ".json")
    if destination.exists():
        restore(digest)
    else:
        store.atomic_json(destination, {"sha256": digest, "content": base64.b64encode(data).decode("ascii")})


def restore(digest):
    import re
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid backup hash.")
    value = json.loads((store.RUNTIME / "backups" / (digest + ".json")).read_text(encoding="utf-8"))
    data = base64.b64decode(value["content"], validate=True)
    if hashlib.sha256(data).hexdigest() != digest:
        raise PermissionError("Backup integrity check failed.")
    return data.decode("utf-8")


def proposal(task_id):
    record = store.load(task_id)
    store.check_digest(record)
    if record["status"] not in ("succeeded", "reviewed", "failed", "interrupted", "correction_requested"):
        raise ValueError("Inspect completed or interrupted task evidence first.")
    actions, created = [], []
    for result in reversed(record.get("results", [])):
        if result.get("type") != "write":
            continue
        if not result.get("before_sha256"):
            created.append(result["path"])
            continue
        actions.append({"type": "write", "path": result["path"], "content": restore(result["before_sha256"]),
                        "expected_sha256": result["after_sha256"]})
    if not actions:
        raise ValueError("No existing files can be restored. Newly created files require separate owner action.")
    return {"version": 1, "kind": "terminal", "goal": "Restore existing files from task " + task_id,
            "actions": actions}, created
