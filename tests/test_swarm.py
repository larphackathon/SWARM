import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import bridge, contracts, lead, providers, store, terminal, workflow
from swarm_core.paths import project_path


class SwarmTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".agent-test-sandbox").mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / ".agent-test-sandbox")
        self.base = Path(self.tmp.name)
        self.patch = patch.object(store, "RUNTIME", self.base / "runtime")
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.tmp.cleanup)
        config = self.base / "config"
        proof_dir = config / "provider-evidence"
        proof_dir.mkdir(parents=True)
        routes = {}
        for name, scope, roles in (("claude-sonnet", ["lead", "coding", "planning", "review"], ["lead", "specialist"]),
                                   ("claude-opus", ["read-tool"], ["specialist"])):
            model = name.split("-")[1]
            evidence = "config/provider-evidence/" + name + ".json"
            (self.base / evidence).write_text(json.dumps({"verified": True, "provider": name, "model": model,
                "runtime": "claude", "scope": scope}), encoding="utf-8")
            routes[name] = {"runtime": "claude", "model": model, "enabled": True, "verified": True,
                            "roles": roles, "capabilities": scope, "ratings": {}, "evidence": evidence}
        registry_path = config / "swarm-providers.json"
        registry_path.write_text(json.dumps(routes), encoding="utf-8")
        for attribute, value in (("ROOT", self.base), ("REGISTRY", registry_path), ("RUNTIME", self.base / "runtime")):
            fixture = patch.object(providers, attribute, value)
            fixture.start()
            self.addCleanup(fixture.stop)

    def plan(self):
        return {"version": 1, "kind": "terminal", "goal": "Test",
                "actions": [{"type": "write", "path": (self.base / "test.txt").relative_to(ROOT).as_posix(),
                             "content": "hello", "expected_sha256": None}]}

    def test_traversal_and_protected_paths(self):
        for path in ("../x", ".git/config", "config/x", ".env", "scripts/swarm.py",
                     "scripts/swarm_core/paths.py", "archive/x", "C:/x"):
            with self.subTest(path=path), self.assertRaises((ValueError, PermissionError)):
                project_path(path)

    def test_approval_required(self):
        record = workflow.submit(self.plan())
        with self.assertRaises(PermissionError):
            workflow.execute(record["id"])
        with patch.object(workflow.sys.stdin, "isatty", return_value=False):
            with self.assertRaises(PermissionError):
                workflow.approve(record["id"])

    def test_approved_execution_and_review(self):
        record = workflow.submit(self.plan())
        with patch.object(workflow.sys.stdin, "isatty", return_value=True), \
             patch.object(workflow.sys.stdout, "isatty", return_value=True), \
             patch("builtins.input", return_value="APPROVE " + record["sha256"]):
            workflow.approve(record["id"])
        result = workflow.execute(record["id"])
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual((self.base / "test.txt").read_text(), "hello")
        with self.assertRaises(PermissionError):
            workflow.execute(record["id"])
        self.assertEqual(workflow.review(record["id"], "accept", "Hash checked")["status"], "reviewed")

    def test_changed_assignment_rejected(self):
        record = workflow.submit(self.plan())
        record["assignment"]["goal"] = "Changed"
        store.save(record)
        with self.assertRaises(PermissionError):
            workflow.execute(record["id"])

    def test_existing_file_requires_matching_hash(self):
        plan = self.plan()
        path = ROOT / plan["actions"][0]["path"]
        path.write_text("old", encoding="utf-8")
        with self.assertRaises(PermissionError):
            terminal.perform(plan["actions"][0])
        plan["actions"][0]["expected_sha256"] = hashlib.sha256(b"old").hexdigest()
        terminal.perform(plan["actions"][0])
        self.assertEqual(path.read_text(), "hello")

    def test_commands_restricted(self):
        contracts.validate_command(["python", "-m", "unittest", "discover", "-s", "tests"])
        contracts.validate_command(["git", "status", "--short"])
        for cmd in (["git", "push"], ["python", "-c", "print(1)"], ["rm", "-rf", "."],
                    ["python", "-m", "unittest", "../outside"]):
            with self.subTest(cmd=cmd), self.assertRaises((ValueError, PermissionError)):
                contracts.validate_command(cmd)

    def test_unknown_fields_and_approval_rejected(self):
        plan = self.plan()
        plan["approved"] = True
        with self.assertRaises(ValueError):
            workflow.submit(plan)

    def test_unverified_cloud_rejected(self):
        plan = {"version": 1, "kind": "cloud", "goal": "Review", "provider": "missing",
                "capabilities": ["review"], "prompt": "Review synthetic data"}
        with self.assertRaises(ValueError):
            workflow.submit(plan)

    def test_candidate_capability_is_not_verified(self):
        plan = {"version": 1, "kind": "cloud", "goal": "Review", "provider": "claude-opus",
                "capabilities": ["architecture"], "prompt": "Review synthetic data"}
        with self.assertRaises(ValueError):
            workflow.submit(plan)

    def test_auto_cloud_route_needs_a_specialist_role(self):
        """A route proven only for general work is never picked for a specialist task."""
        plan = {"version": 1, "kind": "cloud", "goal": "Read", "provider": "auto",
                "capabilities": ["read-tool"], "prompt": "Read this synthetic prompt"}
        with self.assertRaises(ValueError):
            workflow.submit(plan)

    def test_boolean_version_rejected(self):
        plan = self.plan()
        plan["version"] = True
        with self.assertRaises(ValueError):
            workflow.submit(plan)

    def test_redaction(self):
        self.assertNotIn("sensitive", terminal.redact("password=sensitive"))

    def test_lead_output_is_validated_without_execution(self):
        plan = self.plan()
        with patch.object(lead, "confirm_send"), \
             patch.object(lead, "lead_response", return_value=__import__("json").dumps(plan)):
            record = lead.plan("Create a test file")
        self.assertEqual(record["status"], "awaiting_approval")
        self.assertFalse((self.base / "test.txt").exists())

    def test_malformed_lead_response_fails_closed(self):
        with patch.object(lead, "confirm_send"), patch.object(lead, "lead_response", return_value="not JSON"):
            with self.assertRaises(ValueError):
                lead.plan("Test")

    def test_directory_listing(self):
        result = terminal.perform({"type": "list", "path": self.base.relative_to(ROOT).as_posix()})
        self.assertEqual(result["entries"], [])

    def test_cancel_never_executes(self):
        record = workflow.submit(self.plan())
        self.assertEqual(workflow.cancel(record["id"])["status"], "cancelled")
        with self.assertRaises(PermissionError):
            workflow.execute(record["id"])

    def test_native_launcher_uses_manual_permissions(self):
        with patch.object(providers, "executable", return_value="claude"):
            command = providers.lead_command(providers.registry()["claude-sonnet"])
        self.assertEqual(command[command.index("--permission-mode") + 1], "manual")
        self.assertNotIn("--dangerously-skip-permissions", command)

    def test_followup_requires_evidence_and_links_records(self):
        parent = workflow.submit(self.plan())
        with self.assertRaises(ValueError):
            workflow.submit(self.plan(), parent["id"])
        parent["status"] = "failed"
        store.save(parent)
        child = workflow.submit(self.plan(), parent["id"])
        self.assertEqual(child["parent_id"], parent["id"])
        self.assertIn(child["id"], store.load(parent["id"])["children"])

    def test_routing_requires_capabilities(self):
        self.assertEqual(providers.select(providers.registry(), "lead", ["coding"]), "claude-sonnet")
        with self.assertRaises(ValueError):
            providers.select(providers.registry(), "lead", ["architecture"])

    def test_failure_stops_following_actions(self):
        plan = self.plan()
        plan["actions"].insert(0, {"type": "read", "path": (self.base / "missing").relative_to(ROOT).as_posix()})
        record = workflow.submit(plan)
        with patch.object(workflow.sys.stdin, "isatty", return_value=True), \
             patch.object(workflow.sys.stdout, "isatty", return_value=True), \
             patch("builtins.input", return_value="APPROVE " + record["sha256"]):
            workflow.approve(record["id"])
        result = workflow.execute(record["id"])
        self.assertEqual(result["status"], "failed")
        self.assertFalse((self.base / "test.txt").exists())

    def test_recover_never_replays(self):
        record = workflow.submit(self.plan())
        record["status"] = "running"
        store.save(record)
        self.assertEqual(workflow.recover(record["id"])["status"], "interrupted")
        with self.assertRaises(PermissionError):
            workflow.execute(record["id"])

    def test_qwen_brief_is_untrusted(self):
        responses = [{"data": [{"id": bridge.MODEL}]},
                     {"choices": [{"message": {"content": "summary"}}]}]
        with patch.object(bridge, "local_request", side_effect=responses):
            self.assertEqual(bridge.brief("original"),
                             {"user_request": "original", "untrusted_local_summary": "summary"})

    def test_invalid_task_id(self):
        with self.assertRaises(ValueError):
            store.load("../../outside")


if __name__ == "__main__":
    unittest.main()
