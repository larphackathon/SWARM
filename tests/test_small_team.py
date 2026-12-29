"""Builds of the small team: the lead does the work, stays on, and brings in one other AI only by name."""
import json
import unittest

from tests import test_mission as base

engine, mission = base.engine, base.mission
MINE = {"understanding": "An adder.", "requirements": ["add works"], "design": "", "how_to_run": "open calc.py", "tests": None, "smoke": [],
        "tasks": [{"id": "T1", "title": "Write the adder", "role": "lead", "instructions": "write calc.add in calc.py", "files": ["calc.py"]}]}


class SmallTeamTests(base.MissionTests):
    small, waits = True, False

    def start(self, plan, work, accept=None, **fields):
        script = {"plan": [plan], "work": work, "accept": accept or [{**base.ACCEPT, "covers": [{"id": f"R{i}", "quote": "return a + b"} for i in range(1, 9)]}]}

        def caller(meta, messages, timeout=0, on_delta=None):
            system = messages[0]["content"]
            role = "accept" if "says the work is finished" in system else "plan" if "Understand the owner's goal" in system else "work"
            self.asked.append((role, meta["key"], system))
            reply = script[role].pop(0) if len(script[role]) > 1 else script[role][0]
            if isinstance(reply, Exception):
                raise reply
            return {"text": json.dumps(reply), "model": meta["model"], "latency_ms": 5, "usage": {}}
        if not self.waits:
            self.enterContext(base.mock.patch.object(mission, "BUSY_TRIES", 0))
        m = self.build({}, record=mission.new_record("make an adder", self.ws, **fields))
        m.caller = caller
        return m.run()

    def test_the_lead_does_it_alone_in_two_requests(self):
        r = self.start(MINE, [{**base.files(calc__py=base.GOOD), "summary": "You have an adder now."}])
        self.assertEqual((r["status"], r["summary"], r["delivery"]["how_to_run"]), ("succeeded", "You have an adder now.", "open calc.py"))
        self.assertEqual(([a[0] for a in self.asked], len({a[1] for a in self.asked}), r["switches"]), (["plan", "work"], 1, []))
        self.assertEqual([t["seat"] for t in mission.team(r)], ["lead"])

    def test_it_looks_again_when_it_finds_that_needed(self):
        self.start({**MINE, "check": True}, [base.files(calc__py=base.GOOD)])
        self.assertEqual([a[0] for a in self.asked], ["plan", "work", "accept"])

    def test_the_lead_of_the_chat_leads_the_build(self):
        self.start(MINE, [base.files(calc__py=base.GOOD)], lead="p:d")
        self.assertEqual({a[1] for a in self.asked}, {"p:d"})

    def helper(self):
        for _ in range(5):
            engine.record_outcome(self.state, "p:c", latency_ms=4000, call_ok=True, task_passed=True, role="builder")
        return {**MINE, "tasks": [{**MINE["tasks"][0], "role": "builder", "ai": "p:c"}]}

    def test_a_named_helper_does_its_part_and_the_lead_reads_it(self):
        r = self.start(self.helper(), [base.files(calc__py=base.GOOD)], lead="p:d")
        self.assertEqual([a[:2] for a in self.asked], [("plan", "p:d"), ("work", "p:c"), ("accept", "p:d")])
        self.assertIn('"p:c": a', self.asked[0][2])
        self.assertEqual([t["seat"] for t in mission.team(r)], ["lead", "builder"])

    def test_the_lead_takes_over_when_the_helper_fails(self):
        self.start(self.helper(), [engine.ProviderError("overloaded", "503", 60), base.files(calc__py=base.GOOD)], lead="p:d")
        self.assertEqual([a[:2] for a in self.asked][:3], [("plan", "p:d"), ("work", "p:c"), ("work", "p:d")])

    def test_a_busy_ai_is_asked_again_before_another_takes_over(self):
        self.waits = True
        r = self.start(MINE, [engine.ProviderError("overloaded", "503", 45), base.files(calc__py=base.GOOD)], lead="p:d")
        self.assertEqual((r["status"], r["switches"], [a[1] for a in self.asked]), ("succeeded", [], ["p:d"] * 3))

    def test_a_big_goal_is_not_called_finished_while_a_part_is_missing(self):
        many = {**MINE, "requirements": ["add two numbers", "take one from another", "multiply them", "divide them"]}
        more = base.GOOD + "\ndef sub(a, b):\n    return a - b\n"
        missing = {"accept": False, "issues": ["Nothing subtracts yet"], "summary": "Not finished"}
        no_proof = {"accept": True, "summary": "All there", "covers": [{"id": "R1", "quote": "return a + b"}]}
        done = {"accept": True, "summary": "All there", "covers": [{"id": "R1", "quote": "return a + b"}, *({"id": f"R{i}", "quote": "return a - b"} for i in (2, 3, 4))]}
        r = self.start(many, [base.files(calc__py=base.GOOD), base.files(calc__py=more)], accept=[no_proof, missing, done])
        self.assertEqual((r["status"], [a[0] for a in self.asked]), ("succeeded", ["plan", "work", "accept", "accept", "work", "accept"]))
        self.assertEqual((len(r["repairs"]), len({a[1] for a in self.asked})), (1, 1))

    def test_a_shortened_quote_counts_and_the_look_never_calls_a_row_of_ais(self):
        many = {**MINE, "requirements": ["add two numbers", "take one from another", "multiply them", "divide them"]}
        dots = {"accept": True, "summary": "All there", "covers": [{"id": f"R{i}", "quote": "def add(a, b): ... return a + b"} for i in (1, 2, 3, 4)]}
        r = self.start(many, [base.files(calc__py=base.GOOD)], accept=[dots])
        self.assertEqual((r["status"], [a[0] for a in self.asked]), ("succeeded", ["plan", "work", "accept"]))
        self.asked.clear()
        bad = {"accept": True, "summary": "All there", "covers": []}
        r = self.start(many, [base.files(calc__py=base.GOOD)], accept=[bad] * 6)
        self.assertEqual((r["status"], [a[0] for a in self.asked]), ("succeeded", ["plan", "work", "accept", "accept"]))
        self.assertIn("could not read it over", r["delivery"]["limitations"][0])

    def test_a_late_wish_is_followed(self):
        m = mission.Mission(mission.new_record("x", self.ws), self.state)
        m.r["attempts"] = [{"agent": "T1", "started_at": "2026-01-01T10:00:00"}]
        m.r["guidance"] = [{"at": "2026-01-01T09:59:00", "text": "red"}, {"at": "2026-01-01T10:01:00", "text": "green"}]
        self.assertEqual(len(m._late_wishes()), 1)
        self.assertIn("green", m._late_wishes()[0])

    def test_an_unknown_helper_is_not_used(self):
        self.start({**MINE, "tasks": [{**MINE["tasks"][0], "role": "builder", "ai": "p:zzz"}]}, [base.files(calc__py=base.GOOD)])
        self.assertEqual(len({a[1] for a in self.asked}), 1)

    def test_a_new_lead_only_when_the_first_cannot_go_on(self):
        r = self.start(MINE, [engine.ProviderError("rate_limited", "429", 3600), base.files(calc__py=base.GOOD)], lead="p:d")
        self.assertEqual((r["status"], len(r["switches"])), ("succeeded", 1))

    def test_a_broken_file_goes_back_to_the_lead(self):
        r = self.start(MINE, [base.files(calc__py="def add(a, b:\n"), base.files(calc__py=base.GOOD)], lead="p:d")
        self.assertEqual((r["status"], {a[1] for a in self.asked}), ("succeeded", {"p:d"}))


for name in [n for n in dir(base.MissionTests) if n.startswith("test_") and n not in vars(SmallTeamTests)]:
    setattr(SmallTeamTests, name, None)  # those describe the larger team

if __name__ == "__main__":
    unittest.main()
