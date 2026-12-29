"""The durable work record: what a replacement worker needs, checked against the real files.

Each mission has an append-only log next to its run file. Every entry holds the
project's file hashes, Git state, task states, test result and current worker,
and is chained to the entry before it, so a gap or an edit is noticed.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Any

import auto_swarm as engine
from auto_swarm_base import iso_now, redact, scrubbed_env

MAX_FILES = 5000
MAX_HASH_BYTES = 5 * 1024 * 1024
_LOCK = threading.RLock()


def scan(workspace: Path) -> dict[str, str]:
    """Path to SHA-256 for every project file. Very large files are compared by size and time."""
    out: dict[str, str] = {}
    root = workspace.resolve()
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in engine.IGNORE_DIRS)
        for name in sorted(names):
            if len(out) >= MAX_FILES:
                return out
            path = Path(folder) / name
            mark = file_mark(path)
            if mark:
                out[path.relative_to(root).as_posix()] = mark
    return out


def file_mark(path: Path) -> str | None:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        info = path.stat()
        if info.st_size > MAX_HASH_BYTES:
            return f"size:{info.st_size}:{info.st_mtime_ns}"
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def compare(old: dict[str, str], new: dict[str, str]) -> dict[str, list[str]]:
    return {"added": sorted(set(new) - set(old)), "changed": sorted(p for p in old if p in new and old[p] != new[p]),
            "removed": sorted(set(old) - set(new))}


def git_state(workspace: Path) -> dict[str, Any] | None:
    """Read-only. None unless the workspace itself is the top of a repository."""
    if not (workspace / ".git").exists():
        return None

    def git(*args: str) -> str | None:
        try:
            # The project's own hooks and file monitor are switched off, because Git would start them as programs.
            done = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=", "--no-optional-locks", *args], cwd=workspace, capture_output=True,
                                  timeout=10, env=scrubbed_env(), stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else None

    head, branch, names = git("rev-parse", "HEAD"), git("branch", "--show-current"), git("ls-files", "--others", "--modified", "--exclude-standard")
    return {"head": head, "branch": branch, "uncommitted": len(set(names.splitlines())) if names is not None else None}


def _digest(entry: dict[str, Any]) -> str:
    body = {k: v for k, v in entry.items() if k != "digest"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def log_path(runs_dir: Path, run_id: str) -> Path:
    return runs_dir / f"{run_id}.work.jsonl"


def read_log(path: Path) -> tuple[list[dict[str, Any]], bool]:
    """All entries, and whether the chain is whole. A line torn by a crash is left out and reported."""
    rows: list[dict[str, Any]] = []
    whole, previous = True, "0" * 64
    if not path.is_file():
        return rows, True
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            good = isinstance(row, dict) and row.get("previous") == previous and row.get("digest") == _digest(row)
        except ValueError:
            whole = False
            continue
        whole = whole and good
        if isinstance(row, dict) and isinstance(row.get("files"), dict):
            rows.append(row)
            previous = str(row.get("digest"))
    return rows, whole


def checkpoint(runs_dir: Path, record: dict[str, Any], stage: str) -> dict[str, Any]:
    workspace = Path(record["workspace"])
    path = log_path(runs_dir, record["id"])
    final = record.get("final_test") or {}
    workers = record.get("workers") or []
    with _LOCK:
        rows, _ = read_log(path)
        entry = {"n": len(rows) + 1, "at": iso_now(), "stage": stage, "files": scan(workspace), "git": git_state(workspace),
                 "tasks": {t["id"]: t["status"] for t in record.get("tasks") or []},
                 "tests": {"passed": final.get("passed"), "total": final.get("total")} if final else None,
                 "worker": workers[-1]["model"] if workers else None, "previous": rows[-1]["digest"] if rows else "0" * 64}
        entry["digest"] = _digest(entry)
        path.parent.mkdir(parents=True, exist_ok=True)
        torn = path.is_file() and path.stat().st_size > 0 and not path.read_bytes().endswith(b"\n")
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(("\n" if torn else "") + json.dumps(entry, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
    return entry


def since_last(runs_dir: Path, record: dict[str, Any]) -> tuple[dict[str, list[str]] | None, bool]:
    """What differs on disk from the last checkpoint, and whether the log is whole."""
    rows, whole = read_log(log_path(runs_dir, record["id"]))
    return (compare(rows[-1]["files"], scan(Path(record["workspace"]))) if rows else None), whole


def lease(workspace: Path, run_id: str) -> Path:
    """Hold a project folder for one mission. Folders inside one another count as the same project."""
    engine.LOCKS_DIR.mkdir(parents=True, exist_ok=True)
    mine = workspace.resolve()
    key = os.path.normcase(str(mine))
    path = engine.LOCKS_DIR / f"ws-{hashlib.sha256(key.encode()).hexdigest()[:24]}.lock"
    for other in engine.LOCKS_DIR.glob("ws-*.lock"):
        if not engine._lock_is_active(other):
            continue
        try:
            held = json.loads(other.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        theirs = Path(os.path.normcase(held.get("workspace") or ""))
        if held.get("run_id") != run_id and (theirs == Path(key) or theirs in Path(key).parents or Path(key) in theirs.parents):
            raise RuntimeError(f"Mission {held.get('run_id')} is already working in this folder. Wait for it to finish or stop it first.")
    path.unlink(missing_ok=True)
    try:
        with path.open("x", encoding="utf-8") as fh:
            json.dump({"pid": os.getpid(), "run_id": run_id, "workspace": str(mine), "started_at": iso_now()}, fh)
    except FileExistsError:
        raise RuntimeError("Another mission has just started in this folder.") from None
    return path


def handoff(runs_dir: Path, record: dict[str, Any]) -> str:
    """A plain summary for the next worker, model or person. The files on disk outrank it."""
    plan = record.get("plan_detail") or {}
    rows, whole = read_log(log_path(runs_dir, record["id"]))
    last = rows[-1] if rows else {}
    now = scan(Path(record["workspace"]))
    diff = compare(last["files"], now) if last else None
    tests = record.get("final_test") or {}
    out = [f"# Handoff: {record['goal'].splitlines()[0][:120]}", "", f"Mission `{record['id']}`, status **{record['status']}**. Written {iso_now()[:19]} UTC.", "",
           "Compare this with the real files before you continue. The files outrank it.", "", "## Objective", "", record["goal"], "", "## Acceptance criteria", ""]
    out += [f"- {q['id']}: {q['text']}" for q in plan.get("requirements") or []] or ["- No plan yet."]
    out += ["", "## Tasks", ""] + ([f"- {t['id']} ({t['role']}): **{t['status']}**. {t['title']}" for t in record.get("tasks") or []] or ["- None yet."])
    decisions = [d for t in record.get("tasks") or [] for d in ((t.get("result") or {}).get("handoff") or {}).get("decisions") or []]
    out += ["", "## Design and decisions", "", plan.get("design") or "None recorded.", ""] + [f"- {d}" for d in decisions[:30]]
    out += ["", "## Tests", "", f"{tests.get('passed')} of {tests.get('total')} passed at the last run." if tests.get("total") else "No test result recorded."]
    issues = record.get("open_issues") or []
    out += ["", "## Open issues", ""] + ([f"- {i}" for i in issues] or ["- None recorded."])
    out += ["", "## Workers", ""] + ([f"- {w['at'][:19]} {w['agent']} ({w['role']}): {w['model']}" + (f", took over from {w['after']}" if w.get("after") else "") for w in (record.get("workers") or [])[-25:]] or ["- None yet."])
    git = git_state(Path(record["workspace"]))
    out += ["", "## Project state", "", f"- Git: {git['branch'] or 'no branch'} at {(git['head'] or 'no commit')[:12]}, {git['uncommitted']} uncommitted files" if git else "- Git: this folder is not a repository",
            f"- Checkpoints: {len(rows)}" + ("" if whole else ". **The log has a gap or was edited, so check the files with extra care.**")]
    if diff is not None:
        changed = [f"{k} {', '.join(v[:12])}" for k, v in diff.items() if v]
        out += [f"- Since the last checkpoint: {'; '.join(changed) if changed else 'nothing changed'}"]
    out += ["", "## Files written by this mission", ""] + ([f"- `{p}` {(now.get(p) or 'missing')[:12]}" for p in record.get("files_written") or []] or ["- None yet."])
    return redact("\n".join(out)) + "\n"
