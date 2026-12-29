"""Read-only local dashboard. Collection never invokes model inference."""
from contextlib import closing
import ctypes
from ctypes import Structure, byref, c_ulong, c_ulonglong
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import threading
import time
from urllib.parse import urlsplit

from . import accounts, bridge, continuity, health, quota, specialists, store
from .providers import registry

ASSETS = Path(__file__).parent / "dashboard_assets"
_cache = None
_guard = threading.Lock()
_cpu = None


def cached_resources():
    with _guard:
        if not _cache:
            return {"cpu_percent": None, "ram_percent": None, "gpu_percent": None, "vram_used_mb": None,
                    "qwen": "unavailable", "updated_at": None, "stale": True}
        return {**_cache[1], "stale": time.monotonic() - _cache[0] > 180}


def collect_until_stopped(stop, interval):
    while not stop.is_set():
        try:
            resources(interval)
        except Exception:
            pass  # Preserve the last observation; it will become stale.
        stop.wait(interval)


def resources(ttl=60):
    global _cache, _cpu
    with _guard:
        now = time.monotonic()
        if _cache and now - _cache[0] < ttl:
            return _cache[1]
        result = {"cpu_percent": None, "ram_percent": None, "ram_total_bytes": None,
                  "gpu_percent": None, "vram_used_mb": None, "vram_total_mb": None,
                  "qwen": "offline or unavailable", "source": "local", "updated_at": store.now()}
        if os.name == "nt":
            class Memory(Structure):
                _fields_ = [("length", c_ulong), ("load", c_ulong)] + [(n, c_ulonglong) for n in
                    ("total_phys", "avail_phys", "total_page", "avail_page", "total_virtual", "avail_virtual", "extended")]
            class FileTime(Structure):
                _fields_ = [("low", c_ulong), ("high", c_ulong)]
            try:
                mem = Memory()
                mem.length = __import__("ctypes").sizeof(mem)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(byref(mem)):
                    result.update(ram_percent=mem.load, ram_total_bytes=mem.total_phys)
                idle, kernel, user = FileTime(), FileTime(), FileTime()
                if ctypes.windll.kernel32.GetSystemTimes(byref(idle), byref(kernel), byref(user)):
                    number = lambda ft: (ft.high << 32) | ft.low
                    sample = (number(idle), number(kernel) + number(user))
                    if _cpu and sample[1] > _cpu[1]:
                        result["cpu_percent"] = round(100 * (1 - (sample[0] - _cpu[0]) / (sample[1] - _cpu[1])), 1)
                    _cpu = sample
            except (OSError, AttributeError):
                pass
        try:
            import shutil
            command = shutil.which("nvidia-smi")
            if command:
                p = subprocess.run([command, "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
                                   capture_output=True, text=True, timeout=2, check=True)
                values = [float(x.strip()) for x in p.stdout.splitlines()[0].split(",")]
                if len(values) == 3:
                    result.update(gpu_percent=values[0], vram_used_mb=values[1], vram_total_mb=values[2])
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            pass
        try:
            models = bridge.local_request("/v1/models").get("data", [])
            result["qwen"] = "available" if any(isinstance(m, dict) and m.get("id") == bridge.MODEL for m in models) else "model not loaded"
            result["qwen_models"] = [m.get("id") for m in models if isinstance(m, dict)]
        except RuntimeError:
            pass
        _cache = (now, result)
        return result


def snapshot():
    from . import local_qualification
    routes = registry()
    providers = []
    from . import muse as muse_runtime
    muse_status = muse_runtime.status() if any(r.get("runtime") == "local-muse" for r in routes.values()) else None
    requests = quota.requests()
    for name, route in routes.items():
        observed = [r for r in requests if r["provider"] == name]
        recent = observed[-50:]
        providers.append({"id": name, "model": route["model"], "enabled": route.get("enabled", False),
                          "verified": route.get("verified", False), "quota": quota.windows(name),
                          "observed_models": sorted({model for row in recent if row.get("success")
                              for model in row.get("models", []) if isinstance(model, str)}),
                          "authentication": "unknown",
                          "recorded_requests": len(observed), "last_success": next((r["at"] for r in reversed(observed) if r["success"]), None),
                          "errors": sum(not r["success"] for r in observed),
                          "success_percent": round(100 * sum(r["success"] for r in recent) / len(recent), 1) if recent else None,
                          "sample_size": len(recent), "health": health.summarize(observed),
                          "quota_schedule": quota.scheduling_state(name),
                          "runtime_status": muse_status if name == "muse" else None})
    with closing(continuity.connect()) as db:
        tasks = [json.loads(row[0]) for row in db.execute("SELECT body FROM snapshots s WHERE revision=(SELECT MAX(revision) FROM snapshots WHERE task_id=s.task_id) ORDER BY at DESC")]
        handoffs = [{"id": r[0], "task_id": r[1], "revision": r[2], "at": r[3], "characters": r[4]} for r in
                    db.execute("SELECT id,task_id,revision,at,length(body) FROM handoffs ORDER BY id DESC LIMIT 100")]
    holdouts = []
    for path in (p for directory in ("holdout-reports", "opus-holdout-reports")
                 for p in (store.RUNTIME / directory).glob("*.json")):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            if report.get("mode") == "local-holdout":
                holdouts.append({**{k: report.get(k) for k in ("id", "at", "status", "configured_model",
                      "observed_models", "elapsed_ms", "summary", "routing_eligible")},
                      "dataset_version": (report.get("manifest") or {}).get("version")})
        except (OSError, ValueError, AttributeError):
            continue
    counts = {}
    for task in tasks:
        state = task.get("status", "unknown")
        counts[state] = counts.get(state, 0) + 1
    routes_by_role = [{"role": role, "eligible": specialists.candidates(role, routes)} for role in specialists.ROLES]
    for provider in providers:
        provider["eligible_roles"] = [r["role"] for r in routes_by_role if provider["id"] in r["eligible"]]
    return {"schema_version": 1, "updated_at": store.now(), "task_counts": counts,
              "providers": providers, "tasks": tasks, "handoffs": handoffs,
              "resources": cached_resources(), "requests": requests[-200:],
              "qwen_qualification": {"configured_model": bridge.MODEL, "history": local_qualification.history(),
                                     "development_history": local_qualification.history(mode="local-development"),
                                     "holdouts": sorted(holdouts, key=lambda h: str(h.get("at", "")), reverse=True)[:10],
                                     "python_eligible": "qwen" in specialists.candidates("python", routes)},
            "specialist_routes": routes_by_role,
            "accounts": accounts.configured().inspect(), "account_events": accounts.events(),
            "history": {period: quota.aggregates(requests, period)[-200:] for period in ("daily", "weekly", "monthly")},
            "mode": "local read-only"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        host = self.headers.get("Host", "")
        if host not in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"):
            self.send_error(403)
            return
        path = urlsplit(self.path).path
        try:
            if path == "/api/snapshot":
                body, kind = json.dumps(snapshot(), ensure_ascii=False).encode(), "application/json; charset=utf-8"
            elif path.startswith("/api/handoffs/"):
                suffix = path.removeprefix("/api/handoffs/")
                detail = continuity.handoff_detail(int(suffix)) if suffix.isdecimal() and len(suffix) <= 15 else None
                if detail is None:
                    self.send_error(404)
                    return
                body, kind = json.dumps(detail, ensure_ascii=False).encode(), "application/json; charset=utf-8"
            elif path in ("/", "/app.js", "/style.css"):
                name, kind = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                              "/style.css": ("style.css", "text/css")}[path]
                body = (ASSETS / name).read_bytes()
            else:
                self.send_error(404)
                return
        except (OSError, ValueError, KeyError):
            self.send_error(503, "Local data unavailable")
            return
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)


def serve(port=8766, poll_seconds=60):
    if not 1024 <= port <= 65535:
        raise ValueError("Choose a port between 1024 and 65535.")
    if not 15 <= poll_seconds <= 3600:
        raise ValueError("Polling interval must be between 15 and 3600 seconds.")
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        stop = threading.Event()
        worker = threading.Thread(target=collect_until_stopped, args=(stop, poll_seconds), daemon=True)
        worker.start()
        print(f"SWARM dashboard: http://127.0.0.1:{port} (Ctrl+C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            worker.join(timeout=6)
