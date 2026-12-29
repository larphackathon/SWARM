import contextlib
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import continuity, engineering, paths, store, terminal, workflow


class EngineeringTests(unittest.TestCase):
    def test_attempt_binding_rejects_stale_results_and_missing_exit_codes(self):
        action = {"type": "run", "argv": ["python", "-m", "unittest"]}
        record = {"status": "succeeded", "sha256": "plan", "execution_attempt_id": "new",
                  "assignment": {"actions": [action]}, "results": [{"type": "run", "argv": action["argv"],
                  "attempt_id": "old", "assignment_sha256": "plan", "action_index": 0,
                  "action_sha256": workflow.digest(action), "exit_code": 0}]}
        self.assertEqual(continuity.action_progress(record)["confirmed_prefix"], 0)
        record["results"][0].update(attempt_id="new", exit_code=False)
        self.assertEqual(continuity.action_progress(record)["confirmed_prefix"], 0)
        del record["results"][0]["exit_code"]
        self.assertEqual(continuity.action_progress(record)["confirmed_prefix"], 0)

    def test_failed_action_leaves_persisted_inflight_evidence(self):
        task = engineering.submit(self.recipe())
        with patch.object(terminal, "perform", side_effect=RuntimeError("simulated interruption")):
            result = self.execute_fixture(task)
        saved = store.load(task["id"])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(saved["inflight_action"]["action_index"], 0)
        progress = continuity.action_progress(saved)
        self.assertEqual(progress["confirmed_prefix"], 0)
        self.assertFalse(progress["automatic_replay"])

    def test_interrupted_progress_does_not_assume_next_action_is_safe_to_replay(self):
        record = {"status": "interrupted", "assignment": {"actions": [
            {"type": "write", "path": "a.py"}, {"type": "write", "path": "b.py"}]},
            "results": [{"type": "write", "path": "a.py"}]}
        progress = continuity.action_progress(record)
        self.assertEqual(progress["confirmed_prefix"], 1)
        self.assertEqual(progress["first_unconfirmed_action"], 2)
        self.assertIn("partial effects", progress["reconciliation_reason"])
        self.assertFalse(progress["automatic_replay"])

    def test_mismatched_or_failed_results_do_not_complete_actions(self):
        record = {"status": "failed", "assignment": {"actions": [
            {"type": "run", "argv": ["python", "-m", "unittest"]}]},
            "results": [{"type": "run", "argv": ["different"], "exit_code": 0}]}
        self.assertEqual(continuity.action_progress(record)["confirmed_prefix"], 0)
        record["results"][0].update(argv=record["assignment"]["actions"][0]["argv"], exit_code=1)
        self.assertEqual(continuity.action_progress(record)["reconciliation_reason"], "recorded action failed")

    def setUp(self):
        sandbox = ROOT / ".agent-test-sandbox"
        sandbox.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=sandbox)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for obj, name, value in ((paths, "ROOT", self.root), (terminal, "ROOT", self.root),
                                 (store, "RUNTIME", self.root / "runtime")):
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)

    def recipe(self, subtract=False):
        operation = "-" if subtract else "+"
        return {"goal": "Implement and test addition", "changes": [
            {"type": "write", "path": "demo/addition.py", "expected_sha256": None,
             "content": f"def add(a, b):\n    return a {operation} b\n"},
            {"type": "write", "path": "demo/test_addition.py", "expected_sha256": None,
             "content": "import unittest\nfrom addition import add\nclass AdditionTest(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"}],
            "validations": [{"type": "run", "argv": ["python", "-m", "unittest", "discover", "-s", "demo"], "timeout": 30}]}

    def execute_fixture(self, task):
        # Simulate the owner's interactive response only for this isolated test ledger.
        with contextlib.redirect_stdout(io.StringIO()), \
             patch.object(workflow.sys.stdin, "isatty", return_value=True), \
             patch.object(workflow.sys.stdout, "isatty", return_value=True), \
             patch("builtins.input", return_value="APPROVE " + task["sha256"]):
            workflow.approve(task["id"])
        return workflow.execute(task["id"])

    def test_complete_local_workflow_survives_new_process(self):
        task = engineering.submit(self.recipe())
        self.assertEqual(task["executor"], "local-terminal")
        self.assertFalse(engineering.report(task["id"])["verified"])
        result = self.execute_fixture(task)
        self.assertEqual(result["status"], "succeeded")
        self.assertFalse(engineering.report(task["id"])["verified"])
        workflow.review(task["id"], "accept", "Inspected the addition and passing test output.")
        code = ("import sys,json; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
                "from swarm_core import paths,store,engineering; paths.ROOT=Path(sys.argv[2]); "
                "store.RUNTIME=paths.ROOT/'runtime'; print(json.dumps(engineering.report(sys.argv[3])))")
        child = subprocess.run([sys.executable, "-c", code, str(ROOT / "scripts"), str(self.root), task["id"]],
                               check=True, capture_output=True, text=True)
        report = json.loads(child.stdout)
        self.assertTrue(report["verified"])
        self.assertEqual(report["validations"][0]["tests_reported"], 1)
        self.assertEqual(report["discrepancies"], [])
        (self.root / "demo/addition.py").write_text("changed\n", encoding="utf-8")
        self.assertFalse(engineering.report(task["id"])["verified"])

    def test_failed_work_is_corrected_by_new_assignment(self):
        task = engineering.submit(self.recipe(subtract=True))
        self.assertEqual(self.execute_fixture(task)["status"], "failed")
        self.assertFalse(engineering.report(task["id"])["verified"])
        workflow.review(task["id"], "correct", "Addition returned the wrong value.")
        old = (self.root / "demo/addition.py").read_bytes()
        recipe = self.recipe()
        recipe["changes"] = [dict(recipe["changes"][0], expected_sha256=hashlib.sha256(old).hexdigest())]
        successor = engineering.submit(recipe, after=task["id"])
        self.assertEqual(successor["status"], "awaiting_approval")
        self.assertEqual(self.execute_fixture(successor)["status"], "succeeded")
        workflow.review(successor["id"], "accept", "Corrected test passed.")
        self.assertTrue(engineering.report(successor["id"])["verified"])
        self.assertEqual(engineering.report(successor["id"])["parent_id"], task["id"])
        history = engineering.report(successor["id"])["attempt_history"]
        self.assertEqual([a["id"] for a in history], [task["id"], successor["id"]])
        self.assertEqual([a["status"] for a in history], ["correction_requested", "reviewed"])
        self.assertEqual(history[0]["review"], "correct")

    def test_no_tests_or_skips_do_not_verify(self):
        self.assertEqual(engineering.test_count({"stderr": "Ran 0 tests in 0.01s\nOK"}), 0)
        self.assertIsNone(engineering.test_count({"stderr": "Ran 1 test in 0.01s\nOK (skipped=1)"}))
        self.assertIsNone(engineering.test_count({"stdout": "1 passed, 1 skipped"}))
        self.assertIsNone(engineering.test_count({"stdout": "1 passed", "truncated": True}))
        self.assertIsNone(engineering.test_count({"stdout": "no tests ran"}))
