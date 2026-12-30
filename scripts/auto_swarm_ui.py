"""SWARM IDE backend (loopback only).

Serves the IDE frontend from scripts/ide_assets/ and connects every control
directly to the existing standalone SWARM engine (scripts/auto_swarm.py).
Preserves all existing API routes and enforces strict workspace confinement,
loopback-only access, cross-origin POST protection, and secret redaction.

Every change needs the owner token. The page gets it by trading the one-time
code in the link printed at start-up, so projects, previews and generated
programs on this PC cannot start work or approve their own actions.
"""
from __future__ import annotations

import html
import json
import mimetypes
import hmac
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
IDE_ASSETS_DIR = SCRIPT_DIR / "ide_assets"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import auto_swarm  # noqa: E402
import auto_swarm_accounts  # noqa: E402
import auto_swarm_ais as ais  # noqa: E402
import auto_swarm_analytics  # noqa: E402
import auto_swarm_apps as apps  # noqa: E402
import auto_swarm_antigravity as antigravity  # noqa: E402
import auto_swarm_copilot as copilot  # noqa: E402
import auto_swarm_programs as programs  # noqa: E402
import auto_swarm_memory  # noqa: E402
import auto_swarm_autonomy as autonomy  # noqa: E402
import auto_swarm_chat as chat  # noqa: E402
import auto_swarm_claude as claude  # noqa: E402
import auto_swarm_codex as codex  # noqa: E402
import auto_swarm_files as files  # noqa: E402
import auto_swarm_git as git  # noqa: E402
import auto_swarm_backup as backup  # noqa: E402
import auto_swarm_handoffs as handoffs  # noqa: E402
import auto_swarm_projects as projects  # noqa: E402
import auto_swarm_local as local  # noqa: E402
import auto_swarm_mission  # noqa: E402
import auto_swarm_operator as operator_mod  # noqa: E402
import auto_swarm_providers as providers  # noqa: E402
import auto_swarm_runtime as runtime  # noqa: E402
import auto_swarm_setup as setup  # noqa: E402
import auto_swarm_update as update  # noqa: E402
import auto_swarm_work  # noqa: E402
from auto_swarm_base import append_jsonl, atomic_write_json, read_json, read_jsonl  # noqa: E402

ROOT = auto_swarm.ROOT.resolve()
IGNORE_TREE_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache", ".mypy_cache", ".auto-swarm"}

ARTIFACT_KINDS = {
    ".html": "html", ".htm": "html",
    ".md": "markdown", ".markdown": "markdown",
    ".json": "json",
    ".csv": "csv",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image", ".svg": "image", ".gif": "image",
    ".pdf": "pdf",
    ".txt": "text", ".log": "text",
    ".py": "code", ".js": "code", ".ts": "code", ".css": "code", ".ps1": "code",
}


def _project_files(ws: Path, most: int = 1500) -> list[Path]:
    """The files of a project, without the folders that tools fill. Only names below the project count: SWARM keeps every project under its own private folder."""
    found: list[Path] = []
    for folder, dirs, names in os.walk(ws):
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_TREE_DIRS and not projects.is_link(Path(folder) / d))
        found += [Path(folder) / n for n in sorted(names) if not n.startswith(".env")]
        if len(found) >= most:
            break
    return found[:most]


def _made_in_chat() -> set[str]:
    """Files that answers in a chat wrote, of any type."""
    out: set[str] = set()
    for path in sorted(chat.JOBS_DIR.glob("*.json"), reverse=True)[:200] if chat.JOBS_DIR.exists() else []:
        r = read_json(path, {})
        if isinstance(r, dict) and r.get("workspace"):
            out |= {(Path(r["workspace"]) / f).resolve().as_posix() for f in r.get("files_written") or []}
    return out


def list_artifacts(limit: int = 80) -> list[dict[str, Any]]:
    """Collect real generated/modified artifacts across projects and runs."""
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    run_map: dict[str, str] = {}
    history: dict[str, list[dict[str, Any]]] = {}
    if auto_swarm.RUNS_DIR.exists():
        for rf in sorted(auto_swarm.RUNS_DIR.glob("*.json"), reverse=True)[:50]:
            try:
                data = json.loads(rf.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            ws_raw = data.get("workspace")
            rid = data.get("id") or rf.stem
            if not ws_raw:
                continue
            try:
                ws = Path(ws_raw).resolve()
                ws.relative_to(ROOT)
            except (OSError, ValueError):
                continue
            for rel in (data.get("files_written") or []):
                target = ws / rel
                if not target.is_file():
                    continue
                key = target.resolve().as_posix()
                changes = history.setdefault(key, [])
                changes.append({"run_id": rid, "goal": (data.get("goal") or "")[:120], "at": data.get("finished_at") or data.get("started_at"),
                                "status": data.get("status"), "has_diff": rel in (data.get("diffs") or {})})
                if key in seen:
                    continue
                seen.add(key)
                run_map[key] = rid
                ext = target.suffix.lower()
                kind = ARTIFACT_KINDS.get(ext, "file")
                st = target.stat()
                items.append({
                    "name": target.name,
                    "path": rel,
                    "workspace": _rel_to_root(ws),
                    "project": ws.name,
                    "kind": kind,
                    "ext": ext,
                    "size": st.st_size,
                    "run_id": rid,
                    "history": changes,
                    "previewable": kind in ("html", "markdown", "image", "pdf", "csv", "json", "text", "code"),
                    "modified_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
                })
    made = _made_in_chat()
    for proj in list_projects()[:12]:
        ws = _resolve_workspace(proj["path"])
        for f in _project_files(ws):
            key = f.resolve().as_posix()
            kind = ARTIFACT_KINDS.get(f.suffix.lower())
            if key in seen or not kind and key not in made:
                continue
            seen.add(key)
            try:
                st = f.stat()
            except OSError:
                continue
            items.append({
                "name": f.name,
                "path": f.relative_to(ws).as_posix(),
                "workspace": proj["path"],
                "project": proj["name"],
                "kind": kind or "file",
                "ext": f.suffix.lower(),
                "size": st.st_size,
                "run_id": run_map.get(key),
                "from_chat": key in made,
                "previewable": bool(kind),
                "modified_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
            })
    items.sort(key=lambda x: x["modified_at"], reverse=True)
    return items[:limit]


def global_search(query: str) -> dict[str, Any]:
    q = (query or "").strip().lower()
    if not q:
        return {"projects": [], "runs": [], "artifacts": []}
    projects = [p for p in list_projects() if q in p["name"].lower() or q in p["path"].lower()][:10]
    artifacts = [a for a in list_artifacts(100) if q in a["name"].lower() or q in a["path"].lower() or q in a["project"].lower()][:15]
    runs = []
    if auto_swarm.RUNS_DIR.exists():
        for rf in sorted(auto_swarm.RUNS_DIR.glob("*.json"), reverse=True)[:40]:
            try:
                d = json.loads(rf.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if q in (d.get("goal") or "").lower() or q in (d.get("id") or "").lower():
                runs.append({"id": d.get("id"), "status": d.get("status"), "goal": (d.get("goal") or "")[:90]})
            if len(runs) >= 10:
                break
    return {"projects": projects, "runs": runs, "artifacts": artifacts}


def _resolve_workspace(raw: str | None) -> Path:
    """Resolve a workspace path strictly inside ai-workspace."""
    if not raw or not str(raw).strip():
        return (ROOT / ".agent-test-sandbox" / "swarm-fullstack-demo").resolve()
    text = str(raw).strip().replace("\\", "/")
    p = Path(text)
    target = p.resolve() if p.is_absolute() else (ROOT / text).resolve()
    try:
        target.relative_to(ROOT)
    except ValueError:
        raise PermissionError("Workspace must stay inside the ai-workspace directory.")
    operator_mod._refuse_secret_path(target)
    if target == auto_swarm.STATE_DIR.resolve() or (auto_swarm.STATE_DIR.resolve() in target.parents and target.relative_to(auto_swarm.STATE_DIR.resolve()).parts[0] != "workspaces"):
        raise PermissionError("SWARM's private state is not a workspace.")
    return target


def _explorer(target: Path) -> None:
    """Show a folder, or a file in its folder, in File Explorer. Nothing is opened or run: Explorer only gets the place to show."""
    if os.name != "nt":
        raise ValueError("Folders can be opened from here on Windows only.")
    if '"' in str(target) or str(target).startswith("\\\\"):
        raise ValueError("That place cannot be shown in File Explorer.")
    import ctypes
    room = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetWindowsDirectoryW(room, 260)  # the real Windows folder, whatever the environment says
    program = Path(room.value) / "explorer.exe"
    if not room.value or not program.is_file():
        raise ValueError("File Explorer was not found on this PC.")
    what = f'"{target}"' if target.is_dir() else f'/select,"{target}"'
    subprocess.Popen(f'"{program}" {what}', executable=str(program), cwd=room.value, close_fds=True)  # noqa: S603 - no shell; its exit code says nothing


def reveal(workspace: Any, rel_path: str) -> dict[str, Any]:
    """The owner's click on a project folder or on one file in it."""
    if not str(workspace or "").strip():
        raise ValueError("Choose a project first.")
    ws = _resolve_workspace(str(workspace))
    target = auto_swarm.safe_rel_path(rel_path, ws) if rel_path else ws
    operator_mod._refuse_secret_path(target)
    state = auto_swarm.STATE_DIR.resolve()
    if target != ws and (target == state or state in target.parents and state / "workspaces" not in target.parents):
        raise PermissionError("SWARM's private state cannot be opened here.")
    if not target.exists():
        raise FileNotFoundError("That file is not in the project folder any more." if rel_path else "That project folder is not there any more.")
    _explorer(target)
    return {"ok": True, "folder": str(target if target.is_dir() else target.parent)}


def _rel_to_root(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def _detect_stack(ws: Path) -> list[str]:
    if not ws.exists():
        return []
    tags: set[str] = set()
    try:
        for item in ws.iterdir():
            name = item.name.lower()
            if name.endswith(".py"):
                tags.add("Python")
            elif name.endswith(".js"):
                tags.add("JavaScript")
            elif name.endswith(".html"):
                tags.add("HTML")
            elif name.endswith(".db") or name.endswith(".sqlite3"):
                tags.add("SQLite")
            elif name == "static" and item.is_dir():
                tags.add("Web UI")
            elif name == "package.json":
                tags.add("Node")
    except OSError:
        pass
    return sorted(tags)


def list_projects() -> list[dict[str, Any]]:
    """Discover real project workspaces from disk and recorded runs."""
    candidates: dict[str, Path] = {}
    for base in (ROOT / ".agent-test-sandbox", auto_swarm.STATE_DIR / "workspaces"):
        if not base.exists():
            continue
        for entry in sorted(base.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            # Skip empty temp dirs created by old unittest runs
            if entry.name.startswith("tmp") and len(entry.name) >= 8:
                continue
            candidates[entry.resolve().as_posix()] = entry.resolve()

    run_counts: dict[str, int] = {}
    active_counts: dict[str, int] = {}
    last_activity: dict[str, str] = {}
    if auto_swarm.RUNS_DIR.exists():
        for rf in sorted(auto_swarm.RUNS_DIR.glob("*.json"), reverse=True)[:100]:
            try:
                data = json.loads(rf.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            raw_ws = data.get("workspace")
            if not raw_ws:
                continue
            try:
                p = Path(raw_ws).resolve()
                p.relative_to(ROOT)
            except (OSError, ValueError):
                continue
            if projects.is_removed(p):
                continue
            key = p.as_posix()
            candidates.setdefault(key, p)
            run_counts[key] = run_counts.get(key, 0) + 1
            if data.get("status") == "running":
                active_counts[key] = active_counts.get(key, 0) + 1
            ts = data.get("finished_at") or data.get("started_at") or ""
            if ts > last_activity.get(key, ""):
                last_activity[key] = ts

    rows: list[dict[str, Any]] = []
    for key, p in candidates.items():
        if not p.exists():
            continue
        mtime = datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat()
        rows.append({
            "name": p.name,
            "path": _rel_to_root(p),
            "exists": p.exists(),
            "stack": _detect_stack(p),
            "runs": run_counts.get(key, 0),
            "active_tasks": active_counts.get(key, 0),
            "last_activity": last_activity.get(key) or mtime,
            "can_change": projects.can_change(p),
        })
    rows.sort(key=lambda item: (item["runs"] == 0, -(datetime.fromisoformat(item["last_activity"]).timestamp() if item["last_activity"] else 0)))
    return rows


def build_tree(ws: Path, max_depth: int = 4, max_entries: int = 300) -> list[dict[str, Any]]:
    """Build a safe JSON directory tree for a workspace."""
    if not ws.exists() or not ws.is_dir():
        return []
    count = 0

    def walk(folder: Path, depth: int) -> list[dict[str, Any]]:
        nonlocal count
        if depth > max_depth or count >= max_entries:
            return []
        items: list[dict[str, Any]] = []
        try:
            children = sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return []
        for child in children:
            if count >= max_entries:
                break
            if child.name in IGNORE_TREE_DIRS or child.name.startswith(".env"):
                continue
            rel = child.relative_to(ws).as_posix()
            count += 1
            if child.is_dir():
                items.append({
                    "name": child.name,
                    "path": rel,
                    "kind": "dir",
                    "children": walk(child, depth + 1),
                })
            else:
                try:
                    size = child.stat().st_size
                except OSError:
                    size = 0
                items.append({
                    "name": child.name,
                    "path": rel,
                    "kind": "file",
                    "size": size,
                    "ext": child.suffix.lower(),
                })
        return items

    return walk(ws, 0)


def build_usage_payload() -> dict[str, Any]:
    """Aggregate real LLM token usage, call counts, errors, and cooldown reset timers."""
    st = auto_swarm.load_state()
    stats = st.get("stats") or {}
    cooldowns = st.get("cooldowns") or {}
    models_meta = st.get("models") or {}

    token_totals: dict[str, dict[str, Any]] = {}
    grand_prompt = 0
    grand_completion = 0
    grand_calls = 0
    grand_cost = 0.0
    unpriced = 0
    runs_scanned = 0

    if auto_swarm.RUNS_DIR.exists():
        for rf in sorted(auto_swarm.RUNS_DIR.glob("*.json")):
            try:
                data = json.loads(rf.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            runs_scanned += 1
            for att in (data.get("attempts") or []):
                mk = att.get("model_key")
                if not mk:
                    continue
                bucket = token_totals.setdefault(mk, {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "cost": 0.0,
                    "run_attempts": 0,
                    "run_errors": 0,
                    "last_used_at": None,
                })
                bucket["run_attempts"] += 1
                if att.get("error"):
                    bucket["run_errors"] += 1
                usage = att.get("usage") or {}
                pt = int(usage.get("prompt_tokens") or 0)
                ct = int(usage.get("completion_tokens") or 0)
                priced = usage.get("cost") is not None and not mk.startswith("gemini:")  # older rows recorded an assumed 0
                cost = float(usage["cost"]) if priced else 0.0
                if not priced and not att.get("error"):
                    unpriced += 1
                    bucket["unpriced"] = bucket.get("unpriced", 0) + 1
                bucket["prompt_tokens"] += pt
                bucket["completion_tokens"] += ct
                bucket["total_tokens"] += pt + ct
                bucket["cost"] += cost
                grand_prompt += pt
                grand_completion += ct
                grand_cost += cost
                ts = att.get("started_at") or ""
                if ts and ts > (bucket["last_used_at"] or ""):
                    bucket["last_used_at"] = ts

    all_keys = sorted(set(models_meta.keys()) | set(stats.keys()) | set(token_totals.keys()))
    rows: list[dict[str, Any]] = []
    for k in all_keys:
        meta = models_meta.get(k) or {}
        s = stats.get(k) or {}
        tok = token_totals.get(k) or {}
        cd_info = cooldowns.get(k) or {}
        cd_s = auto_swarm.cooldown_remaining_s(st, k)
        calls = int(s.get("calls") or tok.get("run_attempts") or 0)
        grand_calls += calls
        rows.append({
            "key": k,
            "provider": meta.get("provider") or (k.split(":", 1)[0] if ":" in k else "unknown"),
            "model": meta.get("model") or (k.split(":", 1)[1] if ":" in k else k),
            "tier": meta.get("tier") or "free",
            "context_length": meta.get("context_length"),
            "calls": calls,
            "call_ok": int(s.get("call_ok") or 0),
            "errors": int(s.get("errors") or tok.get("run_errors") or 0),
            "task_passed": int(s.get("task_passed") or 0),
            "task_attempts": int(s.get("task_attempts") or 0),
            "avg_latency_ms": s.get("avg_latency_ms"),
            "last_error": s.get("last_error"),
            "last_used_at": s.get("last_used_at") or tok.get("last_used_at"),
            "prompt_tokens": tok.get("prompt_tokens", 0),
            "completion_tokens": tok.get("completion_tokens", 0),
            "total_tokens": tok.get("total_tokens", 0),
            "cost": None if tok.get("unpriced") else round(tok.get("cost", 0.0), 6),
            "cooldown_s": cd_s,
            "cooldown_until": cd_info.get("until") if cd_s > 0 else None,
            "cooldown_reason": cd_info.get("reason") if cd_s > 0 else None,
            "status": "cooldown" if cd_s > 0 else ("active" if tok.get("total_tokens", 0) > 0 or s.get("call_ok", 0) > 0 else "ready"),
        })

    rows.sort(key=lambda r: (r["total_tokens"] == 0, -r["total_tokens"], r["cooldown_s"] > 0, r["key"]))
    return {
        "totals": {
            "runs_scanned": runs_scanned,
            "models_tracked": len(rows),
            "total_calls": grand_calls,
            "prompt_tokens": grand_prompt,
            "completion_tokens": grand_completion,
            "total_tokens": grand_prompt + grand_completion,
            "reported_cost": round(grand_cost, 6),
            "calls_without_price": unpriced,
            "cooling_down": sum(1 for r in rows if r["cooldown_s"] > 0),
        },
        "models": rows,
        "limits_note": "Free-tier rate-limit reset timers reflect actual observed 429/Retry-After/cooldown headers. Providers do not expose remaining daily quota on every call.",
        "generated_at": auto_swarm.iso_now(),
    }


for _ext, _type in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".css", "text/css"), (".svg", "image/svg+xml"), (".json", "application/json")):
    mimetypes.add_type(_type, _ext)  # the Windows registry sometimes maps these to text/plain, which browsers then refuse

TERMINAL_HISTORY = auto_swarm.STATE_DIR / "terminal-history.jsonl"
_ERROR_CLASSES = (
    ("command not found", r"is not recognized as (?:the name of|an internal)|CommandNotFoundException"),
    ("access denied", r"access is denied|UnauthorizedAccess|PermissionError|EACCES|requires elevation"),
    ("missing package", r"ModuleNotFoundError|No module named|Cannot find module|ImportError"),
    ("file not found", r"PathNotFound|cannot find path|FileNotFoundError|ENOENT|No such file"),
    ("syntax error", r"SyntaxError|ParserError|IndentationError|Unexpected token"),
    ("port in use", r"EADDRINUSE|address already in use|WinError 10048"),
    ("network error", r"ENOTFOUND|ECONNREFUSED|getaddrinfo|could not be resolved|Unable to connect"),
    ("test failure", r"FAILED \(|AssertionError|\d+ failed"),
)


def classify_terminal_error(status: str, output: str) -> str | None:
    if status == "succeeded":
        return None
    if status in ("timed_out", "cancelled"):
        return status.replace("_", " ")
    return next((name for name, pattern in _ERROR_CLASSES if re.search(pattern, output, re.I)), "non-zero exit")


class TerminalRunner:
    """The owner's own PowerShell. Agents never use it: they go through the operator's permission gate."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.proc: subprocess.Popen | None = None
        self.stop = threading.Event()
        self.history: list[dict[str, Any]] = read_jsonl(TERMINAL_HISTORY, 40)
        self.current: dict[str, Any] | None = None
        self.cwds: dict[str, str] = {}

    def is_running(self) -> bool:
        return self.current is not None and self.current["status"] == "running"

    def cwd(self, workspace: Path) -> Path:
        path = Path(self.cwds.get(str(workspace), str(workspace)))
        return path if path.is_dir() else workspace

    def run(self, command: str, workspace: Path, timeout: int = 120) -> dict[str, Any]:
        with self.lock:
            if self.is_running():
                raise RuntimeError("A terminal command is already running. Cancel it first.")
            if not workspace.is_dir():
                raise RuntimeError("The workspace folder does not exist yet.")
            cwd = self.cwd(workspace)
            job = {"id": uuid.uuid4().hex[:10], "command": command, "cwd": _rel_to_root(cwd), "status": "running", "output": "", "exit_code": None,
                   "error_class": None, "started_at": auto_swarm.iso_now(), "elapsed_ms": 0.0}
            self.current = job
            self.stop.clear()
        threading.Thread(target=self._work, args=(job, command, workspace, cwd, timeout), daemon=True).start()
        return {"id": job["id"], "status": "running"}

    def _work(self, job: dict[str, Any], command: str, workspace: Path, cwd: Path, timeout: int) -> None:
        started = time.monotonic()
        marker = f"__swarm_{uuid.uuid4().hex}__"
        # The trailer reports the final folder and exit code, so `cd` carries over to the next command.
        script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8\n" + command + "\n"
                  "$__ok=$?; $__c=if($null -ne $LASTEXITCODE){$LASTEXITCODE}elseif($__ok){0}else{1}\n"
                  f"[Console]::Out.WriteLine(); [Console]::Out.WriteLine('{marker}'+(Get-Location).ProviderPath); exit $__c")
        guard = operator_mod.JobObject(memory_mb=4096, processes=200)
        status = "failed"
        try:
            proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], cwd=str(cwd), stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=operator_mod.NO_WINDOW)
            guard.add(proc)
            self.proc = proc

            def pump() -> None:
                assert proc.stdout
                for raw in proc.stdout:
                    line = raw.decode("utf-8", "replace")
                    if line.startswith(marker):
                        self.cwds[str(workspace)] = line[len(marker):].strip()
                        continue
                    with self.lock:
                        job["output"] = auto_swarm.redact((job["output"] + line)[-65536:])

            reader = threading.Thread(target=pump, daemon=True)
            reader.start()
            while proc.poll() is None:
                job["elapsed_ms"] = round((time.monotonic() - started) * 1000, 1)
                if self.stop.is_set() or time.monotonic() - started > timeout:
                    status = "cancelled" if self.stop.is_set() else "timed_out"
                    guard.close()  # ends the whole process tree
                    proc.kill()
                    break
                time.sleep(0.05)
            code = proc.wait(timeout=10)
            reader.join(timeout=2)
            if not reader.is_alive() and proc.stdout:
                proc.stdout.close()
            if status == "failed":
                status = "succeeded" if code == 0 else "failed"
                job["exit_code"] = code
            else:
                job["output"] += f"\n[SWARM] {'Cancelled by you' if status == 'cancelled' else f'Timed out after {timeout}s'}.\n"
        except (OSError, subprocess.SubprocessError) as exc:
            job["output"] += f"\n[SWARM] {auto_swarm.redact(str(exc))}\n"
        finally:
            guard.close()
            with self.lock:
                job.update(output=job["output"].rstrip() + "\n", elapsed_ms=round((time.monotonic() - started) * 1000, 1), error_class=classify_terminal_error(status, job["output"]))
                job["status"] = status
                self.proc = None
                row = {**{k: v for k, v in job.items() if k != "output"}, "output_tail": job["output"][-1500:]}
                self.history = [*self.history, row][-40:]
            append_jsonl(TERMINAL_HISTORY, row)

    def cancel(self) -> dict[str, Any]:
        running = self.is_running()
        self.stop.set()
        return {"status": "cancelled" if running else "idle"}

    def reset_cwd(self, workspace: Path) -> None:
        self.cwds.pop(str(workspace), None)

    def status(self, workspace: Path | None = None) -> dict[str, Any]:
        with self.lock:
            return {"running": self.is_running(), "current": dict(self.current) if self.current else None, "history": list(reversed(self.history[-30:])),
                    "cwd": _rel_to_root(self.cwd(workspace)) if workspace else None}


class RunnerState:
    """Runs one engineering job at a time and queues further missions."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.thread: threading.Thread | None = None
        self.cancel_event = threading.Event()
        self.active: dict[str, Any] | None = None
        self.mission: auto_swarm_mission.Mission | None = None
        self.queue: list[dict[str, Any]] = []

    def is_running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def _on_event(self, ev: dict[str, Any]) -> None:
        with self.lock:
            if self.active is None:
                return
            self.active["stage"] = ev.get("type")
            if ev.get("model"):
                self.active["selected_model"] = ev.get("model")
            self.active["events"] = [*self.active["events"], ev][-250:]

    def _launch(self, active: dict[str, Any], work: Any) -> None:
        """work(state) returns the finished run record."""
        if self.is_running():
            raise RuntimeError("A task is already running.")
        self.cancel_event = threading.Event()
        self.active = {"id": None, "kind": "quick", "status": "running", "stage": "starting", "selected_model": None, "events": [], "running": True, **active}

        def worker() -> None:
            job: Any = work
            while job:
                try:
                    state = auto_swarm.load_state()
                    if not state.get("models"):
                        auto_swarm.discover_all(state)
                        auto_swarm.save_state(state)
                    result = job(state)
                    with self.lock:
                        self.active.update(id=result["id"], status=result["status"], stage=result["stage"], running=False)
                except Exception as exc:
                    message = auto_swarm.redact(str(exc))[:300]
                    self._on_event({"at": auto_swarm.iso_now(), "type": "error", "role": "orchestrator", "message": message})
                    with self.lock:
                        self.active.update(status="failed", stage="error", running=False)
                job = self._next()

        self.thread = threading.Thread(target=worker, daemon=True)
        self.thread.start()

    def _next(self) -> Any:
        with self.lock:
            self.mission = None
            if not self.queue:
                self.thread = None
                return None
            record = self.queue.pop(0)
            self.cancel_event = threading.Event()
            self.active = {"id": record["id"], "kind": "mission", "goal": record["goal"], "workspace": _rel_to_root(Path(record["workspace"])), "status": "running",
                           "stage": "starting", "selected_model": None, "events": [], "running": True}
            return self._mission_job(record)

    def _mission_job(self, record: dict[str, Any]) -> Any:
        def job(state: dict[str, Any]) -> dict[str, Any]:
            self.mission = auto_swarm_mission.Mission(record, state, on_event=self._on_event, cancel=self.cancel_event, claude=claude, runtime=runtime, long_waits=3)
            try:
                done = self.mission.run()
            except Exception as exc:  # it never began, for example because another program holds the project
                CHAT.finished({**record, "status": "failed", "summary": auto_swarm.redact(str(exc))[:400]})
                raise
            CHAT.finished(done)
            return done
        return job

    def start(self, goal: str, workspace: Path, max_attempts: int, preferred_model: str | None, enable_review: bool) -> dict[str, Any]:
        with self.lock:
            self._launch({"goal": goal, "workspace": _rel_to_root(workspace)}, lambda state: auto_swarm.run_task(
                goal, workspace, state=state, max_attempts=max_attempts, preferred_model=preferred_model, enable_review=enable_review,
                on_event=self._on_event, cancel_event=self.cancel_event))
        return {"status": "started"}

    def start_mission(self, record: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            if any(q["id"] == record["id"] for q in self.queue) or (self.is_running() and self.active and self.active["id"] == record["id"]):
                raise RuntimeError("That mission is already running or queued.")
            if self.is_running():
                record["status"] = "queued" if not record.get("plan_detail") else record["status"]
                atomic_write_json(auto_swarm.RUNS_DIR / f"{record['id']}.json", record)
                self.queue.append(record)
                return {"status": "queued", "run_id": record["id"], "position": len(self.queue)}
            self._launch({"id": record["id"], "kind": "mission", "goal": record["goal"], "workspace": _rel_to_root(Path(record["workspace"]))}, self._mission_job(record))
        return {"status": "started", "run_id": record["id"]}

    def resume(self, run_id: str, extra_attempts: int = 3) -> dict[str, Any]:
        record = auto_swarm_mission.load_record(run_id)
        if projects.is_removed(record.get("workspace") or ROOT):
            raise RuntimeError("The project of this mission was removed. Bring the project back first.")
        if record.get("kind") == "mission":
            if auto_swarm._lock_is_active(auto_swarm.LOCKS_DIR / f"{run_id}.lock"):
                raise RuntimeError("That mission is still running.")
            return self.start_mission(auto_swarm_mission.prepare_resume(record, extra_attempts))
        with self.lock:
            self._launch({"id": run_id, "goal": f"Resuming {run_id}"}, lambda state: auto_swarm.resume_task(
                run_id, state=state, extra_attempts=extra_attempts, on_event=self._on_event, cancel_event=self.cancel_event))
        return {"status": "resuming", "run_id": run_id}

    def unqueue(self, run_id: str) -> bool:
        with self.lock:
            record = next((q for q in self.queue if q["id"] == run_id), None)
            if record is None:
                return False
            self.queue.remove(record)
            path = auto_swarm.RUNS_DIR / f"{run_id}.json"
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved["status"] == "queued":  # one that ran before keeps the state it stopped in
                atomic_write_json(path, {**saved, "status": "cancelled", "stage": "cancelled", "summary": "Removed from the queue before it started.", "finished_at": auto_swarm.iso_now()})
            return True

    def lost(self, run_id: str) -> bool:
        """A record says queued, but the server that would have started it has closed."""
        with self.lock:
            return not (any(q["id"] == run_id for q in self.queue) or (self.is_running() and self.active and self.active["id"] == run_id))

    def cancel(self) -> None:
        self.cancel_event.set()


class DesktopRunner:
    """One owner-started desktop goal at a time, outside any mission."""

    def __init__(self) -> None:
        self.job: dict[str, Any] | None = None
        self.cancel = threading.Event()

    def start(self, goal: str) -> dict[str, Any]:
        if self.job and self.job["status"] == "running":
            raise RuntimeError("The operator is already working on a goal.")
        local = operator_mod.local_planner()
        if not local:
            raise RuntimeError("No model on this PC can steer the desktop right now. Start Qwen under AI accounts, This PC, then try again.")
        self.cancel = threading.Event()
        job = self.job = {"id": uuid.uuid4().hex[:10], "goal": goal, "status": "running", "model": local["name"], "steps": [], "summary": None, "started_at": auto_swarm.iso_now()}

        def work() -> None:
            try:
                res = operator_mod.operate(goal, requester={"role": "operator", "run_id": None, "subtask": job["id"]}, planner=local["plan"], view=local["view"], cancel=self.cancel, on_step=job["steps"].append)
                job.update(status=res["status"], summary=res["summary"], screen=res["screen"])
            except Exception as exc:
                job.update(status="failed", summary=auto_swarm.redact(str(exc))[:400])

        threading.Thread(target=work, daemon=True).start()
        return job


DESKTOP = DesktopRunner()
RUNNER = RunnerState()
TERMINAL = TerminalRunner()
CHAT = chat.Chat(RUNNER)


def _at_rest(ws: Path) -> None:
    """A project folder can only move while nothing works in it."""
    if any(chat.Path(r["workspace"]).resolve() == ws for r in [*RUNNER.queue, *([RUNNER.mission.r] if RUNNER.mission else [])]) or (RUNNER.is_running() and _resolve_workspace((RUNNER.active or {}).get("workspace") or ".") == ws):
        raise RuntimeError("A mission is working or waiting in this project. Stop it first.")
    if str(ws) in CHAT.busy or str(chat.GENERAL) in CHAT.busy:
        raise RuntimeError("The chat is still working. Wait a moment, or stop it.")
    if TERMINAL.is_running():
        raise RuntimeError("A terminal command is still running. Wait for it or cancel it.")


def change_project(what: str, body: dict[str, Any]) -> dict[str, Any]:
    if what == "restore":
        ws = projects.restore(CHAT, body.get("id"))
        return {"path": _rel_to_root(ws), "name": ws.name}
    if not str(body.get("path") or "").strip():
        raise ValueError("Choose a project first.")
    ws = _resolve_workspace(str(body["path"]))
    with RUNNER.lock:  # so that no mission can begin meanwhile
        _at_rest(ws)
        TERMINAL.cwds.pop(str(ws), None)
        if what == "remove":
            return projects.remove(CHAT, ws)
        ws = projects.rename(CHAT, ws, body.get("name"))
    return {"path": _rel_to_root(ws), "name": ws.name}


def preview_check(url: str, own_port: int) -> dict[str, Any]:
    """Whether a program of the owner answers at a local address. It only knocks: nothing is asked or read."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return {"ok": False, "why": "That is not a web address."}
    if parts.scheme not in ("http", "https") or parts.hostname not in ("127.0.0.1", "localhost") or parts.username or parts.password:
        return {"ok": False, "why": "The preview shows pages on this PC only, such as http://localhost:3000."}
    if port == own_port:
        return {"ok": False, "why": "That is SWARM itself."}
    for family, host in ((socket.AF_INET, "127.0.0.1"), *(((socket.AF_INET6, "::1"),) if parts.hostname == "localhost" else ())):
        try:
            with socket.socket(family, socket.SOCK_STREAM) as s:
                s.settimeout(0.5)
                s.connect((host, port))
                return {"ok": True, "why": None}
        except OSError:
            continue
    return {"ok": False, "why": f"Nothing answers at {parts.hostname}:{port}. Start your page's server first."}


def report_text() -> str:
    return backup.report(ais.rows(RUNNER, CHAT), [{"state": runtime.state(rid).get("state")} for rid in runtime.files()])
LAUNCH = ais.Launch()


def _chat_of(workspace: Any) -> Path:
    """Which conversation is meant. An empty workspace is the general chat, without a project."""
    return chat.GENERAL if workspace == "" else auto_swarm_mission.check_workspace(_resolve_workspace(workspace))


def build_state_payload() -> dict[str, Any]:
    st = auto_swarm.load_state()
    stats = st.get("stats") or {}
    models_out = []
    for meta in auto_swarm.rank_models(st, exclude=set(), require_keys=False):
        k = meta["key"]
        s = stats.get(k, {})
        models_out.append({
            "key": k,
            "provider": meta.get("provider"),
            "tier": meta.get("tier"),
            "context_length": meta.get("context_length"),
            "cooldown_s": auto_swarm.cooldown_remaining_s(st, k),
            "task_passed": s.get("task_passed", 0),
            "task_attempts": s.get("task_attempts", 0),
            "avg_latency_ms": s.get("avg_latency_ms"),
            "last_error": s.get("last_error"),
            "reason": meta.get("selection_reason"),
        })
    seen = {m["key"] for m in models_out}
    for k, meta in (st.get("models") or {}).items():
        if k in seen:
            continue
        s = stats.get(k, {})
        cd = auto_swarm.cooldown_remaining_s(st, k)
        reason = ((st.get("cooldowns") or {}).get(k) or {}).get("reason", "unavailable")
        models_out.append({
            "key": k,
            "provider": meta.get("provider"),
            "tier": meta.get("tier"),
            "context_length": meta.get("context_length"),
            "cooldown_s": cd,
            "task_passed": s.get("task_passed", 0),
            "task_attempts": s.get("task_attempts", 0),
            "avg_latency_ms": s.get("avg_latency_ms"),
            "last_error": s.get("last_error"),
            "reason": reason,
        })

    runs = []
    if auto_swarm.RUNS_DIR.exists():
        for path in sorted(auto_swarm.RUNS_DIR.glob("*.json"), reverse=True)[:40]:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if data.get("workspace") and projects.is_removed(data["workspace"]):
                    continue  # it comes back with its project
                ft = data.get("final_test") or {}
                runs.append({
                    "id": data.get("id"),
                    "status": data.get("status"),
                    "stage": data.get("stage"),
                    "workspace": _rel_to_root(Path(data["workspace"])) if data.get("workspace") else "",
                    "selected_model": data.get("selected_model"),
                    "review_verdict": (data.get("review") or {}).get("verdict"),
                    "test_exit_code": ft.get("exit_code"),
                    "attempts": len(data.get("attempts") or []),
                    "goal": (data.get("goal") or "")[:120],
                    "kind": data.get("kind") or "quick",
                    **({"status": "interrupted"} if (data.get("status") == "running" and not auto_swarm._lock_is_active(auto_swarm.LOCKS_DIR / f"{path.stem}.lock"))
                       or (data.get("status") == "queued" and RUNNER.lost(path.stem)) else {}),
                    "resumable": bool(data.get("resumable")) or not data.get("restored") and data.get("status") in ("running", "interrupted", "queued"),
                    "started_at": data.get("started_at"),
                    "finished_at": data.get("finished_at"),
                })
            except (OSError, ValueError):
                continue

    provs = auto_swarm.provider_availability()
    provs["ollama"] = any(m.get("provider") == "ollama" for m in (st.get("models") or {}).values())
    with RUNNER.lock:
        active = dict(RUNNER.active) if RUNNER.active else None
        if active:
            active["running"] = RUNNER.is_running()
    return {
        "providers": provs,
        "models": models_out,
        "runs": runs,
        "interrupted": auto_swarm.detect_interrupted_runs(),
        "active": active,
        "queue": [{"id": q["id"], "goal": q["goal"][:120]} for q in RUNNER.queue],
        "approvals": len(operator_mod.OPERATOR.pending),
        "operator_paused": operator_mod.load_policy()["paused"],
    }


def set_mission_modes(run_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Settings for one mission. A running mission follows them from its next step."""
    clean = autonomy.mission_modes(changes)
    if len(clean) != len(changes):
        raise ValueError("Not a setting SWARM has.")
    live = RUNNER.mission
    if live and live.r["id"] == run_id:
        with live.lock:
            live.r["autonomy"].update(clean)
            modes = dict(live.r["autonomy"])
        live.emit("autonomy_changed", "You changed what this mission may do on its own.", role="owner")
    else:
        record = auto_swarm_mission.load_record(run_id)
        modes = record["autonomy"] = {**(record.get("autonomy") or {}), **clean}
        atomic_write_json(auto_swarm.RUNS_DIR / f"{run_id}.json", record)
    return autonomy.payload(modes)


def git_action(kind: str, body: dict[str, Any]) -> dict[str, Any]:
    """The owner's own click. Steps that replace or send work also need the text that NeedsConfirm asks for."""
    ws = auto_swarm_mission.check_workspace(_resolve_workspace(body.get("workspace")))
    say = str(body.get("confirm") or "")[:200]
    name = body.get("branch")
    if kind in ("switch", "merge", "restore", "discard") and RUNNER.mission and RUNNER.is_running() and Path(RUNNER.mission.r["workspace"]).resolve() == ws.resolve():
        raise RuntimeError("A mission is working in this project. Wait for it or stop it first.")
    actions = {
        "init": lambda: git.init(ws), "stage": lambda: git.stage(ws, body.get("paths")), "unstage": lambda: git.stage(ws, body.get("paths"), on=False),
        "commit": lambda: git.commit(ws, str(body.get("message") or ""), say), "branch": lambda: git.create_branch(ws, name), "switch": lambda: git.switch_branch(ws, name),
        "delete-branch": lambda: git.delete_branch(ws, name, say), "checkpoint": lambda: {**git.checkpoint(ws, str(body.get("title") or "Checkpoint")[:200]), "overview": git.overview(ws)},
        "restore": lambda: git.restore(ws, str(body.get("commit") or ""), say), "discard": lambda: git.discard(ws, body.get("paths"), say), "merge": lambda: git.merge(ws, name, say),
        "fetch": lambda: git.fetch(ws, str(body.get("remote") or "origin")), "push": lambda: git.push(ws, remote=str(body.get("remote") or "origin"), force=body.get("force") is True, confirm=say),
    }
    if kind not in actions:
        raise KeyError("SWARM has no such Git step.")
    return actions[kind]()


class AccountRefresher:
    """Asks the providers what they report about each account, at most every ten minutes and only while someone looks."""

    def __init__(self) -> None:
        self.on = False  # serve() switches it on, so tests never reach the network
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None

    def look(self, rows: list[dict[str, Any]], every: int = 600) -> None:
        now = datetime.now(timezone.utc)
        due = [a["id"] for a in rows if a["source"] in ("vault", "environment") and a["enabled"] and a["status"] != "error"
               and not (a["last_checked"] and (now - datetime.fromisoformat(a["last_checked"])).total_seconds() < every)]
        with self.lock:
            if not self.on or not due or (self.thread and self.thread.is_alive()):
                return
            again = [a["id"] for a in rows if a["id"] in due and a["provider"] == "freellmapi"]  # what is ready behind it changes during the day
            self.thread = threading.Thread(target=lambda: ([auto_swarm_accounts.test_account(i) for i in due], [learn_models("freellmapi", i) for i in again]), daemon=True)
            self.thread.start()


REFRESHER = AccountRefresher()


def without_key(text: str, key: str) -> str:
    """A message that can be shown, even if a service repeated the key in its answer."""
    return auto_swarm.redact(text.replace(key, "(your key)") if len(key) > 5 else text)[:300]


LOGINS = {t.ACCOUNT_ID: t for t in (codex, antigravity, copilot)}  # programs with one sign-in, their own


def connect_login(provider: str) -> dict[str, Any]:
    """A program with its own sign-in. SWARM asks it whether someone is signed in and never sees how."""
    if provider == "claude":
        if not claude.find():
            raise ValueError("Claude Code is not installed on this PC. Install it, sign in, then connect it here.")
        setup.answer(claude.ACCOUNT_ID, True)
        autonomy.save({"claude_lead": "auto"})
        tool = claude
    else:
        tool = LOGINS[f"local:{provider}"]
        tool.connect(True)
    now = tool.status(fresh=True)
    if now["status"] == "not_installed":
        raise ValueError(f"{tool.account() and tool.account()['name'] or 'Claude Code'} is not installed on this PC. Install it, sign in, then connect it here.")
    return {"account": tool.account(), "check": {"ok": now["status"] in ("ready", "resting"), "message": now["why"] or ("Added. If nobody is signed in there yet, its first answer says so." if provider in auto_swarm.ASKED_ONLY and not now.get("signed_in") else "Signed in and ready.")}}


LEARN_LOCK = threading.Lock()


def learn_models(provider: str, account_id: str) -> None:
    """Read which models a new account offers, so that it can be used at once."""
    try:
        found = auto_swarm.discover_provider(provider)
    except auto_swarm.ProviderError:
        return
    if found:
        with LEARN_LOCK:
            state = auto_swarm.load_state()
            state["models"] = {**{k: m for k, m in (state.get("models") or {}).items() if m.get("provider") != provider}, **{m["key"]: m for m in found}}
            state["looked_at"] = {**(state.get("looked_at") or {}), provider: auto_swarm.iso_now()}
            auto_swarm.save_state(state)


# ---------------------------------------------------- what a new copy found here

FOUND: dict[str, Any] = {"at": 0.0, "rows": []}


def _found() -> list[dict[str, Any]]:
    """What is on this PC that SWARM could use. Looking uses nothing: a program is only asked whether someone is signed in."""
    if time.monotonic() - FOUND["at"] < 20 and FOUND["at"]:
        return FOUND["rows"]
    rows = []
    add = lambda i, kind, name, provider, where, detail: rows.append({"id": i, "kind": kind, "name": name, "provider": provider, "where": where, "detail": detail})  # noqa: E731
    for tool, name, plan in ((claude, "Claude Code", "your Claude plan"), (codex, "Codex", "your ChatGPT plan")):
        if tool.find():
            on = tool.check().get("signed_in")
            add(tool.ACCOUNT_ID, "login", name, tool.ACCOUNT_ID.split(":")[1], "this PC", f"{name} is signed in on this PC. It uses {plan}." if on else f"{name} is installed, but nobody is signed in.")
    if antigravity.find():
        add(antigravity.ACCOUNT_ID, "login", "Google Antigravity", "antigravity", "this PC", "It is installed. It would answer only messages you send to it. " + antigravity.NOTE)
    if copilot.find():
        add(copilot.ACCOUNT_ID, "login", "GitHub Copilot", "copilot", "this PC", "It is installed. It would answer only messages you send to it. " + copilot.NOTE)
    for provider in setup.KEYS:
        variable = setup.key_variable(provider)
        if variable:
            add(f"env:{provider}", "key", auto_swarm_accounts.SUPPORTED_PROVIDERS[provider]["label"], provider, variable, "SWARM reads it there and never changes it.")
    for rid, r in runtime.RUNTIMES.items():
        if r["file"].is_file():
            add(f"pc:{rid}", "local", r["name"], "local", r["file"].name, "It costs nothing and works without the internet.")
    for s in local.servers():
        if s["port"] == 11434:
            add("pc:ollama", "local", "Ollama", "ollama", s["address"], f"Ollama is running with {len(s['models'])} models.")
        elif local.OWN.get(s["port"]) not in runtime.RUNTIMES or not runtime.RUNTIMES[local.OWN[s["port"]]]["file"].is_file():
            for model in s["models"][:8]:
                add(f"server:{s['port']}:{model}", "local", local.pretty(model), "pc", s["address"], f"It runs in {s['name']} on this PC.")
    FOUND.update(at=time.monotonic(), rows=rows)
    return rows


def _answer_of(item: str) -> str | None:
    if item in LOGINS:
        return "yes" if LOGINS[item].status()["connected"] else setup.answer_of(item) and "no"
    if item.startswith("server:"):
        _, port, model = item.split(":", 2)
        return "yes" if any(m["kind"] == "server" and m["address"] == f"http://127.0.0.1:{port}" and m["model"] == model for m in local.load()["models"]) else setup.answer_of(item) and "no"
    return setup.answer_of(item)


def setup_payload() -> dict[str, Any]:
    where = auto_swarm_accounts.FREELLMAPI_DEFAULT_URL
    program = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Programs" / "freellmapi-desktop" / "FreeLLMAPI.exe"
    running = auto_swarm_accounts.port_open(int(where.rsplit(":", 1)[1]))
    return {"done": setup.load().get("done") is True, "found": [{**r, "answer": _answer_of(r["id"])} for r in _found()],
            "gateway": {"installed": program.is_file() or running, "running": running, "address": where, "get": auto_swarm_accounts.SUPPORTED_PROVIDERS["freellmapi"]["get"],
                        "connected": any(a["provider"] == "freellmapi" for a in auto_swarm_accounts.list_accounts(include_local=False))}}


def setup_answer(item: str, use: Any) -> dict[str, Any]:
    """The owner's yes or no to one thing that was found."""
    row = next((r for r in _found() if r["id"] == item), None)
    if not row or not isinstance(use, bool):
        raise ValueError("Say which of the things that were found, and yes or no.")
    if use and row["kind"] == "login":
        try:
            now = connect_login(row["provider"])
        except ValueError:
            setup.answer(item, False)
            raise
        if not now["check"]["ok"]:
            (setup.answer(item, False) if row["provider"] == "claude" else LOGINS[item].connect(False))
            raise ValueError(now["check"]["message"])
    elif not use and item in LOGINS:
        LOGINS[item].connect(False)
    elif item.startswith("server:"):
        _, port, model = item.split(":", 2)
        mine = next((m for m in local.load()["models"] if m["kind"] == "server" and m["address"] == f"http://127.0.0.1:{port}" and m["model"] == model), None)
        if use and not mine:
            local.add_server(f"http://127.0.0.1:{port}", model)
        elif not use and mine:
            local.remove(mine["id"])
    setup.answer(item, use)
    if use and row["kind"] == "key":
        threading.Thread(target=learn_models, args=(row["provider"], item), daemon=True).start()
    return {"item": {**row, "answer": _answer_of(item)}}


# ------------------------------------------------------------ models on this PC

def local_payload() -> dict[str, Any]:
    now, data = runtime.payload(), local.load()
    rows = []
    for r in now["runtimes"]:
        if r["state"] != "not_installed":
            own = runtime.RUNTIMES.get(r["id"])
            why = {"starting": "It is starting.", "failed": f"It did not start: {r['error']}", "stopped": "It is not running."}.get(r["state"])
            rows.append({"id": r["id"], "name": r["name"], "kind": "file" if own else "server", "address": f"http://127.0.0.1:{r['port']}", "path": str(own["file"]) if own else None, "program": None, "model": ", ".join(r["models"][:3]), "state": r["state"], "why": why,
                         "size": local.size_of(own["file"]) if own else None, "context_length": r["context_length"], "reads": {"text": True, "image": False if own else None, "pdf": False, "audio": False, "video": False}, "can_start": r["can_start"], "why_not": r["why_not"],
                         "can_stop": r["can_stop"], "can_remove": False, "started_by": r["started_by"], "added_by": "swarm", "other_pc": False})
    return {"models": [*rows, *(runtime.added_row(m) for m in data["models"])], "folders": data["folders"], "suggested_folders": local.suggested_folders(), "program": local.find_program(), "minimum": now["minimum"], "resources": now["resources"]}


def local_action(path: str, body: dict[str, Any]) -> Any:
    what, mid = path.rsplit("/", 1)[1], str(body.get("id") or "")[:60]
    if what == "detect":
        return local.detect(body.get("folders"))
    if what == "add":
        row = local.add_file(body["path"], body.get("program"), body.get("name")) if body.get("path") else local.add_server(body.get("address"), body.get("model"), body.get("name"), body.get("other_pc") is True)
        on = row["kind"] == "server"
        return {"model": runtime.added_row(row), "check": {"ok": True, "message": "It runs and is ready." if on else "It is a model file that llama-server can run. Start it when you want to use it."}}
    own = mid in runtime.RUNTIMES
    if not own and not local.get(mid):
        raise KeyError("That model is not in your list.")
    if what == "remove":
        if own:
            raise ValueError("This one belongs to SWARM. You can switch it off instead.")
        if local.get(mid)["kind"] == "file" and runtime.state(mid)["can_stop"]:
            runtime.stop(mid)
        return {"removed": local.remove(mid)}
    if what == "test":
        began = time.monotonic()
        try:
            said = runtime.answer("Answer in one word.", "Reply with the word ready.", rid=mid) if mid != "muse" else runtime.check(mid)
            ok, message = bool(said.get("text") or said.get("ok")), "It answered."
        except auto_swarm.ProviderError as exc:
            ok, message = False, str(exc)
        return {"ok": ok, "message": message, "seconds": round(time.monotonic() - began, 1)}
    if not own and local.get(mid)["kind"] != "file":
        raise RuntimeError("SWARM did not start that server, so it neither starts nor stops it. Use its own program.")
    getattr(runtime, what)(mid)  # the owner's own click is the permission
    return {"model": next(m for m in local_payload()["models"] if m["id"] == mid)}


def accounts_payload() -> dict[str, Any]:
    rows = auto_swarm_accounts.list_accounts()
    REFRESHER.look(rows)
    ready: dict[str, int] = {}
    for m in auto_swarm.rank_models(auto_swarm.load_state()):
        ready[m["provider"]] = ready.get(m["provider"], 0) + (not m.get("router"))
    used = providers.today()
    for a in rows:
        a["limits"] = providers.limits_of(a)
    behind = providers.behind(auto_swarm.load_state())
    for a in rows:
        a["behind"] = behind if a["provider"] == "freellmapi" else None
    for mine in [*claude.accounts(), *(t.account() for t in LOGINS.values())]:
        if mine:
            rows.append({**mine, "limits": [{**r, "source": "reported"} for r in mine["limits"]]})
    ready.update({"claude": len(claude.leads()), "codex": len(codex.leads()), "antigravity": len(antigravity.leads()), "copilot": len(copilot.leads())})
    for a in rows:
        usable = a["enabled"] and a["status"] in ("connected", "untested")
        a["cost"], a["auto_paid"] = a.get("cost") or auto_swarm_accounts.cost_of(a["provider"]), bool(a.get("auto_paid"))
        a["models_ready"], a["requests_today"] = ready.get(a["provider"], 0) if usable else 0, (used.get(a["id"]) or {}).get("requests", 0)
    return {"accounts": rows, "providers": auto_swarm_accounts.catalogue()}


def handoffs_payload(q: dict[str, list[str]]) -> dict[str, Any]:
    first = lambda k: (q.get(k) or [""])[0]  # noqa: E731
    mission, live = RUNNER.mission, None
    if mission:
        with mission.lock:
            live = json.loads(json.dumps({k: mission.r[k] for k in ("id", "goal", "switches")} | {"agents": {k: {"role": a["role"]} for k, a in mission.r["agents"].items()}}, default=str))
    names = {a["id"]: a["name"] for a in auto_swarm_accounts.list_accounts(include_local=False)} | {r["id"]: r["name"] for r in claude.logins()} | {t.ACCOUNT_ID: t.NAME for t in LOGINS.values()}
    return handoffs.search(first("q")[:200], first("kind"), first("mission"), int(first("offset") or 0), int(first("limit") or 50), live=live, accounts=names)


def mission_view(run_id: str) -> dict[str, Any]:
    """The live mission from memory, or a recorded one, without the bulky transcripts."""
    live = RUNNER.mission
    seen: dict[str, Any] = {}
    if live and live.r["id"] == run_id:
        with live.lock:
            r = json.loads(json.dumps({k: v for k, v in live.r.items() if k not in ("diffs", "attempts")}, default=str))
            calls = {"count": len(live.r["attempts"]), "left": live.calls_left}
            seen["review"] = auto_swarm_mission.reviewed(live.r)
    else:
        r = auto_swarm_mission.load_record(run_id)
        calls = {"count": len(r.get("attempts") or []), "left": None}
        seen["review"] = auto_swarm_mission.reviewed(r)
        seen["attempts"] = r.get("attempts")
        r = {k: v for k, v in r.items() if k not in ("diffs", "attempts")}
    r["team"] = auto_swarm_mission.team(r)
    agents = r.get("agents") or {}
    for a in agents.values():
        a["call_count"], a["failed_calls"] = len(a["calls"]), sum(1 for c in a["calls"] if not c["ok"])
        a["tokens"] = sum((c.get("usage") or {}).get(k) or 0 for c in a["calls"] for k in ("prompt_tokens", "completion_tokens"))
        a.pop("calls")
    if r["status"] == "running" and not auto_swarm._lock_is_active(auto_swarm.LOCKS_DIR / f"{run_id}.lock"):
        r.update(status="interrupted", summary="SWARM stopped while this mission was running. Resume continues from the last checkpoint.")
    if r["status"] == "queued" and RUNNER.lost(run_id):
        r.update(status="interrupted", summary="SWARM closed before this mission started. Resume starts it.")
    for t in r["team"] or []:
        if t["model"]:
            shown = chat.ai_of(t["model"], t["name"] if t["name"] != t["model"] else None)
            t.update(name=shown["name"], model=shown["model"])
    for t in r["team"] or [] if r["status"] == "interrupted" else []:
        t.update(state="stopped" if t["state"] == "working" else t["state"], doing=None)
    if any(str(a.get("model_key") or "").startswith("gemini:") for a in r.get("attempts") or []):
        r["cost_complete"] = False
    r["review"], r["blocked"] = seen["review"], auto_swarm_mission.blocked({**r, "attempts": seen.get("attempts")})
    names = {a["id"]: a["name"] for a in auto_swarm_accounts.list_accounts(include_local=False)} | {r["id"]: r["name"] for r in claude.logins()} | {t.ACCOUNT_ID: t.NAME for t in LOGINS.values()}
    r["switches"] = [{**s, "kind": handoffs.kind_of(s), "why": handoffs.plain(s.get("reason")), "detail": handoffs.describe({**s, "kind": handoffs.kind_of(s)}, names)} for s in r.get("switches") or []]
    r["account_names"] = names
    r.update(workspace=_rel_to_root(Path(r["workspace"])), events=(r.get("events") or [])[-120:], calls=calls,
             live=bool(live and live.r["id"] == run_id and RUNNER.is_running()))
    return r


def mission_handoff(run_id: str) -> str:
    live = RUNNER.mission
    if live and live.r["id"] == run_id:
        with live.lock:
            record = json.loads(json.dumps(live.r, default=str))
    else:
        record = auto_swarm_mission.load_record(run_id)
    return auto_swarm_work.handoff(auto_swarm.RUNS_DIR, record)


def agent_view(run_id: str, agent_id: str) -> dict[str, Any]:
    live = RUNNER.mission
    r = live.r if live and live.r["id"] == run_id else auto_swarm_mission.load_record(run_id)
    agent = (r.get("agents") or {}).get(agent_id)
    if not agent:
        raise FileNotFoundError("Agent not found in this mission.")
    tools = [a for a in read_jsonl(operator_mod.AUDIT_FILE, 3000) if (a.get("requester") or {}).get("run_id") == run_id and (a.get("requester") or {}).get("subtask") == agent_id]
    return {"agent": agent, "task": next((t for t in r.get("tasks") or [] if t["id"] == agent_id), None), "tools": tools[-60:],
            "events": [e for e in r["events"] if e.get("agent") == agent_id][-60:], "diffs": {f: r["diffs"][f] for f in agent.get("files") or [] if f in (r.get("diffs") or {})}}


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


FILE_SECRET = secrets.token_bytes(32)


def file_ticket(workspace: str) -> str:
    """Lets frames, images and downloads, which cannot send the owner key, read one project's files until SWARM restarts."""
    return hmac.new(FILE_SECRET, _resolve_workspace(workspace).as_posix().encode(), "sha256").hexdigest()[:32]


def _ticket_fits(ticket: str, workspace: str) -> bool:
    try:
        return hmac.compare_digest(ticket.encode(), file_ticket(workspace).encode())
    except (PermissionError, ValueError, OSError):
        return False


class SwarmHandler(BaseHTTPRequestHandler):
    owner_token = secrets.token_urlsafe(32)
    unlock_code: str | None = None

    @classmethod
    def new_unlock_code(cls) -> str:
        cls.unlock_code = secrets.token_urlsafe(18)
        return cls.unlock_code

    def _is_owner(self) -> bool:
        return hmac.compare_digest((self.headers.get("X-Swarm-Owner") or "").encode(), self.owner_token.encode())

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, code: int, payload: Any) -> None:
        raw = auto_swarm.redact(json.dumps(payload, ensure_ascii=False)).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, code: int, raw: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if content_type.startswith("text/html"):
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                             "frame-src 'self' http://127.0.0.1:* http://localhost:*; object-src 'none'; base-uri 'none'")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _check_host(self) -> bool:
        host = (self.headers.get("Host") or "").split(":", 1)[0].lower()
        return host in ("127.0.0.1", "localhost", "")

    def _check_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        # Another port on this PC is another program, so the whole address must match.
        return origin == f"http://{self.headers.get('Host')}"

    def do_GET(self) -> None:
        if not self._check_host():
            self._send_json(403, {"error": "Loopback access only."})
            return
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)  # an empty workspace means the chat without a project

        if parsed.path == apps.CALLBACK:  # the app sends the browser here, without the owner key. Its one-time state is what counts
            self._came_back(qs)
            return

        # Runs, files and account details are private, so reading needs the owner key too.
        if parsed.path.startswith("/api/") and not self._is_owner():
            if parsed.path != "/api/artifacts/raw" or not _ticket_fits((qs.get("ticket") or [""])[0], (qs.get("workspace") or [""])[0]):
                self._send_json(401, {"error": "Locked. Open the link in the window where SWARM runs.", "locked": True})
                return

        if parsed.path == "/":
            index_file = IDE_ASSETS_DIR / "index.html"
            if not index_file.exists():
                self._send_json(500, {"error": "IDE assets missing."})
                return
            self._send_bytes(200, index_file.read_bytes(), "text/html; charset=utf-8")
            return

        if parsed.path.startswith("/static/"):
            rel = parsed.path.removeprefix("/static/")
            if not rel or "/" in rel or "\\" in rel or ".." in rel:
                self._send_json(400, {"error": "Invalid static asset."})
                return
            asset = (IDE_ASSETS_DIR / rel).resolve()
            try:
                asset.relative_to(IDE_ASSETS_DIR.resolve())
            except ValueError:
                self._send_json(403, {"error": "Forbidden."})
                return
            if not asset.is_file():
                self._send_json(404, {"error": "Asset not found."})
                return
            ctype = mimetypes.guess_type(str(asset))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype == "application/javascript":
                ctype += "; charset=utf-8"
            self._send_bytes(200, asset.read_bytes(), ctype)
            return

        if parsed.path == "/api/state":
            self._send_json(200, build_state_payload())
            return

        if parsed.path == "/api/usage":
            self._send_json(200, build_usage_payload())
            return

        if parsed.path == "/api/accounts":
            self._send_json(200, accounts_payload())
            return

        if parsed.path == "/api/artifacts":
            self._send_json(200, {"artifacts": [{**a, "ticket": file_ticket(a["workspace"])} for a in list_artifacts()]})
            return

        if parsed.path == "/api/artifacts/raw":
            self._send_artifact((qs.get("workspace") or [""])[0], (qs.get("path") or [""])[0], download=bool(qs.get("download")))
            return

        if parsed.path.startswith("/preview/"):  # path form, so a page's own relative css and js load too
            ticket, _, rest = parsed.path.removeprefix("/preview/").partition("/")
            ws_part, _, rel = rest.partition("/")
            if not _ticket_fits(ticket.removeprefix("~"), urllib.parse.unquote(ws_part)):
                self._send_json(401, {"error": "This preview link is out of date. Reload SWARM."})
                return
            self._send_artifact(urllib.parse.unquote(ws_part), urllib.parse.unquote(rel), root=f"/preview/{ticket}/{ws_part}/")
            return

        try:
            if parsed.path.startswith("/api/missions/"):
                run_id, _, agent_id = parsed.path.removeprefix("/api/missions/").partition("/agents/")
                if run_id.endswith("/handoff"):
                    self._send_json(200, {"handoff": mission_handoff(run_id.removesuffix("/handoff"))})
                    return
                self._send_json(200, agent_view(run_id, urllib.parse.unquote(agent_id)) if agent_id else mission_view(run_id))
                return
            if parsed.path == "/api/chat":
                first = lambda k: (qs.get(k) or [""])[0]  # noqa: E731
                self._send_json(200, CHAT.history(_chat_of(qs.get("workspace", [None])[0]), first("before")[:20], int(first("limit") or 50)))
                return
            if parsed.path == "/api/report":
                self._send_json(200, {"text": report_text()})
                return
            if parsed.path == "/api/backup":
                self._send_json(200, backup.listing())
                return
            if parsed.path == "/api/preview/check":
                self._send_json(200, preview_check((qs.get("url") or [""])[0][:500], self.server.server_address[1]))
                return
            if parsed.path == "/api/apps":
                self._send_json(200, apps.payload())
                return
            if parsed.path == "/api/ais":
                self._send_json(200, ais.payload(RUNNER, CHAT))
                return
            if parsed.path == "/api/operator":
                self._send_json(200, {**operator_mod.OPERATOR.snapshot(), "muse": operator_mod.muse_status(), "planner": {k: local[k] for k in ("id", "name")} if (local := operator_mod.local_planner()) else None, "job": DESKTOP.job,
                                      "actions": {k: v[2] for k, v in operator_mod.ACTIONS.items() if v[2]}})
                return
            if parsed.path == "/api/operator/screenshot":
                name = (qs.get("file") or [""])[0]
                if not self._is_owner() or not re.fullmatch(r"[0-9a-f-]{10,40}\.png", name):
                    self._send_json(403, {"error": "Not available."})
                    return
                self._send_bytes(200, (operator_mod.SHOTS_DIR / name).read_bytes(), "image/png")
                return
            if parsed.path == "/api/memory":
                ws = _resolve_workspace((qs.get("workspace") or [""])[0])
                self._send_json(200, {"entries": list(reversed(auto_swarm_memory.entries(ws, include_retired=True))), "kinds": auto_swarm_memory.KINDS})
                return
            if parsed.path == "/api/handoffs":
                self._send_json(200, handoffs_payload(qs))
                return
            if parsed.path in ("/api/git", "/api/git/diff", "/api/git/merge-check", "/api/git/pull-request"):
                first = lambda k: (qs.get(k) or [""])[0]  # noqa: E731
                ws = _resolve_workspace(first("workspace"))
                if parsed.path == "/api/git":
                    self._send_json(200, git.overview(ws))
                elif parsed.path == "/api/git/diff":
                    self._send_json(200, git.diff(ws, first("path") or None, staged=first("staged") == "1", commit=first("commit") or None))
                elif parsed.path == "/api/git/merge-check":
                    self._send_json(200, git.merge_check(ws, first("branch")))
                else:
                    self._send_json(200, git.pull_request(ws, first("base") or "main"))
                return
            if parsed.path == "/api/runtime":
                self._send_json(200, runtime.payload())
                return
            if parsed.path == "/api/setup":
                self._send_json(200, setup_payload())
                return
            if parsed.path == "/api/update":
                self._send_json(200, update.payload())
                return
            if parsed.path == "/api/programs":
                self._send_json(200, {"programs": programs.rows()})
                return
            if parsed.path == "/api/local":
                self._send_json(200, local_payload())
                return
            if parsed.path == "/api/chat/files/raw":
                if not self._is_owner():
                    self._send_json(401, {"error": "Locked."})
                    return
                data, kind = files.raw((qs.get("id") or [""])[0])
                self._send_bytes(200, data, kind)
                return
            if parsed.path == "/api/claude":
                self._send_json(200, claude.status())
                return
            if parsed.path == "/api/autonomy":
                wanted = (qs.get("mission") or [""])[0]
                self._send_json(200, {**autonomy.payload(mission_view(wanted).get("autonomy") if wanted else None), "launch": LAUNCH.payload()})
                return
            if parsed.path == "/api/analytics":
                self._send_json(200, auto_swarm_analytics.build())
                return
            if parsed.path == "/api/models":
                self._send_json(200, models_payload())
                return
        except (FileNotFoundError, KeyError) as exc:
            self._send_json(404, {"error": str(exc)})
            return
        except (ValueError, PermissionError, OSError) as exc:
            self._send_json(400, {"error": auto_swarm.redact(str(exc))[:300]})
            return

        if parsed.path == "/api/search":
            self._send_json(200, global_search((qs.get("q") or [""])[0]))
            return

        if parsed.path == "/api/workspace/preferences":
            self._send_json(200, auto_swarm_accounts.load_preferences())
            return

        if parsed.path == "/api/projects":
            self._send_json(200, {"projects": list_projects(), "removed": projects.removed()})
            return

        if parsed.path == "/api/workspace/tree":
            try:
                ws = _resolve_workspace((qs.get("workspace") or [""])[0])
                self._send_json(200, {"workspace": _rel_to_root(ws), "folder": str(ws), "tree": build_tree(ws), "ticket": file_ticket(_rel_to_root(ws))})
            except PermissionError as exc:
                self._send_json(403, {"error": str(exc)})
            return

        if parsed.path == "/api/workspace/file":
            rel_path = (qs.get("path") or [""])[0]
            try:
                ws = _resolve_workspace((qs.get("workspace") or [""])[0])
                target = auto_swarm.safe_rel_path(rel_path, ws)
                operator_mod._refuse_secret_path(target)
                if auto_swarm.STATE_DIR.resolve() in target.parents and (auto_swarm.STATE_DIR / "workspaces").resolve() not in target.parents:
                    raise PermissionError("SWARM's private state cannot be opened here.")
                if not target.is_file():
                    self._send_json(404, {"error": "File not found."})
                    return
                content = target.read_text(encoding="utf-8", errors="replace")[:262144]
                self._send_json(200, {"workspace": _rel_to_root(ws), "path": rel_path, "content": content, "size": target.stat().st_size})
            except (ValueError, PermissionError, OSError) as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if parsed.path == "/api/terminal/status":
            raw_ws = (qs.get("workspace") or [""])[0]
            try:
                self._send_json(200, TERMINAL.status(_resolve_workspace(raw_ws) if raw_ws else None))
            except PermissionError as exc:
                self._send_json(403, {"error": str(exc)})
            return

        if parsed.path.startswith("/api/runs/"):
            run_id = parsed.path.removeprefix("/api/runs/")
            if not run_id or "/" in run_id or "\\" in run_id or ".." in run_id:
                self._send_json(400, {"error": "Invalid run ID."})
                return
            run_file = auto_swarm.RUNS_DIR / f"{run_id}.json"
            if not run_file.exists():
                self._send_json(404, {"error": "Run not found."})
                return
            self._send_json(200, json.loads(run_file.read_text(encoding="utf-8")))
            return

        if parsed.path == "/api/file":
            run_id = (qs.get("run") or [""])[0]
            rel_path = (qs.get("path") or [""])[0]
            if not run_id or "/" in run_id or ".." in run_id:
                self._send_json(400, {"error": "Invalid run ID."})
                return
            run_file = auto_swarm.RUNS_DIR / f"{run_id}.json"
            if not run_file.exists():
                self._send_json(404, {"error": "Run not found."})
                return
            run_data = json.loads(run_file.read_text(encoding="utf-8"))
            ws = Path(run_data["workspace"])
            try:
                target = auto_swarm.safe_rel_path(rel_path, ws)
                content = target.read_text(encoding="utf-8", errors="replace")[:131072]
                self._send_json(200, {"path": rel_path, "content": content})
            except (ValueError, PermissionError, OSError) as exc:
                self._send_json(400, {"error": str(exc)})
            return

        self._send_json(404, {"error": "Not found."})

    def _came_back(self, qs: dict[str, list[str]]) -> None:
        try:
            title, text, code = f"{apps.came_back(qs)['name']} is connected", "You can close this tab and go back to SWARM.", 200
        except (ValueError, RuntimeError, OSError) as exc:
            title, text, code = "Not connected", auto_swarm.redact(str(exc))[:400], 400
        self._send_bytes(code, f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><meta name="referrer" content="no-referrer"><title>{html.escape(title)}</title>
<body style="margin:0;min-height:100vh;display:grid;place-content:center;text-align:center;padding:1rem;background:#0b0a12;color:#eceaf6;font:16px/1.5 system-ui,sans-serif"><h1 style="font-size:1.5rem;margin:0 0 .5rem">{html.escape(title)}</h1><p style="margin:0;color:#b9b5cc">{html.escape(text)}</p></body></html>""".encode(), "text/html; charset=utf-8")

    def _send_artifact(self, workspace: str, rel_path: str, download: bool = False, root: str = "") -> None:
        try:
            target = auto_swarm.safe_rel_path(rel_path, _resolve_workspace(workspace))
            operator_mod.resolve_path(str(target), write=False)
            if auto_swarm.STATE_DIR.resolve() in target.parents and (auto_swarm.STATE_DIR / "workspaces").resolve() not in target.parents:
                raise PermissionError("SWARM's private state is not an artifact.")
            if not target.is_file():
                self._send_json(404, {"error": "Artifact not found."})
                return
            raw = target.read_bytes()[:20 * 1024 * 1024]
            if root and target.suffix.lower() in (".html", ".htm"):  # "/style.css" means the project's file, not SWARM's
                raw = re.sub(rb"""((?:src|href)\s*=\s*["'])/(?!/)""", lambda m: m[1] + root.encode(), raw)
            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if not ctype.startswith("application/pdf"):  # gives the file its own origin: it cannot act as the IDE
                self.send_header("Content-Security-Policy", "sandbox allow-scripts allow-forms allow-modals")
            if download:
                self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(target.name))
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except (ValueError, PermissionError, OSError) as exc:
            self._send_json(400, {"error": auto_swarm.redact(str(exc))})

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = -1
        fits = 0 <= length <= 524288
        if not self._check_host() or not self._check_origin():
            if fits:
                self.rfile.read(length)  # unread data would make Windows drop the connection before the answer arrives
            else:
                self.close_connection = True
            self._send_json(403, {"error": "Loopback same-origin access only."})
            return
        if self.path.split("?")[0] == "/api/chat/files":
            self._take_file(length)
            return
        if not fits:
            self.close_connection = True
            self._send_json(413, {"error": "Request too large."})
            return
        if self.path != "/api/unlock" and not self._is_owner():
            self.rfile.read(length)
            self._send_json(401, {"error": "Locked. Open the link in the window where SWARM runs.", "locked": True})
            return
        body: dict[str, Any] = {}
        if length > 0:
            try:
                body = json.loads(self.rfile.read(length))
            except ValueError:
                self._send_json(400, {"error": "Invalid JSON body."})
                return
            if not isinstance(body, dict):
                self._send_json(400, {"error": "Body must be an object."})
                return

        if self.path == "/api/unlock":
            code, expected = str(body.get("code") or ""), self.unlock_code
            if not expected or not hmac.compare_digest(code.encode(), expected.encode()):
                self._send_json(401, {"error": "That link was already used or is out of date."})
                return
            print_unlock_link(self.server.server_address[1], again=True)
            raw = json.dumps({"token": self.owner_token}).encode()
            self._send_bytes(200, raw, "application/json")
            return

        try:
            if self._post_platform(body):
                return
        except (FileNotFoundError, KeyError) as exc:
            self._send_json(404, {"error": str(exc.args[0]) if exc.args else "Not found."})
            return
        except (ValueError, PermissionError, TypeError, OSError) as exc:
            self._send_json(400, {"error": auto_swarm.redact(str(exc))[:400]})
            return
        except git.NeedsConfirm as exc:
            self._send_json(409, {"error": str(exc), "confirm": exc.text})
            return
        except RuntimeError as exc:
            self._send_json(409, {"error": auto_swarm.redact(str(exc))[:400]})
            return

        if self.path == "/api/discover":
            st = auto_swarm.load_state()
            res = auto_swarm.discover_all(st)
            auto_swarm.save_state(st)
            self._send_json(200, {"discovered": res["discovered"], "errors": res["errors"]})
            return

        if self.path == "/api/accounts/connect":
            key = str(body.get("api_key") or "").strip()
            try:
                if auto_swarm_accounts.catalogue().get(str(body.get("provider")), {}).get("connect") == "login":
                    if key:
                        raise ValueError("This one signs in by itself. SWARM takes no key for it.")
                    self._send_json(201, connect_login(str(body["provider"])))
                    return
                entry = auto_swarm_accounts.connect_account(
                    str(body.get("name") or ""),
                    str(body.get("provider") or ""),
                    key,
                    account_ref=str(body.get("account_ref") or "").strip() or None,
                    is_default=bool(body.get("is_default", False)),
                    base_url=body.get("base_url") or None,
                    free_plan=bool(body.get("free_plan", False)),
                )
                checked = auto_swarm_accounts.test_account(entry["id"])
                if checked["ok"]:
                    threading.Thread(target=learn_models, args=(entry["provider"], entry["id"]), daemon=True).start()
                shown = next((a for a in auto_swarm_accounts.list_accounts(include_local=False) if a["id"] == entry["id"]), entry)
                self._send_json(201, {"account": shown, "check": {"ok": checked["ok"], "message": without_key(str(checked.get("message") or ""), key)}})
            except (ValueError, RuntimeError) as exc:
                self._send_json(400, {"error": without_key(str(exc), key)})
            return

        if self.path == "/api/accounts/update":
            try:
                entry = auto_swarm_accounts.update_account(
                    str(body.get("id") or ""),
                    name=body.get("name"),
                    enabled=body.get("enabled"),
                    is_default=body.get("is_default"),
                    base_url=body.get("base_url"),
                    free_plan=body.get("free_plan"),
                    own_limits=body.get("own_limits"),
                    auto_paid=body.get("auto_paid"),
                    paid_a_day=body.get("paid_a_day"),
                )
                self._send_json(200, {"account": entry})
            except KeyError as exc:
                self._send_json(404, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if self.path == "/api/accounts/test":
            plan = str(body.get("id") or "")
            if plan in (*LOGINS, *(r["id"] for r in claude.logins())):
                with claude._as(plan if plan.startswith(claude.ACCOUNT_ID) else claude.active_id()):
                    now = LOGINS.get(plan, claude).status(fresh=True)
                self._send_json(200, {"ok": now["status"] in ("ready", "resting"), "status": now["status"], "message": now["why"] or "Signed in and ready."})
                return
            res = auto_swarm_accounts.test_account(str(body.get("id") or ""))
            self._send_json(200 if res["ok"] else 400, res)
            return

        if self.path == "/api/accounts/disconnect":
            if body.get("id") in LOGINS:
                LOGINS[body["id"]].connect(False)
                self._send_json(200, {"removed": True})
                return
            if str(body.get("id") or "").startswith(claude.ACCOUNT_ID) and claude.remove(str(body["id"])):
                self._send_json(200, {"removed": True})
                return
            removed = auto_swarm_accounts.disconnect_account(str(body.get("id") or ""))
            self._send_json(200 if removed else 404, {"removed": removed})
            return

        if self.path == "/api/workspace/preferences":
            self._send_json(200, auto_swarm_accounts.save_preferences(body))
            return

        if self.path == "/api/projects":
            try:
                target = projects.create(body.get("name"))
            except (ValueError, OSError) as exc:
                self._send_json(409 if isinstance(exc, FileExistsError) else 400, {"error": str(exc)[:300]})
                return
            self._send_json(201, {"name": target.name, "path": _rel_to_root(target)})
            return

        if self.path == "/api/workspace/save":
            rel_path = str(body.get("path") or "")
            content = body.get("content")
            if not isinstance(content, str):
                self._send_json(400, {"error": "content must be a string."})
                return
            if len(content.encode("utf-8")) > auto_swarm.MAX_WRITE_BYTES:
                self._send_json(400, {"error": "File exceeds maximum write size."})
                return
            try:
                ws = _resolve_workspace(body.get("workspace"))
                target = auto_swarm.safe_rel_path(rel_path, ws)
                _atomic_write_text(target, content)
                self._send_json(200, {"saved": True, "path": rel_path, "size": target.stat().st_size})
            except (ValueError, PermissionError, OSError) as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if self.path == "/api/workspace/create":
            rel_path = str(body.get("path") or "").strip()
            kind = str(body.get("kind") or "file").lower()
            try:
                ws = _resolve_workspace(body.get("workspace"))
                target = auto_swarm.safe_rel_path(rel_path, ws)
                if target.exists():
                    self._send_json(409, {"error": f"Already exists: {rel_path}"})
                    return
                if kind == "dir":
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    _atomic_write_text(target, str(body.get("content") or ""))
                self._send_json(201, {"created": True, "path": rel_path, "kind": kind})
            except (ValueError, PermissionError, OSError) as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if self.path == "/api/workspace/rename":
            old_rel = str(body.get("old_path") or "").strip()
            new_rel = str(body.get("new_path") or "").strip()
            try:
                ws = _resolve_workspace(body.get("workspace"))
                src = auto_swarm.safe_rel_path(old_rel, ws)
                dst = auto_swarm.safe_rel_path(new_rel, ws)
                if not src.exists():
                    self._send_json(404, {"error": "Source path not found."})
                    return
                if dst.exists():
                    self._send_json(409, {"error": "Destination already exists."})
                    return
                dst.parent.mkdir(parents=True, exist_ok=True)
                src.rename(dst)
                self._send_json(200, {"renamed": True, "old_path": old_rel, "new_path": new_rel})
            except (ValueError, PermissionError, OSError) as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if self.path == "/api/terminal/run":
            cmd = str(body.get("command") or "").strip()
            if not cmd:
                self._send_json(400, {"error": "Command is required."})
                return
            try:
                ws = _resolve_workspace(body.get("workspace"))
                timeout = max(5, min(int(body.get("timeout") or 120), 300))
                res = TERMINAL.run(cmd, ws, timeout=timeout)
                self._send_json(200, res)
            except PermissionError as exc:
                self._send_json(403, {"error": str(exc)})
            except RuntimeError as exc:
                self._send_json(409, {"error": str(exc)})
            return

        if self.path == "/api/terminal/cancel":
            self._send_json(200, TERMINAL.cancel())
            return

        if self.path == "/api/cancel":
            RUNNER.cancel()
            self._send_json(200, {"status": "cancel_requested"})
            return

        if self.path == "/api/resume":
            run_id = str(body.get("run_id") or "").strip()
            if not run_id or "/" in run_id or "\\" in run_id or ".." in run_id:
                self._send_json(400, {"error": "Invalid run_id."})
                return
            extra = max(1, min(int(body.get("extra_attempts") or 3), 6))
            try:
                res = RUNNER.resume(run_id, extra_attempts=extra)
                self._send_json(200, res)
            except RuntimeError as exc:
                self._send_json(409, {"error": str(exc)})
            except (ValueError, OSError) as exc:
                self._send_json(400, {"error": str(exc)})
            return

        if self.path == "/api/run":
            goal = str(body.get("goal") or "").strip()
            if not goal:
                self._send_json(400, {"error": "Goal is required."})
                return
            try:
                ws = auto_swarm_mission.check_workspace(_resolve_workspace(body.get("workspace")))
            except (ValueError, PermissionError) as exc:
                self._send_json(403, {"error": str(exc)})
                return
            max_attempts = max(1, min(int(body.get("max_attempts") or 6), 12))
            preferred = body.get("preferred_model") or None
            enable_review = body.get("enable_review") is not False
            try:
                res = RUNNER.start(goal, ws, max_attempts, preferred, enable_review)
                self._send_json(200, res)
            except RuntimeError as exc:
                self._send_json(409, {"error": str(exc)})
            return

        self._send_json(404, {"error": "Not found."})

    def _take_file(self, length: int) -> None:
        """One attached file as it is, after the same owner check as every other write. Its name and folder are only a label."""
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True)
        first = lambda k: (q.get(k) or [""])[0]  # noqa: E731
        try:
            if not self._is_owner():
                if 0 <= length <= 524288:
                    self.rfile.read(length)  # unread data would make Windows drop the connection before the answer arrives
                self.close_connection = True
                self._send_json(401, {"error": "Locked. Open the link in the window where SWARM runs.", "locked": True})
                return
            if not 0 < length <= files.LIMITS["max_file_bytes"]:
                self.close_connection = True
                self._send_json(400 if length <= 0 else 413, {"error": "The file is empty." if length == 0 else f"A file may have {files.LIMITS['max_file_bytes'] // files.MB} MB."})
                return
            data = self.rfile.read(length)
            self._send_json(201, files.add(chat._name(_chat_of(q.get("workspace", [None])[0])), first("name"), first("path"), data))
        except (ValueError, KeyError, PermissionError, OSError) as exc:
            self._send_json(400, {"error": auto_swarm.redact(str(exc.args[0] if exc.args else exc))[:300]})

    def _post_platform(self, body: dict[str, Any]) -> bool:
        """Missions, operator, memory, routing and credentials. Returns False when the path is not one of these."""
        op, path = operator_mod.OPERATOR, self.path
        text = lambda key, limit=4000: str(body.get(key) or "").strip()[:limit]  # noqa: E731
        if path in ("/api/chat", "/api/chat/stop", "/api/chat/build", "/api/chat/undo", "/api/chat/redo"):
            ws = _chat_of(body.get("workspace"))
            out: Any = (CHAT.send(ws, text("text", chat.MAX_TEXT), text("build", 64) or None, text("ai", 80) or None, body.get("files")) if path == "/api/chat" else CHAT.stop(ws) if path.endswith("/stop")
                        else CHAT.build(ws, text("id", 20)) if path.endswith("/build") else CHAT.redo(ws, text("id", 20)) if path.endswith("/redo") else CHAT.undo(ws, text("id", 20)))
        elif path == "/api/chat/test":
            out = CHAT.test(_chat_of(body.get("workspace")), text("id", 20))
        elif path == "/api/chat/clear":
            out = CHAT.clear(_chat_of(body.get("workspace")))
        elif path == "/api/chat/restore":
            out = CHAT.bring_chat_back(_chat_of(body.get("workspace")), text("id", 40))
        elif path in ("/api/projects/rename", "/api/projects/remove", "/api/projects/restore"):
            out = change_project(path.rsplit("/", 1)[1], body)
        elif path == "/api/backup":
            out = backup.create(busy=RUNNER.is_running() or bool(CHAT.busy))
        elif path == "/api/backup/restore":
            out = backup.restore(body.get("id"))
        elif path == "/api/backup/reveal":
            place = backup.folder()
            _explorer(place)
            out = {"ok": True, "folder": str(place)}
        elif path == "/api/chat/use":
            out = CHAT.use(_chat_of(body.get("workspace")), text("id", 80) or None)
        elif path == "/api/chat/check":
            out = CHAT.check(_chat_of(body.get("workspace")), text("ai", 80) or None, body.get("files"))
        elif path == "/api/workspace/reveal":
            out = reveal(body.get("workspace"), text("path", 1000))
        elif path == "/api/chat/files/remove":
            out = files.remove(text("id", 40))
        elif path == "/api/programs/check":
            FOUND["at"] = 0.0  # the first setup looks again too
            out = {"programs": programs.rows(fresh=True)}
        elif path == "/api/setup/answer":
            out = setup_answer(text("id", 260), body.get("use"))
        elif path == "/api/update/check":
            out = update.check()
        elif path == "/api/update/auto":
            out = update.set_auto(body.get("on"))
        elif path == "/api/update/install":
            out = update.install(text("version", 20), update_waits_for, self.server.restart)
        elif path == "/api/setup/done":
            setup.done()
            out = {"done": True}
        elif path == "/api/apps/connect":
            out = apps.connect(body, f"http://127.0.0.1:{self.server.server_address[1]}{apps.CALLBACK}")
        elif path == "/api/apps/disconnect":
            out = apps.disconnect(text("id", 60))
        elif path == "/api/apps/update":
            out = {"app": apps.update(text("id", 60), body)}
        elif path == "/api/apps/test":
            out = apps.test(text("id", 60))
        elif path == "/api/apps/pull-request":
            out = apps.pull_request(_resolve_workspace(body.get("workspace")), text("base", 200) or "main")
        elif path == "/api/accounts/use":
            out = CHAT.use_account(text("id", 60))
        elif path == "/api/accounts/claude/add":
            if not setup.allowed(claude.ACCOUNT_ID):
                raise ValueError("Connect Claude Code first.")
            made = claude.add_login(body.get("name"))
            out = {"account": next(a for a in claude.accounts() if a["id"] == made["id"]), "command": made["command"]}
        elif path in ("/api/local/detect", "/api/local/add", "/api/local/test", "/api/local/start", "/api/local/stop", "/api/local/remove"):
            try:
                out = local_action(path, body)
            except local.OtherPC as exc:
                self._send_json(409, {"error": str(exc), "confirm": "other_pc"})
                return True
        elif path == "/api/missions/run":
            goal = text("goal", 8000)
            if len(goal) < 5:
                raise ValueError("Describe the goal first.")
            record = auto_swarm_mission.new_record(goal, auto_swarm_mission.check_workspace(_resolve_workspace(body.get("workspace"))), preferred_model=text("preferred_model", 200) or None, modes=body.get("autonomy"))
            out = RUNNER.start_mission(record)
        elif path == "/api/missions/guide":
            mission = RUNNER.mission
            if not mission or mission.r["id"] != body.get("run_id") or not text("text"):
                raise RuntimeError("Guidance can only be added to the running mission.")
            with mission.lock:
                mission.r["guidance"].append({"at": auto_swarm.iso_now(), "text": text("text", 1500)})
            mission.emit("owner_guidance", f"You said: {text('text', 300)}", role="owner")
            out = {"ok": True}
        elif path == "/api/missions/pause":
            mission = RUNNER.mission
            if not mission or mission.r["id"] != body.get("run_id"):
                raise RuntimeError("That mission is not running.")
            mission.r["paused"] = bool(body.get("paused"))
            mission.emit("paused" if mission.r["paused"] else "unpaused", "Paused: no new task will start." if mission.r["paused"] else "Continuing.", role="owner")
            out = {"paused": mission.r["paused"]}
        elif path == "/api/missions/unqueue":
            out = {"removed": RUNNER.unqueue(text("run_id", 64))}
        elif path == "/api/missions/revert":
            out = auto_swarm_mission.revert(text("run_id", 64))
        elif path == "/api/operator/decide":
            out = op.decide(text("id", 40), body.get("approve") is True, confirm=text("confirm", 40))
        elif path == "/api/operator/request":
            out = op.request(text("kind", 40), body.get("params") or {}, requester={"role": "owner"})
        elif path == "/api/operator/goal":
            if len(text("goal", 900)) < 5:
                raise ValueError("Describe what the operator should do.")
            out = DESKTOP.start(text("goal", 900))
        elif path == "/api/operator/cancel":
            DESKTOP.cancel.set()
            out = {"stopped": op.cancel_all()}
        elif path == "/api/operator/policy":
            out = operator_mod.save_policy(body)
        elif path == "/api/memory":
            ws = _resolve_workspace(body.get("workspace"))
            if body.get("id"):
                out = auto_swarm_memory.update(ws, text("id", 20), text=body.get("text"), retired=body.get("retired"))
            else:
                out = auto_swarm_memory.remember(ws, text("kind", 30) or "note", text("text", 600), by="owner")
                if not out:
                    raise ValueError("Write at least a short sentence.")
        elif path == "/api/autonomy":
            changes = body.get("modes")
            if "launch" in body:
                LAUNCH.save(body["launch"])
                changes = changes or {}
            if not isinstance(changes, dict) or not (changes or "launch" in body):
                raise ValueError("Say which setting to change.")
            if text("mission", 64):
                out = set_mission_modes(text("mission", 64), changes)
            else:
                autonomy.save(changes)
                out = {**autonomy.payload(), "launch": LAUNCH.payload()}
        elif path in ("/api/runtime/start", "/api/runtime/stop", "/api/runtime/restart", "/api/runtime/check"):
            rid = text("id", 20)
            if rid not in runtime.RUNTIMES:
                raise ValueError("Say which local model.")
            out = getattr(runtime, path.rsplit("/", 1)[1])(rid)  # the owner's own click is the permission
        elif path.startswith("/api/git/"):
            out = git_action(path.removeprefix("/api/git/"), body)
        elif path == "/api/claude/check":
            out = claude.status(fresh=True)
        elif path == "/api/routing":
            out = providers.save_routing(body)
        elif path == "/api/accounts/replace":
            out = {k: v for k, v in auto_swarm_accounts.replace_credential(text("id", 60), str(body.get("api_key") or "")).items()}
        elif path == "/api/models/try":
            state = auto_swarm.load_state()
            meta = (state.get("models") or {}).get(text("key", 300))
            if not meta:
                raise ValueError("Unknown model. Refresh the list first.")
            try:
                with auto_swarm.attributed(role="connection-test"):
                    resp = auto_swarm.call_model(meta, [{"role": "user", "content": 'Reply with exactly this JSON: {"ok": true}'}], timeout=60)
                out = {"ok": True, **{k: resp.get(k) for k in ("model", "routed_via", "latency_ms", "usage", "account_id", "fallback_attempts")}, "text": resp["text"][:200]}
            except auto_swarm.ProviderError as exc:
                out = {"ok": False, "error": f"{exc.category}: {exc}"}
        elif path == "/api/terminal/reset":
            TERMINAL.reset_cwd(_resolve_workspace(body.get("workspace")))
            out = {"ok": True}
        else:
            return False
        self._send_json(200, out)
        return True


def models_payload() -> dict[str, Any]:
    st = auto_swarm.load_state()
    routing = providers.load_routing()
    order = {m["key"]: (i, m["selection_reason"]) for i, m in enumerate(auto_swarm.rank_models(st), 1)}
    rows = []
    for key, m in (st.get("models") or {}).items():
        s = (st.get("stats") or {}).get(key, {})
        cool = auto_swarm.cooldown_remaining_s(st, key)
        off = m["provider"] in routing["disabled_providers"] or key in routing["excluded_models"]
        status = ("excluded" if off else "not verified free" if not m.get("free_verified") else "cooldown" if cool else
                  m["execution_status"] if m.get("execution_status") not in (None, "ready") else "ready" if key in order else "not connected")
        rows.append({**{k: m.get(k) for k in ("key", "provider", "model", "tier", "context_length", "supports_tools", "supports_vision", "supports_streaming", "router", "note", "platforms", "discovered_at")},
                     "status": status, "cooldown_s": cool, "rank": order.get(key, (None, None))[0], "reason": order.get(key, (None, None))[1], "calls": s.get("calls", 0), "call_ok": s.get("call_ok", 0),
                     "task_attempts": s.get("task_attempts", 0), "task_passed": s.get("task_passed", 0), "avg_latency_ms": s.get("avg_latency_ms"), "last_error": s.get("last_error"), "last_used_at": s.get("last_used_at")})
    rows.sort(key=lambda r: (r["rank"] or 9999, r["key"]))
    return {"models": rows, "routing": routing, "roles": ["mainlead", *auto_swarm_mission.ROLES], "providers": sorted({r["provider"] for r in rows})}


def print_unlock_link(port: int, again: bool = False) -> str:
    link = f"http://127.0.0.1:{port}/#unlock={SwarmHandler.new_unlock_code()}"
    if sys.stdout:
        print(("Unlocked. To open SWARM in another browser, use this link once:\n  " if again else "Open this link to use SWARM (works once):\n  ") + link, flush=True)
    return link


class SwarmServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # on Windows, reuse would let a second program share the port

    updated = False

    def restart(self) -> None:
        """End, so that Start-SWARM.ps1 starts the new version."""
        self.updated = True
        self.shutdown()

    def server_bind(self) -> None:
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def update_waits_for() -> str | None:
    """What must end before SWARM may close for an update."""
    if RUNNER.is_running() or RUNNER.queue:
        return "A mission is running or waiting. Update when it has ended."
    if CHAT.busy:
        return "An AI is still answering. Update when it has finished."
    return None


def look_for_update() -> None:
    while True:
        update.check_if_due()
        time.sleep(600)


def serve(port: int = 8780, open_browser: bool = False) -> int:
    setup.load()  # first of all: is this a new copy, or one that was in use
    try:
        server = SwarmServer(("127.0.0.1", port), SwarmHandler)
    except OSError:
        print(f"Port {port} is already in use. SWARM may already be running in another window.\nTo use another port: & \".\\Start SWARM.cmd\" -Port {port + 1}")
        return 1
    print(f"SWARM is running at http://127.0.0.1:{port}/  (Ctrl+C to stop)")
    REFRESHER.on = True
    LAUNCH.begin()
    threading.Thread(target=look_for_update, name="look-for-update", daemon=True).start()
    threading.Thread(target=auto_swarm.look_for_models, name="look-for-models", daemon=True).start()
    link = print_unlock_link(port)
    if open_browser:
        os.startfile(link)  # noqa: S606 - our own loopback address
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping SWARM IDE...")
    finally:
        TERMINAL.cancel()
        LAUNCH.ended.set()
        CHAT.stop_all()
        RUNNER.cancel()  # leaves a checkpoint that Resume can continue from
        operator_mod.OPERATOR.cancel_all()
        if RUNNER.thread:
            RUNNER.thread.join(timeout=8)
        server.server_close()
    if server.updated:
        print("SWARM was updated and starts again.")
        return update.RESTART
    return 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    raise SystemExit(serve(int(args[0]) if args else 8780, open_browser="--open" in sys.argv))
