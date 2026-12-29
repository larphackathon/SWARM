"""Check dashboard persistence across two disposable local server processes."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import store


class DashboardRestartTests(unittest.TestCase):
    def test_task_state_survives_dashboard_restart(self):
        sandbox = ROOT / ".agent-test-sandbox"
        sandbox.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=sandbox) as tmp, patch.object(store, "RUNTIME", Path(tmp) / "runtime"):
            record = store.create({"version": 1, "kind": "terminal", "goal": "Dashboard fixture",
                                   "actions": [{"type": "read", "path": "note.txt"}]})
            record["status"] = "cancelled"
            store.save(record)
            holdout_dir = store.RUNTIME / "opus-holdout-reports"
            holdout_dir.mkdir(parents=True, exist_ok=True)
            (holdout_dir / "fixture.json").write_text(json.dumps({
                "id": "fixture", "mode": "local-holdout", "status": "finished",
                "manifest": {"version": "fixture-v1"}, "summary": {"passed": 1, "total": 2}
            }), encoding="utf-8")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            code = ("import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
                    "from swarm_core import store,dashboard; store.RUNTIME=Path(sys.argv[2]); "
                    "dashboard.serve(int(sys.argv[3]))")
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for _ in range(2):
                child = subprocess.Popen([sys.executable, "-c", code, str(ROOT / "scripts"),
                                          str(store.RUNTIME), str(port)], stdout=subprocess.DEVNULL,
                                         stderr=subprocess.PIPE, text=True)
                try:
                    deadline = time.monotonic() + 20
                    while True:
                        try:
                            with opener.open(f"http://127.0.0.1:{port}/api/snapshot", timeout=5) as response:
                                snapshot = json.load(response)
                            break
                        except (OSError, urllib.error.URLError):
                            if child.poll() is not None or time.monotonic() >= deadline:
                                self.fail("Dashboard did not start within the test deadline.")
                            time.sleep(.1)
                    tasks = [t for t in snapshot["tasks"] if t["id"] == record["id"]]
                    holdout = next(h for h in snapshot["qwen_qualification"]["holdouts"] if h["id"] == "fixture")
                    self.assertEqual(holdout["dataset_version"], "fixture-v1")
                    self.assertEqual(len(tasks), 1)
                    self.assertEqual((tasks[0]["status"], tasks[0]["record_version"]), ("cancelled", 2))
                    handoff = next(h for h in snapshot["handoffs"] if h["task_id"] == record["id"])
                    with opener.open(f"http://127.0.0.1:{port}/api/handoffs/{handoff['id']}", timeout=2) as response:
                        detail = json.load(response)
                    self.assertEqual(detail["revision"], handoff["revision"])
                    self.assertIn("Dashboard fixture", detail["body"])
                finally:
                    child.terminate()
                    child.communicate(timeout=10)
