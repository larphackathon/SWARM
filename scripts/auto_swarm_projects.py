"""Projects as a whole: a new one, another name, out of the way and back.

A project is its folder plus what SWARM keeps about it: the chat, the notes, the
missions and the attached files. All of that is tied to the folder's path, so it
moves along. Nothing is ever deleted here.
"""
from __future__ import annotations

import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any

import auto_swarm as engine
import auto_swarm_chat as chat
import auto_swarm_files as files
import auto_swarm_git as git
import auto_swarm_memory as memory
from auto_swarm_base import atomic_write_json, iso_now, read_json, replace_with_retry, utc_now

SANDBOX = engine.ROOT / ".agent-test-sandbox"
REMOVED_DIR = engine.STATE_DIR / "removed"
_LOCK = threading.RLock()
_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}")
_DEVICES = re.compile(r"(?i)(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?")


def check_name(name: Any) -> str:
    name = str(name or "").strip()
    if not name:
        raise ValueError("Give the project a name.")
    if len(name) > 80 or name[0] == "." or name[-1] == "." or ".." in name or re.search(r"[\\/:*?\"<>|\x00-\x1f]", name) or _DEVICES.fullmatch(name):
        raise ValueError("A project name can have up to 80 letters, numbers, spaces and dashes. Windows does not allow \\ / : * ? \" < > | in it.")
    return name


def is_link(path: Path) -> bool:
    """A shortcut to another folder, which Python 3.11 does not tell apart by itself."""
    try:
        return path.is_symlink() or bool(getattr(os.lstat(path), "st_file_attributes", 0) & 0x400)
    except OSError:
        return False


def can_change(path: Path) -> bool:
    """Only a folder that sits where SWARM makes projects, and that is really there."""
    return path.parent in (chat.PROJECTS_DIR.resolve(), SANDBOX.resolve()) and path.is_dir() and not is_link(path)


def is_removed(path: Any) -> bool:
    return REMOVED_DIR.resolve() in Path(path).resolve().parents


def create(name: Any) -> Path:
    path = chat.PROJECTS_DIR.resolve() / check_name(name)
    if path.exists():
        raise FileExistsError(f"Project already exists: {path.name}")
    path.mkdir(parents=True)
    git.begin(path)
    return path


# ------------------------------------------------- what belongs to the folder

def _moved(raw: Any, old: Path, new: Path) -> str | None:
    """The new address of something in the old folder, or None when it is not in there."""
    if not raw:
        return None
    try:
        path = Path(str(raw)).resolve()
    except OSError:
        return None
    a, b = os.path.normcase(str(path)), os.path.normcase(str(old))
    if a != b and not a.startswith(b + os.sep):
        return None
    return str(new) + str(path)[len(str(old)):]


def set_aside(path: Path) -> None:
    """Left by a folder of that name that was deleted by hand. It is kept, under another name."""
    if path.exists():
        replace_with_retry(path, path.with_name(f"{path.stem}-earlier-{uuid.uuid4().hex[:6]}{path.suffix}"))


def _shift(src: Path, dst: Path) -> None:
    if not src.exists() or src == dst:
        return
    set_aside(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    replace_with_retry(src, dst)


def _relink(talk: chat.Chat, old: Path, new: Path) -> None:
    """Everything SWARM keeps about this project now belongs to the folder's new place."""
    was, now = memory._file(old), memory._file(new)
    with talk.lock:
        _shift(chat.CHAT_DIR / was.name, chat.CHAT_DIR / now.name)
        _shift(chat.old_dir(was.stem), chat.old_dir(now.stem))
        _shift(memory.MEMORY_DIR / was.name, memory.MEMORY_DIR / now.name)
        kept = memory.MEMORY_DIR / now.name
        if kept.exists():
            atomic_write_json(kept, {**read_json(kept, {}), "workspace": str(new)})
        for path in files.FILES_DIR.glob("*.json") if files.FILES_DIR.exists() else []:
            row = read_json(path, {})
            if isinstance(row, dict) and row.get("chat") == was.stem:
                atomic_write_json(path, {**row, "chat": now.stem})
        for folder in (engine.RUNS_DIR, chat.JOBS_DIR):
            for path in folder.glob("*.json") if folder.exists() else []:
                r = read_json(path, {})
                to = _moved(r.get("workspace"), old, new) if isinstance(r, dict) else None
                if to:
                    atomic_write_json(path, {**r, "workspace": to})
        general = chat.old_dir("general")
        for path in [chat.CHAT_DIR / "general.json", *(general.glob("*.json") if general.exists() else [])]:
            data = read_json(path, {})
            rows = data.get("messages") if isinstance(data, dict) else None
            changed = False
            for m in rows or []:
                to = _moved(m.get("workspace"), old, new) if isinstance(m, dict) else None
                if to:
                    m["workspace"], changed = to, True
            if changed:
                atomic_write_json(path, data)


def _move(talk: chat.Chat, old: Path, new: Path) -> None:
    new.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(old, new)
    except OSError as exc:
        raise RuntimeError("Windows did not let SWARM move the folder. Close the files and windows that are open in it, then try again.") from exc
    try:
        _relink(talk, old, new)
    except BaseException:
        os.rename(new, old)
        _relink(talk, new, old)
        raise


# ------------------------------------------------- what the owner can do

def rename(talk: chat.Chat, path: Path, name: Any) -> Path:
    name = check_name(name)
    with _LOCK:
        if not can_change(path):
            raise PermissionError("SWARM did not make this folder, so it does not rename it.")
        new = path.with_name(name)
        if new.name == path.name:
            return path
        if new.exists() and not os.path.samefile(new, path):  # the same folder when only capitals change
            raise RuntimeError(f"There is already a project called {name}.")
        _move(talk, path, new)
        return new


def remove(talk: chat.Chat, path: Path) -> dict[str, Any]:
    with _LOCK:
        if not can_change(path):
            raise PermissionError("SWARM did not make this folder, so it does not remove it.")
        rid = f"{utc_now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        box = REMOVED_DIR.resolve() / rid
        box.mkdir(parents=True)
        info = {"id": rid, "name": path.name, "at": iso_now(), "sandbox": path.parent == SANDBOX.resolve()}
        atomic_write_json(box / "info.json", info)  # first, so that a stop halfway leaves nothing that is not listed
        try:
            _move(talk, path, box / path.name)
        except BaseException:
            (box / "info.json").unlink(missing_ok=True)
            box.rmdir()
            raise
        return {"id": rid, "name": path.name}


def removed() -> list[dict[str, Any]]:
    out = []
    for path in REMOVED_DIR.glob("*/info.json") if REMOVED_DIR.exists() else []:
        info = read_json(path, {})
        if isinstance(info, dict) and info.get("id") == path.parent.name and (path.parent / str(info.get("name"))).is_dir():
            out.append({k: info.get(k) for k in ("id", "name", "at")})
    return sorted(out, key=lambda r: str(r["at"]), reverse=True)


def restore(talk: chat.Chat, rid: Any) -> Path:
    rid = str(rid or "")
    if not _ID.fullmatch(rid):
        raise KeyError("That project is not among the removed ones.")
    with _LOCK:
        box = REMOVED_DIR.resolve() / rid
        info = read_json(box / "info.json", None)
        name = check_name(info.get("name")) if isinstance(info, dict) else None
        if not name or not (box / name).is_dir():
            raise KeyError("That project is not among the removed ones.")
        home = SANDBOX.resolve() if info.get("sandbox") else chat.PROJECTS_DIR.resolve()
        new = next(p for p in (home / (name if n == 1 else f"{name}-{n}") for n in range(1, 1000)) if not p.exists())
        _move(talk, box / name, new)
        (box / "info.json").unlink(missing_ok=True)
        try:
            box.rmdir()
        except OSError:
            pass
        return new
