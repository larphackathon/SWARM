import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import bridge, providers, specialists, store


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


class LocalCompletionTests(unittest.TestCase):
    def test_specialist_uses_local_completion_result(self):
        completion = {"text": "answer", "models": [bridge.MODEL], "elapsed_ms": 12}
        route = qualified("local-qwen", bridge.MODEL, "qwen")
        with patch.object(bridge, "complete", return_value=completion), \
             patch.object(providers, "registry", return_value={"qwen": route}):
            result = providers.consult(route, "task", ["coding", "role-python"], provider_name="qwen")
        self.assertEqual(result["models"], [bridge.MODEL])
        self.assertEqual(result["text"], "answer")

    def test_generic_coding_alone_never_reaches_the_local_model(self):
        route = qualified("local-qwen", bridge.MODEL, "qwen")
        with patch.object(bridge, "complete") as complete, \
             patch.object(providers, "registry", return_value={"qwen": route}):
            with self.assertRaises(PermissionError):
                providers.consult(route, "task", ["coding"], provider_name="qwen")
        complete.assert_not_called()

    def test_returns_observed_model_and_elapsed_time(self):
        response = {"model": bridge.MODEL, "choices": [{"message": {"content": "5"}}]}
        with patch.object(bridge, "local_request", return_value=response) as request:
            result = bridge.complete("Return 5.")
        self.assertEqual(result["text"], "5")
        self.assertEqual(result["models"], [bridge.MODEL])
        self.assertGreaterEqual(result["elapsed_ms"], 0)
        self.assertEqual(request.call_args.args[0], "/v1/chat/completions")

    def test_missing_completion_is_reported(self):
        with patch.object(bridge, "local_request", return_value={"model": bridge.MODEL, "choices": []}):
            with self.assertRaisesRegex(RuntimeError, "invalid content"):
                bridge.complete("Return 5.")

    def test_unexpected_model_is_not_attributed_to_configured_model(self):
        response = {"model": "different-model", "choices": [{"message": {"content": "5"}}]}
        with patch.object(bridge, "local_request", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "model identity"):
                bridge.complete("Return 5.")
