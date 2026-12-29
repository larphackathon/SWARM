from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from swarm_core import openrouter

MODEL = "qwen/qwen3-coder:free"


class OpenRouterPilotTests(unittest.TestCase):
    def response(self):
        return {"model": MODEL, "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "5"}}],
                "usage": {"cost": 0, "prompt_tokens": 3, "completion_tokens": 1}}

    def request(self, payload=None, error=None):
        class Opener:
            calls = 0
            def open(inner, req, timeout):
                inner.calls += 1
                inner.body = json.loads(req.data)
                if error:
                    raise error
                return io.BytesIO(payload if isinstance(payload, bytes) else json.dumps(payload).encode())
        opener = Opener()
        with patch.dict(openrouter.os.environ, {"OPENROUTER_API_KEY": "fixture"}), \
             patch.object(openrouter.urllib.request, "build_opener", return_value=opener):
            try:
                result = openrouter.complete(MODEL, "Compute 2 + 3")
            finally:
                self.last_opener = opener
        return result

    def test_success_is_bounded_and_free(self):
        result = self.request(self.response())
        self.assertEqual(result["models"], [MODEL])
        self.assertEqual(self.last_opener.body["provider"]["max_price"], {"prompt": 0, "completion": 0, "request": 0})
        self.assertFalse(self.last_opener.body["provider"]["allow_fallbacks"])
        self.assertEqual(self.last_opener.calls, 1)

    def test_unreviewed_and_paid_models_never_send(self):
        with patch.object(openrouter.urllib.request, "build_opener") as opener:
            for model in ("qwen/qwen3-coder", "other/model:free", "openrouter/free"):
                with self.assertRaises(PermissionError):
                    openrouter.complete(model, "test")
            opener.assert_not_called()

    def test_invalid_identity_cost_and_response(self):
        for change in (lambda p: p.update(model="other/model:free"),
                       lambda p: p["usage"].pop("cost"), lambda p: p["usage"].update(cost=0.01),
                       lambda p: p["choices"][0].update(finish_reason="length"),
                       lambda p: p.update(choices=[]), lambda p: p.update(error={"code": 500})):
            payload = self.response()
            change(payload)
            with self.assertRaises(openrouter.OpenRouterError):
                self.request(payload)
        with self.assertRaises(openrouter.OpenRouterError):
            self.request(b"not json")

    def test_rate_limit_preserves_hint_without_retry(self):
        err = urllib.error.HTTPError(openrouter.ENDPOINT, 429, "limited", {"Retry-After": "30", "X-Should-Retry": "false"}, None)
        with self.assertRaises(openrouter.OpenRouterError) as caught:
            self.request(error=err)
        self.assertEqual(caught.exception.category, "rate limited")
        self.assertFalse(caught.exception.retry_allowed)
        self.assertIn("reset_at", caught.exception.observation)
        self.assertEqual(self.last_opener.calls, 1)

    def test_unavailable_and_transport_errors_do_not_retry(self):
        for code, category in ((404, "model unavailable"), (402, "credit limit reached"), (503, "provider error")):
            err = urllib.error.HTTPError(openrouter.ENDPOINT, code, "failed", {}, None)
            with self.assertRaises(openrouter.OpenRouterError) as caught:
                self.request(error=err)
            self.assertEqual(caught.exception.category, category)
            self.assertEqual(self.last_opener.calls, 1)
        with self.assertRaises(openrouter.OpenRouterError):
            self.request(error=TimeoutError())
        self.assertEqual(self.last_opener.calls, 1)

    def test_reset_provenance_and_unknown(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        reset = now + timedelta(minutes=1)
        obs = openrouter.retry_observation({"X-RateLimit-Reset": str(int(reset.timestamp() * 1000))}, now)
        self.assertEqual(obs["reset_at"], reset.isoformat())
        self.assertNotIn("reset_at", openrouter.retry_observation({}, now))

    def test_daily_quota_uses_official_request_counts(self):
        payload = {"data": {"free_model_daily_requests": {"limit": 50, "remaining": 10}}}
        class Opener:
            def open(self, req, timeout):
                return io.BytesIO(json.dumps(payload).encode())
        with patch.dict(openrouter.os.environ, {"OPENROUTER_API_KEY": "fixture"}), \
             patch.object(openrouter.urllib.request, "build_opener", return_value=Opener()):
            result = openrouter.usage_snapshot()
        self.assertEqual(result["remaining_percent"], 20)
        self.assertEqual(result["source"], "official-api")
        self.assertEqual(result["window"], "daily")
