from datetime import datetime, timezone
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import cloud_pilot, providers, specialists, store, workflow


class CloudPilotTests(unittest.TestCase):
    def setUp(self):
        sandbox = ROOT / ".agent-test-sandbox"
        sandbox.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=sandbox)
        self.addCleanup(self.tmp.cleanup)
        answers = [answer for _, answer in specialists.CORE_CASES["python"]]
        routes = {"fixture": {"enabled": True, "verified": True, "free_only_verified": True,
                  "runtime": "openrouter", "model": "fixture/model:free", "roles": ["specialist"],
                  "capabilities": [*cloud_pilot.CAPABILITIES],
                  "qualification_evidence": {"role-python": "fixture"},
                  "specialist_evaluations": {"python": {
                      "provider": "fixture", "model": "fixture/model:free", "observed_models": ["fixture/model:free"],
                      "benchmark_sha256": specialists.fingerprint("python"), "elapsed_ms": 100, "case_count": len(answers),
                      "at": datetime.now(timezone.utc).isoformat(), "score": specialists.score_answers("python", answers)}}}}
        for p in (patch.object(store, "RUNTIME", Path(self.tmp.name)),
                  patch.object(providers, "registry", return_value=routes),
                  patch.object(workflow, "registry", return_value=routes)):
            p.start()
            self.addCleanup(p.stop)
        self.routes = routes

    def execute_fixture(self, task, response=None, failure=False):
        # Owner input and provider output are simulated only in the disposable ledger.
        with contextlib.redirect_stdout(io.StringIO()), \
             patch.object(workflow.sys.stdin, "isatty", return_value=True), \
             patch.object(workflow.sys.stdout, "isatty", return_value=True), \
             patch("builtins.input", return_value="APPROVE " + task["sha256"]):
            workflow.approve(task["id"])
        with patch.object(workflow, "consult", side_effect=RuntimeError("fixture failure") if failure else None,
                          return_value=response) as consult:
            result = workflow.execute(task["id"])
            self.assertEqual(consult.call_count, 1)
            return result

    def test_prepare_and_report_fixture_response(self):
        task = cloud_pilot.prepare()
        self.assertFalse(task["request_sent"])
        self.assertFalse(cloud_pilot.report(task["id"])["verified"])
        response = {"text": '{"task":"addition-check","result":5}', "models": ["fixture/model:free"]}
        self.assertEqual(self.execute_fixture(task, response)["status"], "succeeded")
        workflow.review(task["id"], "accept", "Fixture output inspected.")
        report = cloud_pilot.report(task["id"])
        self.assertTrue(report["verified"])
        self.assertEqual(report["owner"], "fixture")

    def test_failure_requires_new_assignment(self):
        task = cloud_pilot.prepare()
        self.assertEqual(self.execute_fixture(task, failure=True)["status"], "failed")
        self.assertFalse(cloud_pilot.report(task["id"])["verified"])
        successor = cloud_pilot.prepare(after=task["id"])
        self.assertEqual(successor["status"], "awaiting_approval")
        self.assertEqual(store.load(successor["id"])["parent_id"], task["id"])

    def test_identity_and_response_must_match(self):
        task = cloud_pilot.prepare()
        self.execute_fixture(task, {"text": '{"task":"addition-check","result":4}', "models": ["other"]})
        workflow.review(task["id"], "accept", "Fixture review.")
        report = cloud_pilot.report(task["id"])
        self.assertFalse(report["verified"])
        self.assertFalse(report["response_valid"])
        self.assertFalse(report["exact_identity_match"])

    def test_unqualified_or_nonfree_route_is_not_prepared(self):
        self.routes["fixture"]["free_only_verified"] = False
        with self.assertRaises(ValueError):
            cloud_pilot.prepare()
        self.assertEqual(cloud_pilot.readiness()[0]["availability_live"], "unknown")
