"""A new copy, several sign-ins, models on this PC, files in the chat, FreeLLMAPI and switching. Every service and program here is a stand-in."""
import json
import os
import struct
import sys
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from tests import test_chat, test_ide_server, test_switching
from tests.apart import apart
from tests.test_engine import Base, soon
from tests.test_switching import Service
import auto_swarm as engine
import auto_swarm_accounts as accounts
import auto_swarm_ais as ais
import auto_swarm_antigravity as antigravity
import auto_swarm_codex as codex
import auto_swarm_copilot as copilot
import auto_swarm_programs as programs
import auto_swarm_base as base
import auto_swarm_changes as changes
import auto_swarm_chat as chat
import auto_swarm_claude as claude
import auto_swarm_files as files
import auto_swarm_local as local
import auto_swarm_providers as providers
import auto_swarm_runtime as runtime
import auto_swarm_setup as setup
import auto_swarm_ui as ui

PNG = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0) + b"\0" * 30
PDF = b"%PDF-1.4\n1 0 obj<</Type/Page>>endobj\n%%EOF"

FAKE_AGY = '''import json, sys
from pathlib import Path
mode = Path(sys.argv[1]).read_text().strip()
args = sys.argv[2:]
if args == ["--version"]: print("1.5.26"); sys.exit()
if args == ["usage", "--json"]: print("Error: Please sign in to view account usage." if mode == "out" else '{"quota": []}'); sys.exit(mode == "out")
if "-p" in args and "--input-format" in args: print('Error: -p took "--input-format" as its prompt', file=sys.stderr); sys.exit(2)
Path(sys.argv[1]).with_suffix(".args").write_text(json.dumps(args))
sys.stdin.buffer.read()
def say(**k): print(json.dumps(k), flush=True)
if mode == "out": print("authentication required", file=sys.stderr); sys.exit(1)
say(event="init", init={"permission_mode": "auto" if mode == "auto" else "request-review"})
if mode == "tool": say(event="step_update", step_update={"step_type": "run_command", "tool_name": "command"})
if mode == "limit": say(event="result", result={"status": "ERROR", "error": "quota exceeded, resets in 2 hours"}); sys.exit(1)
say(event="step_update", step_update={"step_type": "agent_response", "text_delta": "Hel"})
say(event="result", result={"status": "SUCCESS", "response": "Hello.", "usage": {"input_tokens": 5, "output_tokens": 2}})
'''


class FreshStart(test_switching.Switching):
    """What was found is only offered. The inherited tests run in their own file."""

    def setUp(self):
        super().setUp()
        setup.FILE.unlink()
        self.patch(claude, "find", lambda: sys.executable)
        self.patch(claude, "check", lambda *a: self.fail("asked Claude Code without a yes"))
        os.environ["GEMINI_API_KEY"] = "g" * 30
        setup.FILE.write_text(json.dumps({"version": 1, "done": False, "answers": {}}))

    def test_nothing_that_was_found_is_used_before_a_yes(self):
        self.assertEqual(accounts.list_accounts(include_local=False), [])
        self.assertFalse(engine.provider_availability()["gemini"])
        self.assertEqual((claude.leads(), claude.account(), runtime.discover(), runtime.ready()), ([], None, [], False))
        self.assertIsNone(accounts.get_secret("env:gemini"))

    def test_a_yes_counts_for_one_thing_and_can_be_taken_back(self):
        setup.answer("env:gemini", True)
        self.assertEqual([a["id"] for a in accounts.list_accounts(include_local=False)], ["env:gemini"])
        setup.answer("env:gemini", False)
        self.assertEqual(accounts.list_accounts(include_local=False), [])
        self.assertEqual(os.environ["GEMINI_API_KEY"], "g" * 30)  # the variable is the owner's and stays


for _name in [n for n in dir(test_switching.Switching) if n.startswith("test_")]:
    setattr(FreshStart, _name, None)


class SignIns(Base):
    def setUp(self):
        super().setUp()
        self.patch(claude, "STATE_FILE", self.root / "claude.json")
        self.patch(claude, "find", lambda: sys.executable)

    def test_a_second_claude_sign_in_has_its_own_folder_and_is_used_only_by_hand(self):
        made = claude.add_login("Work")
        self.assertIn("CLAUDE_CONFIG_DIR", made["command"])
        self.assertEqual((claude.active_id(), len(claude.logins())), (claude.ACCOUNT_ID, 2))
        with claude._as(made["id"]):
            self.assertNotEqual(claude.account_id(), claude.ACCOUNT_ID)
        claude.use(made["id"])
        self.assertEqual(claude.active_id(), made["id"])
        self.assertFalse(accounts.may_pool("claude"))

    def test_no_provider_lets_a_second_account_get_around_a_limit(self):
        self.assertEqual([p for p in accounts.SUPPORTED_PROVIDERS if accounts.may_pool(p)], [])


class Antigravity(Base):
    def setUp(self):
        super().setUp()
        self.mode, script = self.root / "mode", self.root / "fake_agy.py"
        script.write_text(FAKE_AGY)
        self.mode.write_text("ok")
        self.patch(antigravity, "find", lambda: sys.executable)
        self.patch(antigravity, "_command", lambda path: [path, str(script), str(self.mode)])
        self.patch(providers, "LEDGER_FILE", self.root / "ledger.jsonl")

    def ask(self, **context):
        with base.attributed(**context):
            return antigravity.call([{"role": "user", "content": "private words"}], timeout=30)

    def test_only_a_message_the_owner_sent_to_it_reaches_it(self):
        self.assertEqual((antigravity.leads(), antigravity.account()), ([], None))
        antigravity.connect(True)
        with self.assertRaisesRegex(base.ProviderError, "send to it yourself"):
            self.ask()
        self.assertFalse(self.mode.with_suffix(".args").exists())
        self.assertEqual(antigravity.account()["status"], "untested")
        self.assertEqual(self.ask(owner_chose="antigravity")["text"], "Hello.")
        args = json.loads(self.mode.with_suffix(".args").read_text())
        self.assertNotIn("private words", " ".join(args))
        self.assertIn("--sandbox", args)
        self.assertFalse(json.loads(args[args.index("--settings") + 1])["useG1Credits"])

    def test_it_is_stopped_at_a_tool_and_its_limit_is_remembered(self):
        antigravity.connect(True)
        self.mode.write_text("out")  # the sign-in is looked at when it is added or checked again, without asking a model
        self.assertEqual(antigravity.status(fresh=True)["status"], "signed_out")
        self.mode.write_text("ok")
        self.assertEqual((antigravity.status(fresh=True)["status"], antigravity.status()["signed_in"]), ("ready", True))
        for mode, says in (("tool", "began to use a tool"), ("auto", "began to use a tool"), ("out", "not signed in"), ("limit", "limit")):
            antigravity.STATE_FILE.unlink(missing_ok=True)
            antigravity.connect(True)
            self.mode.write_text(mode)
            with self.assertRaisesRegex(base.ProviderError, says):
                self.ask(owner_chose="antigravity")
        self.assertEqual((antigravity.status()["status"], antigravity.status()["until_known"]), ("resting", True))


FAKE_COPILOT = '''import json, os, sys
from pathlib import Path
mode, args = Path(sys.argv[1]).read_text().strip(), sys.argv[2:]
if args == ["--version"]: print("GitHub Copilot CLI 1.0.129."); sys.exit()
Path(sys.argv[1]).with_suffix(".args").write_text(json.dumps([args, sorted(os.environ), os.getcwd(), sys.stdin.buffer.read().decode()]))
if mode == "out": print("Error: No authentication information found.", file=sys.stderr); sys.exit(1)
if mode == "limit": print("Error: You have exceeded your monthly quota.", file=sys.stderr); sys.exit(1)
report = next(a.split('=', 1)[1] for a in args if a.startswith('--usage-output-file='))
Path(report).write_text(json.dumps({'totalNanoAiu': 38530000, 'modelMetrics': {'mai-code-2-flash': {'usage': {'inputTokens': 3518, 'outputTokens': 67}}}}) if mode == 'ok' else 'not json')
print("Hello from Copilot.")
'''


class OldFailures(unittest.TestCase):
    def test_only_fresh_failures_make_an_account_a_problem(self):
        a = {"id": "env:openrouter", "name": "OpenRouter", "provider": "openrouter", "source": "env", "enabled": True, "status": "connected", "auto_paid": False}
        for hours, says in ((0.1, "problem"), (25, "ready")):
            at = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
            row = ais._account(a, {}, {"openrouter": [{"model": "m:free"}]}, [{"account_id": a["id"], "ok": False, "error": "rate_limited", "at": at}] * 4)
            self.assertEqual((row["state"], row["can_answer"]), (says, True))


class Copilot(Base):
    def setUp(self):
        super().setUp()
        self.mode, script = self.root / "mode", self.root / "fake_copilot.py"
        script.write_text(FAKE_COPILOT)
        self.mode.write_text("ok")
        self.patch(copilot, "find", lambda: sys.executable)
        self.patch(copilot, "_command", lambda path: [path, str(script), str(self.mode)])
        self.patch(providers, "LEDGER_FILE", self.root / "ledger.jsonl")

    def ask(self, **context):
        with base.attributed(**context):
            return copilot.call([{"role": "user", "content": "private words"}], timeout=30)

    def test_it_answers_only_the_owner_without_tools_or_tokens(self):
        self.assertEqual((copilot.leads(), copilot.account()), ([], None))
        copilot.connect(True)
        with self.assertRaisesRegex(base.ProviderError, "send to it yourself"):
            self.ask()
        self.assertFalse(self.mode.with_suffix(".args").exists())
        os.environ.update(GH_TOKEN="x" * 20, COPILOT_ALLOW_ALL="true", COPILOT_PROVIDER_BASE_URL="http://127.0.0.1:9")
        got = self.ask(owner_chose=("copilot",))
        self.assertEqual((got["text"], got["model"], got["usage"]["credits"], got["usage"]["prompt_tokens"]), ("Hello from Copilot.", "mai-code-2-flash", 0.0385, 3518))
        self.assertEqual(chat.ai_of("copilot:default", got["model"]), {"name": "Copilot", "model": "mai-code-2-flash", "place": "cloud"})
        self.assertFalse(list(self.root.glob("copilot-*/usage.json")))
        self.mode.write_text("no report")
        self.assertEqual((self.ask(owner_chose=("copilot",))["model"], copilot.status()["status"]), ("Copilot", "ready"))
        args, names, where, prompt = json.loads(self.mode.with_suffix(".args").read_text())
        self.assertIn("private words", prompt)
        self.assertNotIn("private words", " ".join(args))
        self.assertFalse([a for a in args if a.startswith(("--allow", "--yolo", "--autopilot"))])
        self.assertIn("--available-tools=none", args)
        self.assertIn("--deny-tool=shell", args)
        self.assertFalse({"GH_TOKEN", "COPILOT_ALLOW_ALL", "COPILOT_PROVIDER_BASE_URL"} & set(names))
        self.assertEqual(Path(where).name, "copilot-cli")

    def test_a_missing_sign_in_and_a_limit_are_said_plainly(self):
        for mode, says, then in (("out", "copilot login", "signed_out"), ("limit", "reached its limit", "resting")):
            copilot.connect(True)
            self.mode.write_text(mode)
            with self.assertRaisesRegex(base.ProviderError, says):
                self.ask(owner_chose=("copilot",))
            self.assertEqual(copilot.status()["status"], then)

    def test_the_list_of_programs_says_what_is_missing_and_asks_no_model(self):
        self.patch(claude, "STATE_FILE", self.root / "claude.json")
        self.patch(codex, "STATE_FILE", self.root / "codex.json")
        self.patch(claude, "find", lambda: sys.executable)
        self.patch(claude, "check", lambda: {"signed_in": False, "version": "2.1"})
        for tool in (codex, antigravity):
            self.patch(tool, "find", lambda: None)
        setup.FILE.write_text(json.dumps({"version": 1, "done": False, "answers": {}}))
        rows = {r["id"]: r for r in programs.rows(fresh=True)}
        self.assertEqual({k: r["state"] for k, r in rows.items()}, {"claude": "signed_out", "codex": "missing", "copilot": "found", "antigravity": "missing"})
        self.assertEqual([s["command"] for s in rows["codex"]["steps"]], ["npm install -g @openai/codex", "codex login", None])
        self.assertIn("credits", rows["copilot"]["note"])
        copilot.connect(True)
        self.assertEqual({r["id"]: r["state"] for r in programs.rows()}["copilot"], "ready")
        copilot.connect(False)
        setup.answer(copilot.ACCOUNT_ID, False)
        self.assertEqual({r["id"]: r["state"] for r in programs.rows()}["copilot"], "off")
        self.assertFalse(self.mode.with_suffix(".args").exists())


class LocalServer(BaseHTTPRequestHandler):
    seen = []

    def do_GET(self):
        self._say({"data": [{"id": "tiny-1b"}]} if self.path == "/v1/models" else {})

    def do_POST(self):
        LocalServer.seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self._say({"model": "tiny-1b", "choices": [{"message": {"content": "Hi from here."}, "finish_reason": "stop"}], "usage": {}})

    def _say(self, body):
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


class LocalModels(Base):
    def setUp(self):
        super().setUp()
        server = ThreadingHTTPServer(("127.0.0.1", 0), LocalServer)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url, LocalServer.seen = f"http://127.0.0.1:{server.server_port}", []
        self.patch(providers, "LEDGER_FILE", self.root / "ledger.jsonl")

    def test_only_this_pc_by_default(self):
        for bad in ("http://example.com:80", "http://8.8.8.8:80", "http://169.254.169.254:80", "http://[::ffff:8.8.8.8]:80", "http://0.0.0.0:1", "http://127.0.0.1", "http://u:p@127.0.0.1:1", "http://127.0.0.1:1/x?y", "file:///c:/x"):
            with self.assertRaises(ValueError, msg=bad):
                local.address(bad, other_pc=True)
        with self.assertRaises(local.OtherPC):
            local.address("http://192.168.1.20:8080")
        self.assertEqual(local.address("localhost:8080"), "http://127.0.0.1:8080")

    def test_a_running_server_is_added_answers_and_is_never_stopped(self):
        row = local.add_server(self.url)
        meta = runtime.added()[0]
        self.assertEqual((row["model"], meta["key"], runtime.ready(row["id"])), ("tiny-1b", f"pc:{row['id']}", True))
        self.assertEqual(engine.call_model(meta, [{"role": "user", "content": "hello"}], timeout=20)["text"], "Hi from here.")
        self.assertFalse(runtime.added_row(row)["can_stop"])
        self.assertTrue(local.remove(row["id"]))
        self.assertEqual((runtime.added(), runtime.ready(row["id"])), ([], False))

    def test_a_file_needs_to_be_a_model_and_the_program_llama_server(self):
        model, other = self.root / "nice-7b-Q4.gguf", self.root / "notes.gguf"
        model.write_bytes(b"GGUF" + b"\0" * 40)
        other.write_bytes(b"hello")
        fake = self.root / "llama-server.exe"
        fake.write_bytes(b"not a program")
        for path, program in ((other, None), (self.root / "none.gguf", None), (model, fake), (model, sys.executable), (r"\\server\share\x.gguf", None)):
            with self.assertRaises(ValueError, msg=str(path)):
                local.add_file(str(path), str(program) if program else None)
        with self.assertRaises(ValueError):
            local.detect([str(Path(self.root.anchor))])
        self.patch(local, "servers", lambda: [])
        self.patch(local, "find_program", lambda: None)
        self.assertEqual([f["model"] for f in local.detect([str(self.root)])["found"]], ["nice-7b-Q4.gguf"])

    def test_a_started_file_listens_on_this_pc_only_and_with_a_key(self):
        model = self.root / "nice-7b-Q4.gguf"
        model.write_bytes(b"GGUF" + b"\0" * 40)
        self.patch(local, "find_program", lambda: "C:/x/llama-server.exe")
        self.patch(local, "program_file", lambda v: (Path("C:/x/llama-server.exe"), "1"))
        rid = local.add_file(str(model))["id"]
        self.patch(runtime, "resources", lambda: {"ram_free": 1, "ram_total": 2, "vram_free": 1, "vram_total": 2, "cpu": None, "at": None})
        with self.assertRaises(RuntimeError):  # the memory rule holds for added models too
            runtime.start(rid)
        self.patch(runtime, "_RUNS", {rid: {"phase": "stopped", "port": 5555, "key": "k"}})
        command = runtime._command(rid)
        self.assertEqual(command[command.index("--host") + 1], "127.0.0.1")
        self.assertIn("--offline", command)


class Attachments(Base):
    def test_kinds_are_read_from_the_content_and_keys_stay_out(self):
        self.assertEqual([files.add("c", n, n, d)["kind"] for n, d in (("a.png", PNG), ("b.pdf", PDF), ("c.py", b"print(1)"))], ["image", "pdf", "text"])
        for name, path, data in ((".env", ".env", b"A=1"), ("id_rsa", "id_rsa", b"x"), ("k.pem", "k.pem", b"x"), ("n.txt", "../../n.txt", b"x"), ("n.txt", "C:/n.txt", b"x"), ("x.png", "x.png", b"MZ" + b"\0" * 50),
                                 ("c.txt", "c.txt", b"key = sk-or-v1-" + b"ab12" * 16), ("c.txt", ".ssh/c.txt", b"x"), ("e.txt", "e.txt", b"")):
            with self.assertRaises((ValueError, PermissionError), msg=name + " " + path):
                files.add("c", name, path, data)
        stored = [p.name for p in files.FILES_DIR.rglob("*") if p.is_file()]
        self.assertFalse([n for n in stored if "a.png" in n or ".." in n])  # names of the owner are never file names here

    def test_a_file_belongs_to_one_chat(self):
        one = files.add("c", "a.txt", "a.txt", b"hello")
        with self.assertRaises((ValueError, KeyError)):
            files.of("other", [one["id"]])
        for bad in ("../x", "a" * 32, "", None):
            with self.assertRaises((ValueError, KeyError, TypeError), msg=str(bad)):
                files.of("c", [bad])

    def test_free_accounts_get_less(self):
        rows = files.of("c", [files.add("c", f"{i}.txt", f"{i}.txt", b"hello")["id"] for i in range(files.LIMITS["free"]["max_files"] + 1)])
        self.assertIsNone(files.too_much(rows, False))
        self.assertIsNotNone(files.too_much(rows, True))

    def test_each_format_of_a_picture(self):
        rows = files.of("c", [files.add("c", "a.png", "a.png", PNG)["id"], files.add("c", "n.md", "docs/n.md", b"# Notes")["id"]])
        said = files.content("Look", rows)
        self.assertEqual([p["type"] for p in said if p["type"] != "text"], ["image_url"])
        self.assertIn("# Notes", files.words(said))
        self.assertTrue([p for p in files.for_gemini(said) if "inline_data" in p or "inlineData" in p])
        self.assertTrue([p for p in files.for_anthropic(said) if p["type"] == "image"])
        self.assertTrue([p for p in files.for_responses(said) if p["type"] == "input_image"])
        self.assertIsNotNone(files.cannot({"provider": "local", "model": "x"}, rows))
        self.assertIsNone(files.cannot({"provider": "claude", "model": "opus"}, rows))


class ChatParts(test_chat.ChatTests):
    """Files and switching in the conversation. The inherited tests run in their own file."""

    LIST = [{"id": "local:claude", "name": "Claude", "provider": "claude", "cost": "plan"}, {"id": "acc-1", "name": "P account", "provider": "p", "cost": "free"},
            {"id": "acc-2", "name": "OpenAI", "provider": "openai", "cost": "paid"}, {"id": "acc-3", "name": "Mistral", "provider": "mistral", "cost": "free", "can_answer": False, "state": "resting", "why": "It reached its limit.", "until": soon(600)},
            {"id": "local:antigravity", "name": "Antigravity", "provider": "antigravity", "cost": "plan"}]

    def setUp(self):
        super().setUp()
        p = mock.patch.object(ais, "rows", lambda *a: [{"can_answer": True, "auto_paid": False, "place": "cloud", "state": "ready", "why": None, "until": None, "model": None, **r} for r in self.LIST])
        p.start()
        self.addCleanup(p.stop)

    def said(self, c, text, **kw):
        c.send(self.ws, text, **kw)
        while c.busy:
            time.sleep(0.01)
        return c.history(self.ws)["messages"][-1]

    def test_the_owner_switches_and_the_rules_hold(self):
        c = self.talk({"do": "answer", "text": "Hello."})
        m = self.said(c, "switch to claude")
        self.assertEqual((m["switched"]["id"], c.history(self.ws)["using"]["id"], self.asked), ("local:claude", "local:claude", []))
        for name, why in (("openai", "bills"), ("mistral", "cannot answer now"), ("antigravity", "send to it yourself")):
            m = self.said(c, f"please switch to {name}")
            self.assertIn(why, m["text"])
            self.assertIsNone(m.get("switched"))
        self.assertEqual(c.history(self.ws)["using"]["id"], "local:claude")
        self.assertEqual(self.said(c, "switch to my other account")["switched"]["id"], "acc-1")
        self.said(c, "switch to automatic")
        self.assertIsNone(c.history(self.ws)["using"])

    def test_words_about_the_project_are_no_switch(self):
        c = self.talk({"do": "answer", "text": "Fine."})
        for text in ("change the colour to blue", "go to the next step", "swap the model to a red one"):
            self.assertIsNone(self.said(c, text).get("switched"), text)

    def test_an_ai_switches_only_when_the_owner_asked(self):
        c = self.talk({"do": "switch", "to": "P account"}, {"do": "answer", "text": "Hello."})
        self.assertIsNone(self.said(c, "hello there").get("switched"))
        self.assertIsNone(c.history(self.ws)["using"])
        c = self.talk({"do": "switch", "to": "OpenAI"})
        m = self.said(c, "I would like another account to go on with this, the one of OpenAI")
        self.assertEqual((m.get("switched"), "bills" in m["text"]), (None, True))

    def test_no_key_and_no_antigravity_reach_a_lead(self):
        c = self.talk({"do": "ask", "ais": ["Antigravity"], "text": "x"}, {"do": "answer", "text": "No."})
        self.said(c, "which accounts are at a limit?")
        self.assertIn("Mistral: resting", self.asked[0][1])
        self.assertNotIn("antigravity:default", [k for k, _ in self.asked])

    def test_files_go_only_to_an_ai_that_reads_them(self):
        c = self.talk({"do": "answer", "text": "A square."})
        pic = files.add(chat._name(self.ws), "a.png", "a.png", PNG)["id"]
        out = c.check(self.ws, None, [pic])
        self.assertFalse(out["ok"])
        with self.assertRaisesRegex(RuntimeError, "Nothing was sent"):
            c.send(self.ws, "what is this", files=[pic])
        self.assertEqual(self.asked, [])
        note = files.add(chat._name(self.ws), "n.md", "docs/n.md", b"We leave on 4 May.")["id"]
        m = self.said(c, "when do we leave", files=[note])
        self.assertEqual(m["state"], "done")
        self.assertIn("4 May", str(self.asked[-1][1]))
        self.assertEqual(c.history(self.ws)["messages"][-2]["attachments"][0]["path"], "docs/n.md")


for _name in [n for n in dir(test_chat.ChatTests) if n.startswith("test_")]:
    setattr(ChatParts, _name, None)


class Gateway(test_switching.Switching):
    """FreeLLMAPI reaches its limit, an account outside it goes on, and FreeLLMAPI comes back after the reset."""

    def test_what_is_behind_it_is_counted_and_shared_limits_are_named(self):
        self.connect("freellmapi")
        self.connect("groq")
        self.model("freellmapi", "a", execution_status="ready", platforms=["groq"])
        self.model("freellmapi", "b", execution_status="exhausted", platforms=["google"])
        now = providers.behind(self.state)
        self.assertEqual((now["ready"], now["exhausted"], now["at_limit"], [s["provider"] for s in now["shared"]]), (1, 1, False, ["groq"]))
        self.state["models"]["freellmapi:a"]["execution_status"] = "exhausted"
        self.assertTrue(providers.behind(self.state)["at_limit"])
        self.assertEqual(chat.ai_of("freellmapi:auto", "groq/openai/gpt-oss-120b")["through"], {"app": "FreeLLMAPI", "provider": "Groq"})

    def test_an_automatic_switch_there_and_back(self):
        gate, out = self.connect("freellmapi"), self.connect("groq")
        a, b = self.model("freellmapi", "m"), self.model("groq", "m")
        self.assertEqual(self.ask(a)["account_id"], gate)
        Service.status, Service.headers_out = 429, {"Retry-After": "120"}
        self.refused(a)
        Service.status, Service.headers_out = 200, {}
        self.assertEqual(self.ask(b)["account_id"], out)
        told = changes.recent()[0]
        self.assertEqual((told["from"]["id"], told["to"]["id"], told["kind"], bool(told["until"])), (gate, out, "limit", True))
        self.refused(a)  # it rests, so it is not even asked
        rested = json.loads(self.file.read_text())
        self.assertTrue([k for k in rested["cooldowns"] if gate in k])
        for k, row in rested["cooldowns"].items():
            row["until"] = soon(-1)  # the clock is moved, instead of waiting for the reset
        self.file.write_text(json.dumps(rested))
        self.assertEqual(self.ask(a)["account_id"], gate)  # after the reset it is back without anyone doing anything


for _name in [n for n in dir(test_switching.Switching) if n.startswith("test_")]:
    setattr(Gateway, _name, None)


class Routes(test_ide_server.ServerTests):
    """The upload has the same checks as every other write. The inherited tests run in their own file."""

    def setUp(self):
        super().setUp()
        apart(self, self.ws, yes=False)
        p = mock.patch.object(chat, "CHAT_DIR", self.ws / "chat")
        p.start()
        self.addCleanup(p.stop)

    def send(self, name, data, path=None, owner=True, **headers):
        q = urllib.parse.urlencode({"workspace": "", "name": name, "path": path or name})
        if owner:
            headers["X-Swarm-Owner"] = ui.SwarmHandler.owner_token
        req = urllib.request.Request(f"{self.origin}/api/chat/files?{q}", data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read() or b"{}")

    def test_an_upload_needs_the_owner_and_this_page(self):
        self.assertEqual(self.send("a.txt", b"hi", owner=False)[0], 401)
        self.assertEqual(self.send("a.txt", b"hi", Origin="https://elsewhere.example")[0], 403)
        self.assertEqual(self.send(".env", b"A=1")[0], 400)
        self.assertEqual(self.send("a.txt", b"hi", "../a.txt")[0], 400)
        code, row = self.send("a.svg", b"<svg xmlns='http://www.w3.org/2000/svg'><script>1</script></svg>")
        if code == 201:
            with urllib.request.urlopen(urllib.request.Request(f"{self.origin}/api/chat/files/raw?id={row['id']}", headers={"X-Swarm-Owner": ui.SwarmHandler.owner_token}), timeout=20) as r:
                self.assertTrue(r.headers["Content-Type"].startswith("text/plain"))
                self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        code, row = self.send("a.txt", b"hi")
        self.assertEqual(code, 201)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f"{self.origin}/api/chat/files/raw?id={row['id']}", timeout=20)
        with ctx.exception as exc:
            self.assertEqual(exc.code, 401)

    def reveal(self, body, owner=True, **headers):
        head = {"Origin": self.origin, "Content-Type": "application/json", **({"X-Swarm-Owner": ui.SwarmHandler.owner_token} if owner else {}), **headers}
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{self.origin}/api/workspace/reveal", data=json.dumps(body).encode(), headers=head), timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read() or b"{}")

    def test_a_folder_is_shown_and_no_file_is_ever_started(self):
        ws, started = self.ws.resolve(), []
        (ws / "a b").mkdir()
        (ws / "a b" / "Install, me.cmd").write_text("exit 1", encoding="utf-8")
        (ws / ".env").write_text("A=1", encoding="utf-8")
        with mock.patch.object(ui.subprocess, "Popen", lambda *a, **k: started.append((a, k))), mock.patch.object(ui.os, "startfile", lambda *a: self.fail("a file was started"), create=True):
            self.assertEqual(self.reveal({"workspace": str(ws)}, owner=False)[0], 401)
            self.assertEqual(self.reveal({"workspace": str(ws)}, Origin="https://elsewhere.example")[0], 403)
            for bad in ({}, {"workspace": str(ws), "path": "../x"}, {"workspace": str(ws), "path": ".env"}, {"workspace": str(ws), "path": "C:/Windows/notepad.exe"},
                        {"workspace": "C:/Windows"}, {"workspace": str(ui.ROOT), "path": ".auto-swarm"}, {"workspace": str(ui.ROOT), "path": ".auto-swarm/vault"}):
                code, said = self.reveal(bad)
                self.assertEqual(code, 400, (bad, said))
            code, said = self.reveal({"workspace": str(ws), "path": "gone.txt"})
            self.assertEqual((code, said["error"]), (404, "That file is not in the project folder any more."))
            self.assertEqual(started, [])
            if ui.os.name != "nt":
                self.assertEqual(self.reveal({"workspace": str(ws)})[0], 400)
                return
            self.assertEqual(self.reveal({"workspace": str(ws)}), (200, {"ok": True, "folder": str(ws)}))
            self.assertEqual(self.reveal({"workspace": str(ws), "path": "a b"}), (200, {"ok": True, "folder": str(ws / "a b")}))
            self.assertEqual(self.reveal({"workspace": str(ws), "path": "a b/Install, me.cmd"}), (200, {"ok": True, "folder": str(ws / "a b")}))
        self.assertEqual([a[0].split('" ', 1)[1] for a, _ in started], [f'"{ws}"', f'"{ws / "a b"}"', f'/select,"{ws / "a b" / "Install, me.cmd"}"'])
        for _, k in started:
            self.assertEqual(Path(k["executable"]).name.lower(), "explorer.exe")
            self.assertNotIn("shell", k)

    def test_the_files_come_with_their_folder(self):
        q = urllib.parse.urlencode({"workspace": str(self.ws)})
        with urllib.request.urlopen(urllib.request.Request(f"{self.origin}/api/workspace/tree?{q}", headers={"X-Swarm-Owner": ui.SwarmHandler.owner_token}), timeout=20) as r:
            self.assertEqual(json.loads(r.read())["folder"], str(self.ws.resolve()))

    def test_the_setup_answers(self):
        head = {"Origin": self.origin, "Content-Type": "application/json"}
        with mock.patch.object(ui, "_found", lambda: [{"id": "env:gemini", "kind": "key", "name": "Google Gemini", "provider": "gemini", "where": "GEMINI_API_KEY", "detail": ""}]), mock.patch.object(ui, "learn_models"):
            self.assertIsNone(self.call("/api/setup")[1]["found"][0]["answer"])
            self.assertEqual(self.call("/api/setup/answer", {"id": "env:gemini", "use": False}, **head)[1]["item"]["answer"], "no")
            self.assertEqual(self.call("/api/setup/answer", {"id": "env:openai", "use": True}, **head)[0], 400)
            self.assertEqual(self.call("/api/setup/answer", {"id": "env:gemini", "use": True}, owner=False, **head)[0], 401)
        code, body = self.call("/api/local/add", {"address": "http://192.168.1.20:8080"}, **head)[:2]
        self.assertEqual((code, body["confirm"]), (409, "other_pc"))


for _name in [n for n in dir(test_ide_server.ServerTests) if n.startswith("test_")]:
    setattr(Routes, _name, None)


if __name__ == "__main__":
    unittest.main()
