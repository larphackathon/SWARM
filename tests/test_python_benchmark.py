import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from swarm_core import python_benchmark, specialists


class PythonBenchmarkTests(unittest.TestCase):
    def test_evidence_freshness_rejects_expired_future_and_undated(self):
        now = datetime(2026, 12, 25, tzinfo=timezone.utc)
        self.assertTrue(specialists.evidence_fresh((now - timedelta(days=7)).isoformat(), now))
        self.assertFalse(specialists.evidence_fresh((now - timedelta(days=8)).isoformat(), now))
        self.assertFalse(specialists.evidence_fresh((now + timedelta(seconds=1)).isoformat(), now))
        self.assertFalse(specialists.evidence_fresh("2026-12-25", now))

    def test_holdout_is_distinct_and_expected_answers_parse(self):
        cases = python_benchmark.QUALIFICATION_CASES
        self.assertEqual(len(cases), 57)
        self.assertEqual(len({c["id"] for c in cases}), len(cases))
        for case in cases:
            with self.subTest(case=case["id"]):
                self.assertTrue(python_benchmark.matches(case, case["expected"]))
        practice = python_benchmark.DEVELOPMENT_CASES
        self.assertEqual(len(practice), 20)
        self.assertFalse({c["id"] for c in practice} & {c["id"] for c in cases})
        for case in practice:
            with self.subTest(case=case["id"]):
                self.assertTrue(python_benchmark.matches(case, case["expected"]))

    def test_categories_have_multiple_unique_cases(self):
        cases = python_benchmark.CASES
        self.assertEqual(len(cases), 38)
        self.assertEqual(len({c["id"] for c in cases}), len(cases))
        for category in {c["category"] for c in cases}:
            self.assertGreaterEqual(sum(c["category"] == category for c in cases), 2)

    def test_none_identity_equivalence_and_wrong_variable(self):
        case = next(c for c in python_benchmark.CASES if c["id"] == "py-conditions-1")
        self.assertTrue(python_benchmark.matches(case, "x if x is not None else []"))
        self.assertFalse(python_benchmark.matches(case, "x if x else []"))
        case = next(c for c in python_benchmark.CASES if c["id"] == "py-lists-1")
        self.assertFalse(python_benchmark.matches(case, "l[:]"))

    def test_complete_score_and_fingerprint(self):
        answers = [c["expected"] for c in python_benchmark.QUALIFICATION_CASES]
        score = specialists.score_answers("python", answers)
        self.assertTrue(specialists.passing_score("python", score))
        self.assertEqual(specialists.fingerprint("python"), python_benchmark.fingerprint())
        self.assertFalse(specialists.evaluate("python", answers[:-1]))
