import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import muse, providers, specialists, store


def qualified(runtime, model, name):
    """A synthetic route holding complete, current evidence for the Python role."""
    answers = [answer for _, answer in specialists.CORE_CASES["python"]]
    return {"runtime": runtime, "model": model, "enabled": True, "verified": True, "roles": ["specialist"],
            "capabilities": ["coding", "debugging", "role-python"],
            "qualification_evidence": {"role-python": "fixture"},
            "specialist_evaluations": {"python": {
                "provider": name, "model": model, "observed_models": [model],
                "benchmark_sha256": specialists.fingerprint("python"), "case_count": len(answers),
                "at": store.now(), "elapsed_ms": 1, "score": specialists.score_answers("python", answers)}}}


class MuseProviderTests(unittest.TestCase):
    def test_registry_discovers_muse_but_keeps_it_unqualified_and_disabled(self):
        route = providers.registry()["muse"]
        self.assertEqual(route["runtime"], "local-muse")
        self.assertFalse(route["enabled"])
        self.assertFalse(route["verified"])
        self.assertEqual(route["capabilities"], [])

    def test_request_is_loopback_only_and_redirects_are_rejected(self):
        self.assertEqual(muse.ENDPOINT, "http://127.0.0.1:8082")
        self.assertIsNone(muse._NoRedirect().redirect_request(None, None, None, None, None, None))

    def test_status_separates_runtime_availability_from_disabled_qualification(self):
        health = {"status": "ok"}
        models = {"data": [{"id": muse.MODEL}]}
        with patch.object(muse, "request", side_effect=[health, models]):
            result = muse.status()
        self.assertEqual(result["availability"], "available")
        self.assertTrue(result["identity_verified"])
        self.assertEqual(result["route_state"], "disabled")
        self.assertEqual(result["qualification"], "unqualified")
        self.assertFalse(result["qualified"])

    def test_conversation_context_is_bounded_and_preserves_recent_turns(self):
        history = [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}]
        context = muse.conversation_context(history, "what is next?")
        self.assertIn("User: hello", context)
        self.assertIn("Muse: hi", context)
        self.assertIn("User: what is next?", context)
        with self.assertRaises(ValueError):
            muse.conversation_context([], "x" * 2001)

    def test_completion_validates_identity_content_and_records_latency(self):
        payload = {"model": muse.MODEL, "choices": [{"message": {"content": "READY"}}]}
        with patch.object(muse, "request", return_value=payload) as request:
            result = muse.complete("reply READY", max_tokens=4)
        self.assertEqual(result["text"], "READY")
        self.assertEqual(result["models"], [muse.MODEL])
        self.assertGreaterEqual(result["elapsed_ms"], 0)
        self.assertEqual(request.call_args.args[0], "/v1/chat/completions")

    def test_completion_rejects_wrong_model_and_empty_content(self):
        for payload in ({"model": "other", "choices": [{"message": {"content": "x"}}]},
                        {"model": muse.MODEL, "choices": [{"message": {"content": " "}}]}):
            with patch.object(muse, "request", return_value=payload):
                with self.assertRaisesRegex(RuntimeError, "identity"):
                    muse.complete("hello")

    def test_failure_does_not_retry(self):
        with patch.object(muse, "request", side_effect=RuntimeError("offline")) as request:
            with self.assertRaisesRegex(RuntimeError, "offline"):
                muse.complete("hello")
        self.assertEqual(request.call_count, 1)

    def test_reliability_blocks_when_model_is_not_identified(self):
        with patch.object(muse, "status", return_value={"identity_verified": False, "health": "offline"}), \
             patch.object(muse.store, "atomic_json") as save:
            result = muse.reliability([{"prompt": "small request", "expected": "ok"}])
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["cases"], [])
        self.assertIn("resources_before", result)
        self.assertEqual(result["provider"], "muse")
        save.assert_called_once()

    def test_resource_snapshot_preserves_unknown_measurements(self):
        with patch.object(muse, "shutil") as shutil_mock:
            shutil_mock.which.return_value = None
            result = muse.resource_snapshot()
        self.assertEqual(result["vram_free_mb"], None)
        self.assertEqual(result["vram_total_mb"], None)

    def test_reliability_records_correctness_and_survival(self):
        online = {"identity_verified": True, "health": "ok"}
        completion = {"text": "42", "models": [muse.MODEL], "elapsed_ms": 18}
        with patch.object(muse, "status", side_effect=[online, online]), \
             patch.object(muse, "resource_snapshot", return_value={"ram_available_bytes": 123}), \
             patch.object(muse, "complete", return_value=completion), \
             patch.object(muse, "_record_request") as record, \
             patch.object(muse.store, "atomic_json"):
            result = muse.reliability([{"prompt": "math", "expected": "42"}])
        self.assertEqual(result["status"], "complete")
        self.assertTrue(result["cases"][0]["correct"])
        self.assertEqual(result["resources_after"]["ram_available_bytes"], 123)
        record.assert_called_once_with([muse.MODEL], 18, True)

    def test_local_route_consults_adapter_without_claiming_tools(self):
        route = qualified("local-muse", muse.MODEL, "muse")
        with patch.object(muse, "complete", return_value={"text": "ok", "models": [muse.MODEL], "elapsed_ms": 1}), \
             patch.object(providers, "registry", return_value={"muse": route}):
            result = providers.consult(route, "prompt", ["coding", "role-python"], provider_name="muse")
            self.assertEqual(result["models"], [muse.MODEL])
            with self.assertRaisesRegex(ValueError, "read tools"):
                providers.consult(route, "prompt", ["read-tool", "role-python"], provider_name="muse")

    def test_disabled_muse_route_cannot_be_called_through_specialist_consult(self):
        with patch.object(muse, "complete") as complete:
            with self.assertRaisesRegex(PermissionError, "disabled"):
                providers.consult({"runtime": "local-muse", "enabled": False, "verified": False}, "prompt", ["coding"])
        complete.assert_not_called()


if __name__ == "__main__":
    unittest.main()
