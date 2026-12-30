"""Git for the owner's projects: look, save, branch, merge, push and go back.

Looking never changes anything. Saving steps are the owner's own click. Steps that
reach other people, or that replace work, need the owner to type a short text first,
and whatever would be replaced is kept as a checkpoint before it is touched.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import threading
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import auto_swarm_autonomy as autonomy
from auto_swarm_base import redact, scrubbed_env
from auto_swarm_operator import SECRET_FILE_RE

SPACE = "refs/swarm/checkpoints/"
PROTECTED = re.compile(r"^(main|master|trunk|develop|production|prod|release([/-].*)?)$", re.I)
MAX_DIFF = 200_000
SAFE = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=", "-c", "core.quotepath=false", "-c", "diff.external=", "-c", "protocol.ext.allow=never")
_LOCKS: dict[str, threading.RLock] = {}


class NeedsConfirm(RuntimeError):
    """The owner has to type `text` before this happens."""

    def __init__(self, text: str, what: str) -> None:
        super().__init__(what)
        self.text = text


class GitError(RuntimeError):
    pass


def _env(ws: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in scrubbed_env().items() if not k.upper().startswith("GIT_")}
    # Never look above the project, never open a prompt, never page.
    return {**env, "GIT_CEILING_DIRECTORIES": str(ws.parent), "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_PAGER": "cat", "GIT_EDITOR": "true", "LC_ALL": "C", **(extra or {})}


def _run(ws: Path, *args: str, ok: tuple[int, ...] = (0,), timeout: int = 30, env: dict[str, str] | None = None, stdin: bytes | None = None, change: bool = False) -> tuple[int, str]:
    try:
        done = subprocess.run(["git", *SAFE, *(() if change else ("--no-optional-locks",)), *args], cwd=ws, env=_env(ws, env), capture_output=True, timeout=timeout,
                              **({"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError:
        raise GitError("Git is not installed on this PC.") from None
    except subprocess.TimeoutExpired:
        raise GitError(f"Git did not finish within {timeout} seconds.") from None
    out = done.stdout.decode("utf-8", "replace")
    if done.returncode not in ok:
        raise GitError(redact((done.stderr.decode("utf-8", "replace").strip() or out.strip() or f"Git ended with code {done.returncode}.")[-600:]))
    return done.returncode, out


def _git(ws: Path, *args: str, **kw: Any) -> str:
    return _run(ws, *args, **kw)[1]


def _maybe(ws: Path, *args: str) -> str | None:
    try:
        return _git(ws, *args).strip(" \r\n") or None  # a bare strip() would eat the field separators too
    except GitError:
        return None


def _lock(ws: Path) -> threading.RLock:
    return _LOCKS.setdefault(str(ws), threading.RLock())


def is_repo(ws: Path) -> bool:
    return (ws / ".git").exists()


def _need(ws: Path) -> None:
    if not is_repo(ws):
        raise GitError("This project does not use Git yet.")


def _paths(ws: Path, paths: Any) -> list[str]:
    if not isinstance(paths, list) or not paths or len(paths) > 500:
        raise ValueError("Say which files.")
    out = []
    for p in paths:
        if not isinstance(p, str) or not p or p.startswith(("/", ":", "-")) or "\\" in p or "\0" in p or ":" in p or any(x in ("", ".", "..") or x.lower() == ".git" for x in p.split("/")):
            raise ValueError("That is not a file in this project.")
        out.append(p)
    return out


def _branch_name(ws: Path, name: Any) -> str:
    if not isinstance(name, str) or not name or name.startswith("-") or len(name) > 120:
        raise ValueError("Give the branch a name.")
    try:
        _git(ws, "check-ref-format", "--branch", name)
    except GitError:
        raise ValueError("Git does not allow that branch name.") from None
    return name


def _commit_id(ws: Path, ref: Any) -> str:
    if not isinstance(ref, str) or not re.fullmatch(r"[0-9a-fA-F]{7,64}", ref):
        raise ValueError("That is not a commit.")
    found = _maybe(ws, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if not found:
        raise ValueError("That commit is not in this project.")
    return found


def _confirm(given: str, text: str, what: str) -> None:
    if (given or "").strip() != text:
        raise NeedsConfirm(text, what)


# ---------------------------------------------------------------- looking

def _status(ws: Path) -> dict[str, Any]:
    out: dict[str, Any] = {"branch": None, "head": None, "upstream": None, "ahead": None, "behind": None, "staged": [], "unstaged": [], "untracked": [], "conflicts": []}
    parts = iter(_git(ws, "status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all").split("\0"))
    for row in parts:
        if row.startswith("# branch.oid "):
            out["head"] = None if row.endswith("(initial)") else row[13:]
        elif row.startswith("# branch.head "):
            out["branch"] = None if row.endswith("(detached)") else row[14:]
        elif row.startswith("# branch.upstream "):
            out["upstream"] = row[18:]
        elif row.startswith("# branch.ab "):
            out["ahead"], out["behind"] = (abs(int(x)) for x in row[12:].split())
        elif row[:2] in ("1 ", "2 "):
            fields = row.split(" ", 9 if row[0] == "2" else 8)
            entry = {"path": fields[-1]}
            if row[0] == "2":
                entry["from"] = next(parts, "")
            x, y = fields[1]
            if x != ".":
                out["staged"].append({**entry, "change": x})
            if y != ".":
                out["unstaged"].append({"path": entry["path"], "change": y})
        elif row.startswith("u "):
            out["conflicts"].append({"path": row.split(" ", 10)[-1], "change": row[2:4]})
        elif row.startswith("? "):
            out["untracked"].append({"path": row[2:], "change": "?"})
    return out


def _clean_url(url: str | None) -> str | None:
    """A remote address without a name or token that somebody put into it."""
    return re.sub(r"(?<=://)[^/@]*@", "", url) if url else None


def github(url: str | None) -> str | None:
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url or "")
    return f"{m[1]}/{m[2]}" if m else None


def _log(ws: Path, *what: str, limit: int = 40) -> list[dict[str, Any]]:
    raw = _maybe(ws, "log", f"-{limit}", "--format=%H%x1f%an%x1f%aI%x1f%s%x1f%P%x1e", *what, "--")
    rows = [r.strip("\n").split("\x1f") for r in (raw or "").split("\x1e") if r.strip()]
    return [{"id": r[0], "author": r[1], "at": r[2], "title": r[3], "parents": r[4].split()} for r in rows if len(r) == 5]


def _busy(ws: Path) -> str | None:
    git = ws / ".git"
    for name, text in (("MERGE_HEAD", "merge"), ("rebase-merge", "rebase"), ("rebase-apply", "rebase"), ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert")):
        if (git / name).exists():
            return text
    return None


def overview(ws: Path) -> dict[str, Any]:
    if not is_repo(ws):
        return {"is_repo": False}
    s = _status(ws)
    fmt = "%(refname:short)%1f%(objectname)%1f%(upstream:short)%1f%(committerdate:iso-strict)"
    rows = [r.split("\x1f") for r in _git(ws, "for-each-ref", f"--format={fmt}", "--sort=-committerdate", "refs/heads").splitlines()]
    remotes = []
    for name in (_maybe(ws, "remote") or "").splitlines():
        url = _maybe(ws, "remote", "get-url", name)
        remotes.append({"name": name, "url": _clean_url(url), "github": github(url)})
    hooks = [p.name for p in (ws / ".git" / "hooks").glob("*") if p.is_file() and p.suffix != ".sample"] if (ws / ".git" / "hooks").is_dir() else []
    return {"is_repo": True, **s, "in_progress": _busy(ws), "branches": [{"name": r[0], "head": r[1], "upstream": r[2] or None, "at": r[3], "current": r[0] == s["branch"], "protected": bool(PROTECTED.match(r[0]))} for r in rows if len(r) == 4],
            "remotes": remotes, "log": _log(ws) if s["head"] else [], "checkpoints": checkpoints(ws), "hooks_skipped": hooks,
            "needs_approval": ["discard", "restore", "merge", "push", "force_push", "delete_branch"]}


def diff(ws: Path, path: str | None = None, *, staged: bool = False, commit: str | None = None) -> dict[str, Any]:
    _need(ws)
    only = _paths(ws, [path]) if path else []
    if only and SECRET_FILE_RE.search(only[0].rsplit("/", 1)[-1]):
        raise PermissionError("SWARM does not show files that hold secrets.")
    base = ("--no-ext-diff", "--no-textconv", "--no-color")
    if commit:
        text = _git(ws, "show", *base, "--format=", _commit_id(ws, commit), "--", *only)
    else:
        text = _git(ws, "diff", *base, *(("--cached",) if staged else ()), "--", *only)
        if not text and only and not staged and (ws / only[0]).is_file() and not _maybe(ws, "ls-files", "--", only[0]):
            text = _run(ws, "diff", *base, "--no-index", "--", "/dev/null", only[0], ok=(0, 1))[1]  # a new file, all of it added
    return {"path": path, "commit": commit, "staged": staged, "diff": redact(text[:MAX_DIFF]), "cut": len(text) > MAX_DIFF}


# ---------------------------------------------------------------- saving

def begin(ws: Path) -> bool:
    """History for a folder that SWARM has just made, so that every build has something to go back to. Without Git it simply has none."""
    if autonomy.mode("git_checkpoint") == "off" or is_repo(ws) or any(ws.iterdir()):
        return False
    try:
        _git(ws, "init", "-b", "main", change=True)
        return True
    except (GitError, OSError, ValueError):
        return False


def init(ws: Path) -> dict[str, Any]:
    if is_repo(ws):
        raise GitError("This project already uses Git.")
    _git(ws, "init", "-b", "main", change=True)
    return overview(ws)


def stage(ws: Path, paths: Any, *, on: bool = True) -> dict[str, Any]:
    _need(ws)
    names = _paths(ws, paths)
    held = [p for p in names if SECRET_FILE_RE.search(p.rsplit("/", 1)[-1])]
    if on and held:
        raise PermissionError(f"{', '.join(held)[:200]} may hold secrets, so SWARM does not add it to Git.")
    with _lock(ws):
        if on:
            _git(ws, "add", "--", *names, change=True)
        elif _maybe(ws, "rev-parse", "--verify", "--quiet", "HEAD"):
            _git(ws, "restore", "--staged", "--", *names, change=True)
        else:
            _git(ws, "rm", "--cached", "-r", "--quiet", "--", *names, change=True)
    return overview(ws)


def commit(ws: Path, message: str, confirm: str = "") -> dict[str, Any]:
    _need(ws)
    message = (message or "").strip()
    if not message:
        raise ValueError("Say what changed.")
    with _lock(ws):
        s = _status(ws)
        if s["conflicts"]:
            raise GitError("Solve the conflicts first.")
        if not s["staged"] and not _busy(ws):
            raise GitError("Nothing is staged.")
        held = [f["path"] for f in s["staged"] if f["change"] != "D" and SECRET_FILE_RE.search(f["path"].rsplit("/", 1)[-1])]
        if held:
            raise PermissionError(f"{', '.join(held)[:200]} may hold secrets. Unstage it first.")
        added = "\n".join(x[1:] for x in _git(ws, "diff", "--cached", "--no-ext-diff", "--no-textconv", "-U0").splitlines() if x.startswith("+") and not x.startswith("+++"))
        if redact(added) != added:
            _confirm(confirm, "commit anyway", "A staged file seems to contain a key or password. Git keeps it for ever, also after you delete it.")
        _git(ws, "commit", "--quiet", "-m", message[:5000], change=True, timeout=60)
    return overview(ws)


def create_branch(ws: Path, name: str, *, switch: bool = True) -> dict[str, Any]:
    _need(ws)
    name = _branch_name(ws, name)
    with _lock(ws):
        _git(ws, "switch", "-c", name, change=True) if switch else _git(ws, "branch", "--", name, change=True)
    return overview(ws)


def switch_branch(ws: Path, name: str) -> dict[str, Any]:
    _need(ws)
    with _lock(ws):  # Git itself refuses when this would overwrite unsaved changes
        _git(ws, "switch", "--no-guess", _branch_name(ws, name), change=True, timeout=60)
    return overview(ws)


def delete_branch(ws: Path, name: str, confirm: str = "") -> dict[str, Any]:
    _need(ws)
    name = _branch_name(ws, name)
    if name == _status(ws)["branch"]:
        raise GitError("You are on that branch. Switch to another one first.")
    _confirm(confirm, name, f"This deletes the branch {name} on this PC. Its last commit stays as a checkpoint.")
    with _lock(ws):
        tip = _maybe(ws, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}")
        if not tip:
            raise GitError("That branch does not exist.")
        _git(ws, "update-ref", _new_ref(ws), tip, change=True)
        _git(ws, "branch", "-D", "--", name, change=True)
    return overview(ws)


# ---------------------------------------------------------------- checkpoints

def _new_ref(ws: Path) -> str:
    stamp, n = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"), 1
    while _maybe(ws, "rev-parse", "--verify", "--quiet", f"{SPACE}{stamp}-{n}"):
        n += 1
    return f"{SPACE}{stamp}-{n}"


def checkpoint(ws: Path, title: str = "Checkpoint", run_id: str | None = None) -> dict[str, Any]:
    """Keep every file as it is now, new ones included, without touching the branch, the staged files or the project."""
    _need(ws)
    with _lock(ws), tempfile.TemporaryDirectory(prefix="swarm-git-") as tmp:
        own = {"GIT_INDEX_FILE": str(Path(tmp) / "index"), "GIT_AUTHOR_NAME": "SWARM", "GIT_AUTHOR_EMAIL": "swarm@localhost", "GIT_COMMITTER_NAME": "SWARM", "GIT_COMMITTER_EMAIL": "swarm@localhost"}
        head = _maybe(ws, "rev-parse", "--verify", "--quiet", "HEAD")
        if head:
            _git(ws, "read-tree", head, env=own, change=True)
        names = [n for n in _git(ws, "ls-files", "--cached", "--others", "--exclude-standard", "-z", env=own).split("\0") if n]
        left = sorted({n for n in names if SECRET_FILE_RE.search(n.rsplit("/", 1)[-1])})
        keep = [n for n in names if n not in left]
        if keep:
            _git(ws, "add", "--all", "--pathspec-from-file=-", "--pathspec-file-nul", env={**own, "GIT_LITERAL_PATHSPECS": "1"}, stdin="\0".join(keep).encode(), change=True, timeout=120)
        tree = _git(ws, "write-tree", env=own, change=True).strip()
        text = f"{' '.join(title.split())[:200]}\n" + (f"\nSWARM-Mission: {run_id}\n" if run_id else "")
        made = _git(ws, "commit-tree", tree, *(("-p", head) if head else ()), "-m", text, env=own, change=True).strip()
        _git(ws, "update-ref", _new_ref(ws), made, change=True)
    return {"id": made, "title": title, "left_out": left}


def checkpoints(ws: Path) -> list[dict[str, Any]]:
    raw = _maybe(ws, "for-each-ref", "--sort=-refname", "--count=100", "--format=%(refname)%1f%(objectname)%1f%(committerdate:iso-strict)%1f%(subject)%1f%(trailers:key=SWARM-Mission,valueonly,separator=%x2C)%1e", SPACE)
    rows = [r.strip("\n").split("\x1f") for r in (raw or "").split("\x1e") if r.strip()]
    return [{"ref": r[0][len(SPACE):], "id": r[1], "at": r[2], "title": r[3], "mission_id": r[4].strip() or None} for r in rows if len(r) == 5]


def _listed(ws: Path, commit_id: str) -> set[str]:
    return {n for n in _git(ws, "ls-tree", "-r", "--name-only", "-z", commit_id).split("\0") if n}


def restore(ws: Path, commit_id: str, confirm: str = "") -> dict[str, Any]:
    """Put the project's files back as they were. The state before this is kept as a checkpoint first."""
    _need(ws)
    target = _commit_id(ws, commit_id)
    if _busy(ws):
        raise GitError(f"A {_busy(ws)} is in progress. Finish it first.")
    _confirm(confirm, "restore", "This puts every file of the project back as it was then. Your files as they are now are kept as a new checkpoint first.")
    with _lock(ws):
        before = checkpoint(ws, "Before going back")
        gone = _listed(ws, before["id"]) - _listed(ws, target)  # each of these is in the new checkpoint
        if _listed(ws, target):
            _git(ws, "restore", f"--source={target}", "--worktree", "--", ".", change=True, timeout=120)
        for name in gone:
            (ws / name).unlink(missing_ok=True)
    return {**overview(ws), "kept_as": before["id"], "removed": sorted(gone)}


def discard(ws: Path, paths: Any, confirm: str = "") -> dict[str, Any]:
    _need(ws)
    names = _paths(ws, paths)
    if any(SECRET_FILE_RE.search(n.rsplit("/", 1)[-1]) for n in names):
        raise PermissionError("A checkpoint cannot keep that file, so SWARM does not discard its changes.")
    ignored = [n for n in (_maybe(ws, "check-ignore", "--", *names) or "").splitlines()]
    if ignored:
        raise PermissionError("Git ignores that file, so its changes could not be kept.")
    _confirm(confirm, "discard", f"This drops your changes to {len(names)} file(s). They are kept as a checkpoint first.")
    with _lock(ws):
        kept = checkpoint(ws, f"Before discarding {', '.join(names)}")
        known = {n for n in _git(ws, "ls-files", "-z", "--", *names).split("\0") if n}
        if known:
            _git(ws, "restore", "--worktree", "--", *sorted(known), change=True)
        for name in set(names) - known:
            if (ws / name).is_file():
                (ws / name).unlink()
    return {**overview(ws), "kept_as": kept["id"]}


# ---------------------------------------------------------------- merging and sending

def merge_check(ws: Path, name: str) -> dict[str, Any]:
    """Which files would conflict, found without touching the project."""
    _need(ws)
    name = _branch_name(ws, name)
    code, out = _run(ws, "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", "HEAD", f"refs/heads/{name}", ok=(0, 1), change=True)
    return {"branch": name, "conflicts": sorted({x for x in out.split("\0")[1:] if x}) if code else [], "commits": _log(ws, f"HEAD..refs/heads/{name}")}


def merge(ws: Path, name: str, confirm: str = "") -> dict[str, Any]:
    _need(ws)
    with _lock(ws):
        s = _status(ws)
        if s["staged"] or s["unstaged"] or s["conflicts"] or _busy(ws):
            raise GitError("Commit or discard your changes first, so a merge cannot mix with them.")
        found = merge_check(ws, name)
        if found["conflicts"]:
            raise GitError(f"Both branches changed {', '.join(found['conflicts'][:8])}. Nothing was merged.")
        if not found["commits"]:
            raise GitError("There is nothing to merge.")
        _confirm(confirm, f"merge {name}", f"This merges {len(found['commits'])} commit(s) from {name} into {s['branch']}.")
        checkpoint(ws, f"Before merging {name}")
        _git(ws, "merge", "--no-ff", "--no-edit", f"refs/heads/{name}", change=True, timeout=60)
    return overview(ws)


def fetch(ws: Path, remote: str = "origin") -> dict[str, Any]:
    _need(ws)
    _remote(ws, remote)
    _git(ws, "fetch", "--no-recurse-submodules", remote, change=True, timeout=120)
    return overview(ws)


def _remote(ws: Path, remote: str) -> str:
    if remote not in (_maybe(ws, "remote") or "").splitlines():
        raise GitError("This project is not connected to that remote.")
    return _maybe(ws, "remote", "get-url", "--push", remote) or ""


def push(ws: Path, *, remote: str = "origin", force: bool = False, confirm: str = "") -> dict[str, Any]:
    """Send the current branch. Always asks, and says exactly where it goes."""
    _need(ws)
    with _lock(ws):
        url, s = _remote(ws, remote), _status(ws)
        branch = s["branch"]
        if not branch or not s["head"]:
            raise GitError("There is no branch with a commit to push.")
        where = f"{github(url) or _clean_url(url)}, branch {branch}"
        guarded = bool(PROTECTED.match(branch))
        count = len(_log(ws, "HEAD", "--not", f"--remotes={remote}", limit=500))
        text = f"{'force push' if force else 'push'} {branch}"
        _confirm(confirm, text, f"This sends {count} commit(s) to {where}." + (" It is a protected branch that others may build on." if guarded else "")
                 + (" Force replaces what is there, unless somebody pushed since your last fetch." if force else ""))
        known = _maybe(ws, "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/{branch}") or ""
        lease = (f"--force-with-lease=refs/heads/{branch}:{known}",) if force else ()
        _git(ws, "push", "--no-recurse-submodules", "--set-upstream", *lease, remote, f"refs/heads/{branch}:refs/heads/{branch}", change=True, timeout=180)
    return overview(ws)


def pull_request(ws: Path, base: str = "main", remote: str = "origin") -> dict[str, Any]:
    """A draft from the real commits, and the GitHub page to open it on. SWARM does not open or merge it."""
    _need(ws)
    base = _branch_name(ws, base)
    s, repo = _status(ws), github(_remote(ws, remote))
    against = next((r for r in (f"refs/remotes/{remote}/{base}", f"refs/heads/{base}") if _maybe(ws, "rev-parse", "--verify", "--quiet", r)), None)
    if not s["branch"] or s["branch"] == base or not against:
        raise GitError(f"Switch to a branch other than {base} that has your work.")
    commits = _log(ws, f"{against}..HEAD", limit=100)
    if not commits:
        raise GitError(f"This branch has nothing that {base} does not have.")
    files = [f for f in _git(ws, "diff", "--name-only", "-z", f"{against}...HEAD").split("\0") if f]
    title = commits[0]["title"] if len(commits) == 1 else s["branch"].rsplit("/", 1)[-1].replace("-", " ").capitalize()
    body = "\n".join(["## Changes", *(f"- {c['title']}" for c in reversed(commits)), "", f"{len(files)} file(s) changed."])
    pushed = _maybe(ws, "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/{s['branch']}") == s["head"]
    url = f"https://github.com/{repo}/compare/{urllib.parse.quote(base)}...{urllib.parse.quote(s['branch'])}?" + urllib.parse.urlencode({"expand": 1, "title": title, "body": body[:4000]}) if repo else None
    return {"base": base, "branch": s["branch"], "title": title, "body": body, "commits": commits, "files": files, "pushed": pushed, "url": url if pushed else None,
            "note": None if pushed else "Push the branch first." if repo else "This project is not connected to GitHub."}
