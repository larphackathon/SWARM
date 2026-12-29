"""Models on this PC that the owner added: a server that already runs, or a model file.

Looking never starts, adds or changes anything. An address must be this PC, or a
numbered address in the owner's own network after an extra yes. A model file is started
only with a llama-server program that says it is one, without a shell, for this PC
only, and under the same memory rule as every other local model (auto_swarm_runtime).
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from auto_swarm_base import ROOT, STATE_DIR, atomic_write_json, iso_now, port_open, read_json, scrubbed_env

FILE = STATE_DIR / "local.json"
PORTS = {8080: "llama-server", 8081: "llama-server", 8082: "llama-server", 1234: "LM Studio", 11434: "Ollama", 8000: "vLLM", 1337: "Jan", 4891: "GPT4All", 5001: "KoboldCpp", 5000: "Text generation web UI"}
OWN = {8081: "qwen", 8082: "muse", 11434: "ollama"}  # SWARM knows these under their own name
NOT_CHAT = re.compile(r"(?i)embed|rerank|whisper|(?<![a-z])tts|mmproj|(?<![a-z])bge-|nomic-")
MAX_MODELS = 40
LOOK_SECONDS, LOOK_FILES, LOOK_DEPTH = 12, 300, 6
_LOCK = threading.RLock()


class OtherPC(ValueError):
    """The address is not this PC. The owner has to say yes to that."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any):
        return None


def load() -> dict[str, Any]:
    data = read_json(FILE, {})
    data = data if isinstance(data, dict) else {}
    return {"folders": [f for f in data.get("folders") or [] if isinstance(f, str)], "program": data.get("program"), "models": [m for m in data.get("models") or [] if isinstance(m, dict) and m.get("id")]}


def _change(change: Any) -> Any:
    with _LOCK:
        data = load()
        out = change(data)
        atomic_write_json(FILE, data)
        return out


def get(mid: str) -> dict[str, Any] | None:
    return next((m for m in load()["models"] if m["id"] == mid), None)


# ------------------------------------------------------------ a server that runs

def address(value: Any, other_pc: bool = False) -> str:
    """The root of a model server. Only this PC, or with a yes a numbered address in the owner's own network."""
    text = str(value or "").strip().rstrip("/")
    if not re.match(r"(?i)https?://", text):
        text = "http://" + text
    try:
        parsed = urllib.parse.urlsplit(text)
        host, port = (parsed.hostname or "").lower(), parsed.port
    except ValueError:
        raise ValueError("That is not a complete address. It looks like http://127.0.0.1:8080") from None
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/v1"):
        raise ValueError("Give only the address and the port, for example http://127.0.0.1:8080")
    if not host or not port:
        raise ValueError("The port is missing. It looks like http://127.0.0.1:8080")
    if host in ("localhost", "127.0.0.1", "::1"):
        return f"http://{'[::1]' if host == '::1' else '127.0.0.1'}:{port}"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError("Use the number of the other PC, such as 192.168.1.20. A name could lead somewhere else later.") from None
    home = ip.version == 4 and any(ip in ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
    if not home:
        raise ValueError("That address is outside your own network. Connect an online service under AI accounts with its key.")
    if not other_pc:
        raise OtherPC(f"{host} is another PC in your network. What you write in the chat would go there without encryption. Allow it only if that PC is yours.")
    return f"{parsed.scheme.lower()}://{host}:{port}"


_OPEN = urllib.request.OpenerDirector()
for _h in (urllib.request.HTTPHandler(), urllib.request.HTTPSHandler(), urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor(), _NoRedirect()):
    _OPEN.add_handler(_h)  # no proxy and no redirects: it only ever talks to the address itself


def ask(base: str, path: str, body: dict[str, Any] | None = None, timeout: float = 2.0, key: str | None = None) -> Any:
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})})
    with _OPEN.open(req, timeout=timeout) as resp:
        return json.loads(resp.read(2_000_000) or b"null")


def models_at(base: str, timeout: float = 2.0) -> list[str]:
    said = ask(base, "/v1/models", timeout=timeout)
    rows = said.get("data") if isinstance(said, dict) else None
    if not isinstance(rows, list):
        raise ValueError("no list of models")
    return [str(r["id"])[:200] for r in rows if isinstance(r, dict) and r.get("id") and not NOT_CHAT.search(str(r["id"]))][:MAX_MODELS]


def about(base: str, model: str) -> dict[str, Any]:
    """What the server itself says about the model: how much it holds, and whether it reads pictures or sound. None: it did not say."""
    out: dict[str, Any] = {"context": None, "image": None, "audio": None}
    try:  # llama-server
        props = ask(base, "/props")
        can = props.get("modalities")
        if isinstance(can, dict):
            out.update(image=can.get("vision") is True, audio=can.get("audio") is True)
        size = (props.get("default_generation_settings") or {}).get("n_ctx")
        if isinstance(size, int) and size > 0:
            return {**out, "context": size}
    except (OSError, ValueError, AttributeError):
        pass
    try:  # LM Studio
        row = next(r for r in ask(base, "/api/v0/models")["data"] if r.get("id") == model)
        size = row.get("loaded_context_length") or row.get("max_context_length")
        return {"context": size if isinstance(size, int) else None, "image": row.get("type") == "vlm", "audio": None}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, StopIteration):
        pass
    try:  # Ollama
        can = ask(base, "/api/show", {"model": model}).get("capabilities")
        if isinstance(can, list):
            out["image"] = "vision" in can
    except (OSError, ValueError, AttributeError):
        pass
    return out


def servers() -> list[dict[str, Any]]:
    """Model servers that answer on this PC now."""
    def one(port: int) -> dict[str, Any] | None:
        if not port_open(port):
            return None
        base = f"http://127.0.0.1:{port}"
        try:
            return {"port": port, "address": base, "name": PORTS[port], "models": models_at(base)}
        except (OSError, ValueError):
            return None
    with ThreadPoolExecutor(len(PORTS)) as pool:
        return [r for r in pool.map(one, PORTS) if r]


# --------------------------------------------------------------- files on the disk

def _on_this_pc(value: Any, what: str) -> Path:
    text = str(value or "").strip().strip('"')
    if not text or "\0" in text or text.startswith(("\\\\", "//")):
        raise ValueError(f"Choose {what} on a disk of this PC.")
    path = Path(text)
    if not path.is_absolute():
        raise ValueError(f"Give the whole path of {what}, such as C:\\Users\\you\\models.")
    try:
        path = path.resolve(strict=True)
    except OSError:
        raise ValueError(f"There is no such file or folder: {text[:200]}") from None
    if str(path).startswith("\\\\"):
        raise ValueError(f"Choose {what} on a disk of this PC.")
    if path.is_relative_to(STATE_DIR.resolve()) or path.is_relative_to(ROOT.resolve()):
        raise ValueError("SWARM starts nothing from its own folder, because an AI may write there.")
    return path


def _is_gguf(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(4) == b"GGUF"
    except OSError:
        return False


def model_file(value: Any) -> Path:
    path = _on_this_pc(value, "a model file")
    if not path.is_file() or path.suffix.lower() != ".gguf" or not _is_gguf(path):
        raise ValueError("That is not a GGUF model file. llama-server runs files that end in .gguf")
    if "mmproj" in path.name.lower():
        raise ValueError("That file only lets a model see pictures. Choose the model itself, and SWARM finds this one next to it.")
    part = re.search(r"-(\d{5})-of-\d{5}\.gguf$", path.name, re.I)
    if part and int(part[1]) != 1:
        raise ValueError("This model has several parts. Choose the first one, which has 00001 in its name.")
    return path


def eyes(path: Path) -> Path | None:
    """The file next to a model that lets it see pictures, when there is exactly one."""
    try:
        near = [p for p in path.parent.iterdir() if p.suffix.lower() == ".gguf" and "mmproj" in p.name.lower() and _is_gguf(p)]
    except OSError:
        return None
    return near[0] if len(near) == 1 else None


def program_file(value: Any) -> tuple[Path, str]:
    """A llama-server program: it has the name, it is a program, and it says so itself."""
    path = _on_this_pc(value, "the llama-server program")
    if not path.is_file() or path.name.lower() not in ("llama-server.exe", "llama-server"):
        raise ValueError("Choose the program llama-server.exe from llama.cpp.")
    try:
        with path.open("rb") as fh:
            if os.name == "nt" and fh.read(2) != b"MZ":
                raise ValueError("That file is not a Windows program.")
        done = subprocess.run([str(path), "--version"], capture_output=True, stdin=subprocess.DEVNULL, timeout=30, env=scrubbed_env(), cwd=path.parent, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        raise ValueError("That program did not start.") from None
    said = re.search(r"(?im)^version:\s*(.{1,80}?)\s*$", (done.stdout + b"\n" + done.stderr).decode("utf-8", "replace"))
    if not said:
        raise ValueError("That program does not answer like llama-server.")
    return path, said[1]


def find_program() -> str | None:
    """A llama-server in the usual places. Finding it does not start it."""
    saved = load()["program"]
    if saved and Path(saved).is_file():
        return saved
    near = shutil.which("llama-server")
    if near and Path(near).suffix.lower() in (".exe", ""):
        return str(Path(near).resolve())
    here = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    for base, pattern in ((here / "OperaIntelligence" / "engines", "llama.cpp*/llama-server.exe"), (here / "Microsoft" / "WinGet" / "Packages", "ggml.llamacpp*/llama-server.exe"),
                          (here / "Programs" / "llama.cpp", "llama-server.exe"), (Path.home() / "llama.cpp", "**/llama-server.exe")):
        try:
            found = sorted(base.glob(pattern)) if base.is_dir() else []
        except OSError:
            found = []
        if found:
            return str(found[-1])
    return None


def suggested_folders() -> list[str]:
    home = Path.home()
    return [str(p) for p in (home / "models", home / ".lmstudio" / "models", home / ".cache" / "lm-studio" / "models", home / ".cache" / "llama.cpp", home / ".cache" / "huggingface" / "hub") if p.is_dir()]


def look_in(folders: list[Path]) -> list[Path]:
    """Model files in folders the owner picked. Links to other places are not followed."""
    end, out = time.monotonic() + LOOK_SECONDS, []
    for top in folders:
        for root, dirs, files in os.walk(top):
            here = Path(root)
            deep = len(here.relative_to(top).parts)
            dirs[:] = [] if deep >= LOOK_DEPTH else [d for d in dirs if not (here / d).is_symlink() and not (here / d).is_junction() and d.lower() not in ("node_modules", "$recycle.bin", ".git")]
            for name in files:
                low = name.lower()
                if low.endswith(".gguf") and not NOT_CHAT.search(low) and not re.search(r"-(?!00001)\d{5}-of-\d{5}\.gguf$", low) and _is_gguf(here / name):
                    out.append(here / name)
            if time.monotonic() > end or len(out) >= LOOK_FILES:
                return out[:LOOK_FILES]
    return out


def size_of(path: Path) -> int:
    part = re.search(r"-00001-of-(\d{5})\.gguf$", path.name, re.I)
    parts = [path.with_name(path.name.replace("-00001-of-", f"-{n:05d}-of-")) for n in range(1, int(part[1]) + 1)] if part and int(part[1]) < 200 else [path]
    try:
        return sum(p.stat().st_size for p in parts if p.is_file())
    except OSError:
        return 0


def pretty(model: str) -> str:
    name = re.sub(r"(?i)\.gguf$|-00001-of-\d{5}", "", model.replace("\\", "/").rsplit("/", 1)[-1])
    return re.sub(r"[-_\s]+", " ", name).strip()[:60] or "Model on this PC"


def detect(folders: Any = None) -> dict[str, Any]:
    """What is on this PC. Nothing is started and nothing is added; the folders are remembered."""
    picked: list[Path] = []
    for f in (folders if isinstance(folders, list) else load()["folders"])[:12]:
        try:
            path = _on_this_pc(f, "a folder")
        except ValueError:
            if isinstance(folders, list):
                raise
            continue  # one from last time that is gone
        if not path.is_dir():
            raise ValueError(f"That is not a folder: {str(f)[:200]}")
        if path == Path(path.anchor) or path == Path.home().resolve():
            raise ValueError("Choose the folder with your models. A whole disk or your whole user folder is too much to look through.")
        picked.append(path)
    if isinstance(folders, list):
        _change(lambda d: d.update(folders=[str(p) for p in picked]))
    known, program, found = load()["models"], find_program(), []
    for s in servers():
        for model in s["models"]:
            found.append({"kind": "server", "name": f"{pretty(model)} in {s['name']}" if s["port"] not in (8080, 8081, 8082) else pretty(model), "address": s["address"], "path": None, "model": model, "program": s["name"], "size": None,
                          "known": s["port"] in OWN and own_allowed(OWN[s["port"]]) or any(m["kind"] == "server" and m["address"] == s["address"] and m["model"] == model for m in known)})
    for path in look_in(picked):
        found.append({"kind": "file", "name": pretty(path.name), "address": None, "path": str(path), "model": path.name, "program": program, "size": size_of(path), "known": any(m["kind"] == "file" and m["path"] == str(path) for m in known)})
    return {"found": found, "program": program, "looked": {"ports": list(PORTS), "folders": [str(p) for p in picked]}}


def own_allowed(rid: str) -> bool:
    import auto_swarm_setup as setup
    return setup.allowed(f"pc:{rid}")


# ---------------------------------------------------------------- the owner's list

def _new(name: Any, fallback: str, **fields: Any) -> dict[str, Any]:
    title = re.sub(r"[\x00-\x1f]", " ", str(name or "")).strip()[:60] or fallback
    slug = re.sub(r"[^a-z0-9.]+", "-", title.lower()).strip("-.")[:32] or "model"
    row = {"id": f"{slug}-{uuid.uuid4().hex[:4]}", "name": title, "added_at": iso_now(), **fields}

    def add(data: dict[str, Any]) -> dict[str, Any]:
        same = next((m for m in data["models"] if m["kind"] == row["kind"] and m.get("address") == row.get("address") and m.get("path") == row.get("path") and m.get("model") == row.get("model")), None)
        if same:
            raise ValueError(f"{same['name']} is already in your list.")
        if len(data["models"]) >= MAX_MODELS:
            raise ValueError("Your list is full. Remove a model first.")
        data["models"].append(row)
        return row
    return _change(add)


def add_server(where: Any, model: Any = None, name: Any = None, other_pc: bool = False) -> dict[str, Any]:
    base = address(where, other_pc)
    try:
        there = models_at(base, 5)
    except urllib.error.HTTPError as exc:
        raise ValueError("That server asks for a key. SWARM adds servers without one here." if exc.code in (401, 403) else f"Something answers there, but not like a model server (HTTP {exc.code}).") from None
    except OSError:
        raise ValueError(f"Nothing answers at {base}. Start the server first, then add it.") from None
    except ValueError:
        raise ValueError("Something answers there, but not like a model server.") from None
    model = str(model or "").strip()
    if not there:
        raise ValueError("That server has no model for chatting. Load one there first.")
    if model and model not in there:
        raise ValueError(f"That server does not have {model[:80]}. It has: {', '.join(there[:8])}")
    if not model and len(there) > 1:
        raise ValueError(f"That server has several models. Say which one: {', '.join(there[:8])}")
    model = model or there[0]
    return _new(name, pretty(model), kind="server", address=base, model=model, path=None, program=None, other_pc=not base.startswith(("http://127.0.0.1:", "http://[::1]:")), **about(base, model))


def add_file(path: Any, program: Any = None, name: Any = None) -> dict[str, Any]:
    file = model_file(path)
    exe = program or find_program()
    if not exe:
        raise ValueError("SWARM found no llama-server on this PC. Install llama.cpp, or choose its llama-server.exe here.")
    exe, _ = program_file(exe)
    _change(lambda d: d.update(program=str(exe)))
    see = eyes(file)
    return _new(name, pretty(file.name), kind="file", address=None, model=file.name, path=str(file), program=str(exe), other_pc=False, context=16384, image=bool(see), audio=False)


def remove(mid: str) -> bool:
    """Takes it off the list. No file is deleted."""
    def drop(data: dict[str, Any]) -> bool:
        before = len(data["models"])
        data["models"] = [m for m in data["models"] if m["id"] != mid]
        return len(data["models"]) < before
    return _change(drop)
