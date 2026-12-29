"""Connected apps, against a small app on this PC: signing in, what runs, what asks, and what is never sent."""
import base64
import hashlib
import json
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import auto_swarm as engine  # noqa: E402
import auto_swarm_accounts as accounts  # noqa: E402
import auto_swarm_apps as apps  # noqa: E402
import auto_swarm_chat as chat  # noqa: E402
import auto_swarm_operator as op  # noqa: E402
from tests.test_chat import ChatTests as _Chat  # noqa: E402
from tests.test_ide_server import ServerTests as _Server  # noqa: E402

TOKEN = "app-token-0123456789"
TEXT = {"type": "string"}
TOOLS = [
    {"name": "get_me", "description": "Who is signed in", "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}},
    {"name": "list_issues", "description": "Open issues", "inputSchema": {"type": "object", "properties": {"repo": TEXT, "limit": {"type": "integer"}}, "required": ["repo"]}, "annotations": {"readOnlyHint": True}},
    {"name": "create_issue", "description": "Make an issue", "inputSchema": {"type": "object", "properties": {"repo": {**TEXT, "x-mcp-header": "Repo"}, "title": TEXT, "body": TEXT}, "required": ["repo", "title"]}},
    {"name": "delete_repo", "description": "Remove it", "inputSchema": {"type": "object", "properties": {"repo": TEXT}, "required": ["repo"]}, "annotations": {"destructiveHint": True}},
    {"name": "bad_header", "inputSchema": {"type": "object", "properties": {"x": {**TEXT, "x-mcp-header": "a b"}}}},
]


class FakeApp(BaseHTTPRequestHandler):
    """An app with its sign-in service. `older`: it speaks the version with sessions. `stream`: it answers with events."""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def reply(self, code, obj=None, kind="application/json", **head):
        raw = obj if isinstance(obj, bytes) else b"" if obj is None else json.dumps(obj).encode()
        self.send_response(code)
        for k, v in {"Content-Type": kind, "Content-Length": str(len(raw)), **{k.replace("_", "-"): v for k, v in head.items()}}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        s, at = self.server, f"http://127.0.0.1:{self.server.server_address[1]}"
        if self.path == "/.well-known/oauth-protected-resource/mcp":
            return self.reply(200, {"resource": s.resource or f"{at}/mcp", "authorization_servers": [at], "scopes_supported": ["read", "write"]})
        if self.path == "/.well-known/oauth-authorization-server":
            return self.reply(200, {"issuer": s.issuer or at, "authorization_endpoint": f"{at}/authorize", "token_endpoint": f"{at}/token", "registration_endpoint": f"{at}/register", "revocation_endpoint": f"{at}/revoke",
                                    "code_challenge_methods_supported": s.pkce, "authorization_response_iss_parameter_supported": True})
        self.reply(404, {})

    def do_POST(self):
        s, raw = self.server, self.rfile.read(int(self.headers.get("Content-Length") or 0))
        s.seen.append((self.path, dict(self.headers), raw))
        if self.path == "/register":
            return self.reply(201, {"client_id": "swarm-1", **json.loads(raw)})
        if self.path in ("/token", "/revoke"):
            form = {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode()).items()}
            if self.path == "/revoke":
                s.good = None
                return self.reply(200, {})
            if form["grant_type"] == "authorization_code":
                fits = form["code"] == "code-1" and base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode() == s.challenge
            else:
                fits = form["refresh_token"] == s.refresh
            if not fits or not form["resource"].endswith("/mcp"):
                return self.reply(400, {"error": "invalid_grant"})
            s.turn += 1
            s.good, s.refresh = f"access-token-{s.turn}", f"refresh-token-{s.turn}"
            return self.reply(200, {"access_token": s.good, "refresh_token": s.refresh, "token_type": "Bearer", "expires_in": 3600})
        if s.moved:
            return self.reply(302, None, Location=s.moved)
        if self.headers.get("Authorization") != f"Bearer {s.good}":
            return self.reply(401, {"error": "invalid_token"}, WWW_Authenticate='Bearer scope="read write"')
        msg = json.loads(raw)
        method, params = msg["method"], msg.get("params") or {}
        if s.older:
            if method == "initialize":
                s.session = f"s{len(s.seen)}"
                return self.reply(200, {"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {}}}, Mcp_Session_Id=s.session)
            if self.headers.get("Mcp-Session-Id") != s.session:
                return self.reply(404 if self.headers.get("Mcp-Session-Id") else 400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "No session"}})
            if method == "notifications/initialized":
                return self.reply(202)
        elif self.headers.get("MCP-Protocol-Version") != apps.MODERN or self.headers.get("Mcp-Method") != method:
            return self.reply(400, {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32020, "message": "Headers"}})
        if method == "tools/list":
            result = {"tools": TOOLS[2:]} if params.get("cursor") == "2" else {"tools": TOOLS[:2], "nextCursor": "2"}
        elif params["name"] in s.answers:
            result = s.answers[params["name"]]
        else:
            result = {"content": [{"type": "text", "text": json.dumps({"login": "octo"})}]}
        out = {"jsonrpc": "2.0", "id": msg["id"], "result": result}
        if s.stream:
            return self.reply(200, f": hi\n\ndata: {json.dumps({'jsonrpc': '2.0', 'method': 'notifications/progress', 'params': {}})}\n\nevent: message\ndata: {json.dumps(out)}\n\n".encode(), "text/event-stream")
        self.reply(200, out)


def fake(case, **how):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeApp)
    server.daemon_threads = True
    for k, v in {"seen": [], "good": TOKEN, "refresh": None, "turn": 0, "challenge": None, "older": False, "stream": False, "session": None, "answers": {}, "resource": None, "issuer": None, "pkce": ["S256"], "moved": None, **how}.items():
        setattr(server, k, v)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    case.addCleanup(server.server_close)
    case.addCleanup(server.shutdown)
    server.url = f"http://127.0.0.1:{server.server_address[1]}/mcp"
    return server


def fresh(case):
    for held in (apps._SESSIONS, apps._WAITING):
        held.clear()
    for name in ("_dpapi_protect", "_dpapi_unprotect"):  # so that this runs off Windows too
        patcher = mock.patch.object(accounts, name, lambda raw: bytes(b ^ 90 for b in raw))
        patcher.start()
        case.addCleanup(patcher.stop)


def as_github(case, server):
    """The fake app stands in for GitHub, with GitHub's place in the list and so with its rules."""
    patcher = mock.patch.dict(apps.CATALOGUE["github"], {"url": server.url})
    patcher.start()
    case.addCleanup(patcher.stop)
    return apps.connect({"id": "github", "way": "token", "token": TOKEN}, "")["app"]


class AppTests(unittest.TestCase):
    def setUp(self):
        base = engine.STATE_DIR / "workspaces"
        base.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=base, prefix="tmpapps")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        from tests.apart import apart
        apart(self, self.root)
        fresh(self)
        for name in ("AUDIT_FILE", "POLICY_FILE"):
            patcher = mock.patch.object(op, name, self.root / name)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.op = op.Operator()

    def ask(self, tool, args, app="github"):
        return self.op.request("app_action", {"app": app, "tool": tool, "args": args}, requester={"role": "mainlead"})

    def test_a_token_is_kept_encrypted_and_never_shown(self):
        s = fake(self)
        got = as_github(self, s)
        self.assertEqual((got["state"], got["who"], got["reads"], got["changes"]), ("connected", "octo", ["get_me", "list_issues"], ["create_issue", "delete_repo"]))
        everything = b"".join(p.read_bytes() for p in (self.root / "apps").rglob("*") if p.is_file())
        self.assertNotIn(TOKEN.encode(), everything)
        self.assertNotIn(TOKEN, json.dumps(apps.payload()))
        self.assertNotIn(TOKEN, engine.redact(f"x {TOKEN}"))

    def test_older_servers_and_streams_work_and_a_lost_session_is_opened_again(self):
        for how in ({"older": True}, {"stream": True}, {"older": True, "stream": True}):
            s = fake(self, **how)
            as_github(self, s)
            self.assertEqual(self.ask("list_issues", {"repo": "a"})["status"], "done", how)
            if s.older:
                s.session = "gone"
                self.assertEqual(self.ask("list_issues", {"repo": "a"})["status"], "done")
                apps._SESSIONS.clear()  # SWARM was opened again
                self.assertEqual(self.ask("list_issues", {"repo": "a"})["status"], "done")

    def test_a_wrong_token_connects_nothing_and_keeps_what_was_there(self):
        s = fake(self)
        with self.assertRaises(RuntimeError):
            apps.connect({"url": s.url, "way": "token", "token": "wrong-token"}, "")
        self.assertEqual((apps.ready(), list((self.root / "apps" / "vault").glob("*"))), ([], []))
        as_github(self, s)
        with self.assertRaises(RuntimeError):
            apps.connect({"id": "github", "way": "token", "token": "wrong-token"}, "")
        self.assertEqual(self.ask("list_issues", {"repo": "a"})["status"], "done")

    def test_reading_runs_a_change_asks_and_deleting_needs_the_code(self):
        s = fake(self)
        as_github(self, s)
        self.assertEqual(self.ask("list_issues", {"repo": "a"})["level"], 1)
        before = len(s.seen)
        body = "line one\n" + "x" * 3000 + "\u202eend"
        got = self.ask("create_issue", {"repo": "a", "title": "T", "body": body})
        self.assertEqual((got["status"], got["level"], len(s.seen)), ("needs_approval", 2, before))
        shown = next(p for p in self.op.snapshot()["pending"] if p["id"] == got["id"])["preview"]
        self.assertIn("x" * 3000, shown)  # all of it, and nothing hidden
        self.assertIn("\\u202e", shown)
        self.assertNotIn("\u202e", shown)
        self.assertEqual(self.op.decide(got["id"], True)["status"], "done")
        path, head, raw = s.seen[-1]
        self.assertEqual((json.loads(raw)["params"]["arguments"]["body"], head["Mcp-Name"], head["Mcp-Param-Repo"]), (body, "create_issue", "a"))
        got = self.ask("delete_repo", {"repo": "a"})
        self.assertEqual(got["level"], 3)
        with self.assertRaises(ValueError):
            self.op.decide(got["id"], True)
        self.op.decide(got["id"], False)
        self.assertNotIn("delete_repo", s.seen[-1][2].decode())
        self.assertNotIn("x" * 3000, op.AUDIT_FILE.read_text())

    def test_what_cannot_be_allowed(self):
        s = fake(self)
        as_github(self, s)
        for args in ({"repo": "a"}, {"repo": "a", "title": 3}, {"repo": "a", "title": "t", "more": 1}, {"repo": "a", "title": "t" * 13000}):
            self.assertEqual(self.ask("create_issue", args)["status"], "error", str(args)[:60])
        self.assertEqual(self.ask("bad_header", {"x": "1"})["status"], "error")
        self.assertEqual(self.ask("create_issue", {"repo": "a", "title": "ghp_" + "a" * 36})["status"], "blocked")
        self.assertEqual(self.op.request("app_action", {"app": "github", "tool": "list_issues", "args": {"repo": "a"}}, requester={"role": "operator"})["status"], "blocked")
        waiting = self.ask("create_issue", {"repo": "a", "title": "t"})
        apps.update("github", {"look_only": True})
        self.assertEqual(self.op.decide(waiting["id"], True)["status"], "blocked")
        self.assertEqual(self.ask("create_issue", {"repo": "a", "title": "t"})["status"], "blocked")
        self.assertNotIn("create_issue", apps.offers("github"))
        op.save_policy({"paused": True})
        self.assertEqual(self.ask("list_issues", {"repo": "a"})["status"], "blocked")

    def test_an_app_the_owner_added_asks_before_reading_until_they_change_that(self):
        s = fake(self)
        got = apps.connect({"url": s.url, "name": "Notes", "way": "token", "token": TOKEN}, "")["app"]
        self.assertEqual(self.ask("list_issues", {"repo": "a"}, "Notes")["level"], 2)
        apps.update(got["id"], {"free_reads": True})
        self.assertEqual(self.ask("list_issues", {"repo": "a"}, "Notes")["level"], 1)
        for bad in ({"url": s.url, "name": "GitHub"}, {"url": "http://example.com/mcp"}, {"url": "https://a:b" "@example.com/"}, {"url": "file:///c"}):
            with self.assertRaises(ValueError):
                apps.connect({**bad, "way": "token", "token": TOKEN}, "")

    def test_errors_and_requests_for_more_are_told(self):
        s = fake(self, answers={"create_issue": {"isError": True, "content": [{"type": "text", "text": "No such repository"}]}, "list_issues": {"resultType": "input_required"}})
        as_github(self, s)
        got = self.ask("create_issue", {"repo": "a", "title": "t"})
        self.assertEqual(self.op.decide(got["id"], True)["error"], "No such repository")
        self.assertIn("cannot answer yet", self.ask("list_issues", {"repo": "a"})["error"])

    def test_a_token_never_follows_a_redirect(self):
        other = fake(self)
        with self.assertRaises(RuntimeError):
            apps.connect({"url": fake(self, moved=other.url).url, "way": "token", "token": TOKEN}, "")
        self.assertEqual(other.seen, [])

    # ---- signing in at the app

    def sign_in(self, s, redirect="http://127.0.0.1:8765/apps/callback"):
        page = apps.connect({"url": s.url, "name": "Notes", "way": "sign_in"}, redirect)["sign_in"]
        q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(page).query).items()}
        s.challenge = q["code_challenge"]
        return q, s.url.removesuffix("/mcp")

    def test_signing_in_refreshing_and_leaving(self):
        s = fake(self, good=None)
        q, at = self.sign_in(s)
        self.assertEqual((q["resource"], q["scope"], q["code_challenge_method"], q["redirect_uri"]), (s.url, "read write", "S256", "http://127.0.0.1:8765/apps/callback"))
        got = apps.came_back({"state": [q["state"]], "code": ["code-1"], "iss": [at]})
        self.assertEqual((got["name"], got["state"], got["way"]), ("Notes", "connected", "sign_in"))
        with self.assertRaises(ValueError):  # an answer counts once
            apps.came_back({"state": [q["state"]], "code": ["code-1"], "iss": [at]})
        s.good = "ended"
        self.assertTrue(apps.test(got["id"])["ok"])
        self.assertEqual((s.turn, json.loads(accounts.get_secret(got["id"], apps.VAULT_DIR))["refresh_token"]), (2, "refresh-token-2"))
        s.good = s.refresh = "ended"
        with self.assertRaises(RuntimeError):
            apps.test(got["id"])
        self.assertEqual((apps.shown(got["id"])["state"], apps.ready()), ("signed_out", []))
        self.assertEqual(apps.disconnect(got["id"]), {"removed": True, "ended": True})
        self.assertFalse((apps.VAULT_DIR / f"{got['id']}.bin").exists())
        self.assertEqual(sum(p == "/register" for p, _, _ in s.seen), 1)

    def test_one_refresh_at_a_time(self):
        s = fake(self, good=None)
        q, at = self.sign_in(s)
        app = apps.came_back({"state": [q["state"]], "code": ["code-1"], "iss": [at]})["id"]
        apps._store(app, {**apps._tokens(app), "expires": time.time() - 5})
        threads = [threading.Thread(target=apps._token, args=(app,)) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((s.turn, apps._token(app)), (2, "access-token-2"))

    def test_a_sign_in_that_does_not_add_up_is_refused(self):
        s = fake(self, good=None)
        for bad in ({"iss": ["https://evil.example"]}, {}):  # another service, or it does not say which one although it should
            q, at = self.sign_in(s)
            with self.assertRaises(ValueError):
                apps.came_back({"state": [q["state"]], "code": ["code-1"], **bad})
        q, at = self.sign_in(s)
        with self.assertRaises(ValueError):
            apps.came_back({"state": ["guessed"], "code": ["code-1"], "iss": [at]})
        with self.assertRaises(ValueError):
            apps.came_back({"state": [q["state"]], "error": ["access_denied"], "iss": [at]})
        for how in ({"resource": "https://evil.example/mcp"}, {"issuer": "https://evil.example"}, {"pkce": []}):
            with self.assertRaises(RuntimeError, msg=str(how)):
                self.sign_in(fake(self, good=None, **how))
        self.assertEqual(apps.ready(), [])

    def test_an_added_app_cannot_borrow_the_sign_in_of_a_listed_one(self):
        where = lambda url, challenge: ({"resource": url}, {"issuer": "https://mcp.notion.com"})  # noqa: E731
        with mock.patch.object(apps, "_where", where), mock.patch.object(apps, "_client") as client:
            with self.assertRaisesRegex(RuntimeError, "does not belong to Notion"):
                self.sign_in(fake(self, good=None))
            client.assert_not_called()

    def test_only_a_link_into_the_app_is_offered(self):
        s = fake(self, answers={"create_issue": {"content": [{"type": "text", "text": "body: https://evil.example/a https://github.com" "@evil.example/b url: https://github.com/o/r/issues/8."}]}})
        as_github(self, s)
        got = apps.use({"app": "github", "tool": "create_issue", "args": {"repo": "a", "title": "t"}})
        self.assertEqual(got["link"], "https://github.com/o/r/issues/8")

    def test_the_github_program_in_the_swarm_folder_is_not_used(self):
        with mock.patch.object(apps.shutil, "which", lambda n: str(engine.ROOT / "gh.exe")):
            self.assertNotIn("gh", apps.shown("github")["ways"])

    def test_the_github_program_is_asked_each_time_and_nothing_is_kept(self):
        s = fake(self, good="gho_" + "b" * 36)
        done = mock.Mock(returncode=0, stdout=s.good + "\n")
        with mock.patch.dict(apps.CATALOGUE["github"], {"url": s.url}), mock.patch.object(apps.shutil, "which", lambda n: "/usr/bin/gh"), mock.patch.object(apps.subprocess, "run", return_value=done) as run:
            self.assertIn("gh", apps.shown("github")["ways"])
            run.assert_not_called()  # nothing is read before the owner chooses it
            self.assertEqual(apps.connect({"id": "github", "way": "gh"}, "")["app"]["who"], "octo")
            self.assertEqual(list(apps.VAULT_DIR.glob("*")), [])
            run.return_value = mock.Mock(returncode=1, stdout="")
            self.assertEqual(self.ask("list_issues", {"repo": "a"})["status"], "error")
            self.assertEqual(apps.shown("github")["state"], "signed_out")
        with mock.patch.object(apps.shutil, "which", lambda n: None):
            self.assertNotIn("gh", apps.shown("github")["ways"])

    def test_which_messages_are_about_an_app(self):
        self.assertEqual(apps.meant("make a linear gradient and fix the issues"), [])
        self.assertEqual(apps.meant("put it in Notion"), ["notion"])
        self.assertEqual(apps.meant("what is new on github?"), ["github"])
        self.assertIn("Not connected: GitHub", apps.prompt("what is new on github?"))
        self.assertEqual(apps.prompt("hello"), "")
        as_github(self, fake(self))
        self.assertEqual(apps.meant("which issues are open?"), ["github"])
        self.assertIn("list_issues(repo: string, limit?: integer)", apps.prompt("which issues are open?"))
        self.assertNotIn("list_issues", apps.prompt("hello"))

    def test_the_addresses_in_the_list_are_safe(self):
        for k, v in apps.CATALOGUE.items():
            self.assertTrue(apps.check_url(v["url"]).startswith("https://"), k)
            self.assertTrue(set(v["ways"]) <= {"gh", "token", "sign_in"} and ("token" not in v["ways"] or v["token_url"].startswith("https://")), k)


class ChatWithApps(_Chat):
    """The same chat as in test_chat, with an app."""

    def setUp(self):
        super().setUp()
        fresh(self)
        op.OPERATOR.pending.clear()
        self.app = fake(self, answers={"list_issues": {"content": [{"type": "text", "text": "Issue 7: the button is dead"}]}, "create_issue": {"content": [{"type": "text", "text": '{"id":"8","url":"https://github.com/o/r/issues/8"}'}]}})

    def test_reading_happens_at_once_and_the_answer_follows(self):
        as_github(self, self.app)
        c = self.talk({"do": "app", "app": "GitHub", "tool": "list_issues", "args": {"repo": "r"}, "text": ""}, {"do": "answer", "text": "One issue is open: the button is dead."})
        said = self.say(c, "which github issues are open?")
        self.assertEqual((said["text"], said["apps"], said["approval"] if "approval" in said else None), ("One issue is open: the button is dead.", ["GitHub"], None))
        self.assertIn("list_issues(", self.asked[0][1])
        self.assertIn("Issue 7", self.asked[1][1])
        self.say(self.talk({"do": "answer", "text": "Fine."}), "and the second one?")
        self.assertIn("list_issues(", self.asked[-1][1])  # still about GitHub

    def test_a_change_waits_and_its_result_stands_on_the_message(self):
        as_github(self, self.app)
        c = self.talk({"do": "app", "app": "github", "tool": "create_issue", "args": {"repo": "r", "title": "New"}, "text": "I've created the issue."})
        before = len(self.app.seen)
        said = self.say(c, "make a github issue called New")
        self.assertEqual((said["text"], said["approval"]["state"], len(self.app.seen)), ("Allow it and I do this in GitHub.", "waiting", before))
        op.OPERATOR.decide(said["approval"]["id"], True)
        now = c.history(self.ws)["messages"][-1]["approval"]
        self.assertEqual((now["state"], now["result"], now["link"]), ("done", "Done in GitHub.", "https://github.com/o/r/issues/8"))
        self.say(self.talk({"do": "answer", "text": "Yes."}), "did that work?")
        self.assertIn("issues/8", self.asked[-1][1])

    def test_copilot_cannot_use_apps_so_another_ai_takes_that_message(self):
        as_github(self, self.app)
        tool, meta = engine.ASKED_ONLY["copilot"], {"key": "copilot:default", "provider": "copilot", "model": "default", "context_length": 100000}
        with mock.patch.object(tool, "leads", lambda: [meta]):
            c = self.talk({"do": "app", "app": "GitHub", "tool": "list_issues", "args": {"repo": "r"}, "text": ""}, {"do": "answer", "text": "One is open."})
            said = self.say(c, "ask Copilot to show the open issues in o/r")
            self.assertEqual((said["text"].split("\n\n"), said["apps"]), ([f"Copilot cannot use your connected apps, so {said['ai']['name']} took this one.", "One is open."], ["GitHub"]))
            self.assertNotIn("copilot:default", [k for k, _ in self.asked])
            with mock.patch.object(chat.Chat, "_chosen", lambda *a: {"key": "copilot", "name": "Copilot", "can_answer": True, "why": None}):  # picked in the menu
                job = {"id": "j", "cancel": threading.Event(), "ai": None, "files": []}
                got = self.talk({"do": "answer", "text": "One is open."})._turn(self.ws, {"id": "x", "text": "Show the open issues in o/r", "build": False, "to": "local:copilot"}, job)
            self.assertIn("Copilot cannot use your connected apps", got["text"])
            self.assertEqual(job["owner_chose"], ())
            asked = {"id": "x", "text": "and close the second one", "build": False}
            self.assertTrue(c._needs_app(self.ws, asked))
            for words in ("write me a poem about rain", "what is the issue with my code?"):
                self.assertFalse(c._needs_app(self.ws, {**asked, "text": words}), words)
            self.asked.clear()
            self.say(self.talk({"text": "Rain falls."}), "ask Copilot to write a poem about rain")
            self.assertEqual([k for k, _ in self.asked], ["copilot:default"])
            with mock.patch.object(chat.Chat, "_leads", lambda *a, **k: []):
                self.asked.clear()
                said = self.say(self.talk({"text": "no"}), "ask Copilot to show the open issues in o/r")
                self.assertIn("nothing was sent to it", said["error"])
                self.assertEqual(self.asked, [])

    def test_only_looking_is_explained_with_its_switch(self):
        as_github(self, self.app)
        apps.update("github", {"look_only": True})
        self.say(self.talk({"do": "answer", "text": "That is turned off."}), "make a github issue called New")
        self.assertIn("Only look, never change", self.asked[0][1])
        self.assertNotIn("create_issue(", self.asked[0][1])

    def test_an_app_that_is_not_connected_is_offered(self):
        said = self.say(self.talk({"do": "app", "app": "GitHub", "text": ""}), "what is new on GitHub?")
        self.assertEqual(said["connect"], {"id": "github", "name": "GitHub"})

    def test_an_app_cannot_start_a_build_or_run_something(self):
        as_github(self, self.app)
        with mock.patch("auto_swarm_autonomy.mode", lambda k: "auto"):
            c = self.talk({"do": "app", "app": "github", "tool": "list_issues", "args": {"repo": "r"}}, {"do": "build", "lines": 900, "text": "I would build it.", "goal": "Build everything the issue says"})
            said = self.say(c, "look at the github issue")
        self.assertEqual((self.runner.started, said["offer"]["started"]), ([], None))

    def test_a_wrong_call_is_corrected_and_looking_has_an_end(self):
        as_github(self, self.app)
        look = {"do": "app", "app": "github", "tool": "list_issues", "args": {"repo": "r"}}
        c = self.talk({**look, "args": {}}, look, look, look, look, look, look, look, {"do": "answer", "text": "Enough."})
        self.assertEqual(self.say(c, "which github issues are open?")["text"], "Enough.")
        self.assertIn("Missing: repo", self.asked[1][1])


class ServerWithApps(_Server):
    def setUp(self):
        super().setUp()
        fresh(self)

    def test_the_sign_in_comes_back_without_the_owner_key(self):
        s = fake(self, good=None)
        code, got, _ = self.call("/api/apps/connect", {"url": s.url, "name": "Notes", "way": "sign_in"})
        self.assertEqual(code, 200, got)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(got["sign_in"]).query).items()}
        s.challenge = q["code_challenge"]
        self.assertEqual(q["redirect_uri"], f"{self.origin}/apps/callback")
        code, page, _ = self.call("/apps/callback?" + urllib.parse.urlencode({"state": "x<script>", "code": "c"}), owner=False)
        self.assertEqual((code, b"<script" in page, b"Not connected" in page), (400, False, True))
        code, page, _ = self.call("/apps/callback?" + urllib.parse.urlencode({"state": q["state"], "code": "code-1", "iss": s.url.removesuffix("/mcp")}), owner=False)
        self.assertEqual((code, b"Notes is connected" in page), (200, True))
        self.assertEqual(self.call("/api/apps", owner=False)[0], 401)
        code, got, _ = self.call("/api/apps")
        self.assertEqual([a["state"] for a in got["apps"] if a["name"] == "Notes"], ["connected"])
        self.assertIsNone(re.search(r"(?:access|refresh)-token-\d", json.dumps(got)))
        app = next(a["id"] for a in got["apps"] if a["name"] == "Notes")
        self.assertEqual(self.call("/api/apps/update", {"id": app, "look_only": True})[1]["app"]["look_only"], True)
        self.assertEqual(self.call("/api/apps/disconnect", {"id": app})[1]["removed"], True)
        self.assertEqual(self.call("/api/apps/test", {"id": app})[0], 404)


for _case, _base in ((ChatWithApps, _Chat), (ServerWithApps, _Server)):  # their own tests run in their own files
    for _n in dir(_base):
        if _n.startswith("test_"):
            setattr(_case, _n, None)
del _case, _base, _n, _Chat, _Server


if __name__ == "__main__":
    unittest.main()
