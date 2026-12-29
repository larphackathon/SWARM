import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from swarm_core import candidate_formats as formats


class CandidateFormatTests(unittest.TestCase):
    def test_request_shapes_and_limits(self):
        groq = formats.request_body("groq", "openai/gpt-oss-20b", "Add 2 and 3", 64)
        gemini = formats.request_body("gemini", "gemini-3.1-flash-lite", "Add 2 and 3", 64)
        self.assertEqual(groq["max_completion_tokens"], 64)
        self.assertEqual(gemini["generationConfig"]["maxOutputTokens"], 64)
        with self.assertRaises(ValueError):
            formats.request_body("groq", "unknown", "test")
        with self.assertRaises(ValueError):
            formats.request_body("gemini", "gemini-3.1-flash-lite", "test", 0)

    def test_groq_response_identity_and_usage(self):
        result = formats.response_evidence("groq", {"model": "openai/gpt-oss-20b",
            "choices": [{"finish_reason": "stop", "message": {"content": "5"}}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 1}})
        self.assertEqual(result["models"], ["openai/gpt-oss-20b"])
        self.assertEqual(result["usage"]["output_tokens"], 1)

    def test_gemini_unknown_identity_and_incomplete_response(self):
        payload = {"candidates": [{"finishReason": "STOP", "content": {"parts": [
            {"text": "internal", "thought": True}, {"text": "5"}]}}]}
        self.assertEqual(formats.response_evidence("gemini", payload)["models"], [])
        self.assertEqual(formats.response_evidence("gemini", payload)["text"], "5")
        payload["candidates"][0]["finishReason"] = "MAX_TOKENS"
        with self.assertRaises(ValueError):
            formats.response_evidence("gemini", payload)
