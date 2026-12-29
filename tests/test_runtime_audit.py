"""Loopback integration checks using disposable state and synthetic credentials."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import continuity, quota, remote, store, workflow


def available_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def opener(context=None):
    handlers = [urllib.request.ProxyHandler({})]
    if context:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers)


def fetch(client, url, data=None, token=None, host=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if host:
        headers["Host"] = host
    req = urllib.request.Request(url, headers=headers,
        data=json.dumps(data).encode() if data is not None else None)
    with client.open(req, timeout=3) as response:
        return response.read()


@contextmanager
def running(code, args, url, client):
    proc = subprocess.Popen([sys.executable, "-c", code, *map(str, args)], cwd=ROOT,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise AssertionError("Local test server exited: " + proc.stderr.read().decode(errors="replace")[-500:])
            try:
                fetch(client, url)
                break
            except (OSError, urllib.error.URLError):
                time.sleep(.1)
        else:
            raise AssertionError("Local test server did not start")
        yield
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=10)
        proc.stderr.close()


class RuntimeAuditTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".agent-test-sandbox").mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / ".agent-test-sandbox")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_cross_process_database_initialization(self):
        code = ("import sys; from pathlib import Path; sys.path.insert(0,'scripts'); "
                "from swarm_core import store; store.RUNTIME=Path(sys.argv[1]); "
                "exec(\"try:\\n store.create({'version':1,'kind':'terminal','goal':'Concurrent',"
                "'actions':[{'type':'list','path':'.'}]}); print('created')"
                "\\nexcept ValueError:\\n print('duplicate')\")")
        processes = [subprocess.Popen([sys.executable, "-c", code, str(self.base / "runtime")], cwd=ROOT,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                     for _ in range(6)]
        results = [p.communicate(timeout=30) for p in processes]
        self.assertTrue(all(p.returncode == 0 for p in processes), [err for _, err in results if err])
        outcomes = [out.strip().splitlines()[-1] for out, _ in results]
        self.assertEqual(outcomes.count("created"), 1)
        self.assertEqual(outcomes.count("duplicate"), 5)

    def test_dashboard_restart_tasks_handoff_and_quota(self):
        runtime = self.base / "runtime"
        patcher = patch.object(store, "RUNTIME", runtime)
        patcher.start()
        self.addCleanup(patcher.stop)
        port = available_port()
        url = f"http://127.0.0.1:{port}"
        client = opener()
        code = ("import sys; from pathlib import Path; sys.path.insert(0,'scripts'); "
                "from swarm_core import store,dashboard; store.RUNTIME=Path(sys.argv[1]); "
                "dashboard.serve(int(sys.argv[2]))")
        args = [runtime, port]
        with running(code, args, url, client):
            self.assertIn(b"SWARM Console", fetch(client, url))
            self.assertIn(b"refresh", fetch(client, url + "/app.js"))
            self.assertIn(b"color-scheme", fetch(client, url + "/style.css"))
            with self.assertRaises(urllib.error.HTTPError) as denied:
                fetch(client, url, host="attacker.invalid")
            self.assertEqual(denied.exception.code, 403)
            denied.exception.close()
            with self.assertRaises(urllib.error.HTTPError) as missing:
                fetch(client, url + "/missing")
            self.assertEqual(missing.exception.code, 404)
            missing.exception.close()
            task = workflow.submit({"version": 1, "kind": "terminal", "goal": "Runtime audit",
                                   "actions": [{"type": "list", "path": "."}]})
            workflow.cancel(task["id"])
            handoff = continuity.handoff(task["id"])
            self.assertTrue(Path(handoff["path"]).is_file())
            quota.observe("synthetic", {"window": "weekly", "remaining_percent": 4})
            snapshot = json.loads(fetch(client, url + "/api/snapshot"))
            self.assertEqual(snapshot["tasks"][0]["status"], "cancelled")
            self.assertTrue(snapshot["handoffs"])
        with running(code, args, url, client):
            snapshot = json.loads(fetch(client, url + "/api/snapshot"))
            self.assertEqual(snapshot["tasks"][0]["id"], task["id"])
            self.assertEqual(snapshot["tasks"][0]["status"], "cancelled")
            self.assertEqual(quota.scheduling_state("synthetic"), "blocked")

    def test_tls_pair_scope_revocation_and_audit(self):
        openssl = shutil.which("openssl")
        if not openssl and os.name == "nt":
            candidate = Path("C:/Program Files/Git/usr/bin/openssl.exe")
            openssl = str(candidate) if candidate.is_file() else None
        if not openssl:
            self.skipTest("OpenSSL unavailable for disposable TLS certificate")
        config, cert, key = (self.base / name for name in ("openssl.cnf", "cert.pem", "key.pem"))
        config.write_text("[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n"
                          "[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost,IP:127.0.0.1\n",
                          encoding="ascii")
        subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-config", str(config), "-keyout", str(key), "-out", str(cert)],
                       capture_output=True, check=True, timeout=20)
        database = self.base / "relay.sqlite3"
        relay = remote.RelayStore(database)
        agent = relay.initialize()
        port = available_port()
        url = f"https://127.0.0.1:{port}"
        client = opener(ssl.create_default_context(cafile=str(cert)))
        code = ("import sys; sys.path.insert(0,'scripts'); from swarm_core.remote import serve_relay; "
                "serve_relay(sys.argv[1],sys.argv[2],sys.argv[3],int(sys.argv[4]))")
        with running(code, [database, cert, key, port], url, client):
            self.assertIn(b"SWARM Remote Console", fetch(client, url))
            # An idle TCP connection must not block other TLS handshakes.
            with socket.create_connection(("127.0.0.1", port), timeout=3):
                self.assertIn(b"SWARM Remote Console", fetch(client, url))
            with self.assertRaises(urllib.error.URLError):
                fetch(opener(ssl.create_default_context()), url)
            pair = json.loads(fetch(client, url + "/agent/pair", {"scopes": ["view"]}, agent))
            device = json.loads(fetch(client, url + "/pair", {"code": pair["code"]}))
            token = device["token"]
            fetch(client, url + "/api/status", {}, token)
            with self.assertRaises(urllib.error.HTTPError) as denied:
                fetch(client, url + "/api/request", {"client_id": uuid.uuid4().hex, "action": "execute",
                      "task_id": "a" * 32, "sha256": "b" * 64}, token)
            self.assertEqual(denied.exception.code, 403)
            denied.exception.close()
            fetch(client, url + "/agent/revoke", {"device_id": device["device_id"]}, agent)
            with self.assertRaises(urllib.error.HTTPError) as revoked:
                fetch(client, url + "/api/status", {}, token)
            self.assertEqual(revoked.exception.code, 403)
            revoked.exception.close()
            pair = json.loads(fetch(client, url + "/agent/pair", {"scopes": ["view", "manage"]}, agent))
            manager = json.loads(fetch(client, url + "/pair", {"code": pair["code"]}))["token"]
            delegated = json.loads(fetch(client, url + "/api/pair", {"scopes": ["view"]}, manager))
            self.assertIn("code", delegated)
            with self.assertRaises(urllib.error.HTTPError) as escalation:
                fetch(client, url + "/api/pair", {"scopes": ["execute"]}, manager)
            self.assertEqual(escalation.exception.code, 403)
            escalation.exception.close()
        self.assertTrue(relay.verify_audit()["valid"])
