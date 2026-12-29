"""Mission orchestration with a scripted model. The commands it runs are real."""
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tests.apart import apart  # noqa: E402
import auto_swarm as engine  # noqa: E402
import auto_swarm_memory as memory  # noqa: E402
import auto_swarm_mission as mission  # noqa: E402
import auto_swarm_operator as op  # noqa: E402

GOOD = "def add(a, b):\n    return a + b\n"
BAD = "def add(a, b):\n    return a - b\n"
TESTS = "import unittest\nfrom calc import add\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"
PLAN = {"understanding": "adder", "requirements": ["add works"], "design": "calc.add(a, b)", "tests": ["python", "-m", "unittest", "discover", "-v"], "smoke": [],
        "tasks": [{"id": "T1", "title": "calc", "role": "backend", "instructions": "write calc.add in calc.py", "files": ["calc.py"], "depends_on": []},
                  {"id": "T2", "title": "tests", "role": "testing", "instructions": "test calc.add well", "files": ["test_calc.py"], "depends_on": ["T1"]}]}
PASS = {"verdict": "pass", "requirements": [{"id": "R1", "met": True, "evidence": "calc.add"}], "critical_issues": [], "summary": "fine"}
CLEARED = {**PASS, "earlier": [{"n": 1, "resolved": True, "quote": "return a + b"}]}
ACCEPT = {"accept": True, "summary": "adder delivered", "how_to_run": "python -m unittest", "memory": [{"kind": "decision", "text": "calc.add takes exactly two numbers"}]}


def files(**kw):
    return {"summary": "done", "files": [{"path": k.replace("__", "."), "content": v} for k, v in kw.items()], "handoff": {"interfaces": ["add(a,b)"]}}


class MissionTests(unittest.TestCase):
    small = False
    def setUp(self):
        base = engine.STATE_DIR / "workspaces"
        base.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=base, prefix="tmpmission")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.ws, self.runs = root / "ws", root / "runs"
        self.ws.mkdir()
        apart(self, root)
        for target, name, value in ((engine.changes, "CHANGES_FILE", root / "changes.json"), (engine.codex, "STATE_FILE", root / "codex.json"), (engine, "LOCKS_DIR", root / "locks"), (engine, "RUNS_DIR", self.runs), (memory, "MEMORY_DIR", root / "mem"), (mission, "BACKUPS_DIR", root / "bak"),
                                    (op, "AUDIT_FILE", root / "audit.jsonl"), (op, "POLICY_FILE", root / "policy.json"), (op, "WRITTEN_FILE", root / "written.json"),
                                    (engine, "provider_availability", lambda: {"p": True}), (engine.providers, "load_routing", lambda *a: json.loads(json.dumps(engine.providers.DEFAULT_ROUTING))),
                                    (op, "muse_status", lambda: {"identity_verified": False})):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.state = engine.default_state()
        for n in "abcdef":
            self.state["models"][f"p:{n}"] = {"provider": "p", "model": n, "key": f"p:{n}", "free_verified": True}
        self.asked = []

    def build(self, script, record=None, cancel=None, on_event=None):
        """script: role -> list of replies (dict, str or exception); the last one repeats."""
        def caller(meta, messages, timeout=0, on_delta=None):
            system = messages[0]["content"]
            role = ("accept" if "giving the final decision" in system else "decide" if "Repairs keep failing" in system else "plan" if "You are the Mainlead" in system
                    else "review" if "independent Code Reviewer" in system else "debug" if "Debugging" in system else "test" if "Testing" in system else "work")
            self.asked.append((role, meta["key"], messages[1]["content"]))
            replies = script[role]
            reply = replies.pop(0) if len(replies) > 1 else replies[0]
            if isinstance(reply, Exception):
                raise reply
            return {"text": reply if isinstance(reply, str) else json.dumps(reply), "model": meta["model"], "latency_ms": 5, "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0}}
        record = record or mission.new_record("make an adder", self.ws)
        if not self.small:  # a record from before the small team
            record.pop("small_team", None)
        return mission.Mission(record, self.state, caller=caller, runs_dir=self.runs, state_file=self.runs.parent / "state.json", operator=op.Operator(), cancel=cancel, on_event=on_event)

    def script(self, **kw):
        return {"plan": [PLAN], "work": [files(calc__py=GOOD)], "test": [files(test_calc__py=TESTS)], "review": [PASS], "accept": [ACCEPT], "debug": [files(calc__py=GOOD, test_calc__py=TESTS + "# more\n")], **kw}

    def test_success_with_independent_review_and_memory(self):
        r = self.build(self.script()).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])
        self.assertEqual(r["final_test"]["passed"], 1)
        self.assertEqual(r["files_created"], ["calc.py", "test_calc.py"])
        self.assertTrue(r["review"]["independent"])
        self.assertIn("add(a,b)", next(c for role, _, c in self.asked if role == "test"))  # handoff reached the tester
        self.assertTrue(any("exactly two numbers" in e["text"] for e in memory.entries(self.ws)))
        self.assertEqual(json.loads((self.runs / f"{r['id']}.json").read_text(encoding="utf-8"))["status"], "succeeded")

    def test_each_specialist_is_credited_for_its_own_work(self):
        self.assertEqual(self.build(self.script()).run()["status"], "succeeded")
        done = {}
        for s in self.state["stats"].values():
            for role, v in (s.get("roles") or {}).items():
                done[role] = done.get(role, 0) + v["passed"]
        self.assertEqual(done, {"backend": 1, "testing": 1, "reviewer": 1, "mainlead": 1})

    def test_the_same_model_at_two_providers_is_not_independent(self):
        same = mission.same_model
        self.assertTrue(same("ovh/nemotron3-omni-30b", "nvidia/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"))
        self.assertTrue(same("openrouter/nvidia/nemotron-3.5-super-vl:free", "kilo/nvidia/nemotron-3.5-super-vl:free"))
        self.assertFalse(same("google/gemini-3.5-flash", "google/gemini-3.5-flash-lite"))
        self.assertFalse(same("ovh/gpt-oss-20b", "groq/gpt-oss-120b"))
        self.assertFalse(same("kilo/kilo-auto/free", "openrouter/free"))

    def test_real_failure_is_repaired(self):
        r = self.build(self.script(work=[files(calc__py=BAD)])).run()
        self.assertEqual((r["status"], len(r["repairs"])), ("succeeded", 1), r["summary"])
        self.assertIn("AssertionError", next(c for role, _, c in self.asked if role == "debug"))

    def test_hopeless_repairs_stop_and_can_resume(self):
        s = self.script(work=[files(calc__py=BAD)], debug=[files(calc__py=BAD)], decide=[{"action": "repair", "diagnosis": "sign", "instructions": "use plus"}])
        r = self.build(s).run()
        self.assertEqual((r["status"], len(r["repairs"])), ("blocked", mission.MAX_REPAIRS))
        self.assertIn("decide", [a[0] for a in self.asked])
        self.asked.clear()
        r = self.build(self.script(), record=mission.prepare_resume(r)).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])
        self.assertFalse({"plan", "work", "test"} & {a[0] for a in self.asked})  # finished work is not repeated

    def test_provider_failure_moves_to_another_model(self):
        r = self.build(self.script(work=[engine.ProviderError("rate_limited", "429", 600), files(calc__py=GOOD)])).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])
        used = [key for role, key, _ in self.asked if role == "work"]
        self.assertEqual(len(set(used)), 2)

    def test_outages_do_not_use_up_tries_and_bad_answers_get_one_correction(self):
        busy = [engine.ProviderError("rate_limited", "429", 600) for _ in range(4)]
        r = self.build(self.script(work=[*busy, "not json", files(calc__py=GOOD)])).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])
        used = [(key, text) for role, key, text in self.asked if role == "work"]
        self.assertEqual(used[-1][0], used[-2][0])
        self.assertIn("REJECTED", used[-1][1])

    def test_one_failing_provider_does_not_take_every_turn(self):
        for n in "gh":
            self.state["models"][f"q:{n}"] = {"provider": "q", "model": n, "key": f"q:{n}", "free_verified": True}
        for n in "abcdef":  # p ranks first throughout
            engine.record_outcome(self.state, f"p:{n}", latency_ms=5, call_ok=True, task_passed=True, role="backend")
        script = self.script(work=[engine.ProviderError("http_error", "502", 600), engine.ProviderError("timeout", "slow", 600), files(calc__py=GOOD)])
        with mock.patch.object(engine, "provider_availability", lambda: {"p": True, "q": True}):
            r = self.build(script).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])
        self.assertEqual([key[0] for role, key, _ in self.asked if role == "work"], ["p", "p", "q"])

    def test_many_quick_refusals_do_not_end_a_mission(self):
        for i in range(12):
            self.state["models"][f"p:x{i}"] = {"provider": "p", "model": f"x{i}", "key": f"p:x{i}", "free_verified": True}
        r = self.build(self.script(work=[*[engine.ProviderError("rate_limited", "429", 600) for _ in range(12)], files(calc__py=GOOD)])).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])

    def test_only_long_rate_limited_requests_count_as_failures(self):
        for i in range(12):
            self.state["models"][f"p:x{i}"] = {"provider": "p", "model": f"x{i}", "key": f"p:x{i}", "free_verified": True}
        limited = [engine.ProviderError("rate_limited", "429", 600) for _ in range(12)]
        with mock.patch.object(mission, "REFUSAL_SECONDS", 0):  # every refusal now looks slow
            r = self.build(self.script(work=[*limited, files(calc__py=GOOD)])).run()
        self.assertEqual(r["status"], "blocked")
        self.assertIn("10 provider failures", r["summary"])

    def test_module_scripts_are_reported_when_a_page_must_open_from_disk(self):
        goal = "a board that runs from index.html with no server"
        broken = {"index.html": "<script type=\"module\">import { B } from './b.js';</script>"}
        self.assertEqual(len(mission.broken_from_disk(goal, broken)), 1)
        self.assertEqual(len(mission.broken_from_disk(goal, {"index.html": '<script type="module" src="b.js"></script>'})), 1)
        self.assertEqual(mission.broken_from_disk("a site with a Python server", broken), [])
        self.assertEqual(mission.broken_from_disk(goal, {"index.html": '<script src="b.js"></script><script type="module">let a = 1</script>'}), [])

    def test_a_page_that_cannot_start_is_repaired_before_review(self):
        page = {"summary": "done", "files": [{"path": "calc.py", "content": GOOD}, {"path": "index.html", "content": "<script type=\"module\">import a from './calc.py';</script>"}], "handoff": {}}
        fixed = {"summary": "fixed", "files": [{"path": "index.html", "content": "<script>let a = 1</script>"}], "handoff": {}}
        plan = json.loads(json.dumps(PLAN))
        plan["tasks"][0]["files"] = ["calc.py", "index.html"]
        r = self.build(self.script(plan=[plan], work=[page], debug=[fixed]), record=mission.new_record("make an adder page with no server", self.ws)).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])
        self.assertIn("opened from disk", next(text for role, _, text in self.asked if role == "debug"))

    def test_a_command_that_explains_its_usage_is_not_a_fault(self):
        tool = GOOD + "import sys\nif __name__ == '__main__' and len(sys.argv) != 3:\n    print('Usage: python calc.py <a> <b>')\n    sys.exit(2)\n"
        r = self.build(self.script(plan=[{**PLAN, "smoke": [["python", "calc.py"]]}], work=[files(calc__py=tool)])).run()
        self.assertEqual((r["status"], r["repairs"]), ("succeeded", []), r["summary"])

    def test_only_a_bare_start_may_answer_with_usage(self):
        usage = {"exit_code": 2, "output": "usage: calc.py [-h] a b\ncalc.py: error: a is required"}
        self.assertTrue(mission.explains_usage(["python", "calc.py"], usage))
        self.assertTrue(mission.explains_usage(["python", "-m", "calc"], usage))
        self.assertFalse(mission.explains_usage(["python", "calc.py", "1", "2"], usage))
        self.assertFalse(mission.explains_usage(["python", "calc.py"], {"exit_code": 2, "output": "can't open file 'calc.py'"}))
        self.assertFalse(mission.explains_usage(["python", "calc.py"], {"exit_code": 1, "output": "Traceback (most recent call last):\nusage: x"}))

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_javascript_tests_added_by_a_repair_are_run(self):
        work = {"summary": "done", "files": [{"path": "calc.py", "content": GOOD}, {"path": "calc.test.js", "content": "require('node:test')('x', () => { throw new Error('js test ran') })"}], "handoff": {}}
        plan = json.loads(json.dumps(PLAN))
        plan["tasks"][0]["files"] = ["calc.py", "calc.test.js"]
        fixed = {"summary": "fixed", "files": [{"path": "calc.test.js", "content": "require('node:test')('x', () => {})"}], "handoff": {}}
        r = self.build(self.script(plan=[plan], work=[work], debug=[fixed])).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])
        self.assertIn("js test ran", next(text for role, _, text in self.asked if role == "debug"))

    def test_a_lead_cannot_reject_with_a_fault_that_is_not_in_the_code(self):
        stale = {"accept": False, "issues": ["calc subtracts"], "proof": ["return a - b"], "summary": "wrong"}
        r = self.build(self.script(accept=[stale, ACCEPT])).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])
        self.assertEqual(r["repairs"], [])

    def test_a_fault_that_is_already_fixed_goes_back_to_the_reviewer(self):
        reject = {"accept": False, "issues": ["calc ignores b"], "proof": ["return a + b"], "summary": "wrong"}
        script = self.script(accept=[reject, ACCEPT], debug=[{"summary": "x", "already_fixed": "return a * b"}, {"summary": "x", "already_fixed": "return a + b"}], review=[PASS, CLEARED])
        r = self.build(script).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])
        self.assertEqual(r["repairs"][0]["files"], [])
        self.assertEqual(len(r["reviews"]), 2)

    def test_text_after_a_complete_answer_is_ignored_but_a_second_answer_is_not(self):
        read = engine.extract_json_object
        self.assertEqual(read('{"verdict": "pass"}}'), {"verdict": "pass"})
        self.assertEqual(read('{"verdict": "pass"}\nThat is all :}'), {"verdict": "pass"})
        for text in ('{"verdict": "pass"}\n{"verdict": "needs_fix"}', '{"verdict": "pass", "a": [1, 2}'):
            with self.assertRaises(ValueError):
                read(text)

    def test_known_models_survive_a_failed_lookup(self):
        def down():
            raise engine.ProviderError("discovery_failed", "catalog down", 0)
        state = {"models": {"gemini:a": {"provider": "gemini", "key": "gemini:a"}, "openrouter:old": {"provider": "openrouter", "key": "openrouter:old"}}}
        with mock.patch.object(engine, "discover_gemini", down), mock.patch.object(engine, "discover_openrouter", lambda: [{"provider": "openrouter", "key": "openrouter:new"}]), \
                mock.patch.object(engine.providers, "discover_freellmapi", lambda: []), mock.patch.object(engine.providers, "discover_groq", lambda: []):
            found = engine.discover_all(state, include_ollama=False)
        self.assertEqual(set(state["models"]), {"gemini:a", "openrouter:new"})
        self.assertEqual(found["errors"], ["catalog down"])

    def test_swarm_itself_is_never_a_workspace(self):
        for path in (engine.ROOT, engine.ROOT / "scripts", engine.STATE_DIR / "runs", engine.ROOT.parent):
            with self.subTest(path=str(path)), self.assertRaises(ValueError):
                mission.check_workspace(path)

    def test_boundaries_and_test_weakening_are_rejected(self):
        m = self.build(self.script())
        (self.ws / "test_calc.py").write_text(TESTS)
        for role, content in (("testing", files(calc__py=GOOD)), ("debugging", files(test_calc__py="x = 1\n")), ("backend", files(calc__py="def (")),
                              ("backend", {"files": [{"path": "../x.py", "content": "x"}]}), ("backend", {"files": [{"path": ".env", "content": "x"}]})):
            with self.subTest(role=role), self.assertRaises((ValueError, PermissionError)):
                m._parse_work(json.dumps(content), role, None)
        self.assertEqual([p.name for p in self.ws.iterdir()], ["test_calc.py"])

    def test_patch_text_must_be_unique_but_may_differ_in_trailing_spaces(self):
        body = "a = 1  \nb = 2\nb = 2\n"
        self.assertEqual(mission.exact_text(body, "a = 1\n", "x.py"), "a = 1  ")
        for target in ("b = 2", "c = 3", " a = 1"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                mission.exact_text(body, target, "x.py")

    def test_code_with_lone_backslashes_is_read_literally(self):
        read = engine.extract_json_object
        self.assertEqual(read('{"c":"re.match(\'\\d+\\n\')"}')["c"], "re.match('\\d+\n')")
        self.assertEqual(read(json.dumps({"c": "a\\d \\\\ \"q\""}))["c"], "a\\d \\\\ \"q\"")
        self.assertEqual(read('{"c":"a\nb"}')["c"], "a\nb")
        with self.assertRaises(ValueError):
            read('{"c": "a" "d"}')

    def test_forbidden_extra_check_is_left_out_and_js_tests_are_recognised(self):
        plan = mission.parse_plan(json.dumps({**PLAN, "smoke": [["cmd", "/c", "dir"], ["python", "-c", "print(1)"]]}), self.ws, operator_ok=False)
        self.assertEqual(plan["smoke"], [])
        for name in ("test_kanban.js", "board-test.mjs", "a/board.test.js", "test.js"):
            self.assertTrue(mission.is_test_file(name), name)
        for name in ("latest.js", "contest.js", "board.js", "testing.md"):
            self.assertFalse(mission.is_test_file(name), name)

    def test_missed_patch_shows_the_real_lines(self):
        with self.assertRaisesRegex(ValueError, "total = price \\* count"):
            mission.exact_text("def f():\n    total = price * count\n    return total\n", "    total = price*count\n", "x.py")

    def test_bad_plans_are_rejected(self):
        bad = [{"tasks": [{**PLAN["tasks"][0], "depends_on": ["T2"]}, PLAN["tasks"][1]]}, {"tests": ["python", "-c", "x"]}, {"requirements": []},
               {"tasks": [{**PLAN["tasks"][0], "role": "wizard"}]}, {"tasks": [{**PLAN["tasks"][0], "role": "operator"}]}, {"tasks": [{**PLAN["tasks"][0], "files": ["../x"]}]}]
        for change in bad:
            with self.subTest(change=str(change)[:80]), self.assertRaises((ValueError, PermissionError)):
                mission.parse_plan(json.dumps({**PLAN, **change}), self.ws, operator_ok=False)
        plan = mission.parse_plan(json.dumps({**PLAN, "tasks": PLAN["tasks"][:1]}), self.ws, operator_ok=False)
        self.assertEqual(plan["tasks"][-1]["role"], "testing")  # tests are never forgotten

    def test_cancel_keeps_finished_work_and_resumes(self):
        cancel = threading.Event()
        r = self.build(self.script(), cancel=cancel, on_event=lambda e: cancel.set() if e["type"] == "subtask_completed" else None).run()
        self.assertEqual(r["status"], "cancelled")
        self.assertTrue((self.ws / "calc.py").exists())
        r = self.build(self.script(), record=mission.prepare_resume(r)).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])

    def test_review_issue_triggers_repair_then_second_review(self):
        bad = {**PASS, "requirements": [{"id": "R1", "met": False, "evidence": "no type check"}]}
        r = self.build(self.script(review=[bad, CLEARED])).run()
        self.assertEqual((r["status"], len(r["reviews"]), len(r["repairs"])), ("succeeded", 2, 1), r["summary"])

    def test_weak_reviewer_cannot_wave_away_an_earlier_finding(self):
        bad = {**PASS, "critical_issues": ["names are not escaped"], "verdict": "needs_fix"}
        claim = lambda **kw: {**PASS, "earlier": [{"n": 1, **kw}]}  # noqa: E731
        fix = files(calc__py=GOOD, test_calc__py=TESTS + "# escaped\n")
        # silence, an invented quote, then an honest "no": none of them may end in success
        r = self.build(self.script(review=[bad, PASS, claim(resolved=True, quote="html.escape(name)"), claim(resolved=False)], debug=[fix])).run()
        self.assertEqual(r["status"], "blocked", r["summary"])
        self.assertIn("names are not escaped", r["open_issues"])
        r = self.build(self.script(review=[bad, claim(resolved=True, quote="return  a + b ")], debug=[fix])).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])

    def test_open_review_issue_is_repaired_first_after_a_resume(self):
        bad = {**PASS, "critical_issues": ["names are not escaped"], "verdict": "needs_fix"}
        r = self.build(self.script(review=[bad], debug=["nonsense"])).run()
        self.assertEqual((r["status"], len(r["open_issues"])), ("blocked", 1))
        self.asked.clear()
        r = self.build(self.script(review=[CLEARED]), record=mission.prepare_resume(r)).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])
        self.assertEqual([a[0] for a in self.asked], ["debug", "review", "accept"])

    def test_revert_restores_originals_and_spares_later_edits(self):
        (self.ws / "calc.py").write_text("old = 1\n")
        r = self.build(self.script()).run()
        self.assertEqual(r["files_modified"], ["calc.py"])
        (self.ws / "test_calc.py").write_text("edited by owner")
        res = mission.revert(r["id"])
        self.assertEqual((res["restored"], res["skipped"]), (["calc.py"], ["test_calc.py"]))
        self.assertEqual((self.ws / "calc.py").read_text(), "old = 1\n")

    def test_desktop_task_goes_through_the_gate(self):
        plan = {**PLAN, "tests": None, "tasks": [{"id": "D1", "title": "look", "role": "operator", "instructions": "list the project folder"}]}
        m = self.build(self.script(plan=[plan]))
        moves = iter([{"action": "list_folder", "params": {"path": str(self.ws)}}, {"done": True, "summary": "looked"}])
        m.desktop_planner = lambda prompt: json.dumps(next(moves))
        r = m.run()
        self.assertEqual(r["status"], "succeeded", r["summary"])
        self.assertEqual(op.read_jsonl(op.AUDIT_FILE)[0]["requester"]["subtask"], "D1")

    def test_memory_owner_notes_survive_models(self):
        memory.remember(self.ws, "preference", "Always use tabs in this project", by="owner")
        memory.remember(self.ws, "preference", "Always use tabs in this project please")
        rows = memory.retrieve(self.ws, "unrelated question")
        self.assertEqual([e["text"] for e in rows], ["Always use tabs in this project"])
        memory.update(self.ws, rows[0]["id"], retired=True)
        self.assertEqual(memory.retrieve(self.ws, "tabs"), [])


if __name__ == "__main__":
    unittest.main()
