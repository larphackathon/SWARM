"""Optional outbound relay protocol. No listener or remote action is enabled by default.

The relay stores scoped device sessions and queues typed requests. The local
agent retains execution authority and uses the existing approval workflow.
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import ssl
import time
import threading
from collections import defaultdict, deque
import urllib.error
import urllib.request
import uuid

from . import store, workflow

SCOPES = frozenset(("view", "execute", "cancel", "request-approval", "stop", "manage"))
ACTION_SCOPE = {"execute": "execute", "cancel": "cancel", "request-approval": "request-approval", "stop": "stop"}
ID = re.compile(r"[0-9a-f]{32}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def hashed(token):
    if not isinstance(token, str) or not 1 <= len(token) <= 256:
        raise PermissionError("Invalid token.")
    return hashlib.sha256(token.encode()).hexdigest()


def expiry(seconds):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).timestamp()


class RelayStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.db()) as db, db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS pairs (hash TEXT PRIMARY KEY, scopes TEXT NOT NULL, expires REAL NOT NULL);
              CREATE TABLE IF NOT EXISTS devices (id TEXT PRIMARY KEY, hash TEXT UNIQUE NOT NULL,
                scopes TEXT NOT NULL, expires REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
              CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, device TEXT NOT NULL, client_id TEXT NOT NULL,
                body TEXT NOT NULL, state TEXT NOT NULL, result TEXT, UNIQUE(device,client_id));
              CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, at REAL NOT NULL, body TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS audit_hashes (id INTEGER PRIMARY KEY, previous TEXT NOT NULL, digest TEXT NOT NULL);
            """)

    def db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def audit(self, db, event, **fields):
        at = time.time()
        body = json.dumps({"event": event, **fields}, sort_keys=True, separators=(",", ":"))
        previous = db.execute("SELECT digest FROM audit_hashes ORDER BY id DESC LIMIT 1").fetchone()
        previous = previous[0] if previous else "0" * 64
        digest = hashlib.sha256((previous + repr(at) + body).encode()).hexdigest()
        row = db.execute("INSERT INTO audit(at,body) VALUES (?,?)", (at, body)).lastrowid
        db.execute("INSERT INTO audit_hashes VALUES (?,?,?)", (row, previous, digest))

    def verify_audit(self):
        previous = "0" * 64
        with closing(self.db()) as db:
            rows = db.execute("SELECT a.id,a.at,a.body,h.previous,h.digest FROM audit a LEFT JOIN audit_hashes h ON a.id=h.id ORDER BY a.id")
            count = 0
            for row in rows:
                expected = hashlib.sha256((previous + repr(row["at"]) + row["body"]).encode()).hexdigest()
                if row["previous"] != previous or row["digest"] != expected:
                    return {"valid": False, "at_id": row["id"]}
                previous = expected
                count += 1
        return {"valid": True, "entries": count, "head": previous}

    def initialize(self):
        token = secrets.token_urlsafe(32)
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM settings WHERE key='agent_hash'").fetchone():
                raise ValueError("Relay is already initialized.")
            db.execute("INSERT INTO settings VALUES ('agent_hash',?)", (hashed(token),))
            self.audit(db, "initialized")
        return token  # Display once to the owner, never log.

    def agent(self, db, token):
        row = db.execute("SELECT value FROM settings WHERE key='agent_hash'").fetchone()
        if not row or not hmac.compare_digest(row[0], hashed(token)):
            raise PermissionError("Invalid agent session.")

    def device(self, db, token, scope):
        row = db.execute("SELECT * FROM devices WHERE hash=?", (hashed(token),)).fetchone()
        if not row or row["revoked"] or row["expires"] <= time.time() or scope not in json.loads(row["scopes"]):
            raise PermissionError("Device session lacks permission.")
        return row["id"]

    def pair_code(self, token, scopes):
        if not isinstance(scopes, list) or not scopes or not all(isinstance(s, str) and s in SCOPES for s in scopes):
            raise ValueError("Invalid device scopes.")
        code = secrets.token_urlsafe(32)
        with closing(self.db()) as db, db:
            self.agent(db, token)
            db.execute("INSERT INTO pairs VALUES (?,?,?)", (hashed(code), json.dumps(sorted(set(scopes))), expiry(300)))
            self.audit(db, "pair-issued", scopes=sorted(set(scopes)))
        return code

    def delegate_pair(self, token, scopes):
        if not isinstance(scopes, list) or not scopes or not all(isinstance(s, str) and s in SCOPES for s in scopes):
            raise ValueError("Invalid device scopes.")
        code = secrets.token_urlsafe(32)
        with closing(self.db()) as db, db:
            device = self.device(db, token, "manage")
            row = db.execute("SELECT scopes FROM devices WHERE id=?", (device,)).fetchone()
            if not set(scopes).issubset(json.loads(row[0])):
                raise PermissionError("Cannot grant scopes beyond the current device.")
            db.execute("INSERT INTO pairs VALUES (?,?,?)", (hashed(code), json.dumps(sorted(set(scopes))), expiry(300)))
            self.audit(db, "pair-delegated", device=device, scopes=sorted(set(scopes)))
        return code

    def devices(self, token):
        with closing(self.db()) as db:
            self.device(db, token, "manage")
            return [{"id": r["id"], "scopes": json.loads(r["scopes"]), "expires": r["expires"], "revoked": bool(r["revoked"])}
                    for r in db.execute("SELECT id,scopes,expires,revoked FROM devices")]

    def stopped(self, db):
        row = db.execute("SELECT value FROM settings WHERE key='stopped'").fetchone()
        return bool(row and row[0] == "1")

    def reset_stop(self, token):
        with closing(self.db()) as db, db:
            self.agent(db, token)
            db.execute("INSERT OR REPLACE INTO settings VALUES ('stopped','0')")
            self.audit(db, "remote-resumed")

    def pair(self, code):
        token, device_id = secrets.token_urlsafe(32), uuid.uuid4().hex
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM pairs WHERE hash=?", (hashed(code),)).fetchone()
            if not row or row["expires"] <= time.time():
                raise PermissionError("Pairing code is invalid or expired.")
            db.execute("DELETE FROM pairs WHERE hash=?", (hashed(code),))
            db.execute("INSERT INTO devices(id,hash,scopes,expires) VALUES (?,?,?,?)", (device_id, hashed(token), row["scopes"], expiry(8*3600)))
            self.audit(db, "paired", device=device_id)
        return {"token": token, "device_id": device_id, "expires_in": 8*3600, "scopes": json.loads(row["scopes"])}

    def revoke(self, token, device_id, device_request=False):
        if not isinstance(device_id, str) or not ID.fullmatch(device_id):
            raise ValueError("Invalid device ID.")
        with closing(self.db()) as db, db:
            if device_request:
                self.device(db, token, "manage")
            else:
                self.agent(db, token)
            db.execute("UPDATE devices SET revoked=1 WHERE id=?", (device_id,))
            db.execute("UPDATE jobs SET state='finished',result='denied' WHERE device=? AND state='queued'", (device_id,))
            self.audit(db, "revoked", device=device_id)

    def publish(self, token, snapshot):
        if not isinstance(snapshot, dict) or set(snapshot) != {"updated_at", "tasks", "providers", "resources"}:
            raise ValueError("Invalid status snapshot.")
        with closing(self.db()) as db, db:
            self.agent(db, token)
            db.execute("INSERT OR REPLACE INTO settings VALUES ('snapshot',?)", (json.dumps(snapshot),))

    def status(self, token):
        with closing(self.db()) as db:
            self.device(db, token, "view")
            row = db.execute("SELECT value FROM settings WHERE key='snapshot'").fetchone()
            return json.loads(row[0]) if row else {"status": "offline"}

    def enqueue(self, token, request):
        if not isinstance(request, dict) or set(request) != {"client_id", "action", "task_id", "sha256"}:
            raise ValueError("Invalid request fields.")
        action, task_id, digest, client_id = (request[k] for k in ("action", "task_id", "sha256", "client_id"))
        if (not isinstance(action, str) or action not in ACTION_SCOPE or not isinstance(client_id, str) or not ID.fullmatch(client_id)
                or (action == "stop" and (task_id is not None or digest is not None))
                or (action != "stop" and (not isinstance(task_id, str) or not ID.fullmatch(task_id)
                     or not isinstance(digest, str) or not DIGEST.fullmatch(digest)))):
            raise ValueError("Invalid typed request.")
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            device = self.device(db, token, ACTION_SCOPE[action])
            old = db.execute("SELECT id,body FROM jobs WHERE device=? AND client_id=?", (device, client_id)).fetchone()
            if old:
                if json.loads(old["body"]) != request:
                    raise ValueError("Request ID conflict.")
                return {"id": old["id"], "duplicate": True}
            if action != "stop" and self.stopped(db):
                raise PermissionError("Remote execution is stopped.")
            if action == "stop":
                db.execute("INSERT OR REPLACE INTO settings VALUES ('stopped','1')")
                db.execute("UPDATE jobs SET state='finished',result='stopped' WHERE state='queued'")
            job = uuid.uuid4().hex
            db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?)", (job, device, client_id, json.dumps(request),
                       "finished" if action == "stop" else "queued", "stopped" if action == "stop" else None))
            self.audit(db, "queued", device=device, job=job, action=action)
            return {"id": job, "duplicate": False}

    def claim(self, token):
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self.agent(db, token)
            if self.stopped(db):
                return {"stopped": True}
            row = db.execute("SELECT id,body FROM jobs WHERE state='queued' ORDER BY rowid LIMIT 1").fetchone()
            if not row:
                return None
            db.execute("UPDATE jobs SET state='claimed' WHERE id=?", (row["id"],))
            return {"id": row["id"], "request": json.loads(row["body"])}

    def finish(self, token, job, result):
        if not isinstance(job, str) or not ID.fullmatch(job) or result not in ("succeeded", "denied", "pending-owner", "failed", "stopped"):
            raise ValueError("Invalid job result.")
        with closing(self.db()) as db, db:
            self.agent(db, token)
            changed = db.execute("UPDATE jobs SET state='finished',result=? WHERE id=? AND state='claimed'", (result, job)).rowcount
            if not changed:
                raise ValueError("Job was not claimed.")
            self.audit(db, "finished", job=job, result=result)

    def permit(self, token, job):
        if not isinstance(job, str) or not ID.fullmatch(job):
            raise ValueError("Invalid job ID.")
        with closing(self.db()) as db:
            self.agent(db, token)
            row = db.execute("SELECT j.state,j.body,d.scopes,d.expires,d.revoked FROM jobs j JOIN devices d ON d.id=j.device WHERE j.id=?", (job,)).fetchone()
            allowed = bool(row and row["state"] == "claimed" and not row["revoked"] and row["expires"] > time.time() and not self.stopped(db))
            if allowed:
                action = json.loads(row["body"])["action"]
                allowed = ACTION_SCOPE[action] in json.loads(row["scopes"])
            return {"allowed": allowed}

    def job_status(self, token, job):
        if not isinstance(job, str) or not ID.fullmatch(job):
            raise ValueError("Invalid job ID.")
        with closing(self.db()) as db:
            device = self.device(db, token, "view")
            row = db.execute("SELECT state,result FROM jobs WHERE id=? AND device=?", (job, device)).fetchone()
            if not row:
                raise PermissionError("Job unavailable.")
            return dict(row)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise urllib.error.HTTPError("", 403, "Redirect denied", {}, None)


def request(url, path, token=None, data=None):
    if not url.startswith("https://") or not path.startswith("/") or path.startswith("//"):
        raise ValueError("Relay requires an HTTPS origin and a relative API path.")
    from urllib.parse import urlsplit
    parsed = urlsplit(url)
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/") or not parsed.hostname:
        raise ValueError("Relay URL must be an HTTPS origin.")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url.rstrip("/") + path, data=json.dumps(data).encode() if data is not None else None, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    with opener.open(req, timeout=15) as response:
        return json.load(response)


class RelayHandler(BaseHTTPRequestHandler):
    _attempts = defaultdict(deque)
    _lock = threading.Lock()

    def log_message(self, *args):
        pass

    def do_GET(self):
        assets = {"/": ("remote.html", "text/html"), "/remote.js": ("remote.js", "text/javascript"),
                  "/style.css": ("style.css", "text/css")}
        if self.path not in assets:
            self.send_error(404)
            return
        name, kind = assets[self.path]
        body = (Path(__file__).parent / "dashboard_assets" / name).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            with self._lock:
                now = time.monotonic()
                attempts = self._attempts[self.client_address[0]]
                while attempts and now - attempts[0] > 60:
                    attempts.popleft()
                if len(attempts) >= (10 if self.path == "/pair" else 180):
                    self.send_error(429)
                    return
                attempts.append(now)
            self.connection.settimeout(10)
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 262144:
                raise ValueError("Invalid request size.")
            data = json.loads(self.rfile.read(size))
            auth = self.headers.get("Authorization", "")
            token = auth[7:] if auth.startswith("Bearer ") else ""
            routes = {"/pair": lambda: self.server.relay.pair(data["code"]),
                "/agent/pair": lambda: {"code": self.server.relay.pair_code(token, data["scopes"])},
                "/agent/revoke": lambda: self.server.relay.revoke(token, data["device_id"]),
                "/agent/reset-stop": lambda: self.server.relay.reset_stop(token),
                "/api/revoke": lambda: self.server.relay.revoke(token, data["device_id"], True),
                "/api/pair": lambda: {"code": self.server.relay.delegate_pair(token, data["scopes"])},
                "/api/devices": lambda: {"devices": self.server.relay.devices(token)},
                "/agent/publish": lambda: self.server.relay.publish(token, data),
                "/agent/claim": lambda: self.server.relay.claim(token),
                "/agent/permit": lambda: self.server.relay.permit(token, data["id"]),
                "/agent/finish": lambda: self.server.relay.finish(token, data["id"], data["result"]),
                "/api/request": lambda: self.server.relay.enqueue(token, data),
                "/api/status": lambda: self.server.relay.status(token),
                "/api/job": lambda: self.server.relay.job_status(token, data["id"])}
            if self.path not in routes:
                self.send_error(404)
                return
            result = routes[self.path]()
            body, status = json.dumps(result or {}).encode(), 200
        except PermissionError:
            body, status = b'{"error":"denied"}', 403
        except (ValueError, TypeError, KeyError, sqlite3.Error):
            body, status = b'{"error":"invalid request"}', 400
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TLSRelayServer(ThreadingHTTPServer):
    """Perform handshakes in worker threads with a bounded socket timeout."""
    def __init__(self, address, context):
        self.tls_context = context
        super().__init__(address, RelayHandler)

    def get_request(self):
        sock, address = super().get_request()
        try:
            sock.settimeout(10)
            return self.tls_context.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), address
        except Exception:
            sock.close()
            raise

    def process_request_thread(self, request, client_address):
        try:
            request.do_handshake()
        except OSError:
            self.shutdown_request(request)
            return
        super().process_request_thread(request, client_address)


def serve_relay(path, cert, key, port=8767):
    if not 1024 <= port <= 65535:
        raise ValueError("Invalid relay port.")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    with TLSRelayServer(("127.0.0.1", port), context) as server:
        server.relay = RelayStore(path)
        server.serve_forever()


def local_snapshot():
    from . import dashboard
    snapshot = dashboard.snapshot()
    return {"updated_at": snapshot["updated_at"],
            "tasks": [{"id": t["id"], "status": t["status"], "sha256": t["assignment_sha256"]} for t in snapshot["tasks"]],
            "providers": [{k: p[k] for k in ("id", "model", "verified", "success_percent", "sample_size")} for p in snapshot["providers"]],
            "resources": snapshot["resources"]}


def process_job(job):
    request_data = job["request"]
    action, task_id, digest = (request_data[k] for k in ("action", "task_id", "sha256"))
    if action == "stop":
        return "stopped"
    record = store.load(task_id)
    store.check_digest(record)
    if not hmac.compare_digest(record["sha256"], digest):
        return "denied"
    if action == "request-approval":
        from . import continuity
        with closing(continuity.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS remote_inbox (id TEXT PRIMARY KEY, task_id TEXT, sha256 TEXT, at TEXT)")
            db.execute("INSERT OR IGNORE INTO remote_inbox VALUES (?,?,?,?)", (job["id"], task_id, digest, store.now()))
        return "pending-owner"  # Only the existing interactive owner gate can approve.
    if action == "execute":
        return "succeeded" if workflow.execute(task_id)["status"] == "succeeded" else "failed"
    if action == "cancel":
        workflow.cancel(task_id)
        return "succeeded"
    return "denied"


def agent_once(url, token):
    request(url, "/agent/publish", token, local_snapshot())
    job = request(url, "/agent/claim", token, {})
    if not job or job.get("stopped"):
        return {"state": "stopped" if job else "idle"}
    if not request(url, "/agent/permit", token, {"id": job["id"]})["allowed"]:
        result = "stopped"
    else:
        try:
            result = process_job(job)
        except (OSError, ValueError, RuntimeError, KeyError):
            result = "denied"
    request(url, "/agent/finish", token, {"id": job["id"], "result": result})
    return {"state": result, "job": job["id"]}
