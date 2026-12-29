"""Bounded local execution. All actions are reviewed before execution."""
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from .contracts import validate_command
from .paths import ROOT, project_path

LIMIT = 65536


def redact(text):
    text = re.sub(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----.*?-----END (?:[A-Z ]+ )?PRIVATE KEY-----",
                  "[REDACTED PRIVATE KEY]", text, flags=re.DOTALL)
    text = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+", "Bearer [REDACTED]", text)
    text = re.sub(r'''(?i)(["']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|password|secret|authorization|cookie)["']?\s*[:=]\s*)["']?[^\s,;"'}]+''',
                  r"\1[REDACTED]", text)
    return re.sub(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)",
                  "[REDACTED]", text)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def perform(action):
    kind = action["type"]
    if kind == "list":
        path = ROOT if action["path"] == "." else project_path(action["path"])
        entries = []
        for child in sorted(path.iterdir(), key=lambda p: p.name.lower()):
            try:
                project_path(child.relative_to(ROOT).as_posix())
            except (ValueError, PermissionError):
                continue
            entries.append({"name": child.name, "kind": "directory" if child.is_dir() else "file"})
            if len(entries) >= 200:
                break
        return {"type": kind, "path": action["path"], "entries": entries}
    if kind == "read":
        path = project_path(action["path"])
        with path.open("rb") as stream:
            data = stream.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError("File exceeds the read limit.")
        return {"type": kind, "path": action["path"], "sha256": sha256(data),
                "content": redact(data.decode("utf-8", "replace"))}
    if kind == "write":
        path = project_path(action["path"])
        if path.exists() and (not path.is_file() or path.stat().st_size > 1048576):
            raise PermissionError("Existing target must be a file at most 1 MiB.")
        previous = sha256(path.read_bytes()) if path.exists() else None
        if previous != action["expected_sha256"]:
            raise PermissionError("File changed since the assignment was prepared.")
        data = action["content"].encode("utf-8")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
        return {"type": kind, "path": action["path"], "before_sha256": previous,
                "after_sha256": sha256(path.read_bytes()), "bytes": len(data)}
    if kind == "run":
        argv = action["argv"]
        validate_command(argv)
        command = ([sys.executable] + argv[1:]) if argv[0] == "python" else (
            ["git", "--no-pager"] + (["diff", "--no-ext-diff", "--no-textconv", "--stat"]
                                      if argv[1] == "diff" else ["status", "--short"]))
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        result = subprocess.run(command, cwd=ROOT, shell=False, capture_output=True,
                                timeout=action["timeout"], env=env)
        def excerpt(data):
            return redact(data[:LIMIT].decode("utf-8", "replace"))
        return {"type": kind, "argv": argv, "exit_code": result.returncode,
                "stdout": excerpt(result.stdout), "stderr": excerpt(result.stderr),
                "truncated": len(result.stdout) > LIMIT or len(result.stderr) > LIMIT}
    raise ValueError("Unknown action.")
