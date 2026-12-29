import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import bridge, local_qualification, python_benchmark, specialists, store


class LocalQualificationTests(unittest.TestCase):
    def test_history_separates_practice_and_qualification(self):
        for mode in ("local-development", "local-live"):
            store.atomic_json(store.RUNTIME / "qualification-reports" / (mode + ".json"),
                              {"id": mode, "provider": "qwen", "mode": mode, "prompt_profile": "single"})
        self.assertEqual([r["id"] for r in local_qualification.history()], ["local-live"])
        practice = local_qualification.history(mode="local-development")
        self.assertEqual((practice[0]["id"], practice[0]["prompt_profile"]), ("local-development", "single"))

    def test_failure_analysis_preserves_missing_and_observed_answers(self):
        case = python_benchmark.QUALIFICATION_CASES[0]
        batch = {"case_ids": [case["id"]], "case_results": [False], "complete": True, "elapsed_ms": 15}
        report = {"id": "example", "batches": [batch]}
        failure = local_qualification.failure_analysis(report)["failures"][0]
        self.assertEqual(failure["type"], "historical-answer-unavailable")
        self.assertIsNone(failure["actual"])
        batch["answers"] = ["[]"]
        failure = local_qualification.failure_analysis(report)["failures"][0]
        self.assertEqual((failure["type"], failure["actual"]), ("answer-mismatch", "[]"))

    def test_new_report_records_answers_for_diagnosis(self):
        with patch.object(bridge, "local_request", return_value={"data": [{"id": bridge.MODEL}]}), \
                patch.object(bridge, "complete", return_value={"text": "wrong", "models": [bridge.MODEL]}):
            result = local_qualification.evaluate(development=True, profile="single")
        self.assertEqual(result["batches"][0]["answers"], ["wrong"])
        self.assertEqual(local_qualification.analyze_saved(result["id"])["failure_count"], 20)

    def setUp(self):
        sandbox = ROOT / ".agent-test-sandbox"
        sandbox.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=sandbox)
        self.addCleanup(self.tmp.cleanup)
        self.runtime = patch.object(store, "RUNTIME", Path(self.tmp.name))
        self.runtime.start()
        self.addCleanup(self.runtime.stop)

    def test_offline_result_is_saved_without_latency(self):
        with patch.object(bridge, "local_request", side_effect=RuntimeError):
            result = local_qualification.evaluate()
        self.assertFalse(result["benchmark_passed"])
        self.assertIsNone(result["elapsed_ms"])
        self.assertTrue(Path(result["path"]).is_file())

    def test_complete_local_response_records_score_and_latency(self):
        batches = iter(python_benchmark.QUALIFICATION_CASES[i:i + 4] for i in range(0, len(python_benchmark.QUALIFICATION_CASES), 4))
        def complete(*args, **kwargs):
            return {"text": "|".join(c["expected"] for c in next(batches)), "models": [bridge.MODEL]}
        with patch.object(bridge, "local_request", return_value={"data": [{"id": bridge.MODEL}]}), \
                patch.object(bridge, "complete", side_effect=complete):
            result = local_qualification.evaluate()
        self.assertTrue(result["benchmark_passed"])
        self.assertEqual(result["score"]["passed"], len(python_benchmark.QUALIFICATION_CASES))
        self.assertIsInstance(result["elapsed_ms"], int)
        self.assertTrue(result["routing_eligible"])
        self.assertIsNotNone(local_qualification.qualified_route())
        failed = {**result, "id": "later", "at": "9999-01-01", "benchmark_passed": False}
        store.atomic_json(store.RUNTIME / "qualification-reports" / "later.json", failed)
        self.assertIsNone(local_qualification.qualified_route())

    def test_incomplete_response_is_not_a_pass(self):
        with patch.object(bridge, "local_request", return_value={"data": [{"id": bridge.MODEL}]}), \
                patch.object(bridge, "complete", return_value={"text": "ValueError", "models": [bridge.MODEL]}):
            result = local_qualification.evaluate()
        self.assertFalse(result["benchmark_passed"])

    def test_development_success_never_qualifies(self):
        batches = iter(python_benchmark.DEVELOPMENT_CASES[i:i + 4]
                       for i in range(0, len(python_benchmark.DEVELOPMENT_CASES), 4))
        def complete(*args, **kwargs):
            return {"text": "|".join(c["expected"] for c in next(batches)), "models": [bridge.MODEL]}
        with patch.object(bridge, "local_request", return_value={"data": [{"id": bridge.MODEL}]}), \
                patch.object(bridge, "complete", side_effect=complete):
            result = local_qualification.evaluate(development=True)
        self.assertTrue(result["benchmark_passed"])
        self.assertFalse(result["routing_eligible"])
        self.assertIsNone(local_qualification.qualified_route())

    def test_indexed_answers_require_exact_ids_and_preserve_case_order(self):
        cases = python_benchmark.DEVELOPMENT_CASES[:2]
        first, second = (c["id"] for c in cases)
        self.assertEqual(local_qualification.indexed_answers(
            '{"%s":"b","%s":"a"}' % (second, first), cases), ["a", "b"])
        self.assertIsNone(local_qualification.indexed_answers('{"%s":"a"}' % first, cases))
        self.assertIsNone(local_qualification.indexed_answers(
            '{"%s":"a","%s":"b","%s":"c"}' % (first, first, second), cases))
