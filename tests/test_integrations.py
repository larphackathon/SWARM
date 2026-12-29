import io
from contextlib import closing
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import swarm_claude_bridge as claude_bridge
from swarm_core import continuity, dashboard, openrouter, providers, quota, specialists, store, workflow, rollback


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".agent-test-sandbox").mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / ".agent-test-sandbox")
        self.addCleanup(self.tmp.cleanup)
        self.patch = patch.object(store, "RUNTIME", Path(self.tmp.name))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_bridge_accepts_only_structured_output(self):
        self.assertEqual(claude_bridge.parse_answer('```json\n{"content":"hello","tool_calls":[]}\n```')["content"], "hello")
        for value in ("plain response", '{"content":"hello"}', '{"content":"hello","tool_calls":[],"extra":1}'):
            with self.assertRaises(claude_bridge.BridgeFailure):
                claude_bridge.parse_answer(value)

    def test_bridge_errors_do_not_echo_sensitive_output(self):
        error = claude_bridge.cli_error("rate limit private output")
        self.assertEqual(error.status, 429)
        self.assertNotIn("private output", str(error))
        self.assertEqual(claude_bridge.cli_error("budget exceeded").status, 402)

    def test_free_only_rejects_paid_and_missing_routes(self):
        routes = {"paid": {"enabled": True, "verified": True, "roles": ["specialist"], "capabilities": ["coding"]}}
        with self.assertRaises(ValueError):
            providers.select(routes, "specialist", ["coding"], free_only=True)
        with self.assertRaises(PermissionError):
            openrouter.complete("vendor/paid", "synthetic")

    def test_openrouter_sends_zero_price_limits(self):
        response = {"model": "qwen/qwen3-coder:free", "choices": [{"finish_reason": "stop", "message": {"content": "ok"}}],
                    "usage": {"cost": 0, "prompt_tokens": 2, "completion_tokens": 1}}
        class Opener:
            def open(self, request, timeout):
                self.body = json.loads(request.data)
                return io.BytesIO(json.dumps(response).encode())
        opener = Opener()
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "synthetic"}), \
             patch.object(openrouter.urllib.request, "build_opener", return_value=opener):
            result = openrouter.complete("qwen/qwen3-coder:free", "synthetic")
        self.assertEqual(result["text"], "ok")
        self.assertEqual(opener.body["provider"]["max_price"], {"prompt": 0, "completion": 0, "request": 0})
        self.assertFalse(opener.body["provider"]["allow_fallbacks"])

    def test_crash_rolls_back_uncommitted_checkpoint(self):
        with closing(continuity.connect()) as db, db:
            db.execute("INSERT INTO project_versions(at,body) VALUES ('now','{}')")
        code = ("import sqlite3,os,sys; c=sqlite3.connect(sys.argv[1]); "
                "c.execute('BEGIN IMMEDIATE'); c.execute(\"INSERT INTO project_versions(at,body) VALUES ('later','{}')\"); os._exit(7)")
        result = subprocess.run([sys.executable, "-c", code, str(Path(self.tmp.name) / "continuity.sqlite3")])
        self.assertEqual(result.returncode, 7)
        with closing(continuity.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM project_versions").fetchone()[0], 1)

    def test_project_handoff_and_resume(self):
        data = {"objective": "Test", "architecture": "Local", "active_assignment": "None",
                "completed": ["Baseline"], "outstanding": ["Review"], "decisions": [],
                "constraints": ["Owner approval"], "files": [], "evidence": [], "next_action": "Review tests"}
        result = continuity.project_checkpoint(data)
        self.assertTrue(Path(result["path"]).exists())
        self.assertEqual(continuity.project_latest()["checkpoint"]["next_action"], "Review tests")
        task = store.create({"version": 1, "kind": "terminal", "goal": "Inspect", "actions": [{"type": "list", "path": "."}]})
        self.assertFalse(continuity.resume(task["id"])["automatic_replay"])

    def test_supervised_rollback_and_dependencies(self):
        path = Path(self.tmp.name) / "example.txt"
        path.write_text("before", encoding="utf-8")
        import hashlib
        rel = path.relative_to(ROOT).as_posix()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        plan = {"version": 1, "kind": "terminal", "goal": "Update test",
                "actions": [{"type": "write", "path": rel, "content": "after", "expected_sha256": digest}]}
        def approve(record):
            with patch.object(workflow.sys.stdin, "isatty", return_value=True), \
                 patch.object(workflow.sys.stdout, "isatty", return_value=True), \
                 patch("builtins.input", return_value="APPROVE " + record["sha256"]):
                workflow.approve(record["id"])
        first = workflow.submit(plan)
        second = workflow.submit({"version": 1, "kind": "terminal", "goal": "Inspect after review",
                                  "dependencies": [first["id"]], "actions": [{"type": "read", "path": rel}]})
        approve(second)
        with self.assertRaises(PermissionError):
            workflow.execute(second["id"])
        approve(first)
        self.assertEqual(workflow.execute(first["id"])["status"], "succeeded")
        workflow.review(first["id"], "accept", "Verified test content")
        self.assertEqual(workflow.execute(second["id"])["status"], "succeeded")
        restore, created = rollback.proposal(first["id"])
        self.assertEqual(created, [])
        third = workflow.submit(restore, parent_id=first["id"])
        approve(third)
        self.assertEqual(workflow.execute(third["id"])["status"], "succeeded")
        self.assertEqual(path.read_text(encoding="utf-8"), "before")

    def test_synthetic_quota_handoff_to_qualified_fallback(self):
        needed = ["coding", "role-database"]
        answers = [answer for _, answer in specialists.CORE_CASES["database"]]
        routes = {name: {"enabled": True, "verified": True, "roles": ["specialist"], "model": name + "-v1",
                         "capabilities": needed, "ratings": {"quality": score},
                         "qualification_evidence": {"role-database": "fixture"},
                         "specialist_evaluations": {"database": {
                             "provider": name, "model": name + "-v1", "observed_models": [name + "-v1"],
                             "benchmark_sha256": specialists.fingerprint("database"), "case_count": len(answers),
                             "at": store.now(), "elapsed_ms": 1,
                             "score": specialists.score_answers("database", answers)}}}
                  for name, score in (("first", 5), ("second", 4))}
        self.assertEqual(providers.rank(routes, "specialist", needed), ["first", "second"])
        task = store.create({"version": 1, "kind": "cloud", "goal": "Synthetic work",
                             "provider": "first", "capabilities": needed, "prompt": "Synthetic"})
        quota.observe("first", {"window": "weekly", "remaining_percent": 5})
        self.assertEqual(providers.select(routes, "specialist", needed), "second")
        resume = continuity.resume(task["id"])
        self.assertEqual(resume["task_id"], task["id"])
        self.assertFalse(resume["automatic_replay"])

    def test_generic_coding_only_routes_do_not_rank_as_specialists(self):
        routes = {name: {"enabled": True, "verified": True, "roles": ["specialist"],
                         "capabilities": ["coding"], "ratings": {"quality": score}}
                  for name, score in (("first", 5), ("second", 4))}
        with self.assertRaises(ValueError):
            providers.rank(routes, "specialist", ["coding"])
        with self.assertRaises(ValueError):
            providers.select(routes, "specialist", ["coding"])

    def test_dashboard_http_without_listening_port(self):
        class Server:
            server_port = 8766
        def exchange(host, path):
            client, server = socket.socketpair()
            def handle():
                with server:
                    dashboard.Handler(server, ("local", 0), Server())
            thread = threading.Thread(target=handle)
            thread.start()
            client.sendall(f"GET {path} HTTP/1.0\r\nHost: {host}\r\n\r\n".encode())
            chunks = []
            while True:
                chunk = client.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
            client.close()
            thread.join(timeout=5)
            server.close()
            return b"".join(chunks)
        self.assertIn(b"200 OK", exchange("127.0.0.1:8766", "/"))
        self.assertIn(b"403", exchange("attacker.invalid", "/"))
        self.assertIn(b"404", exchange("127.0.0.1:8766", "/unknown"))
