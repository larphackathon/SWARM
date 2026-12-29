"""Disposable process-crash tests for task outcome reconciliation."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import continuity, paths, store, workflow


class CrashRecoveryTests(unittest.TestCase):
    def setUp(self):
        sandbox = ROOT / ".agent-test-sandbox"
        sandbox.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=sandbox)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for obj, name, value in ((paths, "ROOT", self.root), (store, "RUNTIME", self.root / "runtime")):
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_crash_after_effect_requires_reconciliation(self):
        # This synthetic approval exists only in the disposable test ledger.
        plan = {"version": 1, "kind": "terminal", "goal": "Write a disposable note", "actions": [
            {"type": "write", "path": "note.txt", "content": "hello", "expected_sha256": None}]}
        record = store.create(plan)
        record.update(status="approved", approved_sha256=record["sha256"], approved_until="2099-01-01T00:00:00+00:00")
        store.save(record)
        code = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from swarm_core import paths, store, terminal, workflow
root = Path(sys.argv[2])
paths.ROOT = terminal.ROOT = root
store.RUNTIME = root / 'runtime'
perform = terminal.perform
def interrupted(action):
    perform(action)
    os._exit(23)
terminal.perform = interrupted
workflow.execute(sys.argv[3])
"""
        child = subprocess.run([sys.executable, "-c", code, str(ROOT / "scripts"), str(self.root), record["id"]],
                               capture_output=True, text=True, timeout=30)
        self.assertEqual(child.returncode, 23, child.stderr)
        self.assertEqual((self.root / "note.txt").read_text(encoding="utf-8"), "hello")
        recovered = workflow.recover(record["id"])
        progress = continuity.action_progress(recovered)
        self.assertEqual(recovered["status"], "interrupted")
        self.assertEqual(progress["confirmed_prefix"], 0)
        self.assertIsNotNone(progress["inflight_action"])
        self.assertFalse(progress["automatic_replay"])
        self.assertTrue(progress["reconciliation_reason"])
        summary = continuity.resume(record["id"])["recovery"]
        self.assertEqual(summary["outcome"], "unknown")
        self.assertTrue(summary["requires_reconciliation"])
        self.assertFalse(summary["automatic_retry"])
        self.assertEqual(summary["owner"], "local-terminal")
        with self.assertRaises(PermissionError):
            workflow.execute(record["id"])

    def test_recovery_preserves_completed_prefix(self):
        plan = {"version": 1, "kind": "terminal", "goal": "Read two notes", "actions": [
            {"type": "read", "path": "one.txt"}, {"type": "read", "path": "two.txt"}]}
        record = store.create(plan)
        record.update(status="running", results=[{"type": "read", "path": "one.txt"}])
        store.save(record)
        recovered = workflow.recover(record["id"])
        progress = continuity.action_progress(recovered)
        self.assertEqual(progress["confirmed_prefix"], 1)
        self.assertEqual(progress["first_unconfirmed_action"], 2)
        self.assertFalse(progress["automatic_replay"])

    def test_unstarted_and_completed_outcomes_are_distinct(self):
        plan = {"version": 1, "kind": "terminal", "goal": "Read note", "actions": [
            {"type": "read", "path": "note.txt"}]}
        record = store.create(plan)
        self.assertEqual(continuity.recovery_summary(record)["outcome"], "not-started")
        record.update(status="succeeded", results=[{"type": "read", "path": "note.txt"}])
        self.assertEqual(continuity.recovery_summary(record)["outcome"], "completed")
