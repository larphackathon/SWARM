"""Projects, earlier chats, the tests button, backups and the problem report. All of it in a folder of its own."""
import json
import os
import shutil
import sys
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import auto_swarm as engine  # noqa: E402
import auto_swarm_autonomy as autonomy  # noqa: E402
import auto_swarm_backup as backup  # noqa: E402
import auto_swarm_base as base  # noqa: E402
import auto_swarm_chat as chat  # noqa: E402
import auto_swarm_claude as claude  # noqa: E402
import auto_swarm_git as git  # noqa: E402
import auto_swarm_memory as memory  # noqa: E402
import auto_swarm_mission as mission  # noqa: E402
import auto_swarm_operator as op  # noqa: E402
import auto_swarm_projects as projects  # noqa: E402
import auto_swarm_providers as providers  # noqa: E402
import auto_swarm_ui as ui  # noqa: E402
from tests import test_chat  # noqa: E402

GOOD = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self): self.assertTrue(%s)\n    def test_b(self): pass\n"
KEY = "sk-" + "a1B2" * 8


class Base(unittest.TestCase):
    talk, say = test_chat.ChatTests.talk, test_chat.ChatTests.say

    def setUp(self):
        test_chat.ChatTests.setUp(self)
        self.root = self.ws.parent
        for target, name, value in ((chat, "PROJECTS_DIR", self.root / "workspaces"), (projects, "SANDBOX", self.root / "sandbox"), (projects, "REMOVED_DIR", self.root / "removed"), (memory, "MEMORY_DIR", self.root / "memory"),
                                    (backup, "BACKUP_DIR", self.root / "exports"), (backup, "STAGE_DIR", self.root / "restoring"), (mission, "BACKUPS_DIR", self.root / "originals")):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def project(self, name="shop"):
        self.ws = projects.create(name)
        return self.ws

    def wait(self, c, ws=None):
        end = time.monotonic() + 30
        while str(ws or self.ws) in c.busy and time.monotonic() < end:
            time.sleep(0.02)
        self.assertNotIn(str(ws or self.ws), c.busy)


class ProjectTests(Base):
    def test_everything_about_a_project_moves_along(self):
        ws = self.project()
        c = self.talk({"do": "change", "text": "Made it.", "files": [{"path": "a/x.txt", "content": "1"}]})
        said = self.say(c, "make a/x.txt")
        memory.remember(ws, "decision", "The shop sells tea and nothing else.")
        engine.RUNS_DIR.mkdir(parents=True, exist_ok=True)
        r = mission.new_record("Build a page", ws)
        (engine.RUNS_DIR / f"{r['id']}.json").write_text(json.dumps(r), encoding="utf-8")
        new = projects.rename(c, ws, "Tea shop")
        self.assertEqual((new.name, ws.exists(), (new / "a" / "x.txt").read_text(encoding="utf-8")), ("Tea shop", False, "1"))
        gone = projects.remove(c, new)
        self.assertEqual((new.exists(), projects.removed()[0]["name"]), (False, "Tea shop"))
        self.assertTrue((self.root / "removed" / gone["id"] / "Tea shop" / "a" / "x.txt").is_file())
        projects.create("Tea shop")
        back = projects.restore(c, gone["id"])
        self.assertEqual((back.name, projects.removed()), ("Tea shop-2", []))
        self.assertEqual([m["text"] for m in c.history(back)["messages"]], ["make a/x.txt", "Made it."])
        self.assertEqual(memory.entries(back)[-1]["text"], "The shop sells tea and nothing else.")
        self.assertEqual(mission.load_record(r["id"])["workspace"], str(back))
        c.undo(back, said["id"])  # Undo still knows its files
        self.assertFalse((back / "a").exists())

    def test_only_folders_that_swarm_made(self):
        c = self.talk("x")
        other = self.root / "mine"
        other.mkdir()
        for what in (lambda: projects.rename(c, other, "z"), lambda: projects.remove(c, other), lambda: projects.remove(c, self.root / "workspaces")):
            with self.assertRaises(PermissionError):
                what()
        ws = self.project()
        projects.create("cafe")
        for name in ("", "..", "a/b", "a\\b", "C:x", "nul", "con.txt", "x" * 81, ".git", "dot."):
            with self.subTest(name=name), self.assertRaises(ValueError):
                projects.rename(c, ws, name)
        with self.assertRaisesRegex(RuntimeError, "already"):
            projects.rename(c, ws, "CAFE" if os.name == "nt" else "cafe")
        self.assertEqual(projects.rename(c, ws, "SHOP").name, "SHOP")
        for bad in ("", "..", "../x", "20260101-000000-aaaaaa"):
            with self.assertRaises(KeyError):
                projects.restore(c, bad)

    def test_a_move_that_fails_changes_nothing(self):
        ws = self.project()
        c = self.talk("Hello.")
        self.say(c, "hi there")
        with mock.patch.object(projects, "_relink", side_effect=[OSError("no"), None]), self.assertRaises(OSError):
            projects.remove(c, ws)
        self.assertEqual((ws.is_dir(), projects.removed(), len(c.history(ws)["messages"])), (True, [], 2))

    @unittest.skipUnless(shutil.which("git"), "needs Git")
    def test_a_new_project_starts_with_git(self):
        self.assertTrue(git.is_repo(self.project()))
        autonomy.save({"git_checkpoint": "off"})
        self.assertFalse(git.is_repo(projects.create("plain")))
        full = self.root / "full"
        full.mkdir()
        (full / "a.txt").write_text("x", encoding="utf-8")
        autonomy.save({"git_checkpoint": "auto"})
        self.assertFalse(git.begin(full))
        fresh = chat.new_folder("fresh")
        chat._drop_empty(fresh)
        self.assertFalse(fresh.exists())
        chat._drop_empty(self.ws / "..")
        self.assertTrue(self.ws.exists())


class ChatAsideTests(Base):
    def test_a_chat_is_set_aside_and_swapped_back(self):
        c = self.talk("One.")
        self.say(c, "first words")
        a = c.clear(self.ws)["id"]
        now = c.history(self.ws)
        self.assertEqual((now["messages"], [(o["id"], o["messages"], o["first"]) for o in now["old"]]), ([], [(a, 2, "first words")]))
        with self.assertRaises(ValueError):
            c.clear(self.ws)
        self.say(c, "second words")
        b = c.bring_chat_back(self.ws, a)["id"]
        now = c.history(self.ws)
        self.assertEqual((now["messages"][0]["text"], [o["id"] for o in now["old"]]), ("first words", [b]))
        for bad in ("../general", a, ""):
            with self.assertRaises(KeyError):
                c.bring_chat_back(self.ws, bad)
        c.busy[str(self.ws)] = {"cancel": threading.Event()}
        with self.assertRaises(RuntimeError):
            c.clear(self.ws)


class TestsButton(Base):
    def made(self, right="True", name="test_x.py"):
        c = self.talk({"do": "change", "text": "Made it.", "files": [{"path": name, "content": GOOD % right}]})
        return c, self.say(c, "make a test")

    def last(self, c):
        return c.history(self.ws)["messages"][-1]["tests"]

    def test_it_says_what_the_tests_said(self):
        for right, state, text in (("True", "passed", "2 tests passed."), ("False", "failed", "1 of 2 tests failed.")):
            self.project(f"p{state}")
            c, said = self.made(right)
            self.assertEqual(self.last(c)["state"], None)
            self.assertEqual(c.test(self.ws, said["id"]), {"started": True})
            self.wait(c)
            self.assertEqual((self.last(c)["state"], self.last(c)["text"]), (state, text))
        c.undo(self.ws, said["id"])
        self.assertIsNone(self.last(c))
        with self.assertRaises(ValueError):
            c.test(self.ws, said["id"])

    def test_stop_ends_it(self):
        c, said = self.made("__import__('time').sleep(60) or True")
        c.test(self.ws, said["id"])
        now = c.history(self.ws)
        self.assertEqual((now["thinking"]["doing"], now["messages"][-1]["tests"]["state"]), ("Running the tests", "running"))
        with self.assertRaisesRegex(RuntimeError, "tests are still running"):
            c.send(self.ws, "hello")
        time.sleep(0.5)
        began = time.monotonic()
        c.stop(self.ws)
        self.wait(c)
        self.assertLess(time.monotonic() - began, 10)
        self.assertEqual((self.last(c)["state"], self.last(c)["text"]), (None, "You stopped it."))

    def test_the_owner_is_asked_first_when_they_want_that(self):
        autonomy.save({"testing": "ask"})
        c, said = self.made()
        with mock.patch.object(op.OPERATOR, "request", return_value={"status": "refused"}) as asked:
            c.test(self.ws, said["id"])
            self.wait(c)
        self.assertEqual([a.args[0] for a in asked.call_args_list], ["mission_step"])
        self.assertEqual(self.last(c)["text"], "You did not allow the tests to run.")

    def test_which_tests_a_project_has(self):
        self.assertIsNone(chat.test_command(self.ws))
        (self.ws / "tests").mkdir()
        (self.ws / "tests" / "test_a.py").write_text("", encoding="utf-8")
        self.assertEqual(chat.test_command(self.ws), ["python", "-m", "unittest", "discover", "-s", "tests"])
        (self.ws / "tests" / "__init__.py").write_text("", encoding="utf-8")
        self.assertEqual(chat.test_command(self.ws), ["python", "-m", "unittest", "discover"])
        for argv in (["python", "-m", "unittest", "discover", "-s", "tests"], ["npm", "test"], ["node", "--test"]):
            self.assertEqual(mission.allowed_check(argv), argv)
        (self.ws / "package.json").write_text('{"scripts":{"test":"echo \\"Error: no test specified\\" && exit 1"}}', encoding="utf-8")
        self.assertEqual(chat.test_command(self.ws)[0], "python")
        (self.ws / "package.json").write_text('{"scripts":{"test":"node --test"}}', encoding="utf-8")
        self.assertEqual(chat.test_command(self.ws), ["npm", "test"])
        self.assertEqual(chat.tests_said({"data": {"exit_code": 1, "output": "# pass 3\n# fail 1\n"}}), ("failed", "1 of 4 tests failed."))
        self.assertEqual(chat.tests_said({"data": {"exit_code": 5, "output": "Ran 0 tests in 0.0s"}}), (None, "No tests were found."))
        self.assertEqual(chat.tests_said({"data": {"status": "timed_out"}})[0], "failed")


class BackupTests(Base):
    def full(self):
        ws = self.project()
        c = self.talk("Tea is best.")
        self.say(c, f"what about {KEY}?")
        with c.lock:
            rows = c._load(ws)
            rows[0].update(to="acc-private/x", account="acc-private")
            c._save(ws, rows)
        c.clear(ws)
        self.say(c, "newer words")
        self.ws = chat.GENERAL
        with c.lock:
            c._add(chat.GENERAL, "owner", "general words", workspace=str(ws))
        self.ws = ws
        memory.remember(ws, "decision", "The shop sells tea and nothing else.")
        (ws / "src").mkdir()
        (ws / "src" / "\u00e9t\u00e9.txt").write_text("tea", encoding="utf-8")
        (ws / "pic.bin").write_bytes(bytes(range(256)) * 9)
        (ws / ".env").write_text("A=1", encoding="utf-8")
        (ws / "conf.py").write_text(f"KEY = '{KEY}'", encoding="utf-8")
        (ws / "node_modules" / "x").mkdir(parents=True)
        (ws / "node_modules" / "x" / "i.js").write_text("1", encoding="utf-8")
        engine.RUNS_DIR.mkdir(parents=True, exist_ok=True)
        r = mission.new_record("Build a page", ws)
        r.update(status="succeeded", finished_at="2026-12-30T01:00:00+00:00", summary=f"Done in {ws}", switches=[{"from": "p:a", "to": "p:b", "from_account": "acc-private", "reason": "timeout"}])
        (engine.RUNS_DIR / f"{r['id']}.json").write_text(json.dumps(r), encoding="utf-8")
        return c, ws, r

    def test_there_and_back(self):
        c, ws, r = self.full()
        made = backup.create()
        self.assertEqual((made["projects"], backup.listing()["items"][0]["projects"]), (1, 1))
        with zipfile.ZipFile(backup._path(made["id"])) as z:
            names, everything = z.namelist(), b"".join(z.read(n) for n in z.namelist())
        self.assertFalse([n for n in names if any(x in n for x in (".env", "conf.py", "node_modules", ".git/"))])
        for private in (KEY, "acc-private", str(engine.ROOT), Path.home().name + "\\"):
            self.assertNotIn(private.encode(), everything)
        self.assertTrue(any("keys or passwords" in t for t in made["left_out"]))
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file() and "exports" not in p.parts}
        got = backup.restore(made["id"])
        self.assertEqual((got["projects"], got["chats"], got["missions"]), (["shop-2"], 3, 1))
        self.assertEqual({p: p.read_bytes() for p in before}, before)  # nothing that was here has changed
        new = ws.with_name("shop-2")
        self.assertEqual((new / "src" / "\u00e9t\u00e9.txt").read_text(encoding="utf-8"), "tea")
        self.assertEqual((new / "pic.bin").read_bytes(), (ws / "pic.bin").read_bytes())
        talk = c.history(new)
        self.assertEqual((talk["messages"][0]["text"], len(talk["old"])), ("newer words", 1))
        self.assertIn("The shop sells tea and nothing else.", [e["text"] for e in memory.entries(new)])
        self.assertEqual([m["text"] for m in c.history(chat.GENERAL)["messages"]][:1], ["general words"])
        self.assertEqual(c.history(chat.GENERAL)["old"][0]["first"], "general words")
        copy = next(x for p in engine.RUNS_DIR.glob("*.json") if (x := json.loads(p.read_text(encoding="utf-8"))).get("restored"))
        self.assertEqual((copy["workspace"], copy["resumable"]), (str(new), False))
        for refused in (lambda: mission.prepare_resume({**copy, "status": "blocked"}), lambda: mission.revert(copy["id"])):
            with self.assertRaisesRegex(ValueError, "from a backup"):
                refused()
        self.assertFalse(list((self.root / "restoring").glob("*")))

    def test_every_backup_it_makes_can_be_put_back(self):
        ws = self.project()
        (ws / "empty.bmp").write_bytes(bytes(3 * backup.MB))
        (ws / "sub").mkdir()
        (ws / "sub" / ".git").write_text("gitdir: ../elsewhere", encoding="utf-8")  # as in a submodule
        (ws / "own.txt").write_text("a key of another shape: qqqq-1234-wwww", encoding="utf-8")
        with mock.patch.object(base, "_KNOWN_SECRETS", {"qqqq-1234-wwww"}):
            made = backup.create()
        self.assertTrue(any("with a name" in t for t in made["left_out"]))
        new = chat.PROJECTS_DIR / backup.restore(made["id"])["projects"][0]
        self.assertEqual((new / "empty.bmp").stat().st_size, 3 * backup.MB)
        self.assertFalse((new / "own.txt").exists() or (new / "sub" / ".git").exists())

    def craft(self, extra, about=None, kind=0):
        bid = chat.new_id()
        backup.BACKUP_DIR.mkdir(exist_ok=True)
        with zipfile.ZipFile(backup._path(bid), "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(about or {"format": 1, "id": bid, "at": "x", "version": "2.2.0", "projects": [{"key": "p1", "name": "evil"}]}))
            for name, data in extra:
                info = zipfile.ZipInfo("x")
                info.filename, info.external_attr, info.compress_type = name, kind << 16, zipfile.ZIP_DEFLATED
                z.writestr(info, data)
        return bid

    def test_a_harmful_file_is_refused_whole(self):
        f = "projects/p1/files/"
        cases = [[(f + "../../x", "1")], [("../x", "1")], [("/x", "1")], [(f + "C:/x", "1")], [(f + "a:b", "1")], [(f + "nul.txt", "1")], [(f + "x. ", "1")], [(f + ".git/config", "1")], [("projects/p2/files/x", "1")],
                 [(f + "a", "1"), (f + "A", "2")], [(f + "a", "1"), (f + "a/b", "2")], [("other/x", "1")], [("general/chat.json", b"0" * (3 * backup.MB))], [("general/chat.json", "[" * 200000)], [("general/chat.json", "not json")], [(f + "x\\..\\y", "1")]]
        for extra in cases:
            with self.subTest(entry=extra[-1][0]):
                with self.assertRaises(ValueError):
                    backup.restore(self.craft([(f + "ok.txt", "1"), *extra]))
        with self.assertRaises(ValueError):
            backup.restore(self.craft([(f + "link", "C:/")], kind=0o120777))
        for name in ("..", "a/b", "nul", ""):
            with self.assertRaises(ValueError):
                backup.restore(self.craft([], about={"format": 1, "projects": [{"key": "p1", "name": name}]}))
        for bad in ("..", "../x", "", None):
            with self.assertRaises(KeyError):
                backup.restore(bad)
        self.assertEqual((list(chat.PROJECTS_DIR.glob("*")) if chat.PROJECTS_DIR.exists() else [], list((self.root / "restoring").glob("*")), (self.root / "x").exists()), ([], [], False))

    def test_odd_contents_do_no_harm(self):
        m = {"kind": "mission", "goal": "x", "status": "running", "workspace": "C:/Windows", "agents": {"a": 1}}
        talk = {"messages": [{"id": "../../x", "role": "owner", "text": "bad id"}, {"id": "ab12", "role": "lead", "text": "hello", "approval": {"state": "waiting", "id": "z"}, "offer": {"goal": "x"}, "job": "chat-1", "undo": True, "project": "p9"}, 7]}
        got = backup.restore(self.craft([("projects/p1/files/.env", "A=1"), ("projects/p1/chat.json", json.dumps(talk)), ("projects/p1/missions/r1.json", json.dumps(m)), ("projects/p1/missions/r2.json", json.dumps({**m, "agents": {}}))]))
        ws = chat.PROJECTS_DIR / "evil"
        self.assertEqual((got["missions"], (ws / ".env").exists()), (1, False))
        rows = self.talk("x").history(ws.resolve())["messages"]
        self.assertEqual([(r["text"], r["offer"], "approval" in r, "job" in r) for r in rows], [("hello", None, False, False)])
        self.assertEqual((mission.load_record("r2")["status"], mission.load_record("r2")["workspace"]), ("interrupted", str(ws.resolve())))

    def test_a_restore_that_fails_halfway_leaves_nothing(self):
        self.full()
        made = backup.create()
        before = sorted(p for p in self.root.rglob("*"))
        with mock.patch.object(backup, "_mission", side_effect=OSError("disk")), self.assertRaises(OSError):
            backup.restore(made["id"])
        self.assertEqual([p for p in sorted(self.root.rglob("*")) if p.name != "restoring"], [p for p in before if p.name != "restoring"])

    def test_the_report_holds_nothing_private(self):
        self.full()
        providers.LEDGER_FILE.write_text(json.dumps({"ok": False, "provider": "gemini", "error": "timeout", "error_message": "Private words", "account_id": "acc-private"}) + "\n", encoding="utf-8")
        said = backup.report([{"provider": "claude", "state": "ready", "name": "Private name"}], [{"state": "off", "name": "Private model"}])
        self.assertIn("- gemini, timeout: 1", said)
        for private in ("rivate name", "rivate words", "acc-private", "shop", "newer words", KEY, str(engine.ROOT), Path.home().name):
            self.assertNotIn(private.lower(), said.lower())


class SmallTruths(Base):
    def test_outputs_lists_what_the_chat_made(self):
        ws = self.project()
        c = self.talk({"do": "change", "text": "Made it.", "files": [{"path": "run.cmd", "content": "echo hi"}, {"path": "index.html", "content": "<h1>x</h1>"}]})
        self.say(c, "make run.cmd")
        (ws / "own.cmd").write_text("x", encoding="utf-8")
        with mock.patch.object(ui, "list_projects", return_value=[{"path": ws.relative_to(engine.ROOT).as_posix(), "name": "shop"}]):
            rows = {r["name"]: r for r in ui.list_artifacts()}
        self.assertEqual({n: (r["kind"], r["previewable"]) for n, r in rows.items()}, {"run.cmd": ("file", False), "index.html": ("html", True)})

    def test_only_the_apps_own_window_is_proof(self):
        w = lambda app, pid=5, title="t": {"hwnd": pid, "title": title, "pid": pid, "app": app}  # noqa: E731
        proc = mock.Mock(pid=77)
        proc.poll.return_value = 0
        cancel = threading.Event()
        with mock.patch.object(op.time, "sleep"), mock.patch.object(op.shutil, "which", return_value="C:/Windows/notepad.exe"), mock.patch.object(op.subprocess, "Popen", return_value=proc), mock.patch.object(op, "list_windows") as seen:
            seen.side_effect = [[]] + [[w("chrome")]] * 60
            got = op._do_open_app({"app": "notepad"}, cancel)
            self.assertEqual((got["shown"], "no window" in got["note"]), (False, True))
            seen.side_effect = [[]] + [[w("chrome"), w("Notepad", 6)]] * 60
            self.assertTrue(op._do_open_app({"app": "notepad"}, cancel)["shown"])
            seen.side_effect = [[w("notepad", 6)]] * 60
            self.assertIn("open already", op._do_open_app({"app": "notepad"}, cancel)["note"])

    def test_a_slow_ai_may_still_answer(self):
        self.state["models"] = {k: v for k, v in self.state["models"].items() if k in ("p:a", "p:b")}
        asked = []

        def caller(meta, messages, timeout=0, on_delta=None):
            asked.append(meta["key"])
            time.sleep(1.0 if len(asked) == 1 else 30)
            return {"text": json.dumps({"do": "answer", "text": f"From {meta['key']}"}), "model": meta["model"], "latency_ms": 5, "usage": {}}
        c = chat.Chat(self.runner, caller=caller)
        with mock.patch.object(chat, "SILENT_SECONDS", 0.3):
            began = time.monotonic()
            said = self.say(c, "why is the sky blue?")
        self.assertEqual((said["text"], said["ai"]["model"], len(asked)), (f"From {asked[0]}", asked[0][2:], 2))
        self.assertLess(time.monotonic() - began, 10)

    def test_the_lead_of_a_small_mission_may_be_claude(self):
        self.assertIn("lead", claude.LEAD_ROLES)

    def test_a_blocked_mission_says_what_to_do(self):
        r = mission.new_record("x", self.ws)
        self.assertIsNone(mission.blocked(r))
        r.update(status="blocked", summary="No usable answer for t1: 2 rejected, 1 provider failures (last: x).", attempts=[{"provider": "claude", "model": "opus", "error": "not_allowed"}])
        got = mission.blocked(r)
        self.assertEqual((got["retry"], got["steps"][0]["to"]), (True, "accounts"))
        self.assertIn("may not do this kind of step", got["why"])

    def test_a_result_says_who_looked_at_it(self):
        r = mission.new_record("x", self.ws)
        r.update(status="succeeded", tasks=[{"wrote": ["a"], "actual_model": "m1"}], delivery={"by": "m1"}, attempts=[{"agent": "mainlead", "started_at": "1"}, {"agent": "t1", "started_at": "2"}])
        self.assertEqual(mission.reviewed(r)["state"], "skipped")
        r["attempts"].append({"agent": "mainlead", "started_at": "3"})
        self.assertEqual((mission.reviewed(r)["state"], mission.reviewed(r)["by"]), ("same_ai", "m1"))
        r["tasks"][0]["actual_model"] = "m2"
        self.assertEqual(mission.reviewed(r)["state"], "done")
        r["review"] = {"verdict": "pass", "independent": True, "reviewer_model": "m3"}
        self.assertEqual((mission.reviewed(r)["state"], mission.reviewed(r)["by"]), ("done", "m3"))

    def test_the_preview_only_knocks_at_this_pc(self):
        import socket
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            port = s.getsockname()[1]
            self.assertTrue(ui.preview_check(f"http://localhost:{port}/x", 1)["ok"])
            self.assertFalse(ui.preview_check(f"http://localhost:{port}/x", port)["ok"])
        for url in (f"http://127.0.0.1:{port}", "http://192.168.0.1", "http://example.com", "file:///c:/x", "http://a@localhost:80", "http://localhost.evil.com", "http://localhost:99999", ""):
            with self.subTest(url=url):
                self.assertFalse(ui.preview_check(url, 1)["ok"])


if __name__ == "__main__":
    unittest.main()
