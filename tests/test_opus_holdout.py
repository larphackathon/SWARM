import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import author_opus_holdout as author


class OpusHoldoutTests(unittest.TestCase):
    def fixture(self):
        return {"version": "python-opus-independent-v1", "cases": [
            {"id": f"fixture-{group}-{i}", "category": f"group-{group}",
             "prompt": f"Synthetic fixture question {group}-{i}", "expected": "1", "scoring": "expr"}
            for group in range(8) for i in range(3)]}

    @unittest.skipUnless((ROOT / "benchmarks/holdouts/python_morning_v1.json").is_file(), "the private holdout is not in this checkout")
    def test_valid_structure(self):
        data = self.fixture()
        self.assertIs(author.validate(data), data)

    def test_duplicate_prompt_rejected(self):
        data = self.fixture()
        data["cases"][1]["prompt"] = data["cases"][0]["prompt"]
        with self.assertRaises(ValueError):
            author.validate(data)

    def test_invalid_expression_rejected(self):
        data = self.fixture()
        data["cases"][0]["expected"] = "("
        with self.assertRaises(SyntaxError):
            author.validate(data)
