import sys
from contextlib import closing
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import remote


class RemoteTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".agent-test-sandbox").mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / ".agent-test-sandbox")
        self.addCleanup(self.tmp.cleanup)
        self.relay = remote.RelayStore(Path(self.tmp.name) / "relay.sqlite3")
        self.agent = self.relay.initialize()

    def pair(self, scopes):
        code = self.relay.pair_code(self.agent, scopes)
        return self.relay.pair(code)

    def request(self, action="execute"):
        return {"client_id": uuid.uuid4().hex, "action": action,
                "task_id": None if action == "stop" else "a" * 32,
                "sha256": None if action == "stop" else "b" * 64}

    def test_pair_once_and_scope(self):
        code = self.relay.pair_code(self.agent, ["view"])
        device = self.relay.pair(code)
        with self.assertRaises(PermissionError):
            self.relay.pair(code)
        self.relay.status(device["token"])
        with self.assertRaises(PermissionError):
            self.relay.enqueue(device["token"], self.request())

    def test_no_scope_escalation(self):
        device = self.pair(["view", "manage"])
        with self.assertRaises(PermissionError):
            self.relay.delegate_pair(device["token"], ["execute"])
        self.assertTrue(self.relay.delegate_pair(device["token"], ["view"]))

    def test_replay_and_revocation(self):
        device = self.pair(["view", "execute"])
        request = self.request()
        job = self.relay.enqueue(device["token"], request)
        self.assertTrue(self.relay.enqueue(device["token"], request)["duplicate"])
        self.relay.claim(self.agent)
        self.relay.revoke(self.agent, device["device_id"])
        self.assertFalse(self.relay.permit(self.agent, job["id"])["allowed"])
        with self.assertRaises(PermissionError):
            self.relay.status(device["token"])

    def test_stop_blocks_queued_and_new_work(self):
        device = self.pair(["view", "execute", "stop"])
        job = self.relay.enqueue(device["token"], self.request())
        stop = self.relay.enqueue(device["token"], self.request("stop"))
        self.assertEqual(self.relay.job_status(device["token"], job["id"])["result"], "stopped")
        self.assertEqual(self.relay.job_status(device["token"], stop["id"])["result"], "stopped")
        self.assertTrue(self.relay.claim(self.agent)["stopped"])
        with self.assertRaises(PermissionError):
            self.relay.enqueue(device["token"], self.request())
        self.relay.reset_stop(self.agent)
        self.assertFalse(self.relay.claim(self.agent))

    def test_requires_matching_approved_assignment(self):
        record = {"sha256": "b" * 64}
        job = {"id": "c" * 32, "request": self.request()}
        with patch.object(remote.store, "load", return_value=record), patch.object(remote.store, "check_digest"), \
             patch.object(remote.workflow, "execute", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                remote.process_job(job)
        job["request"]["sha256"] = "d" * 64
        with patch.object(remote.store, "load", return_value=record), patch.object(remote.store, "check_digest"):
            self.assertEqual(remote.process_job(job), "denied")

    def test_transport_requires_tls(self):
        with self.assertRaises(ValueError):
            remote.request("http://example.invalid", "/api/status", "test", {})
        with self.assertRaises(ValueError):
            remote.request("https://example.invalid/path", "/api/status", "test", {})

    def test_audit_chain_detects_modification(self):
        self.pair(["view"])
        self.assertTrue(self.relay.verify_audit()["valid"])
        with closing(self.relay.db()) as db, db:
            db.execute("UPDATE audit SET body='modified' WHERE id=1")
        self.assertFalse(self.relay.verify_audit()["valid"])
