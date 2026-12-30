"""The IDE server over real HTTP: who may act, what previews may do, and the owner's terminal."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tests.apart import apart  # noqa: E402
import auto_swarm as engine  # noqa: E402
import auto_swarm_accounts as accounts  # noqa: E402
import auto_swarm_operator as op  # noqa: E402
import auto_swarm_providers as providers  # noqa: E402
import auto_swarm_ui as ui  # noqa: E402


class ServerTests(unittest.TestCase):
    def setUp(self):
        base = engine.STATE_DIR / "workspaces"
        base.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=base, prefix="tmpserver", ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name)
        self.rel = self.ws.relative_to(engine.ROOT).as_posix()
        apart(self, self.ws)
        for target, name, value in ((op, "AUDIT_FILE", self.ws / "audit.jsonl"), (op, "POLICY_FILE", self.ws / "policy.json"),
                                    (ui, "TERMINAL_HISTORY", self.ws / "terminal.jsonl"), (ui, "print_unlock_link", mock.Mock())):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(ui, "TERMINAL", ui.TerminalRunner())  # built after the history file is redirected
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ui.SwarmHandler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.origin = f"http://127.0.0.1:{self.server.server_address[1]}"

    def call(self, path, body=None, owner=True, **headers):
        if owner:
            headers["X-Swarm-Owner"] = ui.SwarmHandler.owner_token
        req = urllib.request.Request(self.origin + path, data=None if body is None else json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw, status, head = resp.read(), resp.status, resp.headers
        except urllib.error.HTTPError as exc:
            with exc:
                raw, status, head = exc.read(), exc.code, exc.headers
        try:
            return status, json.loads(raw), head
        except ValueError:
            return status, raw, head

    def test_only_the_owner_page_can_act(self):
        for path in ("/api/run", "/api/missions/run", "/api/operator/decide", "/api/operator/policy", "/api/terminal/run", "/api/accounts/connect", "/api/workspace/save", "/api/cancel"):
            with self.subTest(path=path):
                self.assertEqual(self.call(path, {}, owner=False)[0], 401)
        self.assertEqual(self.call("/api/operator/policy", {}, Origin="http://127.0.0.1:8000")[0], 403)  # another local program
        self.assertEqual(self.call("/api/operator/policy", {}, Origin="null")[0], 403)  # a sandboxed preview
        self.assertEqual(self.call("/api/state", Host="evil.example")[0], 403)
        self.assertEqual(self.call("/api/operator/policy", {"paused": True}, Origin=self.origin)[0], 200)

    def test_projects_chats_and_backups_over_http(self):
        root = self.ws / "all"
        for target, name, value in ((ui.chat, "PROJECTS_DIR", root / "workspaces"), (ui.projects, "SANDBOX", root / "sandbox"), (ui.projects, "REMOVED_DIR", root / "removed"), (ui.chat, "CHAT_DIR", root / "chat"),
                                    (ui.backup, "BACKUP_DIR", root / "exports"), (ui.backup, "STAGE_DIR", root / "restoring"), (engine, "RUNS_DIR", root / "runs")):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for path in ("/api/projects/remove", "/api/projects/rename", "/api/projects/restore", "/api/chat/test", "/api/chat/clear", "/api/chat/restore", "/api/backup", "/api/backup/restore", "/api/backup/reveal"):
            self.assertEqual((self.call(path, {}, owner=False)[0], self.call(path, {}, Origin="http://evil.example")[0]), (401, 403), path)
        for path in ("/api/report", "/api/backup", "/api/preview/check?url=http://localhost:1"):
            self.assertEqual(self.call(path, owner=False)[0], 401, path)
        made = self.call("/api/projects", {"name": "tea"})
        self.assertEqual((made[0], self.call("/api/projects", {"name": "tea"})[0], self.call("/api/projects", {"name": "../x"})[0]), (201, 409, 400))
        path = made[1]["path"]
        tree = self.call(f"/api/workspace/tree?workspace={path}")[1]
        (root / "workspaces" / "tea" / "index.html").write_text("<h1>Tea</h1>", encoding="utf-8")
        quoted = urllib.parse.quote(path, safe="")
        self.assertEqual(self.call(f"/preview/{tree['ticket']}/{quoted}/index.html", owner=False)[0], 200)
        self.assertEqual(self.call(f"/preview/{'0' * 32}/{quoted}/index.html", owner=False)[0], 401)
        self.assertEqual(self.call("/api/projects/rename", {"path": path, "name": "green tea"})[1]["name"], "green tea")
        path = path.replace("tea", "green tea")
        ui.CHAT._add(root / "workspaces" / "green tea", "owner", "hello")
        ui.CHAT.busy[str(ui.chat.GENERAL)] = {"cancel": threading.Event()}
        try:
            self.assertEqual(self.call("/api/projects/remove", {"path": path})[0], 409)
        finally:
            ui.CHAT.busy.clear()
        self.assertEqual(self.call("/api/projects/remove", {"path": self.rel})[0], 400)  # not made by SWARM
        self.assertEqual(self.call("/api/projects/remove", {"path": ""})[0], 400)
        old = self.call("/api/chat/clear", {"workspace": path})[1]["id"]
        self.assertEqual(self.call("/api/chat/restore", {"workspace": path, "id": old})[1], {"id": None})
        made = self.call("/api/backup", {})[1]
        gone = self.call("/api/projects/remove", {"path": path})[1]
        self.assertIn(gone["id"], [r["id"] for r in self.call("/api/projects")[1]["removed"]])
        self.assertEqual(self.call("/api/backup/restore", {"id": made["id"]})[1]["projects"], ["green tea"])
        self.assertEqual(self.call("/api/projects/restore", {"id": gone["id"]})[1]["name"], "green tea-2")
        self.assertEqual(self.call("/api/backup/restore", {"id": "../../x"})[0], 404)
        with mock.patch.object(ui, "_explorer") as shown:
            self.assertEqual(self.call("/api/backup/reveal", {})[0], 200)
        shown.assert_called_once_with((root / "exports").resolve())
        self.assertIn("SWARM problem report", self.call("/api/report")[1]["text"])

    def test_the_window_can_read_updates_and_programs(self):
        with mock.patch.object(ui.programs, "rows", return_value=[]):
            for path, holds in (("/api/update", "auto"), ("/api/programs", "programs")):
                status, body, _ = self.call(path)
                self.assertEqual((status, holds in body), (200, True), path)
        self.assertTrue(callable(ui.SwarmServer.restart))  # without it, an update could not start again

    def test_a_refused_request_still_gets_its_answer(self):
        for _ in range(20):  # Windows drops the connection when an answer leaves unread data behind
            self.assertEqual(self.call("/api/operator/policy", {"x": "y" * 200_000}, Origin="http://127.0.0.1:8000")[0], 403)

    def test_two_settings_changed_at_once_are_both_kept(self):
        prefs, routing = self.ws / "preferences.json", self.ws / "routing.json"
        both = lambda *calls: [t.start() for t in calls] and [t.join() for t in calls]
        for theme, density in [("light", "compact"), ("system", "comfortable")] * 15:
            both(threading.Thread(target=accounts.save_preferences, args=({"theme": theme}, prefs)), threading.Thread(target=accounts.save_preferences, args=({"density": density}, prefs)))
            now = accounts.load_preferences(prefs)
            self.assertEqual((now["theme"], now["density"]), (theme, density))
            both(threading.Thread(target=providers.save_routing, args=({"preferred_models": [theme]}, routing)), threading.Thread(target=providers.save_routing, args=({"excluded_models": [density]}, routing)))
            now = providers.load_routing(routing)
            self.assertEqual((now["preferred_models"], now["excluded_models"]), ([theme], [density]))

    def test_an_account_from_an_environment_variable_counts_its_requests(self):
        path, secret = self.ws / "accounts.json", "not-a-real-key-7431"
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": secret}):
            row = lambda: next(a for a in accounts.list_accounts(path, include_local=False) if a["id"] == "env:openrouter")
            self.assertEqual((row()["requests"], row()["last_ok"], row()["status"]), (0, None, "connected"))
            accounts.record_account_result("env:openrouter", ok=False, error="HTTP 401: key rejected", auth_failed=True, accounts_file=path)
            self.assertEqual((row()["requests"], row()["failures"], row()["status"]), (1, 1, "error"))
            accounts.record_account_result("env:openrouter", ok=True, accounts_file=path)
            self.assertEqual((row()["requests"], row()["failures"], row()["status"], row()["last_error"]), (2, 1, "connected", None))
            self.assertTrue(row()["last_ok"])
        self.assertNotIn(secret, path.read_text(encoding="utf-8"))

    def test_a_mission_leaves_the_queue_for_good(self):
        runs, runner = self.ws / "runs", ui.RunnerState()
        runs.mkdir()
        write = lambda name, **extra: (runs / f"{name}.json").write_text(json.dumps({"id": name, "kind": "mission", "goal": "g", "status": "queued", "finished_at": None, **extra}), encoding="utf-8")
        for name in ("removed", "waiting", "forgotten"):
            write(name)
        write("resumed", status="interrupted")
        runner.queue = [{"id": n, "goal": "g"} for n in ("removed", "waiting", "resumed")]
        with mock.patch.object(ui, "RUNNER", runner), mock.patch.object(engine, "RUNS_DIR", runs):
            for name in ("removed", "resumed"):
                self.assertEqual(self.call("/api/missions/unqueue", {"run_id": name})[1], {"removed": True})
            self.assertEqual(self.call("/api/missions/unqueue", {"run_id": "waiting-not"})[1], {"removed": False})
            shown = {r["id"]: r["status"] for r in self.call("/api/state")[1]["runs"]}
        # "forgotten" waited in a server that has closed since, so nothing will start it by itself.
        self.assertEqual(shown, {"removed": "cancelled", "waiting": "queued", "forgotten": "interrupted", "resumed": "interrupted"})
        self.assertIsNotNone(json.loads((runs / "removed.json").read_text(encoding="utf-8"))["finished_at"])

    def test_reading_needs_the_owner_too(self):
        for path in ("/api/state", "/api/accounts", "/api/models", "/api/projects", "/api/operator", "/api/artifacts", "/api/runs/x", "/api/missions/x", "/api/terminal/status",
                     f"/api/workspace/file?workspace={self.rel}&path=a.txt", f"/api/artifacts/raw?workspace={self.rel}&path=a.txt", "/api/anything-new"):
            with self.subTest(path=path):
                status, body, _ = self.call(path, owner=False)
                self.assertEqual((status, body["locked"]), (401, True))
        for path in ("/", "/static/app.js"):  # the page itself holds nothing private and shows how to unlock
            self.assertEqual(self.call(path, owner=False)[0], 200)

    def test_a_file_ticket_opens_one_project_only(self):
        (self.ws / "a.txt").write_text("hello")
        other = tempfile.TemporaryDirectory(dir=self.ws.parent, prefix="tmpother", ignore_cleanup_errors=True)
        self.addCleanup(other.cleanup)
        Path(other.name, "a.txt").write_text("private")
        other_rel = Path(other.name).relative_to(engine.ROOT).as_posix()
        ticket = ui.file_ticket(self.rel)
        quoted = lambda ws: ws.replace("/", "%2F")  # noqa: E731
        self.assertEqual(self.call(f"/api/artifacts/raw?workspace={self.rel}&path=a.txt&ticket={ticket}", owner=False)[0], 200)
        self.assertEqual(self.call(f"/api/artifacts/raw?workspace={other_rel}&path=a.txt&ticket={ticket}", owner=False)[0], 401)
        self.assertEqual(self.call(f"/preview/~{ticket}/{quoted(self.rel)}/a.txt", owner=False)[0], 200)
        self.assertEqual(self.call(f"/preview/~{ticket}/{quoted(other_rel)}/a.txt", owner=False)[0], 401)
        self.assertEqual(self.call(f"/preview/{quoted(self.rel)}/a.txt", owner=False)[0], 401)
        self.assertEqual(self.call("/api/state?ticket=" + ticket, owner=False)[0], 401)

    def test_unlock_code_is_needed_and_checked(self):
        code = ui.SwarmHandler.new_unlock_code()
        self.assertEqual(self.call("/api/unlock", {"code": "wrong"}, owner=False)[0], 401)
        status, body, _ = self.call("/api/unlock", {"code": code}, owner=False)
        self.assertEqual((status, body["token"]), (200, ui.SwarmHandler.owner_token))

    def test_previews_are_isolated_and_private_state_is_closed(self):
        (self.ws / "index.html").write_text("<script src=app.js></script><link href='/static/style.css'><a href='//example.com/'></a>")
        (self.ws / "app.js").write_text("1")
        root = f"/preview/~{ui.file_ticket(self.rel)}/" + self.rel.replace("/", "%2F")
        status, page, head = self.call(root + "/index.html", owner=False)
        self.assertIn(f"href='{root}/static/style.css'".encode(), page)  # the project's own file, not SWARM's
        self.assertIn(b"href='//example.com/'", page)
        self.assertEqual(status, 200)
        self.assertTrue(head["Content-Security-Policy"].startswith("sandbox"))
        self.assertNotIn("allow-same-origin", head["Content-Security-Policy"])
        self.assertIn("javascript", self.call(root + "/app.js")[2]["Content-Type"])
        for ws, path in ((".", ".auto-swarm/state.json"), (".auto-swarm/runs", "x.json"), (".", "../x"), ("..", "x")):
            with self.subTest(ws=ws, path=path):
                self.assertGreaterEqual(self.call(f"/api/artifacts/raw?workspace={ws}&path={path}")[0], 400)
                self.assertGreaterEqual(self.call(f"/api/workspace/file?workspace={ws}&path={path}")[0], 400)

    def test_agents_cannot_be_pointed_at_swarm(self):
        for ws in ("scripts", ".", "docs"):
            self.assertGreaterEqual(self.call("/api/missions/run", {"goal": "change things", "workspace": ws})[0], 400)
            self.assertGreaterEqual(self.call("/api/run", {"goal": "change things", "workspace": ws})[0], 400)

    def terminal(self, command, wait=15):
        self.assertEqual(self.call("/api/terminal/run", {"workspace": self.rel, "command": command})[0], 200)
        end = time.time() + wait
        while time.time() < end:
            st = self.call("/api/terminal/status?workspace=" + self.rel)[1]
            if not st["running"]:
                return st
            time.sleep(0.1)
        self.fail("terminal did not finish")

    def test_terminal_keeps_folder_reports_errors_and_history(self):
        st = self.terminal("mkdir sub | Out-Null; cd sub; 'hello'")
        self.assertEqual((st["current"]["status"], st["cwd"]), ("succeeded", self.rel + "/sub"))
        self.assertIn("hello", st["current"]["output"])
        self.assertNotIn("__swarm_", st["current"]["output"])
        st = self.terminal("no-such-command-xyz")
        self.assertEqual((st["current"]["status"], st["current"]["error_class"]), ("failed", "command not found"))
        self.assertEqual(st["current"]["cwd"], self.rel + "/sub")
        self.assertEqual(self.terminal("cmd /c exit 7")["current"]["exit_code"], 7)
        self.assertEqual(len(st["history"]), 2)

    def test_terminal_stop_ends_silent_commands(self):
        self.call("/api/terminal/run", {"workspace": self.rel, "command": "Start-Sleep 60"})
        time.sleep(1)
        started = time.time()
        self.call("/api/terminal/cancel", {})
        while ui.TERMINAL.is_running() and time.time() - started < 10:
            time.sleep(0.05)
        self.assertLess(time.time() - started, 5)
        self.assertEqual(ui.TERMINAL.current["error_class"], "cancelled")


if __name__ == "__main__":
    unittest.main()
