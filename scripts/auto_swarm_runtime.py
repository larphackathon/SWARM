"""Models that run on this PC: what is installed, what runs, and starting one when it is safe.

SWARM starts a model only through the project's own start scripts, or with the owner's
llama-server for a model file they added (auto_swarm_local), only when enough memory is
free, and never a second copy. Nothing is used before the owner said yes to it. A model that SWARM started ends with SWARM.
A model that somebody else started is used when it answers, and never stopped.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

import auto_swarm_local as local
import auto_swarm_providers as providers
import auto_swarm_setup as setup
from auto_swarm_base import ROOT, STATE_DIR, ProviderError, iso_now, port_open, redact

GIB = 1024 ** 3
MIN_RAM = 14 * GIB  # the owner's rule for starting a model. No setting lowers it.
MIN_VRAM = 6 * GIB
LOG_DIR = STATE_DIR / "runtime"
MODELS_DIR = Path.home() / "models"
RUNTIMES: dict[str, dict[str, Any]] = {
    "qwen": {"name": "Qwen 3.5 9B", "port": 8081, "script": "Start-Qwen.ps1", "model": "Qwen3.5-9B", "file": MODELS_DIR / "Qwen3.5-9B" / "Qwen_Qwen3.5-9B-Q4_K_M.gguf",
             "context": 16384, "use": "Chooses desktop steps, and writes code and text when no cloud model can.", "wait": 240},
    "muse": {"name": "Muse Glimmer 30B", "port": 8082, "script": "Start-Muse.ps1", "model": "Muse-Glimmer-30B-KQuant-17GB-Q4_K_M", "file": MODELS_DIR / "Muse-Glimmer-30B" / "Muse-Glimmer-30B-KQuant-17GB-Q4_K_M.gguf",
             "context": 2048, "use": "Steers the desktop, one approved step at a time.", "wait": 600},
}
_LOCK = threading.RLock()
_RUNS: dict[str, dict[str, Any]] = {}  # id -> what this SWARM started: {proc, job, phase, error, started_at, checked}
_CPU: list[int] = []


def _of(rid: str) -> dict[str, Any]:
    """One of SWARM's own two, or a model file the owner added. That one gets a free port and its own key each time it starts."""
    if rid in RUNTIMES:
        return RUNTIMES[rid]
    m = local.get(rid)
    if not m or m["kind"] != "file":
        raise ValueError("That model is not in your list.")
    run = _RUNS.get(rid) or {}
    return {"name": m["name"], "port": run.get("port"), "key": run.get("key"), "script": None, "model": rid, "file": Path(m["path"]), "context": m.get("context") or 16384, "use": "A model file you added.", "wait": 600, "program": m["program"]}


def installed(rid: str) -> bool:
    """Its file is here and the owner lets SWARM use it."""
    return (rid not in RUNTIMES or setup.allowed(f"pc:{rid}")) and _of(rid)["file"].is_file()


def found() -> list[dict[str, str]]:
    """Models that are on this PC while the owner has not said yes to using them."""
    return [{"id": rid, "name": RUNTIMES[rid]["name"]} for rid in RUNTIMES if not installed(rid) and _of(rid)["file"].is_file()]


def files() -> list[str]:
    """Every model that SWARM can start."""
    return [*(rid for rid in RUNTIMES if installed(rid)), *(m["id"] for m in local.load()["models"] if m["kind"] == "file")]


class _Memory(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [(n, ctypes.c_uint64) for n in ("total", "free", "page_total", "page_free", "virtual", "virtual_free", "extended")]


def _ram() -> tuple[int | None, int | None]:
    if os.name != "nt":
        return None, None
    m = _Memory()
    m.length = ctypes.sizeof(m)
    return (m.free, m.total) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else (None, None)


def _vram() -> tuple[int | None, int | None]:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=8,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        free, total = (int(x) * 1024 ** 2 for x in out.splitlines()[0].split(","))
        return free, total
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None, None


def _cpu() -> float | None:
    """Percent busy since the last look; unknown on the first one."""
    if os.name != "nt":
        return None
    t = [ctypes.c_uint64() for _ in range(3)]
    if not ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(x) for x in t)):
        return None
    now = [x.value for x in t]
    before, _CPU[:] = list(_CPU), now
    if not before:
        return None
    idle, total = now[0] - before[0], (now[1] - before[1]) + (now[2] - before[2])  # kernel time includes idle time
    return round(100 * (1 - idle / total), 1) if total > 0 else None


def resources() -> dict[str, Any]:
    (ram, ram_all), (vram, vram_all) = _ram(), _vram()
    return {"ram_free": ram, "ram_total": ram_all, "vram_free": vram, "vram_total": vram_all, "cpu": _cpu(), "at": iso_now()}


def _get(port: int, path: str, timeout: float = 1.5, key: str | None = None) -> Any:
    return local.ask(f"http://127.0.0.1:{port}", path, timeout=timeout, key=key)  # loopback only


def _serving(rid: str) -> str:
    """What answers on the port: nothing, loading, the expected model, or something else."""
    r = _of(rid)
    if rid in RUNTIMES and not setup.allowed(f"pc:{rid}") or not r["port"] or not port_open(r["port"]):
        return "nothing"
    try:
        _get(r["port"], "/health")
        names = [str(m.get("id")) for m in (_get(r["port"], "/v1/models", key=r.get("key")) or {}).get("data") or []]
        return "model" if r["model"] in names else "other"
    except urllib.error.HTTPError as exc:
        return "loading" if exc.code == 503 else "other"
    except (OSError, ValueError, AttributeError):
        return "loading"


def _gate(res: dict[str, Any]) -> str | None:
    for key, need, what in (("ram_free", MIN_RAM, "memory"), ("vram_free", MIN_VRAM, "graphics memory")):
        if res[key] is None:
            return f"Free {what} could not be measured, so SWARM will not start a model."
        if res[key] < need:
            return f"{res[key] / GIB:.1f} GiB of {what} is free. Starting a model needs {need // GIB} GiB."
    return None


def why_not(rid: str, res: dict[str, Any] | None = None, serving: str | None = None) -> str | None:
    """Why this model cannot be started now, or None when it can."""
    r = _of(rid)
    if rid in RUNTIMES and not setup.allowed(f"pc:{rid}"):
        return "You have not allowed SWARM to use it yet."
    if not r["file"].is_file():
        return "The model file is not on this PC."
    if r["script"] and not (ROOT / "scripts" / r["script"]).is_file():
        return "Its start script is missing."
    if not r["script"] and not Path(r["program"]).is_file():
        return "The llama-server program is not there any more. Remove this model and add it again."
    serving = serving or _serving(rid)
    if serving != "nothing":
        return "It is already running." if serving == "model" else f"Another program uses port {r['port']}."
    with _LOCK:
        if _RUNS.get(rid, {}).get("phase") == "starting":
            return "It is already starting."
        other = next((o for o, run in _RUNS.items() if o != rid and run["phase"] in ("starting", "ready")), None)
    if other:
        return f"{_of(other)['name'] if other in RUNTIMES or local.get(other) else 'Another model'} is running. This PC has room for one at a time."
    return _gate(res or resources())


def state(rid: str, res: dict[str, Any] | None = None, serving: str | None = None) -> dict[str, Any]:
    r = _of(rid)
    serving = serving or _serving(rid)
    with _LOCK:
        run = dict(_RUNS.get(rid) or {})
    phase, error = run.get("phase"), run.get("error")
    if serving == "model":
        now = "starting" if phase == "starting" else "ready"
        if now == "ready":
            try:
                if any(s.get("is_processing") for s in _get(r["port"], "/slots", key=r.get("key")) or []):
                    now = "busy"
            except (OSError, ValueError, AttributeError):
                pass  # this build does not tell
    elif phase == "starting" or serving == "loading":
        now = "starting"
    elif not installed(rid):
        now = "not_installed"
    else:
        now = "failed" if phase == "failed" else "stopped"
    mine = phase in ("starting", "ready")
    reason = why_not(rid, res, serving)
    return {"id": rid, "name": r["name"], "port": r["port"], "use": r["use"], "state": now, "started_by": None if now in ("stopped", "failed", "not_installed") else "swarm" if mine else "you",
            "models": [r["model"]] if installed(rid) else [], "context_length": r["context"], "needs": {"ram": MIN_RAM, "vram": MIN_VRAM}, "can_start": reason is None, "why_not": reason,
            "can_stop": mine, "error": error, "started_at": run.get("started_at") if mine else None, "last_check": run.get("checked")}


def _ollama() -> dict[str, Any]:
    exe = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    row = {"id": "ollama", "name": "Ollama", "port": 11434, "use": "Runs models you pulled with Ollama.", "started_by": None, "models": [], "loaded": [], "context_length": None, "needs": None,
           "can_start": False, "why_not": "Start Ollama yourself. SWARM uses its models while it runs.", "can_stop": False, "error": None, "started_at": None, "last_check": None}
    if not setup.allowed("pc:ollama"):
        return {**row, "state": "not_installed", "why_not": "You have not allowed SWARM to use it yet."}
    if not port_open(11434):
        return {**row, "state": "stopped" if exe.is_file() else "not_installed"}
    try:
        names = [m["name"] for m in _get(11434, "/api/tags").get("models") or []]
        loaded = [m["name"] for m in _get(11434, "/api/ps").get("models") or []]
        return {**row, "state": "ready", "started_by": "you", "models": names, "loaded": loaded, "why_not": "It is already running."}
    except (OSError, ValueError, KeyError, AttributeError):
        return {**row, "state": "starting", "started_by": "you"}


def payload() -> dict[str, Any]:
    with ThreadPoolExecutor(4) as pool:  # a closed port takes a quarter second to answer, so ask all at once
        got, other = pool.submit(resources), pool.submit(_ollama)
        serving = dict(zip(RUNTIMES, pool.map(_serving, RUNTIMES)))
        res, ollama = got.result(), other.result()
    return {"runtimes": [*(state(rid, res, serving[rid]) for rid in RUNTIMES), ollama], "resources": res, "minimum": {"ram": MIN_RAM, "vram": MIN_VRAM}}


def check(rid: str, timeout: int = 120) -> dict[str, Any]:
    """Ask the model for a real answer. A process that listens is not yet a model that works."""
    r, began = _of(rid), time.monotonic()
    body = {"model": r["model"], "messages": [{"role": "user", "content": "Reply with the word ready."}], "max_tokens": 48, "temperature": 0}
    out: dict[str, Any] = {"ok": False, "at": iso_now(), "tokens": None, "error": None}
    try:
        data = local.ask(f"http://127.0.0.1:{r['port']}", "/v1/chat/completions", body, timeout, r.get("key"))
        said = data["choices"][0]["message"]
        out["ok"] = bool((said.get("content") or said.get("reasoning_content") or "").strip())
        out["tokens"] = (data.get("usage") or {}).get("completion_tokens")
        out["error"] = None if out["ok"] else "It answered with nothing."
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        out["error"] = redact(str(exc))[:200]
    out["seconds"] = round(time.monotonic() - began, 1)
    with _LOCK:
        if rid in _RUNS:
            _RUNS[rid]["checked"] = out
    return out


def _command(rid: str) -> list[str]:
    if rid not in RUNTIMES:
        r, see = _of(rid), local.eyes(_of(rid)["file"])
        return [r["program"], "-m", str(r["file"]), "--alias", rid, "--host", "127.0.0.1", "--port", str(r["port"]), "-c", str(r["context"]), "-np", "1", "--jinja", "--offline", *(["-mm", str(see)] if see else ["--no-mmproj"])]
    return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "scripts" / RUNTIMES[rid]["script"])]


def _said(log: Path) -> str:
    try:
        lines = [x.strip() for x in log.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
    except OSError:
        return ""
    known = next((x for x in lines if re.search(r"refusing|already in use|not found|not present|unavailable|error", x, re.I)), lines[-1] if lines else "")
    return redact(known)[:240]


def _end(run: dict[str, Any]) -> None:
    run["job"].close()  # ends the program and everything it started, and nothing else
    if os.name != "nt" and run["proc"].poll() is None:
        run["proc"].kill()
    try:
        run["proc"].wait(15)
    except subprocess.TimeoutExpired:
        pass


def _watch(rid: str, run: dict[str, Any], log: Path) -> None:
    deadline = time.monotonic() + _of(rid)["wait"]
    error = None
    while run["phase"] == "starting":
        if run["proc"].poll() is not None:
            error = _said(log) or f"It ended with code {run['proc'].returncode}."
            break
        if time.monotonic() > deadline:
            error = f"It was not ready after {_of(rid)['wait'] // 60} minutes."
            break
        if _serving(rid) == "model":
            answer = check(rid)
            if answer["ok"]:
                with _LOCK:
                    if run["phase"] == "starting":
                        run["phase"] = "ready"
                break
            error = f"It started but did not answer: {answer['error']}"
            break
        time.sleep(1)
    if error:
        _end(run)
        with _LOCK:
            if run["phase"] == "starting":
                run.update(phase="failed", error=error)
        return
    run["proc"].wait()  # notice when it ends by itself
    with _LOCK:
        if run["phase"] == "ready":
            run.update(phase="failed", error=_said(log) or "It stopped by itself.")
    run["job"].close()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start(rid: str) -> dict[str, Any]:
    """Start an installed model. The caller has the owner's permission; the memory rule applies regardless."""
    _of(rid)
    from auto_swarm_operator import JobObject  # its process group ends with SWARM
    with _LOCK:
        reason = why_not(rid)
        if reason:
            raise RuntimeError(reason)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = LOG_DIR / f"{rid}.log"
        env = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET|PASSWORD|^LLAMA_|^HF_", k, re.I)}
        own: dict[str, Any] = {}
        if rid not in RUNTIMES:  # the key keeps websites and other programs away from it, and is gone when the model stops
            own = {"port": _free_port(), "key": secrets.token_urlsafe(24)}
            env["LLAMA_API_KEY"] = own["key"]
            _RUNS[rid] = {"phase": "stopped", **own}
        with log.open("wb") as out:
            proc = subprocess.Popen(_command(rid), cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        job = JobObject(memory_mb=48 * 1024)
        job.add(proc)
        run = _RUNS[rid] = {"proc": proc, "job": job, "phase": "starting", "error": None, "started_at": iso_now(), "checked": None, **own}
        threading.Thread(target=_watch, args=(rid, run, log), daemon=True).start()
    return state(rid)


def stop(rid: str) -> dict[str, Any]:
    _of(rid)
    with _LOCK:
        run = _RUNS.get(rid)
        if not run or run["phase"] not in ("starting", "ready"):
            raise RuntimeError("SWARM did not start it, so it leaves it alone." if _serving(rid) != "nothing" else "It is not running.")
        run["phase"] = "stopped"
    _end(run)
    return state(rid)


def restart(rid: str) -> dict[str, Any]:
    stop(rid)
    end = time.monotonic() + 15
    while (port := _of(rid)["port"]) and port_open(port) and time.monotonic() < end:
        time.sleep(0.2)
    return start(rid)


def ensure(rid: str, cancel: threading.Event | None = None, on_wait: Callable[[str], None] | None = None) -> bool:
    """Have this model ready: use it when it runs, start it otherwise, and wait for its first real answer."""
    s = state(rid)
    if s["state"] in ("ready", "busy"):
        return True
    if s["state"] != "starting":
        start(rid)
    if on_wait:
        on_wait(f"Starting {_of(rid)['name']} on this PC.")
    end = time.monotonic() + _of(rid)["wait"] + 130
    while time.monotonic() < end and not (cancel and cancel.is_set()):
        s = state(rid)
        if s["state"] in ("ready", "busy"):
            return True
        if s["state"] in ("failed", "stopped"):
            raise RuntimeError(s["error"] or "It stopped before it was ready.")
        time.sleep(0.5)
    return False


# ---- Qwen as a model that missions can use

def ready(rid: str = "qwen") -> bool:
    if rid in RUNTIMES or (local.get(rid) or {}).get("kind") == "file":
        return _serving(rid) == "model" and _RUNS.get(rid, {}).get("phase") != "starting"
    m = local.get(rid)
    if not m:
        return False
    with _LOCK:
        at, was = _SEEN.get(rid, (0.0, False))
    if time.monotonic() - at > 4:  # asked many times while the models are put in order
        try:
            was = m["model"] in local.models_at(m["address"])
        except (OSError, ValueError):
            was = False
        with _LOCK:
            _SEEN[rid] = (time.monotonic(), was)
    return was


_SEEN: dict[str, tuple[float, bool]] = {}


def added() -> list[dict[str, Any]]:
    """The owner's own additions, as models that SWARM can choose."""
    return [{"provider": "pc", "model": m["id"], "key": f"pc:{m['id']}", "free_verified": True, "context_length": m.get("context"), "name": m["name"], "image": m.get("image"), "audio": m.get("audio")} for m in local.load()["models"]]


def first() -> dict[str, Any] | None:
    """The model on this PC that answers a quick message now."""
    return next((m for m in (*discover(), *added()) if ready("qwen" if m["provider"] == "local" else m["model"])), None)


def where(rid: str) -> dict[str, Any]:
    """Address, model name and key for one request to a model the owner added."""
    m = local.get(rid)
    if not m:
        raise ProviderError("unavailable", "That model is not in your list any more.", cooldown_seconds=0)
    if m["kind"] == "server":
        return {"account_id": f"pc:{rid}", "secret": None, "base_url": m["address"], "model": m["model"]}
    run = _RUNS.get(rid) or {}
    return {"account_id": f"pc:{rid}", "secret": run.get("key"), "base_url": f"http://127.0.0.1:{run.get('port')}", "model": rid}


def next_step(system: str, prompt: str, schema: dict[str, Any], timeout: int = 90) -> str:
    """One desktop step from Qwen as a JSON object. It thinks first: without that it is four times as fast, but skips steps."""
    if not ready():
        raise RuntimeError(f"{RUNTIMES['qwen']['name']} is not running on this PC.")
    body = {"model": RUNTIMES["qwen"]["model"], "messages": [{"role": "system", "content": system}, {"role": "user", "content": redact(prompt)}], "max_tokens": 1500, "temperature": 0,
            "response_format": {"type": "json_schema", "json_schema": {"name": "step", "schema": schema}}, "chat_template_kwargs": {"enable_thinking": True}}
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{RUNTIMES['qwen']['port']}/v1/chat/completions", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return str(json.loads(resp.read(2_000_000))["choices"][0]["message"].get("content") or "")
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"{RUNTIMES['qwen']['name']} did not answer: {redact(str(exc))[:160]}") from None


def answer(system: str, prompt: str, *, schema: dict[str, Any] | None = None, thinking: bool = False, room: int | None = None, timeout: int = 90, rid: str = "qwen", content: Any = None) -> dict[str, Any]:
    """An answer for the project chat. Without thinking a greeting takes a second or two. `content` is the message with pictures or sound in it."""
    own = rid not in RUNTIMES
    r = {"name": (local.get(rid) or {}).get("name") or "That model", "model": rid} if own else RUNTIMES[rid]
    if not ready(rid):
        raise ProviderError("unavailable", f"{r['name']} is not running on this PC.", cooldown_seconds=0)
    to = where(rid) if own else {"base_url": f"http://127.0.0.1:{r['port']}", "secret": None, "model": r["model"]}
    body: dict[str, Any] = {"model": to["model"], "messages": [{"role": "system", "content": system}, {"role": "user", "content": content or redact(prompt)}], "max_tokens": room or (4000 if thinking else 700), "temperature": 0.3,
                            "chat_template_kwargs": {"enable_thinking": thinking}}
    if schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}
    if own and local.get(rid)["kind"] == "server" and "11434" in to["base_url"]:
        body.pop("chat_template_kwargs")  # Ollama has its own word for it
        body["reasoning_effort"] = "medium" if thinking else "none"
    meta, began = {"provider": "pc" if own else "local", "model": r["model"]}, time.monotonic()
    try:
        data = local.ask(to["base_url"], "/v1/chat/completions", body, timeout, to["secret"])
        text = str(data["choices"][0]["message"].get("content") or "").strip()
        if not text:
            raise ValueError("it answered with nothing")
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        error = ProviderError("unavailable", f"{r['name']} did not answer: {redact(str(exc))[:160]}", cooldown_seconds=0)
        providers.record_request(meta, error=error, elapsed_ms=(time.monotonic() - began) * 1000)
        raise error from None
    out = {"text": text, "model": to["model"], "latency_ms": round((time.monotonic() - began) * 1000, 1), "usage": data.get("usage") or {}}
    providers.record_request(meta, response=out)
    return out


def discover() -> list[dict[str, Any]]:
    r = RUNTIMES["qwen"]
    if not installed("qwen"):
        return []
    return [{"provider": "local", "model": r["model"], "key": f"local:{r['model']}", "free_verified": True, "context_length": r["context"], "name": f"{r['name']} on this PC"}]


def call(model: str, messages: list[dict[str, str]], timeout: int, on_delta: Callable[[str], None] | None = None) -> dict[str, Any]:
    r = RUNTIMES["qwen"]
    if model != r["model"] or not ready():
        raise ProviderError("unavailable", f"{r['name']} is not running on this PC.", cooldown_seconds=0)
    return providers.call_openai_compatible("local", model, messages, timeout=max(timeout, 600), on_delta=on_delta)


def added_row(m: dict[str, Any]) -> dict[str, Any]:
    """One model of the owner's own list, for the screens."""
    row = {"id": m["id"], "name": m["name"], "kind": m["kind"], "address": m.get("address"), "path": m.get("path"), "program": m.get("program"), "model": m["model"], "size": None, "context_length": m.get("context"),
           "reads": {"text": True, "image": m.get("image"), "pdf": False, "audio": m.get("audio"), "video": False}, "can_start": False, "why_not": None, "can_stop": False, "can_remove": True, "started_by": None, "added_by": "you", "other_pc": bool(m.get("other_pc"))}
    if m["kind"] == "server":
        on = ready(m["id"])
        return {**row, "state": "ready" if on else "stopped", "why": None if on else f"Nothing with this model answers at {m['address']}. Start it in its own program."}
    path = Path(m["path"])
    if not path.is_file():
        return {**row, "state": "missing", "why": "The model file is not there any more."}
    s = state(m["id"])
    why = {"starting": "It is starting.", "failed": f"It did not start: {s['error']}", "stopped": "It is not running."}.get(s["state"])
    return {**row, "size": local.size_of(path), "state": s["state"], "why": why, "can_start": s["can_start"], "why_not": s["why_not"], "can_stop": s["can_stop"], "started_by": s["started_by"]}


def call_added(rid: str, messages: list[dict[str, Any]], timeout: int, on_delta: Callable[[str], None] | None = None) -> dict[str, Any]:
    if not ready(rid):
        raise ProviderError("unavailable", f"{(local.get(rid) or {}).get('name') or 'That model'} is not running.", cooldown_seconds=0)
    return providers.call_openai_compatible("pc", rid, messages, timeout=max(timeout, 600), on_delta=on_delta, cred=where(rid))
