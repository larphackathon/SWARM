import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import continuity, dashboard, quota, store


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".agent-test-sandbox").mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / ".agent-test-sandbox")
        self.addCleanup(self.tmp.cleanup)
        self.runtime = Path(self.tmp.name) / "runtime"
        self.patch = patch.object(store, "RUNTIME", self.runtime)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def plan(self):
        return {"version": 1, "kind": "terminal", "goal": "Inspect test",
                "actions": [{"type": "list", "path": "."}]}

    def test_resume_keeps_failed_action_outstanding(self):
        plan = self.plan()
        plan["actions"] = [{"type": "list", "path": "."},
                           {"type": "run", "argv": ["synthetic"]},
                           {"type": "list", "path": "."}]
        record = store.create(plan)
        record["results"] = [{"type": "list", "path": "."},
                             {"type": "run", "argv": ["synthetic"], "exit_code": 1}]
        record["status"] = "failed"
        store.save(record)
        resumed = continuity.resume(record["id"])
        self.assertEqual(resumed["completed_actions"], ["Action 1"])
        self.assertEqual(resumed["outstanding_actions"], ["Action 2", "Action 3"])
        self.assertTrue(resumed["requires_owner_review"])
        self.assertFalse(resumed["automatic_replay"])

    def test_checkpoint_and_duplicate(self):
        record = store.create(self.plan())
        revision, body = continuity.latest(record["id"])
        self.assertEqual(revision, 1)
        self.assertEqual(body["status"], "awaiting_approval")
        with self.assertRaises(ValueError):
            store.create(self.plan())

    def test_notes_do_not_replace_evidence(self):
        record = store.create(self.plan())
        continuity.checkpoint(record, {"evidence": ["Unverified claim"], "next_action": "Inspect"})
        _, body = continuity.latest(record["id"])
        self.assertEqual(body["evidence"], [])
        self.assertEqual(body["notes"]["evidence"], ["Unverified claim"])

    def test_handoff_budget_and_external_edit(self):
        record = store.create(self.plan())
        result = continuity.handoff(record["id"], 10000)
        self.assertLessEqual(result["estimated_tokens_upper_bound"], 1000)
        Path(result["path"]).write_text("owner edit", encoding="utf-8")
        with self.assertRaises(PermissionError):
            continuity.handoff(record["id"])
        self.assertEqual(Path(result["path"]).read_text(), "owner edit")

    def test_checkpoint_idempotent(self):
        record = store.create(self.plan())
        self.assertEqual(continuity.checkpoint(record), 1)

    def test_quota_thresholds(self):
        now = datetime.now(timezone.utc)
        base = {"observed_at": now.isoformat(), "confidence": "observed"}
        for percent, expected in ((21, "normal"), (20, "warning"), (10, "checkpoint"), (5, "blocked"), (0, "blocked")):
            self.assertEqual(quota.state({**base, "remaining_percent": percent}, now), expected)
        self.assertEqual(quota.state(None, now), "unknown")
        self.assertEqual(quota.state({**base, "observed_at": (now-timedelta(hours=2)).isoformat()}, now), "stale")
        self.assertEqual(quota.state({**base, "hard_limit": True}, now), "blocked")

    def test_quota_reset_and_scheduling(self):
        now = datetime.now(timezone.utc)
        quota.observe("test", {"window": "weekly", "remaining_percent": 4})
        self.assertFalse(quota.ordinary_allowed("test"))
        quota.observe("test", {"window": "weekly", "remaining_percent": 90, "reset_at": (now-timedelta(seconds=1)).isoformat()})
        self.assertTrue(quota.ordinary_allowed("test"))

    def test_unverified_estimates_do_not_block(self):
        quota.observe("test", {"source": "estimate", "remaining_percent": 1})
        self.assertEqual(quota.scheduling_state("test"), "unknown")
        with self.assertRaises(ValueError):
            quota.observe("test", {"source": "user-entry", "confidence": "verified"})

    def test_request_telemetry_omits_prompt(self):
        quota.record_request("test", ["model"], 32, True)
        data = quota.requests()[0]
        self.assertEqual(data["models"], ["model"])
        self.assertNotIn("prompt", data)

    def test_forecast_requires_comparable_data(self):
        self.assertEqual(quota.forecast("test", "weekly")["confidence"], "unavailable")
        now = datetime.now(timezone.utc)
        for minutes, percent in ((20, 50), (0, 40)):
            quota.observe("test", {"window": "weekly", "remaining_percent": percent,
                "observed_at": (now-timedelta(minutes=minutes)).isoformat()})
        self.assertEqual(quota.forecast("test", "weekly")["confidence"], "estimated")

    def test_dashboard_never_infers(self):
        with patch.object(dashboard, "registry", return_value={}), \
             patch.object(dashboard, "resources", return_value={"qwen": "offline"}), \
             patch.object(dashboard.bridge, "local_request", side_effect=AssertionError("inference")):
            snapshot = dashboard.snapshot()
        self.assertEqual(snapshot["mode"], "local read-only")
        self.assertEqual(snapshot["tasks"], [])


if __name__ == "__main__":
    unittest.main()
