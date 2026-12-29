"""Several accounts that take over from each other. Every service here is a stand-in on this PC; nothing is sent to a provider and nothing costs money."""
import json
import os
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from tests.test_chat import ChatTests as ChatBase
from tests.test_engine import Base, soon
import auto_swarm as engine
import auto_swarm_accounts as accounts
import auto_swarm_ais as ais
import auto_swarm_base as base
import auto_swarm_changes as changes
import auto_swarm_claude as claude
import auto_swarm_codex as codex
import auto_swarm_operator as op
import auto_swarm_providers as providers

FAKE_CODEX = '''import json, os, sys
from pathlib import Path
mode = Path(sys.argv[1]).read_text().strip()
args = sys.argv[2:]
if args == ["--version"]: print("codex-cli 9.9.9"); sys.exit()
if args == ["login", "status"]:
    print({"out": "Not logged in", "key": "Logged in using an API key - sk-hidden"}.get(mode, "Logged in using ChatGPT"), file=sys.stderr); sys.exit()
Path(sys.argv[1]).with_suffix(".args").write_text(json.dumps({"args": args, "keys": [k for k in os.environ if k.startswith("OPENAI")]}))
prompt = sys.stdin.buffer.read().decode()
say = lambda **k: print(json.dumps(k), flush=True)
say(type="thread.started", thread_id="t"); say(type="turn.started")
if mode == "tool": say(type="item.started", item={"type": "command_execution", "command": "dir"})
if mode in ("limit", "vague"):
    say(type="turn.failed", error={"message": "You've hit your usage limit." + (" Try again in 2 hours 5 minutes." if mode == "limit" else "")}); sys.exit(1)
say(type="item.completed", item={"type": "agent_message", "text": json.dumps({"got": len(prompt)})})
say(type="turn.completed", usage={"input_tokens": 7, "output_tokens": 3})
'''


class Service(BaseHTTPRequestHandler):
    """Answers like an OpenAI-style service, OpenAI's Responses API and Anthropic's Messages API."""
    status, headers_out, seen, models, body = 200, {}, [], [], None

    def _send(self, status, body, headers=None):
        raw = json.dumps(body).encode()
        self.send_response(status)
        for k, v in {**(headers or {}), "Content-Length": str(len(raw))}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        Service.seen.append((self.path, dict(self.headers), None))
        self._send(Service.status, {"data": Service.models}, Service.headers_out)

    def do_POST(self):
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Service.seen.append((self.path, dict(self.headers), asked))
        if Service.status != 200:
            return self._send(Service.status, Service.body or {"error": {"message": "slow down"}}, Service.headers_out)
        if self.path.endswith("/responses"):
            return self._send(200, {"model": asked["model"], "output": [{"type": "message", "content": [{"type": "output_text", "text": "hi"}]}], "usage": {"input_tokens": 4, "output_tokens": 1}}, Service.headers_out)
        if self.path.endswith("/messages"):
            return self._send(200, {"model": asked["model"], "content": [{"type": "text", "text": "hi"}], "stop_reason": "end_turn", "usage": {"input_tokens": 4, "output_tokens": 1}}, Service.headers_out)
        self._send(200, {"model": asked["model"], "choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 4, "completion_tokens": 1}}, Service.headers_out)

    def log_message(self, *a):
        pass


class Switching(Base):
    def setUp(self):
        super().setUp()
        server = ThreadingHTTPServer(("127.0.0.1", 0), Service)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"
        Service.status, Service.headers_out, Service.seen, Service.models, Service.body = 200, {}, [], [], None
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for name in base.SECRET_ENV_NAMES:
            os.environ.pop(name, None)
        self.file, vault = self.root / "accounts.json", self.root / "vault"
        for name in ("load_accounts_raw", "list_accounts", "resolve_account", "resolve_credential", "note_failure", "record_account_result", "record_limits", "test_account", "connect_account", "update_account"):
            real = getattr(accounts, name)
            extra = {"vault_dir": vault} if name in ("resolve_credential", "test_account", "connect_account") else {}

            def moved(*a, _real=real, _extra=extra, _name=name, **k):
                if _name == "load_accounts_raw":
                    return _real(self.file)
                return _real(*(x for x in a if x != accounts.ACCOUNTS_FILE), **{"accounts_file": self.file, **_extra, **k}) if not any(isinstance(x, Path) for x in a) else _real(*(self.file if isinstance(x, Path) else x for x in a), **{**_extra, **k})
            self.patch(accounts, name, moved)
        self.patch(accounts, "OPENAI_STYLE", {p: self.url + "/v1" for p in accounts.OPENAI_STYLE})
        self.patch(providers, "LEDGER_FILE", self.root / "ledger.jsonl")
        self.patch(providers, "load_routing", lambda *a: json.loads(json.dumps(providers.DEFAULT_ROUTING)))
        self.patch(claude, "STATE_FILE", self.root / "claude.json")
        self.patch(claude, "find", lambda: None)
        self.patch(codex, "find", lambda: None)
        self.state = engine.default_state()
        self.patch(engine, "load_state", lambda *a: self.state)

    def connect(self, provider, **kw):
        if provider == "freellmapi":
            kw.setdefault("base_url", self.url)  # never the real one that may run on this PC
        return accounts.connect_account(provider.title(), provider, "k" * 24 + provider, **kw)["id"]

    def model(self, provider, name, **kw):
        m = self.state["models"][f"{provider}:{name}"] = {"provider": provider, "model": name, "key": f"{provider}:{name}", "free_verified": True, **kw}
        return m

    def ask(self, meta, scope="job", **kw):
        with base.attributed(role="mainlead", scope=scope, **kw):
            return engine.call_model(meta, [{"role": "system", "content": "s"}, {"role": "user", "content": "hello"}])

    def refused(self, meta, **kw):
        with self.assertRaises(base.ProviderError) as ctx:
            self.ask(meta, **kw)
        return ctx.exception

    # ---- money

    def test_an_account_that_bills_is_used_only_as_far_as_the_owner_allowed(self):
        aid = self.connect("openai")
        meta = self.model("openai", "gpt-6.2-sol", free_verified=False, paid=True)
        free = self.model("groq", "openai/gpt-oss-120b")
        self.connect("groq")
        self.assertEqual(self.refused(meta).category, "paid_blocked")
        self.assertEqual(Service.seen, [])  # nothing was sent
        self.assertNotIn(meta["key"], [m["key"] for m in engine.rank_leads(self.state)])
        self.ask(meta, chosen_account=aid)  # the owner picked it for this message
        self.assertEqual(self.refused(meta).category, "paid_blocked")
        accounts.update_account(aid, auto_paid=True)
        self.assertEqual([m["key"] for m in engine.rank_leads(self.state)], [free["key"], meta["key"]])  # after everything that is free
        self.ask(meta)
        accounts.update_account(aid, paid_a_day=2)
        self.assertEqual(self.refused(meta).category, "paid_blocked")
        self.assertEqual(self.refused(meta, chosen_account=aid).category, "paid_blocked")  # the ceiling holds for a chosen one too
        self.assertEqual(len(Service.seen), 2)

    def test_only_an_account_that_bills_has_the_switch(self):
        with self.assertRaises(ValueError):
            accounts.update_account(self.connect("groq"), auto_paid=True)
        for bad in (0, True, 10 ** 6):
            with self.assertRaises(ValueError):
                accounts.update_account(self.connect("xai"), paid_a_day=bad)

    def test_a_free_mark_cannot_open_a_paid_provider(self):
        self.connect("mistral")
        self.assertEqual(self.refused(self.model("mistral", "mistral-large-latest")).category, "paid_blocked")
        self.assertEqual(self.refused({"provider": "groq", "model": "m", "key": "groq:m", "free_verified": False, "paid": True}).category, "paid_blocked")

    def test_each_paid_service_is_asked_in_its_own_format(self):
        for provider, path in (("openai", "/v1/responses"), ("anthropic", "/v1/messages"), ("deepseek", "/v1/chat/completions")):
            aid = self.connect(provider)
            self.assertEqual(self.ask(self.model(provider, "m", free_verified=False, paid=True), chosen_account=aid)["text"], "hi")
            where, headers, body = Service.seen[-1]
            self.assertEqual(where, path)
            self.assertEqual("X-Api-Key" in {k.title() for k in headers}, provider == "anthropic")
            if provider == "openai":
                self.assertIs(body["store"], False)

    # ---- limits, warnings and who takes over

    def test_a_limit_moves_the_work_and_the_reset_is_remembered(self):
        g, z = self.connect("groq"), self.connect("zai")
        a, b = self.model("groq", "qwen/qwen3.8-27b"), self.model("zai", "glm-4.7-flash")
        Service.status, Service.headers_out = 429, {"Retry-After": "600"}
        e = self.refused(a)
        self.assertAlmostEqual((datetime.fromisoformat(e.resets_at) - datetime.now(timezone.utc)).total_seconds(), 600, delta=5)
        Service.status, Service.headers_out = 200, {}
        told = self.ask(b)["changes"]
        self.assertEqual([(c["from"]["id"], c["to"]["id"], c["kind"], c["until"]) for c in told], [(g, z, "limit", e.resets_at)])
        self.assertEqual(json.loads(changes.CHANGES_FILE.read_text())[0]["until"], e.resets_at)  # on disk, so a restart keeps it
        self.assertIsNone(accounts.resolve_account("groq", model="qwen/qwen3.8-27b"))
        self.assertEqual(self.ask(b)["changes"], [])

    def test_a_second_account_does_not_dodge_a_limit(self):
        self.connect("groq")
        self.connect("groq")
        Service.status = 429
        self.assertFalse(self.refused(self.model("groq", "m")).try_other_account)
        self.assertIsNone(accounts.resolve_account("groq", model="m"))
        for provider in ("openrouter", "groq", "gemini", "cloudflare", "nvidia", "openai", "anthropic"):
            self.assertFalse(accounts.may_pool(provider), provider)

    def test_the_owner_is_warned_once_below_ten_percent(self):
        g, z = self.connect("groq"), self.connect("zai")
        self.model("zai", "glm-4.7-flash")
        meta = self.model("groq", "m")
        Service.headers_out = {"X-RateLimit-Limit-Requests": "100", "X-RateLimit-Remaining-Requests": "11", "X-RateLimit-Reset-Requests": "1h0m0s"}
        self.assertEqual(self.ask(meta)["changes"], [])
        Service.headers_out["X-RateLimit-Remaining-Requests"] = "9"
        c, = self.ask(meta)["changes"]
        self.assertEqual((c["kind"], c["warn"], c["from"]["id"], c["to"]["id"]), ("low", True, g, z))
        self.assertIsNotNone(c["until"])
        self.assertEqual(self.ask(meta)["changes"], [])
        self.assertEqual(engine._short_accounts(), set())  # a limit of one model leaves the others
        self.assertEqual(changes.recent()[0]["id"], c["id"])

    def test_a_limit_for_each_minute_is_no_warning(self):
        rows = [{"name": "m: tokens per minute", "unit": "tokens", "limit": 100, "remaining": 1}, {"name": "Requests", "unit": "requests", "limit": 100, "remaining": None}]
        self.assertIsNone(providers.nearly_used(rows, "m"))
        self.assertTrue(providers.nearly_used([{"name": "5 hours", "unit": "percent", "limit": 100, "remaining": 9}]))

    def test_own_count_is_marked_and_nothing_is_made_up(self):
        until = accounts.next_pacific_midnight()
        a = {"id": "g", "provider": "gemini", "limits": [{"name": "gemini-3.5-flash: requests per day", "unit": "requests", "limit": 20, "remaining": None, "used": None, "resets_at": None}, {"name": "x", "limit": None, "remaining": None}]}
        rows = [{"account_id": "g", "requested_model": "gemini-3.5-flash", "ok": True, "at": base.iso_now()}] * 3 + [{"account_id": "g", "requested_model": "gemini-3.5-flash", "ok": True, "at": (until - timedelta(days=3)).isoformat()}]
        providers.LEDGER_FILE.write_text("".join(json.dumps(r) + "\n" for r in rows))
        day, other = providers.limits_of(a)
        self.assertEqual((day["used"], day["remaining"], day["source"], day["resets_at"]), (3, 17, "counted", until.isoformat()))
        self.assertIsNone(other["remaining"])

    def test_what_costs_nothing_to_count_shows_requests_and_tokens(self):
        self.connect("groq")
        aid = accounts.list_accounts(include_local=False)[0]["id"]
        self.ask(self.model("groq", "m"))
        self.assertEqual((providers.today()[aid], providers.today()[f"{aid}|m"]["requests"]), ({"requests": 1, "tokens": 5, "failed": 0}, 1))

    def test_strong_models_lead_before_light_ones(self):
        self.connect("groq")
        for name in ("tiny-lite", "someone/finetune-70b", "openai/gpt-oss-120b"):
            self.model("groq", name)
        self.state["stats"]["groq:tiny-lite"] = {"roles": {"mainlead": {"attempts": 9, "passed": 9}}}
        self.assertEqual([m["model"] for m in engine.rank_leads(self.state)], ["openai/gpt-oss-120b", "someone/finetune-70b", "tiny-lite"])

    # ---- keys

    def test_a_key_never_follows_a_redirect_or_a_new_address(self):
        Service.status, Service.headers_out = 302, {"Location": self.url + "/elsewhere"}
        aid = self.connect("groq")
        self.assertFalse(accounts.test_account(aid)["ok"])
        self.assertEqual([p for p, *_ in Service.seen], ["/v1/models"])
        gate = self.connect("freellmapi")
        with self.assertRaisesRegex(ValueError, "never sent to a new address"):
            accounts.update_account(gate, base_url="https://elsewhere.example")
        accounts.update_account(gate, base_url="http://127.0.0.1:4000")

    def test_no_key_in_what_is_stored_or_shown(self):
        secret = "k" * 24 + "groq"
        self.connect("groq")
        self.ask(self.model("groq", "m"))
        shown = json.dumps([accounts.list_accounts(), accounts.catalogue(), changes.recent()]) + self.file.read_text() + providers.LEDGER_FILE.read_text()
        self.assertNotIn(secret, shown)
        for blob in (self.root / "vault").iterdir():
            self.assertNotIn(secret.encode(), blob.read_bytes())

    def test_only_free_or_confirmed_models_are_offered(self):
        self.connect("zai")
        self.assertEqual({m["model"] for m in providers.discover_zai()}, set(providers.ZAI_FREE))
        self.connect("cloudflare", account_ref="a" * 32)
        self.assertEqual(providers.discover_cloudflare(), [])  # the free plan was not confirmed
        with self.assertRaises(ValueError):
            self.connect("cloudflare", account_ref="../../x")
        self.connect("openai")
        Service.models = [{"id": "gpt-6.2-sol", "created": 2}, {"id": "gpt-5.1-sol", "created": 1}, {"id": "gpt-image-3"}]
        found = providers.discover_paid("openai")
        self.assertEqual([(m["model"], m["paid"], m["free_verified"]) for m in found], [("gpt-6.2-sol", True, False)])


class CodexTests(Base):
    def setUp(self):
        super().setUp()
        self.mode, script = self.root / "mode", self.root / "fake_codex.py"
        script.write_text(FAKE_CODEX)
        self.mode.write_text("ok")
        self.patch(codex, "WORK_DIR", self.root / "work")
        self.patch(codex, "find", lambda: sys.executable)
        self.patch(codex, "_command", lambda path: [path, str(script), str(self.mode)])
        self.patch(providers, "LEDGER_FILE", self.root / "ledger.jsonl")
        self.meta = {"provider": "codex", "model": "default", "key": "codex:default", "free_verified": False}

    def ask(self):
        return engine.call_model(self.meta, [{"role": "user", "content": "héllo"}], timeout=30)

    def test_it_is_off_until_connected_and_runs_without_tools(self):
        self.assertEqual((codex.leads(), codex.account()), ([], None))
        codex.connect(True)
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "x" * 20}):
            r = self.ask()
        self.assertEqual((r["account_id"], r["usage"]["prompt_tokens"], codex.leads()[0]["key"]), (codex.ACCOUNT_ID, 7, "codex:default"))
        ran = json.loads(self.mode.with_suffix(".args").read_text())
        self.assertEqual((ran["keys"], ran["args"][ran["args"].index("--sandbox") + 1]), ([], "read-only"))
        self.assertTrue({"shell_tool", "unified_exec", "apps"} <= set(ran["args"]))
        self.assertNotIn("héllo", " ".join(ran["args"]))

    def test_a_sign_in_that_bills_is_refused(self):
        self.mode.write_text("key")
        codex.connect(True)
        self.assertEqual((codex.status()["status"], codex.leads()), ("blocked", []))
        self.assertNotIn("sk-hidden", codex.STATE_FILE.read_text())

    def test_it_is_stopped_when_it_starts_a_tool(self):
        codex.connect(True)
        self.mode.write_text("tool")
        with self.assertRaisesRegex(base.ProviderError, "began to use a tool"):
            self.ask()

    def test_its_limit_and_reset_are_remembered(self):
        for mode, known in (("limit", True), ("vague", False)):
            codex.STATE_FILE.unlink(missing_ok=True)
            changes.CHANGES_FILE.unlink(missing_ok=True)
            self.mode.write_text("ok")
            codex.connect(True)
            self.mode.write_text(mode)
            with self.assertRaises(base.ProviderError):
                self.ask()
            now, told = codex.status(), changes.recent()[0]
            self.assertEqual((now["status"], now["until_known"], codex.leads()), ("resting", known, []))
            self.assertEqual((told["from"]["id"], told["kind"], bool(told["until"])), (codex.ACCOUNT_ID, "limit", known))
            if known:
                self.assertAlmostEqual((datetime.fromisoformat(told["until"]) - datetime.now(timezone.utc)).total_seconds(), 7500, delta=20)


class ChatSwitching(ChatBase):
    """Only the new parts; the inherited tests run in their own file."""

    def setUp(self):
        super().setUp()
        self.opened = []
        actions = {**op.ACTIONS, "open_app": (op.ACTIONS["open_app"][0], lambda p, c: self.opened.append(p) or {"opened": p["app"]}, "{}"),
                   "open_url": (op.ACTIONS["open_url"][0], lambda p, c: self.opened.append(p) or {}, "{}"), "list_processes": (op._fixed(1, ""), lambda p, c: {"processes": [{"ProcessName": "x", "MB": 2048}]}, "{}")}
        for target, name, value in ((op, "ACTIONS", actions), (op, "OPERATOR", op.Operator())):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_an_app_opens_only_after_the_owner_agrees(self):
        for yes, state, opened in ((True, "done", [{"app": "notepad"}]), (False, "refused", [])):
            self.opened.clear()
            c = self.talk({"do": "open", "app": "notepad", "text": "I would open Notepad."})
            a = self.say(c, "I want to write something, open Notepad")["approval"]
            self.assertEqual((a["state"], a["text"], self.opened), ("waiting", "Open the app notepad on this PC", []))
            op.OPERATOR.decide(a["id"], yes)
            self.assertEqual((c.history(self.ws)["messages"][-1]["approval"]["state"], self.opened), (state, opened))
            with self.assertRaises(KeyError):
                op.OPERATOR.decide(a["id"], True)  # one answer for one action

    def test_simple_wishes_need_no_ai(self):
        c = self.talk({"do": "answer", "text": "x"})
        for text in ("check my RAM", "How much memory usage is there?", "open Notepad", "please open the calculator app"):
            self.say(c, text)
        self.assertEqual((self.asked, len(op.OPERATOR.pending)), ([], 2))
        self.say(c, "make a page that shows how much RAM a game needs")
        self.say(c, "open the project notes")
        self.assertEqual(len(self.asked), 2)

    def test_shells_and_paths_are_not_opened(self):
        for app in ("powershell", "cmd", "C:\\x\\evil.exe", "..\\x"):
            said = self.say(self.talk({"do": "open", "app": app, "text": "x"}), "open it")
            self.assertEqual((said["state"], said.get("approval"), op.OPERATOR.pending), ("failed", None, {}))

    def test_a_request_does_not_outlive_swarm(self):
        c = self.talk({"do": "open", "url": "https://example.com", "text": "x"})
        self.say(c, "open example.com")
        op.OPERATOR.pending.clear()
        self.assertEqual(c.history(self.ws)["messages"][-1]["approval"]["state"], "expired")
        self.assertEqual(self.opened, [])

    def test_the_memory_is_read_by_swarm_itself(self):
        said = self.say(self.talk({"do": "pc", "text": "You have 999 GB."}), "is there enough RAM here for a big game?")
        self.assertRegex(said["text"], r"Memory: [\d.]+ GB free of")
        self.assertIn("x (2.0 GB)", said["text"])
        self.assertNotIn("999", said["text"])

    def test_a_nearly_used_ai_writes_a_handover_for_the_next(self):
        low = {"id": "c-1", "kind": "low", "warn": True, "from": {"id": "a", "name": "A"}, "to": None}
        c = self.talk({"do": "answer", "text": "Blue it is."})
        plain, first = c.caller, []

        def caller(meta, messages, **k):
            if "handover note" in messages[0]["content"]:
                return {"text": json.dumps({"text": "The owner wants blue."}), "model": "a"}
            return {**plain(meta, messages, **k), "changes": [] if first else first.append(1) or [low]}
        c.caller = caller
        self.assertEqual(self.say(c, "I like blue")["changes"], [low])
        for _ in range(200):
            if c.history(self.ws)["messages"][-1].get("handover"):
                break
            threading.Event().wait(0.02)
        self.say(c, "go on then please")
        self.assertIn("The owner wants blue.", self.asked[-1][1])


for _name in dir(ChatBase):
    if _name.startswith("test_"):
        setattr(ChatSwitching, _name, None)
del ChatBase

if __name__ == "__main__":
    unittest.main()
