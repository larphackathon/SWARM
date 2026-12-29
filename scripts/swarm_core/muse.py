"""Bounded loopback-only client for the unqualified Muse local model."""
import json
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid

from .contracts import MAX_TEXT
from . import store

ENDPOINT = "http://127.0.0.1:8082"
MODEL = "Muse-Glimmer-30B-KQuant-17GB-Q4_K_M"
MAX_RESPONSE_BYTES = 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def request(path, payload=None, timeout=3):
    if path not in ("/health", "/v1/models", "/v1/chat/completions"):
        raise ValueError("Unsupported Muse endpoint.")
    if not 0 < timeout <= 180:
        raise ValueError("Invalid Muse timeout.")
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(ENDPOINT + path, data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with _OPENER.open(req, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise RuntimeError("Muse response exceeded the size limit.")
            return json.loads(raw)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise RuntimeError("Muse request failed or returned invalid JSON.") from exc


def status():
    """Observe health and model identity, without inference or startup."""
    result = {"provider": "muse", "endpoint": ENDPOINT, "configured_model": MODEL,
              "availability": "unavailable", "health": "offline", "reported_models": [],
              "identity_verified": False, "provider_enabled": False, "route_state": "disabled",
              "qualification": "unqualified", "qualified": False, "routing_enabled": False}
    try:
        health = request("/health", timeout=2)
        models = request("/v1/models", timeout=2)
        rows = models.get("data") if isinstance(models, dict) else None
        ids = [row.get("id") for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)] \
            if isinstance(rows, list) else []
        result.update(availability="available",
                      health=(health.get("status", "online") if isinstance(health, dict) else "online"),
                      reported_models=ids, identity_verified=MODEL in ids)
        if not result["identity_verified"]:
            result["health"] = "identity-mismatch"
    except (RuntimeError, ValueError, TypeError):
        pass
    return result


def conversation_context(history, message):
    """Bound conversation state to three recent user/assistant exchanges."""
    if not isinstance(message, str) or not 1 <= len(message.strip()) <= 2000:
        raise ValueError("Muse messages must contain 1 to 2000 characters.")
    if not isinstance(history, list) or any(not isinstance(row, dict) or
            set(row) != {"role", "content"} or row["role"] not in ("user", "assistant") or
            not isinstance(row["content"], str) for row in history):
        raise ValueError("Invalid Muse conversation history.")
    turns = (history + [{"role": "user", "content": message.strip()}])[-6:]
    text = "\n".join(("User" if row["role"] == "user" else "Muse") + ": " + row["content"]
                     for row in turns)
    if len(text) > 10000:
        text = text[-10000:]
    return text


def complete(prompt, timeout=90, max_tokens=128, system_prompt=None):
    if not isinstance(prompt, str) or not 1 <= len(prompt) <= MAX_TEXT:
        raise ValueError("Invalid Muse prompt.")
    if not 1 <= timeout <= 180 or type(max_tokens) is not int or not 1 <= max_tokens <= 512:
        raise ValueError("Invalid Muse completion limits.")
    messages = [{"role": "user", "content": prompt}]
    if system_prompt:
        if not isinstance(system_prompt, str) or len(system_prompt) > 4000:
            raise ValueError("Invalid Muse system prompt.")
        messages.insert(0, {"role": "system", "content": system_prompt})
    started = time.monotonic()
    response = request("/v1/chat/completions", {"model": MODEL, "temperature": 0,
        "max_tokens": max_tokens, "messages": messages}, timeout=timeout)
    try:
        model = response["model"]
        content = response["choices"][0]["message"]["content"]
        if model != MODEL or not isinstance(content, str) or not content.strip():
            raise ValueError
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise RuntimeError("Muse completion has invalid content or model identity.") from exc
    return {"text": content, "models": [model],
            "elapsed_ms": round((time.monotonic() - started) * 1000)}


def resource_snapshot():
    """Return observed host RAM and NVIDIA VRAM, or null for unavailable data."""
    result = {"ram_available_bytes": None, "ram_load_percent": None,
              "gpu_name": None, "vram_used_mb": None, "vram_free_mb": None,
              "vram_total_mb": None}
    if __import__("os").name == "nt":
        try:
            import ctypes
            from ctypes import Structure, byref, c_ulong, c_ulonglong
            class Memory(Structure):
                _fields_ = [("length", c_ulong), ("load", c_ulong),
                    ("total_phys", c_ulonglong), ("avail_phys", c_ulonglong),
                    ("total_page", c_ulonglong), ("avail_page", c_ulonglong),
                    ("total_virtual", c_ulonglong), ("avail_virtual", c_ulonglong),
                    ("extended", c_ulonglong)]
            memory = Memory()
            memory.length = ctypes.sizeof(memory)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(byref(memory)):
                result.update(ram_available_bytes=memory.avail_phys,
                              ram_load_percent=memory.load)
        except (OSError, AttributeError, ValueError):
            pass
    tool = shutil.which("nvidia-smi")
    if tool:
        try:
            proc = subprocess.run([tool, "--query-gpu=name,memory.used,memory.free,memory.total",
                "--format=csv,noheader,nounits"], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=3, check=True)
            fields = [part.strip() for part in proc.stdout.splitlines()[0].split(",")]
            if len(fields) == 4:
                result.update(gpu_name=fields[0], vram_used_mb=int(fields[1]),
                    vram_free_mb=int(fields[2]), vram_total_mb=int(fields[3]))
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            pass
    return result


def reliability(prompts):
    """Run bounded sequential requests against an already-running server only."""
    if (not isinstance(prompts, list) or not prompts or len(prompts) > 5 or
            not all(isinstance(item, dict) and set(item) == {"prompt", "expected"}
                    and isinstance(item["prompt"], str) and isinstance(item["expected"], str)
                    for item in prompts)):
        raise ValueError("Reliability checks accept one to five prompt/expected-answer cases.")
    before = status()
    resources_before = resource_snapshot()
    if not before["identity_verified"]:
        return _save_reliability({"status": "blocked", "reason": "Muse is offline or model identity is unverified.",
                "before": before, "resources_before": resources_before, "cases": []})
    cases = []
    for item in prompts:
        started = time.monotonic()
        try:
            result = complete(item["prompt"], timeout=90, max_tokens=64)
            normalized = result["text"].strip().strip(". `\"'\n\t").casefold()
            correct = normalized == item["expected"].strip().casefold()
            cases.append({"success": True, "correct": correct, "latency_ms": result["elapsed_ms"],
                          "model": result["models"][0], "response_chars": len(result["text"]),
                          "resources_after_request": resource_snapshot()})
            _record_request(result["models"], result["elapsed_ms"], correct)
        except (RuntimeError, ValueError) as exc:
            elapsed_ms = round((time.monotonic() - started) * 1000)
            cases.append({"success": False, "latency_ms": elapsed_ms, "error": str(exc)})
            _record_request([], elapsed_ms, False)
    after = status()
    return _save_reliability({"status": "complete" if all(x["success"] and x.get("correct") is True for x in cases)
            and after["identity_verified"] else "failed",
            "before": before, "resources_before": resources_before, "cases": cases,
            "after": after, "resources_after": resource_snapshot()})


def _record_request(models, elapsed_ms, success):
    import sqlite3
    try:
        from . import quota
        quota.record_request("muse", models, elapsed_ms, success)
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        pass


def _save_reliability(result):
    result = {"id": uuid.uuid4().hex, "at": store.now(), "provider": "muse", **result}
    path = store.RUNTIME / "muse-reliability" / (result["id"] + ".json")
    result["evidence_path"] = path.relative_to(store.RUNTIME).as_posix()
    store.atomic_json(path, result)
    return result
