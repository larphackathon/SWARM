"""One file with the owner's chats and projects, and a problem report that is safe to share.

A backup never holds keys, accounts or files that look like secrets. Putting one
back only adds: nothing that is here now is replaced. The file may come from
another PC, so it is checked like anything else from outside before it is used.
"""
from __future__ import annotations

import collections
import json
import os
import platform
import re
import shutil
import stat
import threading
import uuid
import zipfile
from pathlib import Path
from typing import Any

import auto_swarm as engine
import auto_swarm_chat as chat
import auto_swarm_files as files
import auto_swarm_memory as memory
import auto_swarm_mission as missions
import auto_swarm_projects as projects
import auto_swarm_providers as providers
from auto_swarm_base import atomic_write_json, holds_known_secret, iso_now, read_json, read_jsonl, redact, utc_now

BACKUP_DIR = engine.STATE_DIR / "exports"
STAGE_DIR = engine.STATE_DIR / "restoring"
VERSION_FILE = engine.ROOT / "config" / "version.json"
SKIP = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "env", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".next", ".agent-runtime", ".auto-swarm"}
MB = 1024 * 1024
MAX_FILE, MAX_TOTAL, MAX_FILES, MAX_JSON = 50 * MB, 2048 * MB, 20000, 64 * MB
MAX_RATIO = 200
_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
_KEY = re.compile(r"p\d{1,4}")
_LOCK = threading.Lock()
_SEEN: dict[str, tuple[float, int, dict[str, Any]]] = {}


def version() -> str:
    now = read_json(VERSION_FILE, {})
    return str(now.get("version") or "unknown")[:20] if isinstance(now, dict) else "unknown"


def _path(bid: Any) -> Path:
    if not _ID.fullmatch(str(bid or "")):
        raise KeyError("That backup is not in the backup folder.")
    return BACKUP_DIR / f"SWARM-backup-{bid}.zip"


# ------------------------------------------------------------- what goes along

def _text(value: Any, limit: int) -> str:
    return redact(value)[:limit] if isinstance(value, str) else ""


def _message(m: Any) -> dict[str, Any] | None:
    """The words of a message and who said them. Accounts, open requests and what Undo needs stay behind."""
    if not isinstance(m, dict) or m.get("role") not in ("owner", "lead") or not re.fullmatch(r"[0-9a-f]{1,32}", str(m.get("id") or "")):
        return None
    ai = m.get("ai") if isinstance(m.get("ai"), dict) else None
    names = [_text(a.get("name"), 120) for a in m.get("attachments") or [] if isinstance(a, dict)] if isinstance(m.get("attachments"), list) else []
    text = _text(m.get("text"), chat.MAX_TEXT) + (f"\n(Attached: {', '.join(names)})" if names else "")
    seconds = m.get("seconds")
    return {"id": m["id"], "at": _text(m.get("at"), 40) or None, "role": m["role"], "text": text, "state": m["state"] if m.get("state") in ("done", "failed") else "done", "error": _text(m.get("error"), 500) or None,
            "ai": {k: _text(ai.get(k), 120) for k in ("name", "model", "place")} if ai else None, **({"from": "pc"} if m.get("from") == "pc" else {}),
            "seconds": seconds if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) else None, "build": _text(m.get("build"), 64) or None, "offer": None,
            "files": [{"path": _text(f.get("path"), 300), "change": "new" if f.get("change") == "new" else "changed"} for f in m.get("files") or [] if isinstance(f, dict)][:50] if isinstance(m.get("files"), list) else None,
            **({"undone": _text(m["undone"], 40)} if isinstance(m.get("undone"), str) else {})}


def _messages(rows: Any) -> list[dict[str, Any]]:
    return [c for m in (rows if isinstance(rows, list) else [])[-chat.MAX_MESSAGES:] if (c := _message(m))]


def _without_accounts(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_accounts(v) for k, v in value.items() if "account" not in str(k).lower() and k != "git_checkpoints"}
    return [_without_accounts(v) for v in value] if isinstance(value, list) else value


def _here(text: str) -> str:
    """Without the folder SWARM is in, because that usually holds the name of the person."""
    for root in {str(engine.ROOT), engine.ROOT.as_posix(), str(Path.home()), Path.home().as_posix()}:
        for form in {root, root.replace("\\", "\\\\"), root.replace("\\", "\\\\\\\\")}:
            text = re.sub(re.escape(form), "SWARM", text, flags=re.I)
    return text


def _holds_key(data: bytes) -> bool:
    if b"\0" in data[:4096]:
        return False
    text = data.decode("utf-8", "replace")
    return bool(re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY", text) or files._KEY.search(text) or holds_known_secret(text))


def _bad_part(p: str) -> bool:
    """A name that Windows does not take, or that would become part of a tool's own folder."""
    return not p or p in (".", "..") or p[-1] in ". " or bool(re.search(r"[\\:*?\"<>|\x00-\x1f]", p) or projects._DEVICES.fullmatch(p)) or p.lower() in (".git", ".auto-swarm")


def _files(ws: Path, left: collections.Counter) -> list[tuple[Path, str]]:
    out = []
    for folder, dirs, names in os.walk(ws):
        for d in list(dirs):
            if d in SKIP or projects.is_link(Path(folder) / d):
                dirs.remove(d)
                left["folders"] += 1
        for n in sorted(names):
            path = Path(folder) / n
            rel = path.relative_to(ws).as_posix()
            try:
                if any(_bad_part(p) for p in rel.split("/")) or len(rel) > 350:  # restore would refuse the whole backup because of it
                    left["names"] += 1
                elif projects.is_link(path):
                    left["links"] += 1
                elif chat._secret(str(path)):
                    left["secret"] += 1
                elif path.stat().st_size > MAX_FILE:
                    left["large"] += 1
                else:
                    out.append((path, rel))
            except OSError:
                left["unreadable"] += 1
    return out


# ------------------------------------------------------------------- making one

def _own_projects() -> list[Path]:
    out = []
    for base in (chat.PROJECTS_DIR, projects.SANDBOX):
        for entry in sorted(base.resolve().iterdir(), key=lambda p: p.name.lower()) if base.exists() else []:
            if projects.can_change(entry) and not (entry.name.startswith("tmp") and len(entry.name) >= 8):
                out.append(entry)
    return out


def _put(z: zipfile.ZipFile, name: str, value: Any) -> None:
    z.writestr(name, redact(_here(json.dumps(value, ensure_ascii=False))))


def _talk(z: zipfile.ZipFile, base: str, stem: str, keys: dict[str, str]) -> None:
    def rows(path: Path) -> list[dict[str, Any]]:
        data = read_json(path, {})
        out = []
        for m in (data.get("messages") if isinstance(data, dict) else None) or []:
            row = _message(m)
            if row:
                key = keys.get(os.path.normcase(str(m.get("workspace") or "")))
                out.append({**row, **({"project": key} if key else {})})
        return out
    now = rows(chat.CHAT_DIR / f"{stem}.json")
    if now:
        _put(z, f"{base}/chat.json", {"messages": now})
    old = chat.old_dir(stem)
    for path in sorted(old.glob("*.json")) if old.exists() else []:
        _put(z, f"{base}/old/{path.stem}.json", {"messages": rows(path)})


def create(busy: bool = False) -> dict[str, Any]:
    with _LOCK:
        bid = f"{utc_now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        path, part = _path(bid), BACKUP_DIR / f"{bid}.part"
        rows = _own_projects()
        keys = {os.path.normcase(str(ws)): f"p{i}" for i, ws in enumerate(rows, 1)}
        left: collections.Counter = collections.Counter()
        total = count = 0
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
                for ws in rows:
                    base = f"projects/{keys[os.path.normcase(str(ws))]}"
                    for src, rel in _files(ws, left):
                        try:
                            data = src.read_bytes()
                        except OSError:
                            left["unreadable"] += 1
                            continue
                        if _holds_key(data):
                            left["secret"] += 1
                            continue
                        total, count = total + len(data), count + 1
                        if total > MAX_TOTAL or count > MAX_FILES:
                            raise RuntimeError("Your projects are larger than 2 GB or 20,000 files together, and SWARM does not make a backup that large. Copy the largest project yourself, or remove it first.")
                        z.writestr(f"{base}/files/{rel}", data)
                    stem = memory._file(ws).stem
                    _talk(z, base, stem, keys)
                    notes = [{k: e.get(k) for k in ("kind", "text", "status", "created_at", "updated_at")} for e in memory.entries(ws, include_retired=True)]
                    if notes:
                        _put(z, f"{base}/notes.json", {"entries": notes})
                _talk(z, "general", "general", keys)
                for run in sorted(engine.RUNS_DIR.glob("*.json")) if engine.RUNS_DIR.exists() else []:
                    r = read_json(run, {})
                    key = keys.get(os.path.normcase(str(r.get("workspace") or ""))) if isinstance(r, dict) and r.get("kind") == "mission" else None
                    if key:
                        _put(z, f"projects/{key}/missions/{run.stem}.json", {**_without_accounts(r), "workspace": ""})
                about = {"format": 1, "id": bid, "at": iso_now(), "version": version(), "projects": [{"key": keys[os.path.normcase(str(ws))], "name": ws.name} for ws in rows]}
                z.writestr("manifest.json", json.dumps(about, ensure_ascii=False))
            os.replace(part, path)
        finally:
            part.unlink(missing_ok=True)
        said = ["Keys, connected accounts and settings.", "Files you attached to messages. Their names are kept.", "What Undo needs, so older changes cannot be taken back after a restore."]
        for what, text in (("secret", "{} that look like they hold keys or passwords."), ("large", "{} larger than 50 MB."), ("links", "{} that only point to another place."), ("names", "{} with a name that Windows or Git keeps for itself."), ("unreadable", "{} that could not be read.")):
            if left[what]:
                said.append(text.format(f"{left[what]} file{'s' * (left[what] != 1)}"))
        if left["folders"]:
            said.append("Folders that tools fill again by themselves, such as node_modules, and the Git history.")
        if projects.removed():
            said.append("Projects you removed.")
        if busy:
            said.append("Something was still working, so its last changes may be missing.")
        return {"id": bid, "at": about["at"], "size": path.stat().st_size, "projects": len(rows), "left_out": said}


def listing() -> dict[str, Any]:
    items = []
    for path in BACKUP_DIR.glob("SWARM-backup-*.zip") if BACKUP_DIR.exists() else []:
        bid = path.stem.removeprefix("SWARM-backup-")
        if not _ID.fullmatch(bid):
            continue
        try:
            st = path.stat()
            known = _SEEN.get(bid)
            if not known or known[:2] != (st.st_mtime, st.st_size):
                with zipfile.ZipFile(path) as z:
                    known = _SEEN[bid] = (st.st_mtime, st.st_size, _manifest(z))
        except (OSError, ValueError, KeyError, zipfile.BadZipFile, RuntimeError, NotImplementedError):
            continue
        items.append({"id": bid, "at": known[2]["at"], "size": st.st_size, "projects": len(known[2]["projects"]), "version": known[2]["version"]})
    return {"folder": str(BACKUP_DIR), "items": sorted(items, key=lambda i: str(i["at"]), reverse=True)}


def folder() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    return BACKUP_DIR.resolve()


# ------------------------------------------------------------- putting one back

def _read(z: zipfile.ZipFile, name: str, limit: int = MAX_JSON) -> bytes:
    info = z.getinfo(name)
    if info.file_size > limit:
        raise ValueError("This backup holds something that is too large, so nothing was put back.")
    with z.open(info) as fh:
        data = fh.read(limit + 1)
    if len(data) > limit:
        raise ValueError("This backup holds something that is too large, so nothing was put back.")
    return data


def _json(z: zipfile.ZipFile, name: str) -> dict[str, Any]:
    try:
        data = json.loads(_read(z, name).decode("utf-8"))
    except (UnicodeDecodeError, RecursionError, json.JSONDecodeError):
        raise ValueError("This file is damaged or is not a SWARM backup, so nothing was put back.") from None
    return data if isinstance(data, dict) else {}


def _manifest(z: zipfile.ZipFile) -> dict[str, Any]:
    about = json.loads(_read(z, "manifest.json", MB).decode("utf-8"))
    if not isinstance(about, dict) or about.get("format") != 1 or not isinstance(about.get("projects"), list):
        raise ValueError("This file is not a backup that this version of SWARM can read.")
    rows = []
    for p in about["projects"][:5000]:
        if not isinstance(p, dict) or not _KEY.fullmatch(str(p.get("key") or "")) or p["key"] in {r["key"] for r in rows}:
            raise ValueError("The list of projects in this backup is damaged.")
        rows.append({"key": p["key"], "name": projects.check_name(p.get("name"))})
    return {"at": _text(about.get("at"), 40), "version": _text(about.get("version"), 20), "projects": rows}


def _checked(z: zipfile.ZipFile, keys: set[str]) -> dict[str, list[str]]:
    """Every entry is looked at before anything is written. One wrong entry and the whole file is refused."""
    bad = ValueError("This backup holds a file with an unsafe name or kind, so nothing was put back.")
    infos = z.infolist()
    if len(infos) > MAX_FILES * 2:
        raise ValueError("This backup holds too many files, so nothing was put back.")
    if sum(i.file_size for i in infos) > MAX_TOTAL + 512 * MB:
        raise ValueError("This backup is too large, so nothing was put back.")
    seen: set[str] = set()
    out: dict[str, list[str]] = collections.defaultdict(list)
    for i in infos:
        name, parts = i.filename, i.filename.split("/")
        kind = stat.S_IFMT(i.external_attr >> 16)
        if i.is_dir() or i.flag_bits & 1 or kind not in (0, stat.S_IFREG) or name.casefold() in seen or len(name) > 400 or i.orig_filename != name:
            raise bad
        if not name.startswith("projects/") or name.split("/")[2:3] != ["files"]:
            packed = i.file_size > MB and i.file_size > max(1, i.compress_size) * MAX_RATIO
        else:
            packed = False  # a real drawing or database may be mostly empty. Its size is limited below
        if packed:
            raise ValueError("This backup holds a file that unpacks to far more than it should, so nothing was put back.")
        for p in parts:
            if _bad_part(p):
                raise bad
        seen.add(name.casefold())
        if name == "manifest.json":
            continue
        base = "general" if parts[0] == "general" else "/".join(parts[:2])
        rest = parts[1:] if base == "general" else parts[2:]
        if base != "general" and (parts[0] != "projects" or len(parts) < 3 or parts[1] not in keys):
            raise bad
        if base != "general" and rest[0] == "files" and len(rest) > 1:
            if i.file_size > MAX_FILE:
                raise bad
            out[f"{base}/files"].append(name)
        elif rest in (["chat.json"], ["notes.json"]):
            out[f"{base}/{rest[0]}"].append(name)
        elif len(rest) == 2 and rest[0] in ("old", "missions") and rest[1].endswith(".json"):
            out[f"{base}/{rest[0]}"].append(name)
        else:
            raise bad
    names = {n for group in out.values() for n in group}
    folders = {"/".join(n.casefold().split("/")[:k]) for n in names for k in range(1, n.count("/") + 1)}
    if folders & seen:  # a file that is also the folder of another one
        raise bad
    return out


def _mission(raw: dict[str, Any], ws: Path, rid: str) -> dict[str, Any] | None:
    """A mission to read, not to go on with: what it would need for that did not come along."""
    r = _without_accounts(raw)
    if r.get("kind") != "mission" or not isinstance(r.get("goal"), str):
        return None
    r = {**missions.new_record(r["goal"], ws), **r, "id": rid, "workspace": str(ws), "resumable": False, "restored": True, "paused": False, "live": False}
    if r["status"] not in ("succeeded", "failed", "cancelled", "blocked"):
        r.update(status="interrupted", summary=r.get("summary") or "This mission was not finished when the backup was made.")
    try:
        lists = ("tasks", "attempts", "switches", "repairs", "events", "files_written", "files_created", "files_modified", "guidance", "workers", "progress", "open_issues", "reviews")
        if any(not isinstance(r.get(k), list) for k in lists) or not isinstance(r["agents"], dict) or any(not isinstance(a, dict) or not isinstance(a.get("calls"), list) for a in r["agents"].values()):
            return None
        missions.team(json.loads(json.dumps(r)))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        return None
    return r


def restore(bid: Any) -> dict[str, Any]:
    path = _path(bid)
    if not path.is_file():
        raise KeyError("That backup is not in the backup folder.")
    with _LOCK:
        stage = STAGE_DIR.resolve() / uuid.uuid4().hex
        placed: list[Path] = []
        written: list[Path] = []
        try:
            with zipfile.ZipFile(path) as z:
                about = _manifest(z)
                groups = _checked(z, {p["key"] for p in about["projects"]})
                need = sum(i.file_size for i in z.infolist())
                if shutil.disk_usage(engine.STATE_DIR).free < need + 200 * MB:
                    raise RuntimeError("There is not enough free space on this disk to put the backup back.")
                notes: list[str] = []
                talks = lost = skipped = 0
                for p in about["projects"]:
                    home = stage / p["key"]
                    home.mkdir(parents=True)
                    for name in groups.get(f"projects/{p['key']}/files", []):
                        rel = name.split("/", 3)[3]
                        if chat._secret(rel):
                            skipped += 1
                            continue
                        dst = engine.safe_rel_path(rel, home)
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        dst.write_bytes(_read(z, name, MAX_FILE))
                # Everything is read and good, so now it gets its place.
                data = {n: _json(z, n) for key, names in groups.items() if not key.endswith("/files") for n in names}
        except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, NotImplementedError, UnicodeDecodeError, json.JSONDecodeError, KeyError) as exc:
            shutil.rmtree(stage, ignore_errors=True)
            raise ValueError("This file is damaged or is not a SWARM backup, so nothing was put back.") from exc
        except BaseException:
            shutil.rmtree(stage, ignore_errors=True)
            raise
        try:
            chat.PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
            where: dict[str, Path] = {}
            for p in about["projects"]:
                ws = next(q for q in (chat.PROJECTS_DIR.resolve() / (p["name"] if n == 1 else f"{p['name']}-{n}") for n in range(1, 1000)) if not q.exists())
                os.rename(stage / p["key"], ws)
                placed.append(ws)
                where[p["key"]] = ws
                if ws.name != p["name"]:
                    notes.append(f"{p['name']} is there already, so the one from the backup is called {ws.name}.")

            def save(dst: Path, value: Any) -> None:
                if dst.exists():
                    raise RuntimeError("Something with that name is there already.")
                atomic_write_json(dst, value)
                written.append(dst)

            ran: dict[str, str] = {}
            for p in about["projects"]:
                for name in groups.get(f"projects/{p['key']}/missions", []):
                    stem = name.rsplit("/", 1)[-1].removesuffix(".json")
                    if not re.fullmatch(r"[A-Za-z0-9_-]{1,55}", stem):
                        lost += 1
                        continue
                    rid = stem if not (engine.RUNS_DIR / f"{stem}.json").exists() else f"{stem}-{uuid.uuid4().hex[:6]}"
                    r = _mission(data[name], where[p["key"]], rid)
                    if r is None:
                        lost += 1
                        continue
                    save(engine.RUNS_DIR / f"{rid}.json", r)
                    ran[stem] = rid

            def rows(name: str) -> list[dict[str, Any]]:
                out = []
                raw = data[name].get("messages")
                for m in raw if isinstance(raw, list) else []:
                    row = _message(m)
                    if row:
                        ws = where.get(str(m.get("project")))
                        out.append({**row, "build": ran.get(row["build"] or ""), **({"workspace": str(ws)} if ws else {})})
                return out[-chat.MAX_MESSAGES:]

            def talk(base: str, stem: str, aside: bool) -> int:
                n = 0
                old = chat.old_dir(stem)
                for name in groups.get(f"{base}/chat.json", []) + groups.get(f"{base}/old", []):
                    found = rows(name)
                    if not found:
                        continue
                    dst = chat.CHAT_DIR / f"{stem}.json" if name.endswith("/chat.json") and not aside else old / f"{chat.new_id()}.json"
                    save(dst, {"version": 1, "messages": found, "using": None})
                    n += 1
                return n

            for p in about["projects"]:
                ws = where[p["key"]]
                file = memory._file(ws)
                for old_file in (chat.CHAT_DIR / file.name, chat.old_dir(file.stem), memory.MEMORY_DIR / file.name):  # of a folder with this name that is gone
                    projects.set_aside(old_file)
                talks += talk(f"projects/{p['key']}", file.stem, aside=False)
                for name in groups.get(f"projects/{p['key']}/notes.json", []):
                    kept = []
                    raw = data[name].get("entries")
                    for e in (raw if isinstance(raw, list) else [])[-memory.MAX_ENTRIES:]:
                        if isinstance(e, dict) and e.get("kind") in memory.KINDS and _text(e.get("text"), 600):
                            at = _text(e.get("created_at"), 40) or iso_now()
                            kept.append({"id": uuid.uuid4().hex[:10], "kind": e["kind"], "text": _text(e["text"], 600), "status": "active" if e.get("status") == "active" else "retired",
                                         "source": {"run_id": None, "agent": None, "by": "backup"}, "created_at": at, "updated_at": _text(e.get("updated_at"), 40) or at, "uses": 0})
                    if kept:
                        save(memory._file(ws), {"version": 1, "workspace": str(ws), "entries": kept})
            before = talks
            talks += talk("general", "general", aside=True)
            if talks > before:
                notes.append("The General chat from the backup is among your earlier chats. Your General chat of now is as it was.")
            if skipped:
                notes.append(f"{skipped} file{'s' * (skipped != 1)} that look like they hold keys or passwords were left out.")
            if lost:
                notes.append(f"{lost} mission{'s' * (lost != 1)} could not be read and were left out.")
            if ran:
                notes.append("Missions from a backup can be read, but not resumed.")
            return {"projects": [w.name for w in placed], "chats": talks, "missions": len(ran), "notes": notes}
        except BaseException:  # all or nothing. Only what this restore made itself is taken away again
            for f in written:
                f.unlink(missing_ok=True)
            for ws in placed:
                shutil.rmtree(ws, ignore_errors=True)
            raise
        finally:
            shutil.rmtree(stage, ignore_errors=True)


# ---------------------------------------------------------------- problem report

_CODE = re.compile(r"[a-z0-9_ .-]{1,40}")


def _code(value: Any) -> str:
    text = str(value or "").lower()
    return text if _CODE.fullmatch(text) else "other"


def report(ais: list[dict[str, Any]], models: list[dict[str, Any]]) -> str:
    """What someone needs to help. It holds counts and kinds only: no words of the owner, no names, no places."""
    lines = ["SWARM problem report", f"Made at: {iso_now()}", "", f"SWARM: {version()}", f"Python: {platform.python_version()}", f"System: {platform.system()} {platform.version()}",
             f"Git: {'found' if shutil.which('git') else 'not found'}", f"Free disk space: {shutil.disk_usage(engine.ROOT).free // (1024 * MB)} GB", "", "AIs (kind: state)"]
    states = collections.Counter((_code(a.get("provider")), _code(a.get("state"))) for a in ais)
    lines += [f"- {p}: {s}{f' ({n} times)' if n > 1 else ''}" for (p, s), n in sorted(states.items())] or ["- none"]
    lines += ["", "Models on this PC"] + ([f"- {i}: {_code(m.get('state'))}" for i, m in enumerate(models, 1)] or ["- none"])
    runs = collections.Counter()
    blocked = collections.Counter()
    for path in sorted(engine.RUNS_DIR.glob("*.json"), reverse=True)[:200] if engine.RUNS_DIR.exists() else []:
        r = read_json(path, {})
        if isinstance(r, dict):
            runs[_code(r.get("status"))] += 1
            for a in r.get("attempts") or [] if isinstance(r.get("attempts"), list) else []:
                if isinstance(a, dict) and a.get("error"):
                    blocked[(_code(a.get("provider")), _code(a["error"]))] += 1
    lines += ["", f"Projects: {len(_own_projects())}, removed: {len(projects.removed())}", "Missions: " + (", ".join(f"{n} {s}" for s, n in sorted(runs.items())) or "none")]
    talks = messages = failed = 0
    for path in chat.CHAT_DIR.glob("*.json") if chat.CHAT_DIR.exists() else []:
        data = read_json(path, {})
        rows = [m for m in data.get("messages") or [] if isinstance(m, dict)] if isinstance(data, dict) else []
        talks, messages, failed = talks + 1, messages + len(rows), failed + sum(m.get("state") == "failed" for m in rows)
    lines += [f"Chats: {talks} with {messages} messages, {failed} answers failed"]
    asked = read_jsonl(providers.LEDGER_FILE, 500)
    wrong = collections.Counter((_code(r.get("provider")), _code(r.get("error"))) for r in asked if not r.get("ok"))
    lines += ["", f"Last {len(asked)} requests to AIs: {sum(bool(r.get('ok')) for r in asked)} answered"] + [f"- {p}, {e}: {n}" for (p, e), n in wrong.most_common(20)]
    if blocked:
        lines += ["", "What went wrong inside missions"] + [f"- {p}, {e}: {n}" for (p, e), n in blocked.most_common(20)]
    lines += ["", "This report holds no keys, account names, messages, file names or file contents."]
    return redact(_here("\n".join(lines)))
