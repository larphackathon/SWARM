import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from swarm_core import failover, health, quota, specialists, store, workflow


class ProviderHealthTests(unittest.TestCase):
    def qualified_route(self, name="first", score=0):
        answers = [answer for _, answer in specialists.CORE_CASES["database"]]
        return {"enabled": True, "verified": True, "roles": ["specialist"], "model": name + "-v1",
                "capabilities": ["coding", "role-database"], "ratings": {"quality": score},
                "qualification_evidence": {"role-database": "fixture"},
                "specialist_evaluations": {"database": {
                    "provider": name, "model": name + "-v1", "observed_models": [name + "-v1"], "elapsed_ms": 100,
                    "benchmark_sha256": specialists.fingerprint("database"), "case_count": len(answers),
                    "at": datetime.now(timezone.utc).isoformat(), "score": specialists.score_answers("database", answers)}}}

    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        (root / ".agent-test-sandbox").mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=root / ".agent-test-sandbox")
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.object(store, "RUNTIME", Path(self.tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_health_distinguishes_missing_stale_and_degraded(self):
        now = datetime.now(timezone.utc)
        row = lambda minutes, ok: {"at": (now - timedelta(minutes=minutes)).isoformat(),
                                   "success": ok, "latency_ms": 100}
        self.assertEqual(health.summarize([], now)["state"], "unknown")
        self.assertEqual(health.summarize([row(90, True)], now)["state"], "stale")
        self.assertEqual(health.summarize([row(2, True), row(1, False)], now)["state"], "degraded")
        self.assertEqual(health.summarize([row(1, True)], now)["state"], "observed healthy")
        self.assertEqual(health.summarize([row(-1, True)], now)["state"], "unknown")

    def test_estimates_cannot_override_measured_quota(self):
        quota.observe("route", {"window": "weekly", "remaining_percent": 4})
        quota.observe("route", {"window": "weekly", "remaining_percent": 90, "source": "estimate"})
        self.assertFalse(quota.ordinary_allowed("route"))
        quota.observe("route", {"window": "weekly", "remaining_percent": 80})
        self.assertTrue(quota.ordinary_allowed("route"))

    def test_future_observation_rejected(self):
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        with self.assertRaises(ValueError):
            quota.observe("route", {"observed_at": future, "remaining_percent": 90})

    def test_legacy_future_observation_cannot_override_current_quota(self):
        now = datetime.now(timezone.utc)
        rows = [{"window": "weekly", "observed_at": (now - timedelta(minutes=1)).isoformat(),
                 "confidence": "observed", "remaining_percent": 4},
                {"window": "weekly", "observed_at": (now + timedelta(hours=1)).isoformat(),
                 "confidence": "observed", "remaining_percent": 90}]
        with patch.object(quota, "history", return_value=rows):
            self.assertEqual(quota.scheduling_state("route"), "blocked")

    def test_forecast_requires_past_comparable_sources(self):
        now = datetime.now(timezone.utc)
        def observation(minutes, remaining, source):
            return {"window": "weekly", "observed_at": (now + timedelta(minutes=minutes)).isoformat(),
                    "remaining_percent": remaining, "source": source, "confidence": "observed"}
        rows = [observation(-2, 90, "user-entry"), observation(-1, 80, "provider-response"),
                observation(1, 70, "provider-response")]
        with patch.object(quota, "history", return_value=rows):
            self.assertIsNone(quota.forecast("route", "weekly", now)["exhausted_at"])

    def test_failover_creates_only_a_new_qualified_proposal(self):
        routes = {name: self.qualified_route(name, score)
                  for name, score in (("first", 5), ("second", 4), ("third", 3))}
        plan = {"version": 1, "kind": "cloud", "goal": "Synthetic", "provider": "first",
                "capabilities": ["coding", "role-database"], "prompt": "Synthetic task"}
        record = store.create(plan)
        record["status"] = "failed"
        store.save(record)
        quota.observe("second", {"window": "weekly", "remaining_percent": 4})
        with patch.object(failover.providers, "registry", return_value=routes), \
             patch.object(workflow, "registry", return_value=routes):
            result = failover.propose(record["id"])
        self.assertEqual(result["provider"], "third")
        self.assertEqual(result["status"], "awaiting_approval")
        self.assertEqual(store.load(result["id"])["parent_id"], record["id"])
        self.assertEqual(store.load(record["id"])["status"], "failed")

    def test_failover_excludes_degraded_routes(self):
        routes = {"first": self.qualified_route("first"), "second": self.qualified_route("second")}
        record = store.create({"version": 1, "kind": "cloud", "goal": "Synthetic",
                               "provider": "first", "capabilities": ["coding", "role-database"], "prompt": "Synthetic"})
        record["status"] = "failed"
        store.save(record)
        quota.record_request("second", [], 100, False)
        with patch.object(failover.providers, "registry", return_value=routes):
            with self.assertRaises(ValueError):
                failover.propose(record["id"])

    def test_failover_rejects_generic_only_qualification(self):
        plan = {"version": 1, "kind": "cloud", "goal": "Synthetic", "provider": "first",
                "capabilities": ["coding"], "prompt": "Synthetic"}
        record = store.create(plan)
        record["status"] = "failed"
        store.save(record)
        with self.assertRaisesRegex(ValueError, "explicitly qualified specialist role"):
            failover.propose(record["id"])

    def test_failover_excludes_missing_role_evidence(self):
        plan = {"version": 1, "kind": "cloud", "goal": "Synthetic", "provider": "first",
                "capabilities": ["coding", "role-database"], "prompt": "Synthetic"}
        record = store.create(plan)
        record["status"] = "failed"
        store.save(record)
        route = self.qualified_route()
        route.pop("qualification_evidence")
        with patch.object(failover.providers, "registry", return_value={"second": route}):
            with self.assertRaises(ValueError):
                failover.propose(record["id"])
