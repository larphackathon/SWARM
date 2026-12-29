"""Moves this copy of SWARM to a newer version, after the owner says so.

It asks one address, SWARM's own website over https, and follows no redirect. The question
holds nothing about the owner or this PC. A ZIP is used only when its size and SHA-256 are
the published ones, it holds only the kinds of files that a SWARM ZIP holds, and the new
program can be loaded. What it replaces is kept, and comes back when anything goes wrong.
Accounts, keys, chats and projects lie in folders that a ZIP may not touch.

What this cannot do: tell a real release from a false one if the website itself were taken
over, because the SHA-256 comes from the same website.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable

import auto_swarm_setup as setup
from auto_swarm_base import ROOT, STATE_DIR, atomic_write_json, iso_now, read_json

SITE = "https://swarm-workforce.vercel.app"
FILE = STATE_DIR / "update.json"
WORK = ROOT / ".agent-runtime" / "update"
BEFORE, NEW, UNFINISHED = WORK / "before", WORK / "new", WORK / "unfinished"
FOLDERS = ("scripts", "config", "profiles", "docs")
FILES = ("Start SWARM.cmd", "README.md", "LICENSE", "CHANGELOG.md", "SECURITY.md", "CONTRIBUTING.md", "AGENTS.md", "opencode.jsonc", ".env.example")
CONFIG = ("version.json", "swarm-providers.example.json")  # the rest of config belongs to the owner
MAX_FEED, MAX_ZIP, MAX_OPEN, MAX_FILES = 512 * 1024, 60 * 1024 * 1024, 300 * 1024 * 1024, 5000
DAY = 86400
RESTART = 75  # Start-SWARM.ps1 starts SWARM again when it ends with this number
_LOCK = threading.RLock()
_NOW: dict[str, Any] = {"state": "idle", "error": None}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        raise ValueError("The website sent SWARM to another address, so it stopped.")


def _get(url: str, limit: int) -> bytes:
    opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    with opener.open(urllib.request.Request(url, headers={"User-Agent": "SWARM", "Cache-Control": "no-cache"}), timeout=30) as r:  # noqa: S310 - always SITE
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("The website sent more than expected, so SWARM stopped.")
    return data


def number(version: Any) -> tuple[int, ...]:
    if not isinstance(version, str) or not re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", version):
        raise ValueError("The list of releases could not be read.")
    return tuple(map(int, version.split(".")))


def here() -> dict[str, str]:
    known = read_json(ROOT / "config" / "version.json", {})
    try:
        number(known["version"])
        return {"version": known["version"], "date": str(known["date"])}
    except (KeyError, TypeError, ValueError):
        return {}


def newest(raw: bytes) -> dict[str, Any]:
    """The newest release in the list, with every field checked."""
    try:
        rows = json.loads(raw)["releases"]
        r = max(rows, key=lambda x: number(x["version"]))
        text = lambda x, n: str(x)[:n]  # noqa: E731
        out = {"version": r["version"], "date": text(r["date"], 10), "title": text(r["title"], 200), "changes": [text(x, 400) for x in r["changes"][:20]],
               "known": [text(x, 400) for x in r.get("known") or []][:20], "sha256": r["sha256"], "size": r["size"]}
        good = r["zip"] == f"{SITE}/download/SWARM-{r['version']}.zip" and re.fullmatch(r"[0-9a-f]{64}", r["sha256"]) and type(r["size"]) is int and 0 < r["size"] <= MAX_ZIP
    except (ValueError, KeyError, TypeError, AttributeError):
        good = False
    if not good:
        raise ValueError("The list of releases could not be read.")
    return out


def why_not() -> str | None:
    """Why this copy cannot replace itself, or nothing."""
    if not here():
        return "This copy does not say which version it is. Download the new one from the website."
    if (ROOT / ".git").exists():
        return "This copy is under Git, so SWARM does not replace its files. Update it with Git."
    if os.environ.get("SWARM_RESTART") != "1":
        return "Open SWARM with Start SWARM to update it from here."
    return None


def payload() -> dict[str, Any]:
    with _LOCK:
        saved, now = _saved(), here()
        found = saved.get("found") if isinstance(saved.get("found"), dict) else None
        newer = bool(now and found and number(found["version"]) > number(now["version"]))
        return {**now, "newer": {k: found[k] for k in ("version", "date", "title", "changes", "known", "size")} if newer else None, "checked_at": saved.get("checked_at"),
                "auto": saved.get("auto", True) is not False, "state": _NOW["state"], "error": _NOW["error"], "can_install": why_not() is None, "why_not": why_not(), "page": f"{SITE}/releases.html"}


def _saved() -> dict[str, Any]:
    data = read_json(FILE, {})
    return data if isinstance(data, dict) else {}


def _save(**change: Any) -> None:
    with _LOCK:
        atomic_write_json(FILE, {**_saved(), **change})


def set_auto(on: Any) -> dict[str, Any]:
    if not isinstance(on, bool):
        raise ValueError("Say yes or no.")
    _save(auto=on)
    return payload()


def _enter(state: str) -> None:
    with _LOCK:
        if _NOW["state"] != "idle":
            raise RuntimeError("SWARM is already busy with an update.")
        _NOW.update(state=state, error=None)


def _say(exc: Exception) -> str:
    if isinstance(exc, (urllib.error.URLError, TimeoutError, ssl.SSLError, ConnectionError)):
        return "The website could not be reached. SWARM works on as it is."
    return str(exc) if isinstance(exc, (ValueError, RuntimeError)) else f"The update could not go on: {type(exc).__name__}. SWARM works on as it is."


def check() -> dict[str, Any]:
    _enter("checking")
    error = None
    try:
        _save(found=newest(_get(f"{SITE}/releases.json", MAX_FEED)), checked_at=iso_now(), tried=time.time())
    except Exception as exc:  # noqa: BLE001 - said to the owner, and SWARM goes on
        error = _say(exc)
        _save(tried=time.time())
    _NOW.update(state="idle", error=error)
    return payload()


def check_if_due() -> None:
    """Once a day while SWARM is open, unless the owner turned it off. A new copy asks nothing before its setup, which says this, is finished."""
    saved = _saved()
    if not setup.load()["done"] or saved.get("auto", True) is False or not here() or time.time() - float(saved.get("tried") or 0) < DAY:
        return
    try:
        check()
        _NOW["error"] = None  # nobody asked, so a missing network is not worth a word
    except RuntimeError:
        pass


def _names(z: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    """The files of a ZIP, once all of them may be placed in SWARM's folder."""
    rows = [i for i in z.infolist() if not i.is_dir()]
    if len(rows) > MAX_FILES or sum(i.file_size for i in rows) > MAX_OPEN:
        raise ValueError("The new version is larger than expected, so nothing was changed.")
    seen = set()
    for i in rows:
        path = PurePosixPath(i.filename)
        parts = path.parts[1:]
        low = "/".join(parts).lower()
        ok = (i.filename == path.as_posix() and path.parts[0] == "SWARM" and parts and low not in seen
              and all(re.fullmatch(r"[\w .()+-]+", p) and p not in (".", "..") and not p.endswith((".", " ")) for p in parts)
              and (i.external_attr >> 16) & 0o170000 in (0, 0o100000)
              and (parts[0] in FILES if len(parts) == 1 else parts[0] in FOLDERS and (parts[0] != "config" or len(parts) == 2 and parts[1] in CONFIG)))
        if not ok:
            raise ValueError("The new version holds a file that does not belong in it, so nothing was changed.")
        seen.add(low)
    return rows


def _unpack(data: bytes, found: dict[str, Any]) -> list[Path]:
    if len(data) != found["size"] or hashlib.sha256(data).hexdigest() != found["sha256"]:
        raise ValueError("The download is not the published file, so nothing was changed.")
    shutil.rmtree(NEW, ignore_errors=True)
    out = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for i in _names(z):
                rel = Path(*PurePosixPath(i.filename).parts[1:])
                (NEW / rel).parent.mkdir(parents=True, exist_ok=True)
                (NEW / rel).write_bytes(z.read(i))
                out.append(rel)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
        raise ValueError("The download is damaged, so nothing was changed.") from None
    if read_json(NEW / "config" / "version.json", {}).get("version") != found["version"] or not (NEW / "scripts" / "auto_swarm_ui.py").is_file() or not (NEW / "Start SWARM.cmd").is_file():
        raise ValueError("The download is not the version it should be, so nothing was changed.")
    return out


def _starts() -> None:
    """The new program must load on this PC, in its own empty folder, before it replaces anything."""
    code = "import sys; sys.path.insert(0, sys.argv[1]); import auto_swarm_ui"
    done = subprocess.run([sys.executable, "-B", "-c", code, str(NEW / "scripts")], cwd=NEW, capture_output=True, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode:
        raise ValueError("The new version does not start on this PC, so nothing was changed.")


def _put(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".new-version")
    shutil.copyfile(source, part)
    os.replace(part, target)


def _place(files: list[Path]) -> None:
    """Replace what changed. All of it, or none: on an error every file goes back."""
    changed = [f for f in files if not (ROOT / f).is_file() or (ROOT / f).read_bytes() != (NEW / f).read_bytes()]
    for f in changed:
        inside = (ROOT / f).parent.resolve()
        if not inside.is_relative_to(ROOT.resolve()) or (ROOT / f).is_symlink():
            raise ValueError("SWARM's folder holds a link to another place, so nothing was changed.")
    shutil.rmtree(BEFORE, ignore_errors=True)
    BEFORE.mkdir(parents=True)
    old = [f for f in changed if (ROOT / f).exists()]
    for f in old:
        (BEFORE / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / f, BEFORE / f)
    UNFINISHED.write_text("Start-SWARM.ps1 puts the files in \"before\" back while this file is here.\n", encoding="utf-8")
    try:
        for f in changed:
            _put(NEW / f, ROOT / f)
    except OSError:
        left = []
        for f in changed:
            try:
                if f in old:
                    if (ROOT / f).read_bytes() != (BEFORE / f).read_bytes():
                        _put(BEFORE / f, ROOT / f)
                else:
                    (ROOT / f).unlink(missing_ok=True)
            except OSError:
                left.append(f)
        if left:
            raise RuntimeError("Windows did not let SWARM finish or go back. Close SWARM and open it again: the version before is put back then.") from None
        UNFINISHED.unlink(missing_ok=True)
        raise RuntimeError("Windows did not let SWARM replace a file. The version before is back, and nothing changed.") from None
    UNFINISHED.unlink(missing_ok=True)


def install(version: str, busy: Callable[[], str | None], restart: Callable[[], None]) -> dict[str, Any]:
    """Begin the update that the owner saw and agreed to. `busy` says why SWARM cannot close now."""
    found = _saved().get("found") or {}
    stop = why_not() or busy()
    if stop:
        raise RuntimeError(stop)
    if not found or version != found.get("version") or number(version) <= number(here()["version"]):
        raise ValueError("That is not the version SWARM offered. Check again.")
    _enter("downloading")

    def work() -> None:
        try:
            data = _get(f"{SITE}/download/SWARM-{version}.zip", MAX_ZIP)
            _NOW["state"] = "testing"
            files = _unpack(data, found)
            _starts()
            stop = busy()
            if stop:
                raise RuntimeError(stop)
            _NOW["state"] = "installing"
            _place(files)
            shutil.rmtree(NEW, ignore_errors=True)
            _NOW["state"] = "restarting"
            time.sleep(1.5)  # the page reads this once more
            restart()
        except Exception as exc:  # noqa: BLE001 - said to the owner, and the version before goes on
            shutil.rmtree(NEW, ignore_errors=True)
            _NOW.update(state="idle", error=_say(exc))

    threading.Thread(target=work, name="update", daemon=True).start()
    return payload()
