from datetime import datetime, timezone
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
import tempfile
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from swarm_core import specialists, integrations
from swarm_core.probe import matches_answer


class SpecialistTests(unittest.TestCase):
    def route(self, role, name="model"):
        answers = [answer for _, answer in specialists.CORE_CASES[role]]
        skills = specialists.ROLES[role][2]
        tag = "role-" + role
        return {"enabled": True, "verified": True, "roles": ["specialist"], "model": name + "-v1",
                "capabilities": [*skills, tag], "qualification_evidence": {tag: "proof.json"},
                "specialist_evaluations": {role: {
                    "provider": name, "model": name + "-v1", "observed_models": [name + "-v1"],
                    "benchmark_sha256": specialists.fingerprint(role), "elapsed_ms": 100, "case_count": len(answers),
                    "at": datetime.now(timezone.utc).isoformat(), "score": specialists.score_answers(role, answers)}}}

    def test_generic_connectivity_does_not_qualify(self):
        route = self.route("python")
        route["qualification_evidence"] = {}
        self.assertEqual(specialists.candidates("python", {"model": route}), [])

    def test_competing_routes_and_exclusion(self):
        routes = {"a": self.route("python", "a"), "b": self.route("python", "b")}
        with patch.object(specialists.providers, "rank", side_effect=lambda r, *_: sorted(r)):
            self.assertEqual(specialists.candidates("python", routes), ["a", "b"])
            self.assertEqual(specialists.candidates("python", routes, ["a"]), ["b"])

    def test_missing_skill_and_unavailable_role(self):
        route = self.route("python")
        route["capabilities"].remove("coding")
        with patch.object(specialists.providers, "rank", side_effect=ValueError):
            self.assertEqual(specialists.candidates("python", {"model": route}), [])
        with self.assertRaises(ValueError):
            specialists.candidates("security-auditor", {})

    def test_challenges_and_descriptions(self):
        self.assertEqual(len(specialists.challenges()), 11)
        self.assertEqual(len(specialists.describe({})), 12)
        self.assertTrue(all(len(v) == 3 for v in specialists.challenges().values()))

    def test_integration_inventory_does_not_claim_connections(self):
        entries = integrations.inventory()
        self.assertEqual({e["id"] for e in entries}, {"github", "openai", "linear", "redis"})
        self.assertTrue(all(e["health"] == "unknown" and not e["supported_actions"] for e in entries))

    def test_multicase_evaluation_rejects_partial_and_incorrect_answers(self):
        for role, cases in specialists.CORE_CASES.items():
            answers = [answer for _, answer in cases]
            self.assertTrue(specialists.evaluate(role, answers))
            self.assertFalse(specialists.evaluate(role, answers[:-1]))
            self.assertFalse(specialists.evaluate(role, [*answers[:-1], "incorrect"]))
            self.assertTrue(matches_answer("role-" + role, "|".join(answers), ""))
            self.assertFalse(matches_answer("role-" + role, "|".join(answers[:-1]), ""))
        self.assertFalse(specialists.evaluate("unknown", []))

    def test_current_benchmark_required_and_measured_routes_ranked(self):
        slow, fast, stale = (self.route("database", name) for name in ("slow", "fast", "stale"))
        slow["specialist_evaluations"]["database"]["elapsed_ms"] = 200
        fast["specialist_evaluations"]["database"]["elapsed_ms"] = 50
        stale["specialist_evaluations"]["database"]["benchmark_sha256"] = "old"
        with patch.object(specialists.providers, "rank", side_effect=lambda routes, *_: sorted(routes)):
            self.assertEqual(specialists.candidates("database", {"slow": slow, "fast": fast, "stale": stale}),
                             ["fast", "slow"])

    def test_report_distinguishes_missing_capabilities_and_failed_probe(self):
        from swarm_core import paths
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            folder = runtime / "probes" / "sample"
            folder.mkdir(parents=True)
            (folder / "evidence.json").write_text(json.dumps({
                "provider": "sample", "model": "model", "runtime": "test",
                "capability": "role-database", "verified": False, "at": "2026-01-01"}))
            route = {"enabled": True, "verified": True, "runtime": "test",
                     "model": "model", "roles": ["specialist"], "capabilities": ["coding"]}
            with patch.object(paths, "RUNTIME", runtime), patch.object(specialists.quota, "provider_metrics", return_value={}):
                report = specialists.qualification_report({"sample": route})
            database = next(r for r in report if r["role"] == "database")["routes"][0]
            self.assertEqual(database["status"], "recorded unsuccessful probe")
            self.assertFalse(database["last_probe_verified"])
            python = next(r for r in report if r["role"] == "python")["routes"][0]
            self.assertEqual(python["missing_capabilities"], ["debugging"])

    def test_partial_benchmark_scores_never_qualify(self):
        answers = [answer for _, answer in specialists.CORE_CASES["database"]]
        score = specialists.score_answers("database", answers[:-1])
        self.assertFalse(score["complete"])
        self.assertEqual(score["passed"], 3)
        self.assertEqual(score["total"], 4)
        self.assertFalse(specialists.evaluate("database", answers[:-1]))
        self.assertFalse(specialists.evaluate("database", [*answers, "extra"]))
        self.assertFalse(specialists.passing_score("database", score))
        self.assertTrue(specialists.passing_score("database", specialists.score_answers("database", answers)))
