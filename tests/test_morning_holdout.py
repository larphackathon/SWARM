import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import evaluate_qwen_holdout as holdout
from swarm_core import bridge, python_benchmark, store


@unittest.skipUnless((ROOT / "benchmarks/holdouts/python_morning_v1.json").is_file(), "the private holdout is not in this checkout")
class MorningHoldoutTests(unittest.TestCase):
    def test_frozen_manifest_and_prompt_separation(self):
        cases, manifest, _ = holdout.frozen_cases()
        prior = python_benchmark.QUALIFICATION_CASES + python_benchmark.DEVELOPMENT_CASES
        self.assertEqual(len(cases), 24)
        self.assertEqual(manifest["dataset_sha256"], holdout.FROZEN_DATA_SHA)
        self.assertFalse({c["prompt"] for c in cases} & {c["prompt"] for c in prior})

    def test_fixture_results_are_saved_without_routing_eligibility(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(store, "RUNTIME", Path(tmp)), \
             patch.object(bridge, "local_request", return_value={"data": [{"id": bridge.MODEL}]}), \
             patch.object(bridge, "complete", return_value={"text": "wrong", "models": [bridge.MODEL]}):
            result = holdout.run()
            self.assertEqual(result["summary"]["attempted"], 24)
            self.assertEqual(result["summary"]["passed"], 0)
            self.assertFalse(result["routing_eligible"])
            self.assertTrue(Path(result["path"]).is_file())

    def test_missing_runtime_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(store, "RUNTIME", Path(tmp)), \
             patch.object(bridge, "local_request", side_effect=RuntimeError("offline")):
            result = holdout.run()
            self.assertEqual(result["status"], "blocked")
            self.assertFalse(result["summary"]["complete"])
            self.assertEqual(result["summary"]["attempted"], 0)
