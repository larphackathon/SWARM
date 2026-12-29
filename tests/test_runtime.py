"""Starting, checking and stopping a model on this PC. The model here is a small stand-in server; no real model is started."""
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tests.apart import apart  # noqa: E402
import auto_swarm as engine  # noqa: E402
import auto_swarm_autonomy as autonomy  # noqa: E402
import auto_swarm_base as base  # noqa: E402
import auto_swarm_operator as desktop  # noqa: E402
import auto_swarm_providers as providers  # noqa: E402
import auto_swarm_runtime as runtime  # noqa: E402
from tests import test_mission  # noqa: E402

SERVER = '''import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
port, mode = int(sys.argv[1]), sys.argv[2]
if mode == "fails": print("GPU free memory is unknown. Refusing to launch."); sys.exit(1)
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, data, code=200):
        body = json.dumps(data).encode(); self.send_response(code); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        self.out({"/health": {"status": "ok"}, "/v1/models": {"data": [{"id": "M"}]}, "/slots": [{"is_processing": False}]}.get(self.path, {}))
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.out({"model": "M", "choices": [{"message": {"content": "" if mode == "mute" else "ready"}, "finish_reason": "stop"}], "usage": {"completion_tokens": 1}})
ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
'''
ROOM = {"ram_free": 15 * runtime.GIB, "ram_total": 24 * runtime.GIB, "vram_free": 7 * runtime.GIB, "vram_total": 8 * runtime.GIB, "cpu": 1.0, "at": None}


class RuntimeBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        apart(self, root)
        (root / "server.py").write_text(SERVER)
        (root / "model.gguf").write_text("x")
        self.mode, self.room = "ok", dict(ROOM)
        fake = {k: {**v, "port": self.port, "model": "M", "file": root / "model.gguf", "wait": 20} for k, v in runtime.RUNTIMES.items()}
        fake["muse"]["port"] = self.port + 1 if self.port < 65000 else self.port - 1
        for target, name, value in ((runtime, "RUNTIMES", fake), (runtime, "_RUNS", {}), (runtime, "LOG_DIR", root / "logs"), (runtime, "resources", lambda: self.room),
                                    (runtime, "_command", lambda rid: [sys.executable, "-u", str(root / "server.py"), str(fake[rid]["port"]), self.mode]),
                                    (autonomy, "SETTINGS_FILE", root / "autonomy.json"), (providers, "LEDGER_FILE", root / "requests.jsonl"),
                                    (desktop, "POLICY_FILE", root / "policy.json"), (desktop, "AUDIT_FILE", root / "audit.jsonl")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: [runtime._end(r) for r in runtime._RUNS.values()])


class RuntimeTests(RuntimeBase):
    def until(self, want, rid="qwen"):
        end = time.monotonic() + 20
        while time.monotonic() < end:
            s = runtime.state(rid)
            if s["state"] == want:
                return s
            time.sleep(0.1)
        self.fail(f"still {s}")

    def test_the_owner_limits_are_exact(self):
        self.assertEqual((runtime.MIN_RAM, runtime.MIN_VRAM), (14 * 1024 ** 3, 6 * 1024 ** 3))
        for key, value in (("ram_free", 14 * runtime.GIB - 1), ("vram_free", 6 * runtime.GIB - 1), ("ram_free", None), ("vram_free", None)):
            self.room = {**ROOM, key: value}
            with self.assertRaises(RuntimeError):
                runtime.start("qwen")
        self.assertEqual(runtime._RUNS, {})
        self.room = {**ROOM, "ram_free": 14 * runtime.GIB, "vram_free": 6 * runtime.GIB}
        self.assertIsNone(runtime.why_not("qwen"))

    def test_start_check_use_and_stop(self):
        self.assertEqual(runtime.start("qwen")["state"], "starting")
        with self.assertRaisesRegex(RuntimeError, "already"):
            runtime.start("qwen")
        s = self.until("ready")
        self.assertEqual((s["started_by"], s["last_check"]["ok"], s["can_stop"]), ("swarm", True, True))
        with self.assertRaisesRegex(RuntimeError, "one at a time"):
            runtime.start("muse")
        self.assertTrue(runtime.ready())
        runtime.stop("qwen")
        self.assertEqual(self.until("stopped")["started_by"], None)

    def test_a_failed_start_says_why_and_can_be_repeated(self):
        self.mode = "fails"
        runtime.start("qwen")
        self.assertIn("Refusing to launch", self.until("failed")["error"])
        self.mode = "mute"
        runtime.start("qwen")
        self.assertIn("did not answer", self.until("failed")["error"])
        self.mode = "ok"
        self.assertTrue(runtime.ensure("qwen"))

    def test_a_model_that_dies_is_noticed(self):
        runtime.ensure("qwen")
        runtime._RUNS["qwen"]["proc"].kill()
        self.assertEqual(self.until("failed")["can_start"], True)

    def test_somebody_elses_model_is_used_and_never_stopped(self):
        import subprocess
        proc = subprocess.Popen(runtime._command("qwen"))
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        self.assertEqual(self.until("ready")["started_by"], "you")
        self.assertTrue(runtime.ensure("qwen"))
        for act in (runtime.stop, runtime.restart, runtime.start):
            with self.assertRaises(RuntimeError):
                act("qwen")
        self.assertIsNone(proc.poll())

    def test_a_model_may_not_ask_for_a_start(self):
        for role in ("muse", "operator"):
            self.assertEqual(desktop.Operator().request("start_local_model", {"id": "qwen"}, requester={"role": role})["status"], "blocked")
        self.assertEqual(runtime._RUNS, {})


class MissionRuntimeTests(test_mission.MissionTests):
    """What a mission does when no cloud model is left, on the mission test bench."""

    setUpBench = test_mission.MissionTests.setUp

    def setUp(self):
        self.setUpBench()
        RuntimeBase.setUp(self)
        for key in list(self.state["models"]):  # every cloud model rests for an hour
            engine.set_cooldown(self.state, key, 3600, "rate_limited")
        p = mock.patch.object(engine, "provider_availability", lambda: {"p": True, "local": runtime.ready()})
        p.start()
        self.addCleanup(p.stop)

    def go(self, mode, answer=None):
        autonomy.save({"local_start": mode})
        m = self.build(self.script())
        m.runtime, m.operator = runtime, desktop.Operator()
        if answer is not None:
            def owner():
                end = time.monotonic() + 20
                while time.monotonic() < end and not m.operator.pending:
                    time.sleep(0.05)
                m.operator.decide(next(iter(m.operator.pending)), answer)
            threading.Thread(target=owner, daemon=True).start()
        return m.run()

    def test_starts_by_itself_when_allowed(self):
        r = self.go("auto")
        self.assertEqual({a["model"] for a in r["attempts"]}, {"M"}, r["summary"])

    def test_asks_first(self):
        r = self.go("ask", True)
        self.assertEqual({a["model"] for a in r["attempts"]}, {"M"}, [e["message"] for e in r["events"]])
        self.assertTrue(any(e["type"] == "approval_requested" for e in r["events"]))

    def test_a_no_or_off_starts_nothing(self):
        for mode, answer in (("ask", False), ("off", None)):
            r = self.go(mode, answer)
            self.assertEqual((r["status"], runtime._RUNS), ("blocked", {}))

    def test_too_little_memory_is_reported_and_nothing_starts(self):
        self.room["ram_free"] = 8 * runtime.GIB
        r = self.go("auto")
        self.assertEqual((r["status"], runtime._RUNS), ("blocked", {}))
        self.assertTrue(any("needs 14 GiB" in e["message"] for e in r["events"]))


for _name in [n for n in dir(test_mission.MissionTests) if n.startswith("test_")]:
    setattr(MissionRuntimeTests, _name, None)

if __name__ == "__main__":
    unittest.main()


class ManualByDefaultTests(unittest.TestCase):
    def test_a_mission_never_starts_a_local_model_unless_the_owner_turns_it_on(self):
        self.assertEqual(autonomy.FEATURES["local_start"][-1], "off")
