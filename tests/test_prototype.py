import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import continuity, paths, prototype, store, terminal, workflow


class PrototypeTests(unittest.TestCase):
    def test_prepare_uses_fixed_read_only_workflow_and_no_provider(self):
        submitted = {"id": "a" * 32, "sha256": "b" * 64,
                     "status": "awaiting_approval", "executor": "local-terminal",
                     "validation_start": 2}
        with patch.object(prototype, "eligible_specialists", return_value=[]), \
             patch.object(prototype.engineering, "submit", return_value=submitted) as submit:
            result = prototype.prepare("Check local SWARM readiness")
        self.assertEqual(result["mode"], "deterministic-demo")
        self.assertIsNone(result["provider"])
        self.assertIsNone(result["model"])
        self.assertEqual(result["status"], "awaiting_approval")
        recipe = submit.call_args.args[0]
        self.assertTrue(all(action["type"] in ("read", "list") for action in recipe["changes"]))
        self.assertEqual(len(recipe["validations"]), 2)
        self.assertTrue(all(action["argv"][2] == "unittest" for action in recipe["validations"]))

    def test_prepare_does_not_accept_unbounded_or_empty_task_text(self):
        for value in ("short", "x" * 241, "  \n "):
            with self.assertRaises(ValueError):
                prototype.prepare(value)

    def test_report_labels_demo_and_preserves_execution_review_state(self):
        task = {"assignment": {"goal": "DETERMINISTIC DEMO — check readiness"},
                "status": "succeeded", "error": None, "events": [
                    {"event": "started", "at": "2026-12-26T10:00:00+00:00"},
                    {"event": "execution_succeeded", "at": "2026-12-26T10:00:01+00:00"}]}
        evidence = {"verified": False, "validations": [{"exit_code": 0, "tests_reported": 10}]}
        with patch.object(prototype.store, "load", return_value=task), \
             patch.object(prototype.engineering, "report", return_value=evidence), \
             patch.object(prototype.muse, "status", return_value={"availability": "unavailable"}), \
             patch.object(prototype, "eligible_specialists", return_value=[]):
            result = prototype.report("a" * 32)
        self.assertEqual(result["mode"], "deterministic-demo")
        self.assertIsNone(result["provider"])
        self.assertFalse(result["result"]["verified"])
        self.assertEqual(result["validation_status"], "passed")
        self.assertEqual(result["elapsed_ms"], 1000)
        self.assertIn("Final verification requires the standard human review.", result["limitations"])

    def test_prototype_executes_approved_local_assignment_and_reports_evidence(self):
        sandbox = ROOT / ".agent-test-sandbox"
        sandbox.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=sandbox) as name:
            root = Path(name)
            (root / "docs").mkdir()
            (root / "docs/REVISION-29-MUSE-IMPLEMENTATION-REPORT.md").write_text("Fixture report\n", encoding="utf-8")
            (root / "scripts/swarm_core").mkdir(parents=True)
            (root / "tests").mkdir()
            (root / "tests/test_demo.py").write_text(
                "import unittest\nclass Demo(unittest.TestCase):\n def test_truth(self): self.assertEqual(2+3,5)\n",
                encoding="utf-8")
            for obj, attribute, value in ((paths, "ROOT", root), (terminal, "ROOT", root),
                                          (continuity, "ROOT", root), (store, "RUNTIME", root / "runtime")):
                p = patch.object(obj, attribute, value)
                p.start()
                self.addCleanup(p.stop)
            validation = {"type": "run", "argv": ["python", "-m", "unittest", "discover",
                "-s", "tests", "-p", "test_demo.py", "-v"], "timeout": 30}
            with patch.object(prototype, "eligible_specialists", return_value=[]), \
                 patch.object(prototype, "VALIDATIONS", [validation]):
                task = prototype.prepare("Verify local deterministic task execution")
            with contextlib.redirect_stdout(io.StringIO()), \
                 patch.object(workflow.sys.stdin, "isatty", return_value=True), \
                 patch.object(workflow.sys.stdout, "isatty", return_value=True), \
                 patch("builtins.input", return_value="APPROVE " + task["sha256"]):
                workflow.approve(task["id"])
            execution = workflow.execute(task["id"])
            self.assertEqual(execution["status"], "succeeded")
            workflow.review(task["id"], "accept", "Inspected exact local test evidence.")
            with patch.object(prototype.muse, "status", return_value={"availability": "unavailable"}), \
                 patch.object(prototype, "eligible_specialists", return_value=[]):
                report = prototype.report(task["id"])
            self.assertTrue(report["result"]["verified"])
            self.assertEqual(report["validation_status"], "passed")
            self.assertEqual(report["result"]["validations"][0]["tests_reported"], 1)
            self.assertIsNone(report["provider"])


if __name__ == "__main__":
    unittest.main()
