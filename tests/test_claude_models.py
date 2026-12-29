"""Choosing Claude Opus, Sonnet or Haiku: through the owner's own sign-in, or through an Anthropic key that bills. The program and the service are stand-ins."""
import json
import sys
import time
import unittest
from unittest import mock

from tests import test_chat, test_engine, test_switching
from tests.test_engine import FAKE
import auto_swarm as engine
import auto_swarm_ais as ais
import auto_swarm_base as base
import auto_swarm_chat as chat
import auto_swarm_claude as claude

# Haiku's plan says no in "nohaiku". In "opusfull" only Opus has reached its own weekly limit.
PER_MODEL = FAKE.replace('prompt = sys.stdin.read()\n', '''prompt = sys.stdin.read()
model = args[args.index("--model") + 1]
if mode == "nohaiku" and model == "haiku": print(json.dumps({"type": "result", "is_error": True, "result": "There's an issue with the selected model (haiku). It may not exist or you may not have access to it."})); sys.exit(1)
if mode == "opusfull" and model == "opus": print(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "rateLimitType": "seven_day_opus", "resetsAt": int(time.time()) + 3600}})); sys.exit(1)
''').replace('"claude-opus-9"', 'f"claude-{model}-9"')


class Models(test_engine.ClaudeTests):
    def setUp(self):
        super().setUp()
        (self.root / "fake.py").write_text(PER_MODEL)

    def one(self, model):
        with base.attributed(role="mainlead"):
            return engine.call_model({"provider": "claude", "model": model, "key": f"claude:{model}"}, [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}], timeout=20)

    def can(self):
        return {c["name"]: c["can_answer"] for c in claude.choices()}

    def test_each_model_answers_under_its_own_name_and_haiku_never_leads_by_itself(self):
        for model in claude.MODELS:
            self.assertEqual(self.one(model)["model"], f"claude-{model}-9")
            args = json.loads(self.mode.with_suffix(".args").read_text())
            self.assertEqual(args[args.index("--model") + 1], model)
        self.assertEqual([m["model"] for m in claude.leads()], ["opus", "sonnet"])
        self.assertEqual([m["model"] for m in claude.leads("haiku")], ["haiku"])
        self.assertEqual([(c["id"], c["model"]) for c in claude.choices()], [(f"local:claude/{m}", f"claude-{m}-9") for m in ("opus", "sonnet", "haiku")])

    def test_a_web_search_is_its_only_tool_and_only_when_a_message_needs_it(self):
        def tools():
            args = json.loads(self.mode.with_suffix(".args").read_text())
            return args[args.index("--tools") + 1], "--allowedTools" in args
        self.one("opus")
        self.assertEqual(tools(), ("", False))
        with base.attributed(look_up=True):
            self.one("opus")
        self.assertEqual(tools(), ("WebSearch", True))

    def test_the_model_that_wrote_the_answer_is_named_not_the_one_behind_the_search(self):
        fake = (self.root / "fake.py").read_text()
        (self.root / "fake.py").write_text(fake.replace('prompt = sys.stdin.read()\n', 'prompt = sys.stdin.read()\nprint(json.dumps({"type": "assistant", "message": {"model": "claude-opus-9"}}))\nprint(json.dumps({"type": "result", "result": "found", "modelUsage": {"claude-haiku-9": {"outputTokens": 900}, "claude-opus-9": {"outputTokens": 5}}, "usage": {}})); sys.exit(0)\n', 1))
        self.assertEqual(self.one("opus")["model"], "claude-opus-9")

    def test_a_model_the_plan_does_not_include_is_said_so_and_the_others_go_on(self):
        self.set("nohaiku")
        with self.assertRaises(base.ProviderError) as ctx:
            self.one("haiku")
        self.assertEqual(ctx.exception.category, "model_unavailable")
        self.assertIn("does not include Claude Haiku", str(ctx.exception))
        self.assertEqual(self.can(), {"Claude Opus": True, "Claude Sonnet": True, "Claude Haiku": False})
        self.assertEqual(self.one("sonnet")["model"], "claude-sonnet-9")
        claude._save(plan="max")  # another plan may include it
        self.assertTrue(self.can()["Claude Haiku"])

    def test_a_limit_of_one_model_rests_only_that_model(self):
        self.set("opusfull")
        with self.assertRaises(base.ProviderError):
            self.one("opus")
        self.assertEqual((claude.status()["status"], [m["model"] for m in claude.leads()]), ("ready", ["sonnet"]))
        self.assertTrue(next(c for c in claude.choices() if c["name"] == "Claude Opus")["until"])

    def test_a_full_window_of_one_model_does_not_stop_the_plan(self):
        claude.check()
        claude._save(limits=[{"name": "Weekly window, Opus", "used": 99, "resets_at": test_engine.soon(900)}])
        self.assertEqual([m["model"] for m in claude.leads()], ["sonnet"])
        claude._save(limits=[{"name": "Weekly window", "used": 99, "resets_at": test_engine.soon(900)}])
        self.assertEqual((claude.leads(), set(self.can().values())), ([], {False}))


class Asking(test_chat.ChatTests):
    PLAN = {"provider": "claude", "id": "local:claude", "name": "Claude", "cost": "plan", "choose": [{"id": f"local:claude/{k}", "name": n, "model": None, "can_answer": k != "sonnet", "why": None if k != "sonnet" else "Your Claude plan does not include Claude Sonnet.", "until": None} for k, n in claude.MODELS.items()]}

    def setUp(self):
        super().setUp()
        rows = lambda *a: [{"can_answer": True, "auto_paid": False, "place": "cloud", "state": "ready", "why": None, "until": None, "model": None, **self.PLAN}]  # noqa: E731
        lead = lambda only=None: [{"provider": "claude", "model": k, "key": f"claude:{k}"} for k in ((only,) if only else claude.LEADS)]  # noqa: E731
        for p in (mock.patch.object(ais, "rows", rows), mock.patch.object(claude, "leads", lead)):
            p.start()
            self.addCleanup(p.stop)

    def said(self, c, text, **kw):
        c.send(self.ws, text, **kw)
        while c.busy:
            time.sleep(0.01)
        return c.history(self.ws)["messages"][-1]

    def test_choosing_naming_and_switching(self):
        c = self.talk(*[{"do": "answer", "text": "Hello."}] * 4)
        self.assertEqual(self.said(c, "hello", ai="local:claude/haiku")["ai"]["name"], "Claude Haiku")
        self.assertEqual(self.said(c, "ask claude haiku what 2+2 is")["ai"]["name"], "Claude Haiku")
        self.assertEqual(self.said(c, "ask Opus what 2+2 is")["ai"]["name"], "Claude Opus")
        m = self.said(c, "switch to haiku")
        self.assertEqual((m["switched"]["id"], c.history(self.ws)["using"]), ("local:claude/haiku", {"id": "local:claude/haiku", "name": "Claude Haiku"}))
        self.assertEqual([k for k, _ in self.asked], ["claude:haiku", "claude:haiku", "claude:opus"])
        self.said(c, "hello again")
        self.assertEqual(self.asked[-1][0], "claude:haiku")
        self.assertIn("does not include", self.said(c, "switch to claude sonnet 5.6")["text"])
        m = self.said(c, "hello", ai="local:claude/sonnet")
        self.assertEqual(m["state"], "failed")
        self.assertIn("does not include", m["error"])
        with self.assertRaises(ValueError):
            c.send(self.ws, "hello", ai="local:claude/other")

    def test_names_and_poems(self):
        self.assertEqual(chat.asked_for("what do claude haiku and sonnet think of tabs"), ["haiku", "sonnet"])
        for text in ("write a haiku about rain", "tell me a haiku", "make a sonnet for my mother"):
            self.assertEqual(chat.asked_for(text), [], text)
        c = self.talk({"do": "answer", "text": "This haiku says that spring is here."})
        self.assertEqual(self.said(c, "what does my poem mean")["text"], "This haiku says that spring is here.")
        self.assertEqual(chat.ai_of("claude:opus", "claude-sonnet-9")["name"], "Claude Sonnet")


class Keys(test_switching.Switching):
    def test_a_key_that_bills_is_used_only_when_its_model_is_chosen(self):
        aid = self.connect("anthropic")
        state = {"models": {m: {"provider": "anthropic", "model": m, "key": f"anthropic:{m}", "paid": True} for m in ("claude-sonnet-9", "claude-haiku-9")}}
        row = {"id": aid, "provider": "anthropic", "can_answer": True, "why": None, "until": None}
        got = {c["name"]: (c["id"], c["model"], c["can_answer"]) for c in ais._choose(row, state)}
        self.assertEqual(got, {"Claude Opus": (f"{aid}/opus", None, False), "Claude Sonnet": (f"{aid}/sonnet", "claude-sonnet-9", True), "Claude Haiku": (f"{aid}/haiku", "claude-haiku-9", True)})
        self.assertIsNone(ais._choose({**row, "provider": "groq"}, state))
        c = chat.Chat(mock.Mock())
        with mock.patch.object(claude, "status", lambda *a, **k: {"connected": False, "why": "Not connected."}), mock.patch.object(claude, "leads", lambda only=None: []):
            rows, why = c._family("haiku", state, [])
            self.assertEqual(rows, [])
            self.assertIn("bills each use", why)
            meta = self.model("anthropic", "claude-haiku-9", free_verified=False, paid=True)
            with mock.patch.object(engine, "rank_leads", lambda s, **k: [meta] if engine.provider_availability()["anthropic"] else []), mock.patch.object(chat.Chat, "_state", lambda *a: ({"models": {}}, None, None)):
                self.assertEqual(c._family("account:anthropic/haiku", state)[0], [])
                with base.attributed(chosen_account=aid):  # what sending a message with this choice does
                    self.assertEqual(c._family("account:anthropic/haiku", state)[0], [meta])
                    self.assertEqual(engine.call_model(meta, [{"role": "user", "content": "hi"}])["text"], "hi")


for _own, _from in ((Models, test_engine.ClaudeTests), (Asking, test_chat.ChatTests), (Keys, test_switching.Switching)):
    for _name in [n for n in dir(_from) if n.startswith("test_") and n not in vars(_own)]:
        setattr(_own, _name, None)

if __name__ == "__main__":
    unittest.main()
