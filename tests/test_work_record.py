"""Durable work record: checkpoints, handoff between models, and conflicting edits. Files and Git are real."""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_mission as base  # noqa: E402
from test_mission import GOOD, PASS, PLAN, TESTS, engine, files, mission  # noqa: E402
import auto_swarm_work as work  # noqa: E402

OWNER = "# owner's note\n" + GOOD


class WorkRecordTests(base.MissionTests):
    """Uses the scripted-model setup only; the inherited tests run in their own file."""

    def log(self, r):
        return work.read_log(work.log_path(self.runs, r["id"]))

    def test_checkpoints_hold_real_hashes_and_form_a_chain(self):
        r = self.build(self.script()).run()
        rows, whole = self.log(r)
        self.assertTrue(whole)
        self.assertEqual((rows[0]["stage"], rows[-1]["stage"]), ("started", "finished"))
        self.assertEqual(rows[-1]["files"], work.scan(self.ws))
        self.assertEqual(rows[-1]["tests"], {"passed": 1, "total": 1})
        path = work.log_path(self.runs, r["id"])
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join([lines[0], lines[1].replace('"stage": "', '"stage": "x'), *lines[2:]]) + "\n", encoding="utf-8")
        self.assertFalse(self.log(r)[1])

    def test_a_line_torn_by_a_crash_does_not_stop_the_next_checkpoint(self):
        r = self.build(self.script()).run()
        path = work.log_path(self.runs, r["id"])
        count = len(self.log(r)[0])
        with path.open("a", encoding="utf-8") as fh:
            fh.write('{"n": 99, "files": {"a')
        work.checkpoint(self.runs, r, "after crash")
        rows, whole = self.log(r)
        self.assertEqual((len(rows), rows[-1]["stage"], whole), (count + 1, "after crash", False))

    def test_edit_made_while_a_model_is_thinking_is_not_overwritten(self):
        (self.ws / "calc.py").write_text("old = 1\n", encoding="utf-8")
        m = self.build(self.script(work=[files(calc__py=GOOD), files(calc__py=OWNER)]))
        inner, edited = m.caller, []

        def caller(meta, messages, **kw):
            resp = inner(meta, messages, **kw)
            if self.asked[-1][0] == "work" and not edited:
                edited.append(1)
                (self.ws / "calc.py").write_text(OWNER, encoding="utf-8")  # the owner saves the file before the answer arrives
            return resp
        m.caller = caller
        r = m.run()
        prompts = [a[2] for a in self.asked if a[0] == "work"]
        self.assertEqual(len(prompts), 2)
        self.assertNotIn("owner's note", prompts[0])
        self.assertIn("owner's note", prompts[1])
        self.assertIn("changed while you were working", prompts[1])
        self.assertIn("owner's note", (self.ws / "calc.py").read_text(encoding="utf-8"))
        self.assertEqual(r["status"], "succeeded", r["summary"])

    def test_replacement_model_continues_from_the_real_project_after_a_stop(self):
        bad = {**PASS, "critical_issues": ["names are not escaped"], "verdict": "needs_fix"}
        r = self.build(self.script(review=[bad], debug=["nonsense"])).run()
        self.assertEqual(r["status"], "blocked")
        first = {w["model"] for w in r["workers"] if w["agent"] == "T1"}
        (self.ws / "calc.py").write_text(OWNER, encoding="utf-8")
        (self.ws / "notes.txt").write_text("from the owner", encoding="utf-8")
        for key in ("p:a", "p:b", "p:c"):  # the earlier models are gone
            self.state["models"].pop(key, None)
        self.asked.clear()
        saved = mission.load_record(r["id"], self.runs)
        fixed = files(calc__py=OWNER + "# escaped\n", test_calc__py=TESTS + "# escaped\n")
        r = self.build(self.script(review=[base.CLEARED], debug=[fixed]), record=mission.prepare_resume(saved)).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])
        self.assertEqual((r["outside_changes"]["added"], r["outside_changes"]["changed"]), (["notes.txt"], ["calc.py"]))
        self.assertEqual([a[0] for a in self.asked], ["debug", "review", "accept"])  # finished tasks are not repeated
        prompt = self.asked[0][2]
        self.assertIn("CHANGED OUTSIDE THIS MISSION", prompt)
        self.assertIn("owner's note", prompt)
        self.assertFalse({w["model"] for w in r["workers"][-3:]} & first & {"p/a", "p/b", "p/c"})
        kept = r["kept_edits"][0]
        self.assertEqual((mission.BACKUPS_DIR / r["id"] / "_edited" / kept["sha256"][:12] / "calc.py").read_text(encoding="utf-8"), OWNER)

    def test_a_failed_model_and_its_replacement_are_both_recorded(self):
        r = self.build(self.script(work=[engine.ProviderError("rate_limited", "busy", 1), files(calc__py=GOOD)])).run()
        s = next(s for s in r["switches"] if s["agent"] == "T1")
        w = next(w for w in r["workers"] if w["agent"] == "T1")
        self.assertEqual((s["reason"], s["to"], w["after"]), ("rate_limited", w["model_key"], s["from"]))

    def test_undo_leaves_an_owner_edit_made_during_the_mission(self):
        def on_event(e):
            if e["type"] == "files_written" and e["agent"] == "T1":
                (self.ws / "calc.py").write_text(OWNER, encoding="utf-8")
        r = self.build(self.script(), on_event=on_event).run()
        self.assertEqual(r["status"], "succeeded", r["summary"])
        self.assertIn("calc.py", self.revert(r)["skipped"])
        self.assertEqual((self.ws / "calc.py").read_text(encoding="utf-8"), OWNER)

    def revert(self, r):
        return mission.revert(r["id"])

    def test_two_missions_cannot_share_a_project_folder(self):
        inside = self.ws / "app"
        inside.mkdir()
        held = work.lease(self.ws, "one")
        for folder in (self.ws, inside, self.ws.parent):
            with self.assertRaises(RuntimeError, msg=str(folder)):
                work.lease(folder, "two")
        other = self.ws.parent / "ws2"
        other.mkdir()
        work.lease(other, "two").unlink()
        held.write_text(json.dumps({"pid": 999999999, "run_id": "one", "workspace": str(self.ws)}), encoding="utf-8")  # its process died
        work.lease(inside, "two").unlink()
        r = self.build(self.script()).run()
        self.assertEqual(r["status"], "succeeded")
        self.assertEqual(list(engine.LOCKS_DIR.glob("*.lock")), [])

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_git_state_and_handoff(self):
        self.assertIsNone(work.git_state(self.ws))
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        for args in (["init", "-q", "-b", "main"], ["-c", "user.name=t", "-c", "user.email=t", "commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.ws, check=True, env=env, capture_output=True)
        r = self.build(self.script()).run()
        git = self.log(r)[0][-1]["git"]
        self.assertEqual((git["branch"], len(git["head"]), git["uncommitted"]), ("main", 40, 2))
        (self.ws / "calc.py").write_text(OWNER, encoding="utf-8")
        text = work.handoff(self.runs, mission.load_record(r["id"], self.runs))
        for part in ("make an adder", "R1: add works", "T1 (backend): **done**", "1 of 1 passed", "Git: main at", "Since the last checkpoint: changed calc.py", "`calc.py`"):
            self.assertIn(part, text)


for name in [n for n in dir(base.MissionTests) if n.startswith("test_")]:
    setattr(WorkRecordTests, name, None)  # already run by test_mission


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(WorkRecordTests)


if __name__ == "__main__":
    unittest.main()
