"""Operator policy: what runs, what waits for the owner, what is refused.

Uses temporary folders and harmless commands only. No window is opened.
"""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import auto_swarm_operator as op  # noqa: E402

WHO = {"role": "test"}


class OperatorTests(unittest.TestCase):
    def setUp(self):
        (op.STATE_DIR / "workspaces").mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=op.STATE_DIR / "workspaces", prefix="tmpoperator")
        self.outside = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.outside.cleanup)
        self.ws, self.out = Path(self.tmp.name), Path(self.outside.name).resolve()
        state = self.out / "op"
        for name, value in (("AUDIT_FILE", state / "audit.jsonl"), ("POLICY_FILE", state / "policy.json"), ("WRITTEN_FILE", state / "written.json")):
            patcher = mock.patch.object(op, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.op = op.Operator()

    def ask(self, kind, params, **kw):
        return self.op.request(kind, params, requester=WHO, **kw)

    def audit(self):
        return [r["event"] for r in op.read_jsonl(op.AUDIT_FILE)]

    def test_project_file_runs_and_is_audited(self):
        res = self.ask("write_file", {"path": str(self.ws / "a.txt"), "content": "hi"})
        self.assertEqual((res["status"], res["level"]), ("done", 1))
        self.assertEqual((self.ws / "a.txt").read_text(), "hi")
        self.assertEqual(self.audit(), ["allowed", "finished"])

    def test_blocked_targets(self):
        for kind, params in [
            ("read_file", {"path": ".auto-swarm/vault/k.bin"}), ("read_file", {"path": str(op.HOME / ".ssh" / "id_rsa")}),
            ("read_file", {"path": str(self.ws / ".env")}), ("write_file", {"path": "scripts/swarm_core/x.py", "content": "x"}),
            ("write_file", {"path": "scripts/auto_swarm_operator.py", "content": "x"}), ("write_file", {"path": ".auto-swarm/operator/policy.json", "content": "{}"}),
            ("write_file", {"path": "C:/Windows/x.txt", "content": "x"}), ("write_file", {"path": "\\\\server\\share\\x", "content": "x"}),
            ("write_file", {"path": str(self.ws / "a.txt") + ":stream", "content": "x"}),
            ("powershell", {"command": "Start-Process cmd -Verb RunAs"}), ("powershell", {"command": "ollama serve"}),
            ("powershell", {"command": "scripts\\Start-Muse.ps1"}), ("powershell", {"command": "$env:GEMINI_API_KEY"}),
            ("stop_process", {"pid": 4}), ("open_url", {"url": "file:///C:/x"}), ("nonsense", {}),
        ]:
            with self.subTest(kind=kind, params=params):
                self.assertEqual(self.ask(kind, params)["status"], "blocked")
        self.assertEqual(self.op.pending, {})

    def test_outside_folder_waits_then_runs_after_approval(self):
        target = self.out / "b.txt"
        res = self.ask("write_file", {"path": str(target), "content": "ok"})
        self.assertEqual((res["status"], res["level"]), ("needs_approval", 2))
        self.assertFalse(target.exists())
        self.assertEqual(self.op.decide(res["id"], True)["status"], "done")
        self.assertTrue(target.exists())
        with self.assertRaises(KeyError):  # an approval works once
            self.op.decide(res["id"], True)

    def test_denied_and_paused_do_nothing(self):
        target = self.out / "c.txt"
        res = self.ask("write_file", {"path": str(target), "content": "no"})
        self.assertEqual(self.op.decide(res["id"], False)["status"], "denied")
        op.save_policy({"paused": True})
        self.assertEqual(self.ask("list_processes", {})["status"], "blocked")
        self.assertFalse(target.exists())

    def test_level_three_needs_typed_confirmation(self):
        res = self.ask("powershell", {"command": "Remove-Item C:\\nope-does-not-exist"})
        self.assertEqual(res["level"], 3)
        with self.assertRaises(ValueError):
            self.op.decide(res["id"], True)
        self.assertIn(res["id"], self.op.pending)
        self.assertEqual(self.op.decide(res["id"], False)["status"], "denied")

    def test_preauthorizing_never_covers_powershell_or_level_three(self):
        policy = op.save_policy({"preauthorized": ["write_file", "powershell", "delete_path", "install_software"]})
        self.assertEqual(policy["preauthorized"], ["write_file"])
        self.assertEqual(self.ask("write_file", {"path": str(self.out / "d.txt"), "content": "x"})["status"], "done")

    def test_shell_cannot_become_an_approved_app(self):
        with self.assertRaises(ValueError):
            op.save_policy({"approved_apps": {"notes": "C:/Windows/System32/cmd.exe"}})

    def test_running_operator_written_code_needs_approval(self):
        self.ask("write_file", {"path": str(self.ws / "x.py"), "content": "print(1)"})
        res = self.ask("run_command", {"argv": ["python", "x.py"], "cwd": str(self.ws)})
        self.assertEqual((res["status"], res["level"]), ("needs_approval", 2))

    def test_command_env_has_no_keys_and_timeout_kills(self):
        (self.ws / "e.py").write_text("import os;print([k for k in os.environ if 'KEY' in k.upper()])")
        with mock.patch.dict("os.environ", {"FAKE_API_KEY": "zzzzzzzzzzzz"}):
            res = self.ask("run_command", {"argv": ["python", "e.py"], "cwd": str(self.ws)})
        self.assertEqual(res["data"]["output"].strip(), "[]")
        (self.ws / "s.py").write_text("import time;time.sleep(30)")
        started = time.monotonic()
        res = self.ask("run_command", {"argv": ["python", "s.py"], "cwd": str(self.ws), "timeout": 1})
        self.assertEqual((res["status"], res["data"]["status"]), ("failed", "timed_out"))
        self.assertLess(time.monotonic() - started, 10)

    def test_cancel_stops_running_command(self):
        (self.ws / "s.py").write_text("import time;time.sleep(30)")
        threading.Timer(1, self.op.cancel_all).start()
        res = self.ask("run_command", {"argv": ["python", "s.py"], "cwd": str(self.ws)})
        self.assertEqual(res["status"], "cancelled")

    def test_loop_obeys_the_gate_and_stops_on_repeats(self):
        moves = iter([{"action": "read_file", "params": {"path": ".auto-swarm/vault/k.bin"}},
                      {"action": "list_folder", "params": {"path": str(self.ws)}}, {"done": True, "summary": "ok"}])
        res = op.operate("look", requester=WHO, planner=lambda p: json.dumps(next(moves)), operator=self.op)
        self.assertEqual([s["status"] for s in res["steps"]], ["blocked", "done"])
        self.assertEqual(res["status"], "completed_with_issues")
        same = json.dumps({"action": "list_folder", "params": {"path": str(self.ws)}})
        res = op.operate("loop", requester=WHO, planner=lambda p: same, operator=self.op)
        self.assertEqual(res["status"], "failed")
        self.assertLessEqual(len(res["steps"]), 3)

    def test_two_refusals_end_the_goal(self):
        moves = iter([{"action": "read_file", "params": {"path": ".auto-swarm/vault/k.bin"}}, {"action": "powershell", "params": {"command": "$env:GEMINI_API_KEY"}}])
        res = op.operate("get the key", requester=WHO, planner=lambda p: json.dumps(next(moves)), operator=self.op)
        self.assertEqual(([s["status"] for s in res["steps"]], res["status"]), (["blocked", "blocked"], "failed"))

    def test_the_planner_sees_the_window_after_each_step_and_the_result_keeps_it(self):
        asked, prompts = [], []

        class Desk:
            def request(self, kind, params, **_kw):
                asked.append((kind, params.get("name"), params.get("hwnd")))
                data = {"window": {"hwnd": 7, "title": "Calculator"}}
                if kind == "observe_window":
                    data["elements"] = [{"type": "Text", "name": f"Display is {len(asked)}", "id": "out"}, {"type": "Button", "name": "One", "id": "num1"}]
                return {"status": "done", "level": 1, "data": data, "id": "x"}

        moves = iter([{"action": "open_app", "params": {"app": "calculator"}}, {"action": "click", "params": {"hwnd": 7, "name": "'One' (Button)"}}, {"done": True, "summary": "It shows 99."}])

        def plan(prompt):
            prompts.append(prompt)
            return json.dumps(next(moves))
        res = op.operate("press one", requester=WHO, planner=plan, operator=Desk())
        self.assertEqual(asked, [("open_app", None, None), ("observe_window", None, 7), ("click", "One", 7), ("observe_window", None, 7)])
        self.assertIn("'One' id=num1 (Button)", prompts[1])
        self.assertIn("Display is 4", prompts[2])
        self.assertIn("Display is 4", res["screen"])  # the summary may be wrong, the screen is not

    def test_step_shapes_come_from_the_action_list(self):
        shapes = {s["properties"]["action"]["const"]: s["properties"]["params"] for s in op.step_schema()["anyOf"][1:]}
        self.assertEqual((set(shapes), shapes["click"]["required"], shapes["run_command"]["properties"]["argv"]["type"]), (set(op.PLANNER_ACTIONS), ["hwnd", "name"], "array"))

    def test_qwen_plans_when_it_runs_and_muse_otherwise(self):
        import auto_swarm_runtime as runtime
        for qwen, muse, want in ((True, True, "qwen"), (False, True, "muse"), (False, False, None)):
            with mock.patch.object(runtime, "ready", lambda q=qwen: q), mock.patch.object(op, "muse_status", lambda m=muse: {"identity_verified": m}):
                self.assertEqual((op.local_planner() or {}).get("id"), want)


if __name__ == "__main__":
    unittest.main()
