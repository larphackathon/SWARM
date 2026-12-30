"""The project chat with a scripted lead: what it answers itself, what becomes a build, and what never does."""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import auto_swarm as engine  # noqa: E402
import auto_swarm_ais as ais  # noqa: E402
import auto_swarm_autonomy as autonomy  # noqa: E402
import auto_swarm_chat as chat  # noqa: E402
import auto_swarm_claude as claude  # noqa: E402
import auto_swarm_memory as memory  # noqa: E402
import auto_swarm_mission as mission  # noqa: E402
import auto_swarm_operator as op  # noqa: E402
import auto_swarm_providers as providers  # noqa: E402
import auto_swarm_runtime as runtime  # noqa: E402
from tests.apart import apart  # noqa: E402

BUILD = {"do": "build", "lines": 900, "text": "I would make one page with a timer.", "goal": "Build a page index.html with a countdown timer", "tests": None}


class Runner:
    """Stands in for the server's runner: remembers what was started and runs nothing."""

    def __init__(self):
        self.mission, self.started = None, []

    def is_running(self):
        return self.mission is not None

    def start_mission(self, record):
        self.started.append(record)
        return {"status": "started", "run_id": record["id"]}


class ChatTests(unittest.TestCase):
    def setUp(self):
        base = engine.STATE_DIR / "workspaces"
        base.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=base, prefix="tmpchat")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.ws = root / "ws"
        self.ws.mkdir()
        apart(self, root)
        state = engine.default_state()
        for n in "abc":
            state["models"][f"p:{n}"] = {"provider": "p", "model": n, "key": f"p:{n}", "free_verified": True}
        self.state = state
        self.local = False
        for target, name, value in ((engine.changes, "CHANGES_FILE", root / "changes.json"), (engine.codex, "STATE_FILE", root / "codex.json"), (engine, "LOCKS_DIR", root / "locks"), (engine, "RUNS_DIR", root / "runs"), (memory, "MEMORY_DIR", root / "mem"), (mission, "BACKUPS_DIR", root / "bak"),
                                    (chat, "CHAT_DIR", root / "chat"), (chat, "JOBS_DIR", root / "chat" / "jobs"), (ais, "LAUNCH_FILE", root / "launch.json"), (autonomy, "SETTINGS_FILE", root / "autonomy.json"),
                                    (op, "AUDIT_FILE", root / "audit.jsonl"), (op, "POLICY_FILE", root / "policy.json"), (op, "WRITTEN_FILE", root / "written.json"), (providers, "LEDGER_FILE", root / "ledger.jsonl"),
                                    (engine, "provider_availability", lambda: {"p": True}), (engine, "load_state", lambda *a: self.state), (engine, "save_state", lambda *a: None),
                                    (providers, "load_routing", lambda *a: json.loads(json.dumps(providers.DEFAULT_ROUTING))), (claude, "leads", lambda: []),
                                    (claude, "status", lambda fresh=False: {"id": claude.ACCOUNT_ID, "name": "Claude Code", "connected": True, "installed": True, "status": "resting", "why": "Your Claude plan has reached its limit.", "resting_until": None, "last_ok": None, "enabled": True, "limits": [], "auth_expires_at": None, "last_checked": None, "last_error": None}),
                                    (engine.accounts, "list_accounts", lambda *a, **k: []),
                                    (runtime, "ready", lambda *a: self.local)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.runner, self.asked = Runner(), []

    def talk(self, *replies):
        replies = list(replies)

        def caller(meta, messages, timeout=0, on_delta=None):
            self.asked.append((meta["key"], messages[1]["content"]))
            reply = replies.pop(0) if len(replies) > 1 else replies[0]
            if isinstance(reply, Exception):
                raise reply
            return {"text": reply if isinstance(reply, str) else json.dumps(reply), "model": meta["model"], "latency_ms": 5, "usage": {}}
        return chat.Chat(self.runner, caller=caller)

    def say(self, c, text, build=None):
        sent = c.send(self.ws, text, build)
        end = time.monotonic() + 20
        while str(self.ws) in c.busy and time.monotonic() < end:
            time.sleep(0.01)
        rows = c.history(self.ws)["messages"]
        self.assertIn(sent["id"], [m["id"] for m in rows])
        return rows[-1]

    def test_a_greeting_is_answered_and_nothing_else_happens(self):
        said = self.say(self.talk({"do": "answer", "text": "Hello! What shall we make?"}), "hello help")
        self.assertEqual((said["role"], said["state"], said["text"]), ("lead", "done", "Hello! What shall we make?"))
        self.assertEqual((len(self.asked), self.runner.started, list(self.ws.iterdir())), (1, [], []))
        self.assertFalse(engine.RUNS_DIR.exists())
        self.assertIsNone(said["offer"])

    def test_plain_words_are_an_answer(self):
        self.assertEqual(self.say(self.talk("Hi there."), "hi")["text"], "Hi there.")

    def test_the_model_on_this_pc_answers_first_and_passes_work_on(self):
        self.local = True
        quick = mock.Mock(return_value={"text": json.dumps({"do": "answer", "text": "Hey!"}), "model": "q"})
        with mock.patch.object(runtime, "answer", quick), mock.patch.object(runtime, "discover", lambda: [{"provider": "local", "model": "q", "key": "local:q", "free_verified": True}]):
            c = self.talk({"do": "answer", "text": "From the cloud"})
            said = self.say(c, "hello")
            self.assertEqual((said["text"], said["ai"]["place"], self.asked), ("Hey!", "pc", []))
            quick.return_value = {"text": json.dumps({"do": "pass", "text": ""}), "model": "q"}
            self.assertEqual(self.say(c, "why is the sky blue?")["text"], "From the cloud")
            quick.return_value = {"text": json.dumps({"do": "answer", "text": "I've created a new project folder called jokes."}), "model": "q"}
            self.assertEqual(self.say(c, "now a page that shows a joke")["text"], "From the cloud")  # nothing was made, so that is not an answer
            quick.reset_mock()
            self.say(c, "fix the title")  # work goes to the strongest at once
            quick.assert_not_called()
            autonomy.save({"small_answers": "off"})
            self.say(c, "hello")
            quick.assert_not_called()

    def test_a_small_change_is_done_and_can_be_taken_back(self):
        (self.ws / "index.html").write_text("<h1>Old</h1>\n", encoding="utf-8")
        c = self.talk({"do": "change", "text": "The title now says New.", "patches": [{"path": "index.html", "target": "<h1>Old</h1>", "replacement": "<h1>New</h1>"}], "files": [{"path": "note.txt", "content": "x"}]})
        said = self.say(c, "change the title to New")
        self.assertEqual(said["files"], [{"path": "index.html", "change": "changed"}, {"path": "note.txt", "change": "new"}])
        self.assertIn("New", (self.ws / "index.html").read_text(encoding="utf-8"))
        self.assertEqual((self.runner.started, engine.RUNS_DIR.exists()), ([], False))
        c.undo(self.ws, said["id"])
        self.assertIn("Old", (self.ws / "index.html").read_text(encoding="utf-8"))
        self.assertFalse((self.ws / "note.txt").exists())
        self.assertFalse(c.history(self.ws)["messages"][-1]["undo"])
        with self.assertRaises(ValueError):
            c.undo(self.ws, said["id"])

    def test_undo_spares_a_later_edit(self):
        c = self.talk({"do": "change", "text": "Made it.", "files": [{"path": "a.txt", "content": "1"}]})
        said = self.say(c, "make a.txt")
        (self.ws / "a.txt").write_text("mine", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "a.txt"):
            c.undo(self.ws, said["id"])
        self.assertEqual((self.ws / "a.txt").read_text(encoding="utf-8"), "mine")

    def test_words_without_a_change_behind_them_are_refused(self):
        real = {"do": "change", "text": "The page is there.", "files": [{"path": "index.html", "content": "<h1>Hi</h1>"}]}
        for empty in ({"do": "answer", "text": "I've created the page."}, {"do": "build", "text": "I've updated the page.", "goal": "Make a page with a title", "lines": 900}, {"do": "answer", "text": "Sure, I'll create the page for you."}):
            said = self.say(self.talk(empty, real), "make a page")
            self.assertEqual((said["text"], said["offer"]), ("The page is there.", None))
            (self.ws / "index.html").unlink()
        self.assertEqual(self.say(self.talk({"do": "answer", "text": "Earlier I created index.html."}), "what did you do?")["state"], "done")

    def test_a_change_outside_the_project_is_refused(self):
        said = self.say(self.talk({"do": "change", "text": "Done.", "files": [{"path": "../out.txt", "content": "1"}]}), "write it")
        self.assertEqual(said["state"], "failed")
        self.assertFalse((self.ws.parent / "out.txt").exists())

    def test_a_build_waits_for_yes_and_starts_once(self):
        c = self.talk(BUILD)
        said = self.say(c, "build me a timer")
        self.assertEqual((said["offer"]["goal"], said["offer"]["started"], self.runner.started), (BUILD["goal"], None, []))
        self.assertEqual(self.say(c, "yes, go ahead")["build"], self.runner.started[0]["id"])
        self.assertEqual(len(self.asked), 1)  # a plain yes needs no AI
        self.assertTrue(self.runner.started[0]["small_team"] and self.runner.started[0]["from_chat"])
        with self.assertRaises(RuntimeError):
            c.build(self.ws, said["id"])

    def test_a_small_job_is_not_offered_as_a_build(self):
        said = self.say(self.talk({**BUILD, "lines": 150}, {"do": "change", "text": "Your timer is ready.", "files": [{"path": "index.html", "content": "<p>0:00</p>"}]}), "build me a timer")
        self.assertEqual((said["text"], said["offer"]), ("Your timer is ready.", None))

    def test_a_large_file_is_not_invisible(self):
        (self.ws / "index.html").write_text("<p>hello</p>" + "x" * 36000, encoding="utf-8")
        (self.ws / "photo.png").write_bytes(b"\x89PNG\0" * 9000)
        self.assertEqual(list(engine.snapshot_workspace(self.ws)), ["index.html"])

    def test_every_edit_to_a_file_arrives(self):
        (self.ws / "a.txt").write_text("one two three", encoding="utf-8")
        engine.apply_patches(self.ws, [{"path": "a.txt", "target": "one", "replacement": "1"}, {"path": "a.txt", "target": "three", "replacement": "3"}])
        self.assertEqual((self.ws / "a.txt").read_text(encoding="utf-8"), "1 two 3")

    def test_a_change_that_changes_nothing_is_refused(self):
        (self.ws / "a.txt").write_text("one two", encoding="utf-8")
        same = {"do": "change", "text": "Added a switch.", "patches": [{"path": "a.txt", "target": "one", "replacement": "one"}]}
        real = {"do": "change", "text": "Added the switch.", "patches": [{"path": "a.txt", "target": "one", "replacement": "switch one"}]}
        said = self.say(self.talk(same, real), "add a switch")
        self.assertEqual((said["text"], (self.ws / "a.txt").read_text(encoding="utf-8")), ("Added the switch.", "switch one two"))

    def test_a_wish_is_not_a_yes(self):
        c = self.talk(BUILD)
        self.say(c, "build me a timer")
        said = self.say(self.talk({"do": "start", "text": "Starting!"}, {"do": "answer", "text": "What should I fix?"}), "fix it")
        self.assertEqual((said["text"], self.runner.started), ("What should I fix?", []))

    def test_the_lead_stays_and_quick_talk_goes_to_a_fast_one(self):
        for _ in range(5):
            engine.record_outcome(self.state, "p:c", latency_ms=2000, call_ok=True, task_passed=True, role="mainlead")
        self.say(self.talk({"do": "answer", "text": "Hi"}), "hello")
        self.assertEqual(self.asked[-1][0], "p:c")
        self.say(self.talk(engine.ProviderError("timeout", "503", 0), {"do": "answer", "text": "Which one?"}), "fix the title")
        first, second = self.asked[-2][0], self.asked[-1][0]
        self.assertNotEqual(first, second)
        self.say(self.talk({"do": "answer", "text": "Which one?"}), "change the colour")
        self.assertEqual(self.asked[-1][0], second)
        c = self.talk(BUILD)
        self.say(c, "build a big app")
        self.say(c, "yes")
        self.assertEqual(self.runner.started[-1]["chat_lead"], second)

    def on_this_pc(self, *says):
        """A model on this PC that answers quick messages at once."""
        self.local = True
        quick = mock.Mock(side_effect=[{"text": json.dumps(s), "model": "q"} for s in says])
        for name, value in (("answer", quick), ("discover", lambda: [{"provider": "local", "model": "q", "key": "local:q", "free_verified": True}])):
            patcher = mock.patch.object(runtime, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return quick

    def test_who_answered_last_gets_the_follow_up_and_a_new_one_knows_who_said_what(self):
        quick = self.on_this_pc({"do": "answer", "text": "Hey!"}, {"do": "answer", "text": "Hello again"})
        c = self.talk({"do": "answer", "text": "My pick is the Blue one."})
        self.assertEqual(self.say(c, "hello")["ai"]["place"], "pc")
        first = self.say(c, "review my list")  # work, so a stronger one leads
        self.assertIn("YOU TAKE OVER: Qwen", self.asked[-1][1])
        quick.reset_mock()
        again = self.say(c, "and why that one?")
        self.assertEqual((again["last_key"], quick.called), (first["last_key"], False))
        self.assertNotIn("YOU TAKE OVER", self.asked[-1][1])
        with mock.patch.object(engine, "rank_leads", lambda s, **k: [m for m in s["models"].values() if m["key"] != first["last_key"]]):  # it reached its limit
            quick.side_effect = [{"text": json.dumps({"do": "pass", "text": ""}), "model": "q"}]
            other = self.say(c, "and the second best?")
        self.assertNotEqual(other["last_key"], first["last_key"])
        self.assertIn(f"YOU TAKE OVER: {first['ai']['name']} gave the last answer", self.asked[-1][1])
        with mock.patch.object(chat, "STAY_SECONDS", -1):  # much later it is a new talk
            quick.side_effect = [{"text": json.dumps({"do": "answer", "text": "Hey!"}), "model": "q"}]
            self.assertEqual(self.say(c, "hello")["ai"]["place"], "pc")

    def test_an_address_from_memory_is_not_simply_passed_on(self):
        self.on_this_pc({"do": "answer", "text": "It is https://github.com/Made/Up"})
        c = self.talk({"do": "answer", "text": "It is https://github.com/also/guessed."}, {"do": "answer", "text": "I am not sure of the address."})
        said = self.say(c, "where is the code of that tool?")
        self.assertEqual((said["text"], len(self.asked), said.get("unsure_links")), ("I am not sure of the address.", 2, None))
        self.assertIn("https://github.com/also/guessed is not in anything you were shown", self.asked[-1][1])
        sure = self.say(self.talk({"do": "answer", "text": "It is https://www.python.org/"}, {"do": "answer", "text": "It is https://www.python.org/"}), "the python link please")
        self.assertEqual((sure["text"], sure["unsure_links"]), ("It is https://www.python.org/", ["https://www.python.org/"]))
        self.assertIn("You cannot look anything up", self.asked[-1][1])
        self.asked.clear()
        shown = self.say(self.talk({"do": "answer", "text": "You wrote https://a.test/x."}), "why did https://a.test/x fail?")
        self.assertEqual((len(self.asked), shown.get("unsure_links")), (1, None))

    def test_claude_searches_the_web_when_a_message_needs_it(self):
        opus, seen = {"provider": "claude", "model": "opus", "key": "claude:opus", "tier": "plan", "free_verified": False}, []
        c = self.talk({"do": "answer", "text": "https://github.com/real/one"})
        call = c.caller
        c.caller = lambda *a, **k: (seen.append(engine.call_context().get("look_up")), call(*a, **k))[1]
        with mock.patch.object(claude, "leads", lambda only=None: [opus]):
            said = self.say(c, "github link of the tool pls")
            self.say(c, "thanks")
        self.assertEqual((seen, said["last_key"], said.get("unsure_links")), ([True, False], "claude:opus", None))

    def test_a_build_starts_by_itself_when_the_owner_chose_that(self):
        autonomy.save({"build_start": "auto"})
        said = self.say(self.talk(BUILD), "build me a timer")
        self.assertEqual((said["build"], said["offer"]["started"]), (self.runner.started[0]["id"],) * 2)

    def test_files_are_read_before_answering_and_secrets_stay_out(self):
        (self.ws / "big.py").write_text("answer = 42\n" + "#" * 45000, encoding="utf-8")
        (self.ws / ".env").write_text("TOKEN=abc", encoding="utf-8")
        said = self.say(self.talk({"do": "read", "read": ["big.py", ".env"]}, {"do": "answer", "text": "It is 42."}), "what is the answer?")
        self.assertEqual(said["text"], "It is 42.")
        self.assertNotIn("answer = 42", self.asked[0][1])
        self.assertIn("answer = 42", self.asked[1][1])
        self.assertNotIn("TOKEN=abc", self.asked[1][1])

    def test_another_ai_takes_over_and_nobody_is_said_plainly(self):
        c = self.talk(engine.ProviderError("rate_limited", "429", 0), {"do": "answer", "text": "Here."})
        self.assertEqual(self.say(c, "hello")["text"], "Here.")
        self.assertEqual(len({k for k, _ in self.asked}), 2)
        said = self.say(self.talk(engine.ProviderError("rate_limited", "429", 0)), "hello")
        self.assertEqual(said["state"], "failed")
        self.assertIn("Claude: Your Claude plan has reached its limit.", said["error"])

    def test_a_new_user_is_told_to_connect_an_account(self):
        self.state["models"] = {}
        gone = {"installed": False, "status": "not_installed", "why": "Claude Code is not installed on this PC.", "resting_until": None, "last_ok": None}
        with mock.patch.object(claude, "status", lambda fresh=False: gone), mock.patch.object(engine, "provider_availability", lambda: {"p": False, "local": False}), \
                mock.patch.dict(runtime.RUNTIMES["qwen"], file=self.ws / "none.gguf"):
            said = self.say(self.talk(), "hello")
        self.assertEqual(said["state"], "failed")
        self.assertIn("Connect a free account", said["error"])
        self.assertNotIn("Qwen", said["error"])

    def test_the_models_of_an_account_from_windows_are_found_without_being_asked(self):
        models, self.state["models"] = self.state["models"], {}

        def discover(state):
            state["models"] = models
        with mock.patch.object(engine, "discover_all", discover):
            said = self.say(self.talk({"do": "answer", "text": "Hi."}), "hello")
        self.assertEqual(said["text"], "Hi.")
        self.assertEqual(len(self.state["models"]), 3)
        with mock.patch.object(engine, "discover_all", side_effect=AssertionError):
            self.assertFalse(engine.look_for_models())

    # ---- the owner chooses who answers, or asks for an AI by name

    def rows(self, **claude_row):
        base = {"provider": "claude", "id": "local:claude", "name": "Claude", "can_answer": True, "why": None, "place": "cloud", "cost": "free", "auto_paid": False, "state": "ready", "until": None, "model": None}
        return mock.patch.object(ais, "rows", lambda *a: [{**base, **claude_row}, {**base, "provider": "p", "id": "acc-1", "name": "P account", "can_answer": True, "why": None}])

    def with_claude(self):
        return mock.patch.object(claude, "leads", lambda: [{"provider": "claude", "model": "opus", "key": "claude:opus"}])

    def test_the_chosen_ai_answers_and_no_other(self):
        c = self.talk({"do": "answer", "text": "Hello."})
        with self.rows(), self.with_claude():
            c.send(self.ws, "hello", ai="local:claude")
            while c.busy:
                time.sleep(0.01)
            self.assertEqual([k for k, _ in self.asked], ["claude:opus"])
            c.send(self.ws, "hello", ai="acc-1")
            while c.busy:
                time.sleep(0.01)
            self.assertTrue(self.asked[-1][0].startswith("p:"))
            with self.assertRaises(ValueError):
                c.send(self.ws, "hello", ai="somebody")
        asked = len(self.asked)
        with self.rows(can_answer=False, why="Turned off by you."):
            c.send(self.ws, "hello", ai="local:claude")
            while c.busy:
                time.sleep(0.01)
        last = c.history(self.ws)["messages"][-1]
        self.assertEqual((last["state"], len(self.asked)), ("failed", asked))
        self.assertIn("Turned off by you.", last["error"])

    def test_a_chosen_ai_that_fails_is_not_replaced(self):
        c = self.talk(engine.ProviderError("rate_limited", "Your Claude plan has reached its limit.", 0))
        with self.rows(), self.with_claude():
            c.send(self.ws, "hello", ai="local:claude")
            while c.busy:
                time.sleep(0.01)
        last = c.history(self.ws)["messages"][-1]
        self.assertEqual((last["state"], {k for k, _ in self.asked}), ("failed", {"claude:opus"}))
        self.assertIn("reached its limit", last["error"])

    def test_an_ai_named_by_the_owner_gets_the_message(self):
        with self.with_claude():
            said = self.say(self.talk({"do": "answer", "text": "Four."}), "ask claude what 2+2 is")
        self.assertEqual((said["ai"]["name"], said["text"], [k for k, _ in self.asked]), ("Claude Opus", "Four.", ["claude:opus"]))
        self.assertNotIn("others", said)
        said = self.say(self.talk({"do": "answer", "text": "x"}), "ask claude what 2+2 is")
        self.assertEqual(said["state"], "failed")
        self.assertIn("reached its limit", said["error"])
        self.assertEqual(len(self.asked), 1)
        self.assertIn("ChatGPT is not connected", self.say(self.talk({"do": "answer", "text": "x"}), "ask chatgpt what 2+2 is")["error"])

    def test_which_messages_are_for_another_ai(self):
        for text, who in (("What do Claude and Gemini think about dark mode?", ["claude", "gemini"]), ("let Claude build me a timer", ["claude"]), ("can you ask gemini how this works", ["gemini"]),
                          ("can u also use claude ?", []), ("build me an app that uses the Claude API", []), ("use gemini api for the chat", []), ("what is claude", []), ("did you ask claude about this?", []), ("have you ever asked gemini what it is", []), ("hello", [])):
            self.assertEqual(chat.asked_for(text), who, text)

    def test_several_ais_answer_side_by_side(self):
        self.state["models"]["p:gemini-9"] = {"provider": "p", "model": "gemini-9", "key": "p:gemini-9", "free_verified": True}
        with self.with_claude():
            said = self.say(self.talk("I like it."), "what do claude and gemini think of tabs")
            self.assertEqual([(o["ai"]["name"], o["state"], o["text"]) for o in said["others"]], [("Claude Opus", "done", "I like it."), ("Gemini 9", "done", "I like it.")])
            c = self.talk({"do": "answer", "text": "Fine."})
            self.say(c, "which is better?")
        self.assertIn("Claude Opus: I like it.", self.asked[-1][1])
        said = self.say(self.talk({"text": "Yes."}), "what do claude and gemini think of tabs")
        self.assertEqual(said["others"][1]["text"], "Yes.")
        self.assertEqual([o["state"] for o in said["others"]], ["failed", "done"])

    def test_the_lead_passes_a_wish_on_and_never_pretends(self):
        with self.with_claude(), mock.patch.object(chat.Chat, "_leads", lambda *a, **k: [self.state["models"]["p:a"]]):
            said = self.say(self.talk({"do": "ask", "ais": ["Claude"], "text": ""}, "Blue."), "I would love to hear claude on this colour")
            self.assertEqual((said["others"][0]["text"], said["ai"]["model"], [k for k, _ in self.asked]), ("Blue.", "a", ["p:a", "claude:opus"]))
        self.asked.clear()
        fresh = self.ws.parent / "ws2"
        fresh.mkdir()
        self.ws = fresh
        said = self.say(self.talk({"do": "answer", "text": "I asked Gemini and it agrees."}, {"do": "answer", "text": "I like it."}), "is blue nice?")
        self.assertEqual((said["text"], len(self.asked)), ("I like it.", 2))

    def test_the_lead_knows_the_other_ais(self):
        self.say(self.talk({"do": "answer", "text": "Yes."}), "can u also use claude ?")
        self.assertIn("- Claude: cannot be used now. Your Claude plan has reached its limit.", self.asked[0][1])

    # ---- the chat without a project

    def general(self, c, text):
        root = self.ws.parent / "projects"
        with mock.patch.object(chat, "PROJECTS_DIR", root), mock.patch.object(chat, "GENERAL", chat.CHAT_DIR / "general"):
            c.send(chat.GENERAL, text)
            while c.busy:
                time.sleep(0.01)
            return c.history(chat.GENERAL), root

    def test_general_chat_makes_a_folder_and_goes_on_in_it(self):
        projects = self.ws.parent / "projects"
        (projects / "timer").mkdir(parents=True)
        (projects / "timer" / "index.html").write_text("not mine", encoding="utf-8")
        page = {"do": "change", "folder": "timer", "text": "Here is your timer.", "files": [{"path": "index.html", "content": "<h1>red</h1>\n"}]}
        seen, _ = self.general(self.talk(page), "build me a timer")
        last = seen["messages"][-1]
        self.assertTrue(seen["general"])
        self.assertEqual((last["state"], Path(last["workspace"]).name), ("done", "timer-2"), last["error"])
        self.assertEqual((projects / "timer" / "index.html").read_text(encoding="utf-8"), "not mine")
        self.assertNotIn("not mine", self.asked[0][1])
        c = self.talk({"do": "change", "folder": "timer-2", "text": "It is blue.", "patches": [{"path": "index.html", "target": "red", "replacement": "blue"}]})
        seen, _ = self.general(c, "make it blue")
        self.assertIn("<h1>red</h1>", self.asked[-1][1])
        self.assertIn("blue", (projects / "timer-2" / "index.html").read_text(encoding="utf-8"))
        with mock.patch.object(chat, "PROJECTS_DIR", projects), mock.patch.object(chat, "GENERAL", chat.CHAT_DIR / "general"):
            c.undo(chat.GENERAL, seen["messages"][-1]["id"])
        self.assertIn("red", (projects / "timer-2" / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(sorted(p.name for p in projects.iterdir()), ["timer", "timer-2"])

    def test_an_undo_can_be_taken_back(self):
        (self.ws / "old.txt").write_text("one red\n", encoding="utf-8")
        c = self.talk({"do": "change", "text": "Done.", "files": [{"path": "sub/new file.cmd", "content": "echo hi\n"}], "patches": [{"path": "old.txt", "target": "red", "replacement": "blue"}]})
        said = self.say(c, "change old.txt to blue and add a new file")
        self.assertEqual(said["state"], "done", said["error"])
        old, new = self.ws / "old.txt", self.ws / "sub" / "new file.cmd"
        after = old.read_bytes(), new.read_bytes()
        look = lambda: next(m for m in c.history(self.ws)["messages"] if m["id"] == said["id"])  # noqa: E731
        with self.assertRaises(ValueError):
            c.redo(self.ws, said["id"])
        for _ in range(2):  # there and back, twice
            c.undo(self.ws, said["id"])
            self.assertEqual((old.read_text(encoding="utf-8"), new.exists(), look()["redo"], look()["undo"]), ("one red\n", False, True, False))
            self.assertTrue(look()["undone"])
            self.assertEqual(c.redo(self.ws, said["id"]), {"brought_back": ["old.txt", "sub/new file.cmd"]})
            self.assertEqual((old.read_bytes(), new.read_bytes()), after)
            self.assertEqual((look()["undone"], look()["undo"], "redo" in look()), (None, True, False))
        c.undo(self.ws, said["id"])
        self.assertFalse(new.parent.exists())  # the folder was made for that file
        new.parent.mkdir()
        new.write_text("mine", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "sub/new file.cmd is in the project again"):
            c.redo(self.ws, said["id"])
        self.assertEqual((old.read_text(encoding="utf-8"), new.read_text(encoding="utf-8")), ("one red\n", "mine"))
        new.unlink()
        old.write_text("one green\n", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "old.txt changed after the undo"):
            c.redo(self.ws, said["id"])
        self.assertFalse(new.exists())
        old.write_bytes((mission.BACKUPS_DIR / said["job"] / "old.txt").read_bytes())
        real = mission.shutil.copy2

        def full(src, dst):
            if "_undone" in str(src):
                Path(dst).write_bytes(b"half")
                raise OSError("disk full")
            return real(src, dst)
        with mock.patch.object(mission.shutil, "copy2", full), self.assertRaisesRegex(RuntimeError, "nothing was brought back"):
            c.redo(self.ws, said["id"])
        self.assertEqual((old.read_text(encoding="utf-8"), new.exists()), ("one red\n", False))
        self.runner.mission = mock.Mock(r={"workspace": str(self.ws), "status": "running", "chat": None})
        with self.assertRaisesRegex(RuntimeError, "A build is working"):
            c.redo(self.ws, said["id"])
        self.runner.mission = None
        (mission.BACKUPS_DIR / said["job"] / "_undone" / "old.txt").unlink()  # an undo from before 2.1.3 kept no copy
        self.assertFalse(look()["redo"])
        with self.assertRaisesRegex(ValueError, "were not kept"):
            c.redo(self.ws, said["id"])
        self.assertFalse(new.exists())

    def test_a_project_from_the_general_chat_knows_how_it_began(self):
        page = {"do": "change", "folder": "timer", "text": "Here is your timer.", "files": [{"path": "index.html", "content": "<h1>red</h1>\n"}]}
        c = self.talk({"do": "answer", "text": "Hello."}, page)
        self.general(c, "something else entirely")
        seen, projects = self.general(c, "build me a timer for eggs")
        made = engine.ROOT / seen["messages"][-1]["workspace"]
        with mock.patch.object(chat, "PROJECTS_DIR", projects), mock.patch.object(chat, "GENERAL", chat.CHAT_DIR / "general"):
            asked = {"id": "x", "text": "how do I open it?"}
            about = c._about(made, asked, {}, room=0, shown=[])
            self.assertIn("THIS PROJECT BEGAN IN THE GENERAL CHAT", about)
            self.assertIn("Owner: build me a timer for eggs", about)
            self.assertNotIn("something else entirely", about)
            self.assertNotIn("took these changes back", about)
            c.undo(chat.GENERAL, seen["messages"][-1]["id"])
            for place in (made, chat.GENERAL):
                self.assertIn("took these changes back with Undo. They are not in the project now: index.html", c._about(place, asked, {}, room=0, shown=[]))
            self.assertNotIn("GENERAL CHAT. What was said", c._about(self.ws, asked, {}, room=0, shown=[]))

    def test_general_chat_builds_in_a_new_folder_after_a_yes(self):
        c = self.talk({**BUILD, "folder": "big timer"})
        seen, projects = self.general(c, "build me a big app")
        self.assertFalse(projects.exists())
        self.assertNotIn("workspace", seen["messages"][-1])
        with mock.patch.object(mission, "check_workspace", lambda p: Path(p)):
            seen, _ = self.general(c, "yes")
        record = self.runner.started[0]
        self.assertEqual((Path(record["workspace"]).name, record["chat"]), ("big-timer", "general"))
        with mock.patch.object(chat, "GENERAL", chat.CHAT_DIR / "general"):
            c.finished({**record, "status": "succeeded", "summary": "Ready."})
            last = c.history(chat.GENERAL)["messages"][-1]
        self.assertEqual((last["text"], Path(last["workspace"]).name), ("Ready.", "big-timer"))

    def test_one_answer_at_a_time_and_stop(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        c = chat.Chat(self.runner, caller=lambda *a, **k: gate.wait(20))
        c.send(self.ws, "hello")
        with self.assertRaises(RuntimeError):
            c.send(self.ws, "again")
        self.assertIsNotNone(c.history(self.ws)["thinking"])
        c.stop(self.ws)
        end = time.monotonic() + 5
        while c.busy and time.monotonic() < end:
            time.sleep(0.01)
        last = c.history(self.ws)["messages"][-1]
        self.assertEqual((last["state"], last["error"]), ("failed", "You stopped this answer."))

    def test_a_running_build_is_told_what_changed(self):
        live = mock.Mock(r={**mission.new_record("a timer", self.ws), "status": "running"}, lock=threading.RLock(), state=self.state, state_file=None)
        self.runner.mission = live
        c = self.talk({"do": "tell", "text": "I'll make it blue.", "note": "Use blue"})
        said = self.say(c, "make it blue", build=live.r["id"])
        self.assertEqual((said["build"], live.r["guidance"][0]["text"]), (live.r["id"], "Use blue"))
        self.assertEqual(self.say(self.talk({"do": "change", "text": "x", "files": [{"path": "a.txt", "content": "1"}]}), "write a.txt")["state"], "failed")
        self.assertFalse((self.ws / "a.txt").exists())

    def test_a_message_cut_off_by_closing_is_not_left_hanging(self):
        c = self.talk("x")
        c._add(self.ws, "owner", "hello")
        self.assertEqual(c.history(self.ws)["messages"][-1]["state"], "failed")

    def test_a_finished_build_is_reported_in_the_chat(self):
        c = self.talk("x")
        c.finished({**mission.new_record("a", self.ws, from_chat=True), "status": "succeeded", "summary": "The page is ready.", "delivery": {"how_to_run": "open index.html"}})
        self.assertIn("open index.html", c.history(self.ws)["messages"][-1]["text"])
        c.finished({**mission.new_record("a", self.ws), "status": "succeeded", "summary": "Other"})
        self.assertEqual(len(c.history(self.ws)["messages"]), 1)

    def test_starting_a_model_with_swarm_is_off_until_chosen_and_says_why_it_waits(self):
        launch = ais.Launch()
        state = {"state": "stopped", "can_start": False, "why_not": "10.0 GiB of memory is free. Starting a model needs 14 GiB.", "error": None}
        with mock.patch.object(runtime, "files", lambda: ["qwen"]), mock.patch.object(runtime, "state", lambda rid, *a: dict(state)), mock.patch.object(runtime, "start") as start:
            self.assertFalse(launch.payload()["on"])
            launch.begin()
            self.assertIsNone(launch.thread)
            launch.save({"on": True, "model": "qwen"})
            end = time.monotonic() + 5
            while not launch.waiting and time.monotonic() < end:
                time.sleep(0.01)
            self.assertIn("14 GiB", launch.payload()["why"])
            start.assert_not_called()
            launch.ended.set()
            launch.thread.join(5)
            state.update(can_start=True)
            launch.ended = threading.Event()
            launch.begin()
            launch.thread.join(5)
            start.assert_called_once_with("qwen")
            with self.assertRaises(ValueError):
                launch.save({"on": True, "model": "other"})


if __name__ == "__main__":
    unittest.main()
