"""FreeLLMAPI adapter and vault wiring, against a loopback stand-in for the gateway.

These cover failure paths only. They are not evidence that the real gateway works.
"""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import auto_swarm  # noqa: E402
import auto_swarm_accounts as accounts  # noqa: E402
import auto_swarm_base as base  # noqa: E402
import auto_swarm_providers as providers  # noqa: E402

KEY = "freellmapi-" + "t" * 24
MODELS = {"data": [
    {"id": "auto"}, {"id": "fusion"},
    {"id": "good-chat", "execution_status": "ready", "context_window": 131072, "supports_tools": True,
     "supports_vision": False, "platforms": ["groq"]},
    {"id": "tired-chat", "execution_status": "exhausted", "context_window": 8192, "platforms": ["google"]},
    {"id": "hand-added", "execution_status": "ready", "platforms": ["custom"]},
]}


class Gateway(BaseHTTPRequestHandler):
    status = 200
    seen: list = []
    cost = None

    def log_message(self, *args):
        pass

    def _reply(self, code, payload, headers=None, ctype="application/json"):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(code)
        for k, v in {"Content-Type": ctype, "Content-Length": str(len(raw)), **(headers or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        ok = self.headers.get("Authorization") == f"Bearer {KEY}"
        self._reply(200 if ok else 401, MODELS if ok else {"error": {"message": "Invalid API key"}})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Gateway.seen.append((self.headers.get("Authorization"), body))
        if Gateway.status != 200:
            self._reply(Gateway.status, {"error": {"message": f"nope {KEY}"}}, {"Retry-After": "42"})
        elif body.get("stream"):
            events = [{"model": "m", "choices": [{"delta": {"content": t}}]} for t in ("Hel", "lo")]
            events += [{"choices": [{"delta": {}, "finish_reason": "stop"}]}, {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 2}}]
            raw = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
            self._reply(200, raw.encode(), {"X-Routed-Via": "groq/good-chat"}, "text/event-stream")
        else:
            self._reply(200, {"model": "good-chat", "choices": [{"finish_reason": "stop", "message": {"content": "hi"}}],
                              "usage": {"prompt_tokens": 5, "completion_tokens": 1, "cost": Gateway.cost}},
                        {"X-Routed-Via": "groq/good-chat", "X-Fallback-Attempts": "1"})


class FreeLLMAPITest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.acc, self.vault, self.ledger = root / "accounts.json", root / "vault", root / "requests.jsonl"
        real_resolve, real_record = accounts.resolve_credential, accounts.record_account_result
        real_account, real_note, real_limits = accounts.resolve_account, accounts.note_failure, accounts.record_limits
        for patcher in (
            mock.patch.object(accounts, "resolve_credential", lambda p, model=None: real_resolve(p, self.acc, self.vault, model)),
            mock.patch.object(accounts, "resolve_account", lambda p, f=None, model=None: real_account(p, f or self.acc, model)),
            mock.patch.object(accounts, "record_account_result", lambda a, **k: real_record(a, **{"accounts_file": self.acc, **k})),
            mock.patch.object(accounts, "note_failure", lambda *a, **k: real_note(*a, accounts_file=self.acc, **k)),
            mock.patch.object(accounts, "record_limits", lambda a, *r, **k: real_limits(a, *r, accounts_file=self.acc, **k)),
            mock.patch.object(providers, "LEDGER_FILE", self.ledger),
            mock.patch.object(auto_swarm.changes, "CHANGES_FILE", root / "changes.json"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        Gateway.status, Gateway.seen, Gateway.cost = 200, [], None

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def connect(self, name="main", key=KEY, **kw):
        return accounts.connect_account(name, "freellmapi", key, base_url=self.url, accounts_file=self.acc, vault_dir=self.vault, **kw)

    def call(self, **kw):
        meta = {"provider": "freellmapi", "model": "auto:smart", "key": "freellmapi:auto:smart", "free_verified": True}
        return auto_swarm.call_model({**meta, **kw}, [{"role": "user", "content": "x"}], timeout=5)

    def test_vault_key_reaches_request_and_nowhere_else(self):
        entry = self.connect()
        with base.attributed(run_id="r1", role="mainlead"):
            resp = self.call()
        self.assertEqual(Gateway.seen[0][0], f"Bearer {KEY}")
        self.assertEqual((resp["routed_via"], resp["model"], resp["fallback_attempts"]), ("groq/good-chat", "good-chat", 1))
        row = json.loads(self.ledger.read_text())
        self.assertEqual((row["run_id"], row["role"], row["account_id"], row["actual_model"]), ("r1", "mainlead", entry["id"], "good-chat"))
        self.assertIsNone(row["cost"])  # not reported stays unknown
        for text in (self.acc.read_text(), self.ledger.read_text(), json.dumps(resp), json.dumps(entry)):
            self.assertNotIn(KEY, text)
        blob = next(self.vault.glob("*.bin")).read_bytes()
        self.assertNotIn(KEY.encode(), blob)

    def test_discovery_uses_reported_status(self):
        self.connect()
        found = {m["model"]: m for m in providers.discover_freellmapi()}
        self.assertNotIn("fusion", found)
        self.assertTrue(found["auto:smart"]["router"])
        self.assertEqual(found["good-chat"]["context_length"], 131072)
        self.assertFalse(found["hand-added"]["free_verified"])
        with mock.patch.object(auto_swarm, "provider_availability", return_value={"freellmapi": True}), \
                mock.patch.object(providers, "load_routing", return_value=json.loads(json.dumps(providers.DEFAULT_ROUTING))):
            ranked = [m["model"] for m in auto_swarm.rank_models({"models": {m["key"]: m for m in found.values()}})]
        self.assertEqual(ranked[0], "auto:smart")
        self.assertNotIn("tired-chat", ranked)
        self.assertNotIn("hand-added", ranked)

    def test_rejected_key_fails_over_but_rate_limit_does_not(self):
        first = self.connect("a", is_default=True)
        second = self.connect("b", key=KEY[:-1] + "u")
        Gateway.status = 429
        with self.assertRaises(base.ProviderError) as ctx:
            self.call()
        self.assertEqual((ctx.exception.category, ctx.exception.cooldown_seconds), ("rate_limited", 42))
        self.assertNotIn(KEY, str(ctx.exception))
        self.assertEqual(accounts.resolve_account("freellmapi")["id"], first["id"])
        accounts.mark_account_cooldown(first["id"], 60, "rate_limited", self.acc)
        self.assertIsNone(accounts.resolve_account("freellmapi"))
        Gateway.status = 401
        accounts.update_account(first["id"], enabled=True, accounts_file=self.acc)
        data = accounts.load_accounts_raw(self.acc)
        data["cooldowns"] = {}
        accounts.save_accounts_raw(data, self.acc)
        with self.assertRaises(base.ProviderError):
            self.call()
        self.assertEqual(accounts.resolve_account("freellmapi")["id"], second["id"])
        self.assertNotIn(KEY, self.ledger.read_text())

    def test_cost_and_unverified_models_are_blocked(self):
        self.connect()
        Gateway.cost = 0.01
        with self.assertRaises(base.ProviderError) as ctx:
            self.call()
        self.assertEqual(ctx.exception.category, "nonzero_cost")
        sent = len(Gateway.seen)
        with self.assertRaises(base.ProviderError) as ctx:
            self.call(free_verified=False)
        self.assertEqual(ctx.exception.category, "paid_blocked")
        self.assertEqual(len(Gateway.seen), sent)

    def test_streaming(self):
        self.connect()
        got = []
        resp = providers.call_openai_compatible("freellmapi", "auto", [{"role": "user", "content": "x"}], 5, on_delta=got.append)
        self.assertEqual((got, resp["text"], resp["usage"]["completion_tokens"]), (["Hel", "lo"], "Hello", 2))

    def test_base_url_rules(self):
        ok = accounts.normalize_base_url
        self.assertEqual(ok("freellmapi", None), "http://127.0.0.1:31415")
        self.assertEqual(ok("freellmapi", "http://localhost:3001/v1/"), "http://localhost:3001")
        for bad in ("http://example.com", "ftp://127.0.0.1", "https://u:p" + "@example.com", "http://127.0.0.1:99999", "https://x.com/?a=b"):
            with self.assertRaises(ValueError, msg=bad):
                ok("freellmapi", bad)

    def test_child_processes_cannot_see_keys(self):
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-" + "or-xxxxxxxxxxxxxxxxxxxx", "GITHUB_TOKEN": "abc"}):
            env = base.scrubbed_env()
        self.assertNotIn("OPENROUTER_API_KEY", env)
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertIn("PATH", {k.upper() for k in env})


if __name__ == "__main__":
    unittest.main()
