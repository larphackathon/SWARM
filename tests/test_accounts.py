import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core.accounts import Broker, Profile
from swarm_core import store


class Adapter:
    def __init__(self):
        self.active = "a"
        self.fail = False
        self.allowed = True

    def inspect(self, alias):
        return alias in ("a", "b")

    def switch_allowed(self, source, target, reason):
        return self.allowed

    def activate(self, alias):
        self.active = alias

    def verify(self, alias):
        return self.active == alias and not (self.fail and alias == "b")


class AccountTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".agent-test-sandbox").mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / ".agent-test-sandbox")
        self.addCleanup(self.tmp.cleanup)
        self.patch = patch.object(store, "RUNTIME", Path(self.tmp.name))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.adapter = Adapter()
        self.broker = Broker([Profile("a", "provider", True, True), Profile("b", "provider", True, True)],
                             {"provider": self.adapter})

    def test_verified_switch(self):
        self.assertTrue(self.broker.switch("a", "b", "owner-request")["verified"])
        self.assertEqual(self.adapter.active, "b")

    def test_quota_evasion_and_policy_denied(self):
        with self.assertRaises(PermissionError):
            self.broker.switch("a", "b", "quota-exhausted")
        self.adapter.allowed = False
        with self.assertRaises(PermissionError):
            self.broker.switch("a", "b", "degraded")
        self.assertEqual(self.adapter.active, "a")

    def test_failed_auth_restores_previous(self):
        self.adapter.fail = True
        with self.assertRaises(RuntimeError):
            self.broker.switch("a", "b", "owner-request")
        self.assertEqual(self.adapter.active, "a")

    def test_no_adapter_or_authorization(self):
        broker = Broker([Profile("a", "provider", True, True), Profile("b", "provider")])
        with self.assertRaises(PermissionError):
            broker.switch("a", "b", "owner-request")

    def test_qwen_advice_does_not_override_gate(self):
        with patch.object(self.broker, "advise", return_value={"action": "recommend", "target": "b"}):
            with self.assertRaises(PermissionError):
                self.broker.coordinate("a", "quota-exhausted", "Synthetic situation")
        self.assertEqual(self.adapter.active, "a")
