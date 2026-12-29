"""Regression tests for issues found during the independent Core Assembly audit."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import bridge, continuity, contracts, lead, providers, quota, store, terminal
from swarm_core.paths import project_path


class AuditTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".agent-test-sandbox").mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / ".agent-test-sandbox")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        patcher = patch.object(store, "RUNTIME", self.base / "runtime")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_stale_low_quota_stays_blocked_until_reset_or_replacement(self):
        now = datetime.now(timezone.utc)
        quota.observe("test", {"window": "weekly", "remaining_percent": 4,
                               "observed_at": (now - timedelta(hours=2)).isoformat(),
                               "reset_at": (now + timedelta(hours=2)).isoformat()})
        self.assertEqual(quota.windows("test")["weekly"]["state"], "stale")
        self.assertFalse(quota.ordinary_allowed("test"))
        quota.observe("test", {"window": "weekly", "remaining_percent": 80})
        self.assertTrue(quota.ordinary_allowed("test"))

    def test_explicit_lead_cannot_bypass_quota_or_capabilities(self):
        route = {"enabled": True, "verified": True, "roles": ["lead"],
                 "capabilities": ["planning", "review"]}
        quota.observe("test", {"remaining_percent": 5})
        with patch.object(lead, "registry", return_value={"test": route}), \
             patch.object(lead, "confirm_send") as confirm, \
             patch.object(lead, "lead_response") as response:
            with self.assertRaises(PermissionError):
                lead.plan("Synthetic", "test")
            with self.assertRaises(PermissionError):
                lead.assess("a" * 32, "test")
            confirm.assert_not_called()
            response.assert_not_called()
        with patch.object(lead, "registry", return_value={"test": {**route, "capabilities": []}}):
            with self.assertRaises(ValueError):
                lead.plan("Synthetic", "test")

    def test_resume_uses_latest_hash_for_each_path(self):
        path = self.base / "sample.txt"
        path.write_text("after", encoding="utf-8")
        name = path.relative_to(ROOT).as_posix()
        before = hashlib.sha256(b"before").hexdigest()
        after = hashlib.sha256(b"after").hexdigest()
        record = store.create({"version": 1, "kind": "terminal", "goal": "Inspect",
                               "actions": [{"type": "read", "path": name}]})
        record["results"] = [{"type": "read", "path": name, "sha256": before},
                             {"type": "write", "path": name, "after_sha256": after}]
        store.save(record)
        self.assertEqual(continuity.resume(record["id"])["discrepancies"], [])

    def test_read_and_outbound_context_redact_common_secrets(self):
        path = self.base / "sample.txt"
        path.write_text('{"password": "synthetic-secret", "authorization": "Bearer synthetic-token"}', encoding="utf-8")
        result = terminal.perform({"type": "read", "path": path.relative_to(ROOT).as_posix()})
        self.assertNotIn("synthetic-secret", result["content"])
        self.assertNotIn("synthetic-token", result["content"])
        self.assertNotIn("synthetic-secret", lead.sanitize_prompt('password=synthetic-secret'))
        for name in ("NUL.txt", "folder/COM1", "file?.txt"):
            with self.assertRaises(PermissionError):
                project_path(name)

    def test_qwen_redirects_are_denied(self):
        with self.assertRaises(urllib.error.HTTPError) as denied:
            bridge.NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.invalid")
        denied.exception.close()

    def test_model_identity_is_never_inferred_from_requested_alias(self):
        self.assertEqual(providers.reported_models([{"type": "text", "part": {"text": "ok"}}]), [])
        self.assertEqual(providers.reported_models([{"part": {"modelID": "model", "providerID": "vendor"}}]),
                         ["vendor/model"])

    def test_cloud_assignment_rejects_recognizable_credentials(self):
        route = {"enabled": True, "verified": True, "roles": ["specialist"], "capabilities": ["review"]}
        plan = {"version": 1, "kind": "cloud", "goal": "Review", "provider": "test",
                "capabilities": ["review"], "prompt": "Review password=synthetic-secret"}
        with self.assertRaises(ValueError):
            contracts.assignment(plan, {"test": route})

    def test_initialization_concurrent_submissions_are_unique(self):
        barrier = threading.Barrier(6)
        plan = {"version": 1, "kind": "terminal", "goal": "Same",
                "actions": [{"type": "list", "path": "."}]}
        def submit(_):
            barrier.wait()
            try:
                return store.create(plan)["id"]
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(submit, range(6)))
        self.assertEqual(sum(x is not None for x in results), 1)

    def test_existing_database_is_upgraded_without_losing_rows(self):
        store.RUNTIME.mkdir()
        with closing(sqlite3.connect(store.RUNTIME / "continuity.sqlite3")) as db, db:
            db.execute("CREATE TABLE snapshots (task_id TEXT NOT NULL, revision INTEGER NOT NULL, at TEXT NOT NULL, digest TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(task_id,revision))")
            db.execute("INSERT INTO snapshots VALUES ('legacy',1,'then','digest','{}')")
        with closing(continuity.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0], 1)
            self.assertIsNotNone(db.execute("SELECT name FROM sqlite_master WHERE name='project_versions'").fetchone())

    def test_project_handoff_enforces_utf8_budget(self):
        data = {"objective": "Test", "architecture": "Local", "active_assignment": "None",
                "completed": [], "outstanding": [], "decisions": [], "constraints": [],
                "files": [], "evidence": [], "next_action": "界" * 500}
        with self.assertRaises(ValueError):
            continuity.project_checkpoint(data, 2048)

    def test_free_only_requires_observed_zero_cost_evidence(self):
        root = self.base
        proof_dir = root / "config" / "provider-evidence"
        proof_dir.mkdir(parents=True)
        proof = {"verified": True, "provider": "router", "model": "qwen/qwen3-coder:free",
                 "runtime": "openrouter", "scope": ["free-only"]}
        (proof_dir / "proof.json").write_text(json.dumps(proof), encoding="utf-8")
        registry = root / "registry.json"
        registry.write_text(json.dumps({"router": {"runtime": "openrouter", "model": "qwen/qwen3-coder:free",
            "enabled": True, "verified": True, "free_only": True,
            "evidence": "config/provider-evidence/proof.json"}}), encoding="utf-8")
        with patch.object(providers, "ROOT", root), patch.object(providers, "REGISTRY", registry):
            self.assertFalse(providers.registry()["router"]["free_only_verified"])
            proof["free_only_observed"] = True
            (proof_dir / "proof.json").write_text(json.dumps(proof), encoding="utf-8")
            self.assertTrue(providers.registry()["router"]["free_only_verified"])
