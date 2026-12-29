import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from swarm_core import providers


class RegistryDiscoveryTests(unittest.TestCase):
    def test_disabled_openrouter_candidate_is_discovered_without_qualification(self):
        sandbox = Path(__file__).resolve().parents[1] / ".agent-test-sandbox"
        sandbox.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=sandbox) as folder:
            root = Path(folder)
            registry = root / "providers.json"
            registry.write_text(json.dumps({"openrouter": {"runtime": "openrouter",
                "model": "qwen/qwen3-coder:free", "free_only": True, "enabled": False,
                "verified": False, "roles": ["specialist"], "capabilities": []}}), encoding="utf-8")
            with patch.object(providers, "ROOT", root), patch.object(providers, "REGISTRY", registry):
                route = providers.registry()["openrouter"]
            self.assertEqual(route["model"], "qwen/qwen3-coder:free")
            self.assertFalse(route["enabled"])
            self.assertFalse(route["verified"])
            self.assertFalse(route["free_only_verified"])
