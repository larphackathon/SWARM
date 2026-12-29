from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import qualification, specialists, store


class QualificationPipelineTests(unittest.TestCase):
    def test_route_explanation_matches_selection(self):
        explanation = qualification.explain_route("python")
        self.assertEqual(explanation["eligible_order"], qualification.route("python"))
        self.assertEqual(explanation["selected"], "fixture")
        self.routes["fixture"]["specialist_evaluations"]["python"]["score"]["complete"] = False
        explanation = qualification.explain_route("python")
        self.assertIsNone(explanation["selected"])
        self.assertTrue(explanation["providers"][0]["blockers"])

    def setUp(self):
        sandbox = ROOT / ".agent-test-sandbox"
        sandbox.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=sandbox)
        self.addCleanup(self.tmp.cleanup)
        p = patch.object(store, "RUNTIME", Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)
        count = len(specialists.CORE_CASES["python"])
        self.routes = {"fixture": {"runtime": "claude", "model": "sonnet", "enabled": True,
            "verified": True, "roles": ["specialist"], "capabilities": ["coding", "debugging", "role-python"],
            "qualification_evidence": {"role-python": "fixture"}, "specialist_evaluations": {"python": {
                "benchmark_sha256": specialists.fingerprint("python"), "observed_models": ["sonnet-version"],
                "elapsed_ms": 100, "at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
                "provider": "fixture", "model": "sonnet", "case_count": count,
                "score": {"total": count, "passed": count, "complete": True, "case_results": [True] * count}}}}}
        p = patch.object(qualification.providers, "registry", return_value=self.routes)
        p.start()
        self.addCleanup(p.stop)

    def test_complete_existing_evidence_and_persistence(self):
        result = qualification.assess("fixture")
        self.assertTrue(result["qualified"])
        self.assertEqual(result["authentication"], "unknown")
        saved = qualification.run("fixture")
        self.assertEqual(qualification.saved(saved["id"])["result"], result)
        self.assertEqual(qualification.route(), ["fixture"])

    def test_missing_identity_or_partial_benchmark_never_qualifies(self):
        benchmark = self.routes["fixture"]["specialist_evaluations"]["python"]
        benchmark["observed_models"] = []
        self.assertFalse(qualification.assess("fixture")["qualified"])
        benchmark["observed_models"] = ["sonnet-version"]
        benchmark["score"]["complete"] = False
        self.assertEqual(qualification.route(), [])

    def test_newer_failure_blocks_assessment(self):
        path = store.RUNTIME / "probes" / "failed" / "evidence.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"provider": "fixture", "runtime": "claude", "model": "sonnet",
            "capability": "role-python", "verified": False, "at": datetime.now(timezone.utc).isoformat()}), encoding="utf-8")
        result = qualification.assess("fixture")
        self.assertFalse(result["qualified"])
        self.assertIn("The latest recorded role probe failed.", result["blockers"])
        self.assertEqual(qualification.route(), [])

    def test_openrouter_and_qwen_do_not_gain_qualification(self):
        self.routes["fixture"].update(runtime="openrouter", model="qwen/qwen3-coder:free", free_only_verified=False)
        self.assertFalse(qualification.assess("fixture")["qualified"])
        self.assertFalse(qualification.assess("qwen")["routing_eligible"])
        self.assertEqual(qualification.assess("qwen")["kind"], "local-candidate")

    def test_unknown_provider_and_role_are_rejected(self):
        with self.assertRaises(ValueError):
            qualification.assess("missing")
        with self.assertRaises(ValueError):
            qualification.assess("fixture", "missing")
