"""Accounts, limits, leads, Claude Code and handoffs. The Claude program here is a stand-in; nothing is sent to a provider."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from email.message import Message
from io import BytesIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import auto_swarm as engine  # noqa: E402
import auto_swarm_accounts as accounts  # noqa: E402
import auto_swarm_autonomy as autonomy  # noqa: E402
import auto_swarm_base as base  # noqa: E402
import auto_swarm_claude as claude  # noqa: E402
import auto_swarm_handoffs as handoffs  # noqa: E402
import auto_swarm_mission as mission  # noqa: E402
import auto_swarm_providers as providers  # noqa: E402
from tests.apart import apart  # noqa: E402
from tests.test_mission import MissionTests  # noqa: E402

FAKE = '''import json, sys, time
from pathlib import Path
mode = Path(sys.argv[1]).read_text().strip()
args = sys.argv[2:]
if args == ["--version"]: print("9.9.9 (Claude Code)"); sys.exit()
if args == ["auth", "status"]:
    print(json.dumps({"loggedIn": mode != "out", "authMethod": "console" if mode == "api" else "claude.ai", "subscriptionType": "pro", "email": "private" + "@" + "example.com", "orgName": "Private Org"})); sys.exit()
Path(sys.argv[1]).with_suffix(".args").write_text(json.dumps(args))
prompt = sys.stdin.read()
say = lambda **k: print(json.dumps(k), flush=True)
if mode == "slow": time.sleep(60)
if mode == "expired": say(type="result", is_error=True, result="Please run /login"); sys.exit(1)
used = {"nearly": 0.96, "low": 0.93}.get(mode, 0.4)
say(type="stream_event", event={"delta": {"text": "{"}})
soon = int(time.time()) + 3600
say(type="rate_limit_event", rate_limit_info={"status": "rejected" if mode == "limit" else "allowed", "resetsAt": soon, "isUsingOverage": mode == "extra", "unifiedWindows": {"five_hour": {"utilization": used, "resetsAt": soon}}})
if mode == "limit": say(type="result", is_error=True, result="limit"); sys.exit(1)
say(type="result", is_error=False, result=json.dumps({"got": len(prompt)}), total_cost_usd=0.5, usage={"input_tokens": 2, "cache_creation_input_tokens": 8, "output_tokens": 3},
    modelUsage={"claude-opus-9": {"outputTokens": 3, "contextWindow": 1000000}})
'''


def soon(seconds):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        apart(self, self.root)
        self.patch(autonomy, "SETTINGS_FILE", self.root / "autonomy.json")
        self.patch(engine.changes, "CHANGES_FILE", self.root / "changes.json")
        self.patch(engine.codex, "STATE_FILE", self.root / "codex.json")

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)


class AccountTests(Base):
    def setUp(self):
        super().setUp()
        self.file, self.vault = self.root / "accounts.json", self.root / "vault"
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        for name in base.SECRET_ENV_NAMES:
            os.environ.pop(name, None)
        self.a = self.connect("first", is_default=True)
        self.b = self.connect("second")

    def connect(self, name, provider="freellmapi", **kw):
        return accounts.connect_account(name, provider, "k" * 20 + name, accounts_file=self.file, vault_dir=self.vault, **kw)["id"]

    def pick(self, model=None):
        found = accounts.resolve_account("freellmapi", self.file, model)
        return found and found["id"]

    def fail(self, category, model="m", who=None, **kw):
        return accounts.note_failure(who or self.a, "freellmapi", model, category, category, 60, accounts_file=self.file, **kw)

    def test_a_second_account_never_takes_over_at_a_limit(self):
        self.assertFalse(self.fail("rate_limited", whole_account=True))
        self.assertIsNone(self.pick())  # moving on would dodge the provider's quota
        self.assertEqual({a["id"]: a["status"] for a in accounts.list_accounts(self.file, include_local=False)}, {self.a: "cooldown", self.b: "resting"})
        with self.assertRaises(ValueError):  # and the owner cannot turn that on by mistake
            accounts.update_account(self.b, own_limits=True, accounts_file=self.file)

    def test_a_limit_on_one_model_leaves_the_others(self):
        self.assertFalse(self.fail("rate_limited"))
        self.assertEqual((self.pick("m"), self.pick("n")), (None, self.a))

    def test_a_refused_key_or_dead_connection_moves_to_any_other_account(self):
        self.assertTrue(self.fail("network"))
        self.assertEqual(self.pick(), self.b)
        self.assertEqual(next(a["status"] for a in accounts.list_accounts(self.file) if a["id"] == self.a), "unreachable")
        self.assertFalse(self.fail("auth_failed", who=self.b))
        self.assertIsNone(self.pick())

    def test_switching_can_be_turned_off(self):
        autonomy.save({"account_switching": "off"})
        self.assertFalse(self.fail("auth_failed"))
        self.assertIsNone(self.pick())
        with base.attributed(autonomy={"account_switching": "auto"}):  # a mission's own setting wins
            self.assertEqual(self.pick(), self.b)

    def test_reported_limits_are_kept_and_unknown_stays_unknown(self):
        row = lambda: next(a for a in accounts.list_accounts(self.file) if a["id"] == self.a)  # noqa: E731
        self.assertEqual((row()["limits"], row()["credit"]), ([], None))
        accounts.record_limits(self.a, [{"name": "Requests", "used": 5, "limit": 10, "remaining": 5, "resets_at": soon(60)}], accounts_file=self.file)
        self.assertEqual(row()["limits"][0]["remaining"], 5)
        accounts.record_limits(self.a, [{"name": "Requests", "used": 5, "limit": 10, "remaining": 5, "resets_at": soon(-1)}], accounts_file=self.file)
        self.assertEqual((row()["limits"][0]["remaining"], row()["limits"][0]["limit"]), (None, 10))

    def test_headers_and_key_information_are_read(self):
        h = Message()
        self.assertEqual(accounts.header_limits(h, "R"), [])
        for k, v in (("x-ratelimit-limit-requests", "100"), ("x-ratelimit-remaining-requests", "40"), ("x-ratelimit-reset-requests", "2m59.5s")):
            h[k] = v
        got = accounts.header_limits(h, "R")[0]
        self.assertEqual((got["used"], got["remaining"], got["resets_at"] > soon(170)), (60, 40, True))
        limits, credit, expires = accounts.openrouter_allowance({"limit": None, "usage": 0, "expires_at": "2027-01-01T00:00:00Z", "free_model_daily_requests": {"used": 37, "limit": 50, "remaining": 13}})
        self.assertEqual((limits[0]["remaining"], credit["remaining"], expires), (13, None, "2027-01-01T00:00:00Z"))
        self.assertEqual(accounts.openrouter_allowance({})[0], [])


class LimitAnswerTests(Base):
    def answer(self, body):
        self.patch(accounts, "record_limits", mock.Mock())
        self.patch(providers, "last_account", lambda: "acc")
        return engine._limit_reached(urllib.error.HTTPError("u", 429, "x", Message(), BytesIO(json.dumps(body).encode())), "m")

    def test_openrouter_daily_limit_covers_the_account(self):
        at = int((time.time() + 5000) * 1000)
        e = self.answer({"error": {"message": "Rate limit exceeded: free-models-per-day", "metadata": {"headers": {"X-RateLimit-Limit": "50", "X-RateLimit-Reset": str(at)}}}})
        self.assertTrue(e.whole_account)
        self.assertAlmostEqual(e.cooldown_seconds, 5000, delta=5)
        self.assertEqual(accounts.record_limits.call_args[0][1][0]["remaining"], 0)

    def test_a_busy_upstream_covers_one_model(self):
        self.assertFalse(self.answer({"error": {"message": "m is temporarily rate-limited upstream"}}).whole_account)

    def test_gemini_says_which_quota_and_when(self):
        body = {"error": {"details": [{"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "quotaValue": "5"}]}, {"retryDelay": "36.2s"}]}}
        e = self.answer(body)
        self.assertEqual((e.whole_account, e.cooldown_seconds), (False, 37))
        body["error"]["details"][0]["violations"][0]["quotaId"] = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
        e, until = self.answer(body), accounts.next_pacific_midnight()
        self.assertEqual(e.resets_at, until.isoformat())
        self.assertAlmostEqual(e.cooldown_seconds, (until - datetime.now(timezone.utc)).total_seconds(), delta=10)

    def test_reset_times_in_seconds_and_milliseconds(self):
        for factor in (1, 1000):
            self.assertAlmostEqual(base.parse_retry_after({"X-RateLimit-Reset": str((time.time() + 100) * factor)}), 100, delta=3)


class ClaudeTests(Base):
    def setUp(self):
        super().setUp()
        self.mode = self.root / "mode"
        script = self.root / "fake.py"
        script.write_text(FAKE)
        self.set("ok")
        self.patch(claude, "STATE_FILE", self.root / "claude.json")
        self.patch(claude, "WORK_DIR", self.root / "work")
        self.patch(claude, "find", lambda: sys.executable)
        self.patch(claude, "_command", lambda path: [path, str(script), str(self.mode)])
        self.patch(providers, "LEDGER_FILE", self.root / "requests.jsonl")

    def set(self, mode):
        self.mode.write_text(mode)

    def ask(self, role="mainlead", **kw):
        meta = {"provider": "claude", "model": "opus", "key": "claude:opus", "free_verified": False}
        with base.attributed(role=role, **kw):
            return engine.call_model(meta, [{"role": "system", "content": "s"}, {"role": "user", "content": "héllo"}], timeout=kw.pop("wait", 20), on_delta=lambda t: None)

    def refused(self, *a, **k):
        with self.assertRaises(base.ProviderError) as ctx:
            self.ask(*a, **k)
        return ctx.exception

    def test_a_request_runs_without_tools_keys_or_a_cost(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x" * 20, "ANTHROPIC_BASE_URL": "http://x"}):
            self.assertFalse([k for k in claude._environment() if k.startswith("ANTHROPIC")])
            r = self.ask()
        self.assertEqual((r["model"], r["account_id"], r["usage"]), ("claude-opus-9", claude.ACCOUNT_ID, {"prompt_tokens": 10, "completion_tokens": 3, "cost": None, "plan": True}))
        args = json.loads(self.mode.with_suffix(".args").read_text())
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertNotIn("héllo", " ".join(args))  # the prompt goes through standard input
        self.assertEqual(claude.status()["limits"][0]["used"], 40)
        self.assertEqual(claude.leads()[0]["context_length"], 1000000)

    def test_personal_details_are_not_kept(self):
        claude.check()
        self.assertNotIn("rivate", claude.STATE_FILE.read_text() + json.dumps([claude.status(), claude.account()]))

    def test_only_the_lead_may_use_it(self):
        self.assertEqual(self.refused(role="backend").category, "not_allowed")
        self.assertFalse(self.mode.with_suffix(".args").exists())

    def test_it_stops_before_the_plan_is_used_up(self):
        self.set("nearly")
        self.ask()
        self.assertEqual((claude.status()["status"], claude.leads()), ("resting", []))
        self.assertEqual(self.refused().category, "unavailable")

    def test_plan_limit_and_extra_usage_rest_it(self):
        for mode in ("limit", "extra"):
            claude.STATE_FILE.unlink(missing_ok=True)
            self.set(mode)
            if mode == "limit":
                self.assertEqual(self.refused().category, "rate_limited")
            else:
                self.ask()
            self.assertEqual(claude.status()["status"], "resting")
            self.assertGreater(claude.account()["cooldown_s"], 3000)

    def test_expired_sign_in_is_noticed_and_recovers(self):
        self.set("expired")
        self.assertEqual(self.refused().category, "auth_failed")
        self.assertEqual(claude.status()["status"], "signed_out")
        self.set("ok")
        self.assertEqual(claude.status(fresh=True)["status"], "ready")

    def test_states_that_keep_it_out(self):
        for mode, want in (("out", "signed_out"), ("api", "blocked")):
            self.set(mode)
            self.assertEqual(claude.status(fresh=True)["status"], want)
        self.set("ok")
        claude.check()
        autonomy.save({"claude_lead": "off"})
        self.assertEqual((claude.status()["status"], claude.leads()), ("off", []))
        self.patch(claude, "find", lambda: None)
        self.assertEqual(claude.status(fresh=True)["status"], "not_installed")
        self.assertIsNone(claude.account())

    def test_cancel_stops_the_program(self):
        claude.check()
        self.set("slow")
        cancel = threading.Event()
        threading.Timer(0.6, cancel.set).start()
        started = time.monotonic()
        self.assertEqual(self.refused(cancel=cancel).category, "cancelled")
        self.assertLess(time.monotonic() - started, 8)


class FakeClaude:
    MAX_PER_MISSION = 8

    def __init__(self, why=None):
        self.why = why

    def status(self):
        return {"why": self.why}

    def leads(self):
        return [] if self.why else [{"provider": "claude", "model": m, "key": f"claude:{m}", "selection_reason": "chosen lead"} for m in ("opus", "sonnet")]


class LeadTests(MissionTests):
    """Runs on the mission test bench; the inherited tests are not repeated."""

    def lead(self, script, helper):
        m = self.build(script)
        m.claude = helper
        return m, m.run()

    def test_claude_leads_and_specialists_stay_free(self):
        m, r = self.lead(self.script(), FakeClaude())
        self.assertEqual(r["status"], "succeeded", r["summary"])
        self.assertEqual({k for role, k, _ in self.asked if role in ("plan", "accept")}, {"claude:opus"})
        self.assertFalse([k for role, k, _ in self.asked if role not in ("plan", "accept") and k.startswith("claude")])
        self.assertEqual((r["lead"]["model_key"], r["lead"]["why"]), ("claude:opus", "chosen lead"))

    def test_without_claude_another_lead_is_chosen_and_explained(self):
        _, r = self.lead(self.script(), FakeClaude("Weekly window is 95% used."))
        self.assertEqual((r["status"], r["lead"]["claude"]), ("succeeded", "Weekly window is 95% used."))
        self.assertTrue(r["lead"]["why"])

    def test_a_failing_claude_hands_over(self):
        _, r = self.lead(self.script(plan=[engine.ProviderError("rate_limited", "limit", 600), PLAN_OK]), FakeClaude())
        self.assertEqual(r["status"], "succeeded", r["summary"])
        s = r["switches"][0]
        self.assertEqual((s["from"], s["kind"], s["outcome"], s["role"]), ("claude:opus", "provider", "continued", "mainlead"))
        self.assertFalse(r["leads"][0]["model_key"].startswith("claude"))

    def test_claude_requests_per_mission_are_limited(self):
        helper = FakeClaude()
        helper.MAX_PER_MISSION = 1
        _, r = self.lead(self.script(), helper)
        self.assertEqual([k.startswith("claude") for role, k, _ in self.asked if role in ("plan", "accept")], [True, False])
        self.assertIn("1 Claude requests", r["leads"][-1]["claude"])

    def test_the_best_lead_is_not_the_best_coder(self):
        self.state["stats"] = {"p:a": {"task_attempts": 9, "task_passed": 9, "roles": {"backend": {"attempts": 9, "passed": 9}}},
                               "p:b": {"task_attempts": 3, "task_passed": 3, "roles": {"reviewer": {"attempts": 3, "passed": 3}}}}
        self.assertEqual(engine.rank_leads(self.state)[0]["key"], "p:b")
        self.assertEqual(engine.rank_models(self.state, role="backend")[0]["key"], "p:a")

    def test_a_model_that_cannot_hold_the_request_is_left_out(self):
        self.state["models"]["p:a"]["context_length"] = 8000
        self.assertNotIn("p:a", [m["key"] for m in engine.rank_models(self.state, need_tokens=20000)])

    def test_same_model_continues_on_another_account(self):
        failed = engine.ProviderError("rate_limited", "limit", 600)
        failed.account_id, failed.try_other_account = "one", True
        r = self.build(self.script(work=[failed, mission_files(calc__py="def add(a, b):\n    return a + b\n")])).run()
        s = r["switches"][0]
        self.assertEqual((s["kind"], s["from"] == s["to"], s["from_account"], s["outcome"]), ("account", True, "one", "continued"))
        self.assertEqual(s["carried"]["criteria"], len(r["tasks"][0]["acceptance"]))

    def test_staying_with_one_provider(self):
        self.state["models"]["q:z"] = {"provider": "q", "model": "z", "key": "q:z", "free_verified": True}
        record = mission.new_record("make an adder", self.ws, modes={"provider_selection": "off", "nonsense": "auto"})
        self.assertEqual(record["autonomy"], {"provider_selection": "off"})
        with mock.patch.object(engine, "provider_availability", lambda: {"p": True, "q": True}):
            r = self.build(self.script(), record=record).run()
        self.assertEqual(len({a["provider"] for a in r["attempts"]}), 1)

    def test_handoffs_can_be_searched(self):
        bad = mission_files(calc__py="def add(a, b):\n    return a - b\n")
        r = self.build(self.script(work=[engine.ProviderError("timeout", "slow", 600), bad])).run()
        found = handoffs.search()
        self.assertEqual({x["kind"] for x in found["items"]}, {"model", "specialist"})
        self.assertEqual([x["at"] for x in found["items"]], sorted((x["at"] for x in found["items"]), reverse=True))
        self.assertIn("took too long", handoffs.search("took long", mission=r["id"])["items"][0]["detail"])
        self.assertEqual(handoffs.search("nothing like this")["total"], 0)
        self.assertEqual(handoffs.search(limit=1)["total"], 2)
        with self.assertRaises(ValueError):
            handoffs.search(kind="odd")


from tests.test_mission import PLAN as PLAN_OK, files as mission_files  # noqa: E402
for _name in [n for n in dir(MissionTests) if n.startswith("test_")]:
    setattr(LeadTests, _name, None)
del MissionTests


class AutonomyTests(Base):
    def test_only_known_modes_are_saved_and_fixed_rules_stay(self):
        for bad in ({"testing": "off"}, {"paid": "auto"}, {"locked-1": "auto"}):
            with self.assertRaises(ValueError):
                autonomy.save(bad)
        autonomy.save({"claude_lead": "off"})
        rows = {r["id"]: r for r in autonomy.payload({"claude_lead": "auto"})["features"]}
        self.assertEqual((rows["claude_lead"]["mode"], rows["claude_lead"]["from_mission"]), ("auto", True))
        self.assertTrue(all(r["why_locked"] for r in rows.values() if r["locked"]))


if __name__ == "__main__":
    unittest.main()
