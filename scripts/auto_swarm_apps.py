"""Apps the owner connects, such as GitHub or Notion, so that the lead can use them in the chat.

An app is reached through its own official MCP server (modelcontextprotocol.io), over HTTPS. There are three ways in:
the owner signs in at the app in the browser (OAuth with PKCE), pastes a token, or lets SWARM use the sign-in of the
GitHub command line program. Tokens are encrypted like account keys (Windows DPAPI) and are sent to that app only.
They never reach an AI, a log or the page.

Every use goes through the operator, which holds the rules: reading runs directly, a change waits for the owner, who
sees everything that would be sent, and a tool that its app calls destructive needs a typed code. Whether a tool only
reads is the app's own word. That word counts for the apps listed here, not for an address the owner added.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import shutil
import subprocess
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import auto_swarm_accounts as accounts
from auto_swarm_base import ROOT, STATE_DIR, atomic_write_json, iso_now, read_json, redact, register_secret, scrubbed_env

APPS_DIR = STATE_DIR / "apps"
FILE = APPS_DIR / "apps.json"
VAULT_DIR = APPS_DIR / "vault"
CALLBACK = "/apps/callback"
MODERN, LEGACY = "2026-07-28", "2025-11-25"
MODERN_ERRORS = (-32020, -32021, -32022)
CLIENT = {"name": "SWARM", "version": "1.0.0"}
MAX_BYTES = 4 * 1024 * 1024
MAX_TOOLS = 200
MAX_SHOWN = 12000  # an approval shows everything that is sent, so nothing longer than this is
MAX_TEXT = 40000
SIGN_IN_SECONDS = 600
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_GITHUB_TOKEN = "https://github.com/settings/personal-access-tokens/new?" + urllib.parse.urlencode(
    {"name": "SWARM", "description": "Lets SWARM on my PC work with my repositories", "expires_in": 90, "contents": "write", "issues": "write", "pull_requests": "write", "actions": "read"})

# ways: "sign_in" opens the app's own page, "token" is pasted, "gh" uses the GitHub command line program.
CATALOGUE: dict[str, dict[str, Any]] = {
    "github": {"name": "GitHub", "url": "https://api.githubcopilot.com/mcp/", "home": "github.com", "ways": ("gh", "token"), "about": "Repositories, issues and pull requests.", "me": "get_me",
               "token_url": _GITHUB_TOKEN, "token_note": "The page is filled in for you. Choose the repositories SWARM may use, create the token and paste it here.",
               "words": r"github|pull[ -]?requests?|\bprs?\b|\brepos?\b|repositor(?:y|ies)|\bissues?\b"},
    "notion": {"name": "Notion", "url": "https://mcp.notion.com/mcp", "home": "notion.so", "ways": ("sign_in",), "about": "Pages, notes and databases.", "words": r"\bnotion\b", "word": True},
    "linear": {"name": "Linear", "url": "https://mcp.linear.app/mcp", "home": "linear.app", "ways": ("sign_in", "token"), "about": "Issues and projects.", "token_url": "https://linear.app/settings/account/security",
               "token_note": "Create a personal API key in Linear's settings and paste it here.", "words": r"\blinear\b", "word": True},
    "todoist": {"name": "Todoist", "url": "https://ai.todoist.net/mcp", "home": "todoist.com", "ways": ("sign_in",), "about": "Tasks and projects.", "words": r"todoist|to-?do list"},
    "supabase": {"name": "Supabase", "url": "https://mcp.supabase.com/mcp", "home": "supabase.com", "ways": ("sign_in",), "about": "Databases and backend projects.", "words": r"supabase"},
    "sentry": {"name": "Sentry", "url": "https://mcp.sentry.dev/mcp", "home": "sentry.io", "ways": ("sign_in",), "about": "Errors in your own apps.", "words": r"\bsentry\b", "word": True},
    "huggingface": {"name": "Hugging Face", "url": "https://huggingface.co/mcp", "home": "huggingface.co", "ways": ("token",), "about": "Models, datasets and papers.", "token_url": "https://huggingface.co/settings/tokens",
                    "token_note": "Create a token there. One that only reads is enough for searching.", "words": r"hugging ?face"},
}

_LOCK = threading.RLock()
_APP_LOCKS: dict[str, threading.RLock] = {}
_WAITING: dict[str, dict[str, Any]] = {}  # sign-ins under way, by their one-time state
_SESSIONS: dict[str, dict[str, str]] = {}  # app -> session of an older server


class AppError(RuntimeError):
    """The app said no, or could not be reached."""


class Unsure(AppError):
    """No answer came, so a change may or may not have been made."""


class SignIn(AppError):
    """The app wants a new sign-in."""

    def __init__(self, message: str, challenge: str = "") -> None:
        super().__init__(message)
        self.challenge = challenge


# ---------------------------------------------------------------- what is kept

def _load() -> dict[str, Any]:
    data = read_json(FILE, {})
    data = data if isinstance(data, dict) else {}
    return {"version": 1, "apps": data.get("apps") if isinstance(data.get("apps"), dict) else {}, "clients": data.get("clients") if isinstance(data.get("clients"), dict) else {}}


def _record(app: str) -> dict[str, Any] | None:
    return _load()["apps"].get(app)


def _keep(app: str, **fields: Any) -> dict[str, Any]:
    with _LOCK:
        data = _load()
        row = {**data["apps"].get(app, {}), **fields}
        data["apps"][app] = row
        atomic_write_json(FILE, data)
        return row


def _tokens(app: str) -> dict[str, Any]:
    try:
        held = json.loads(accounts.get_secret(app, VAULT_DIR) or "{}")
    except ValueError:
        return {}
    for k in ("access_token", "refresh_token"):
        register_secret(held.get(k))
    return held


def _store(name: str, value: dict[str, Any]) -> None:
    for k in ("access_token", "refresh_token", "client_secret"):
        register_secret(value.get(k))
    accounts._store_secret(name, json.dumps(value), VAULT_DIR)


def _lock(app: str) -> threading.RLock:
    with _LOCK:
        return _APP_LOCKS.setdefault(app, threading.RLock())


def _name(app: str) -> str:
    return CATALOGUE[app]["name"] if app in CATALOGUE else (_record(app) or {}).get("name") or app


# ----------------------------------------------------------------- addresses

def _local(url: str) -> bool:
    return urllib.parse.urlsplit(url).hostname in ("127.0.0.1", "localhost", "::1")


def check_url(raw: Any, *, local: bool = True) -> str:
    """https, or a program on this PC. Nothing that carries a sign-in."""
    url = str(raw or "").strip()
    try:
        at = urllib.parse.urlsplit(url)
        at.port
    except ValueError:
        raise ValueError("That is not a valid address.") from None
    if re.search(r"[\s\x00-\x1f\\]", url) or not at.hostname or at.username or at.password or at.fragment or len(url) > 500:
        raise ValueError("That is not a valid address.")
    if at.scheme != "https" and not (at.scheme == "http" and local and _local(url)):
        raise ValueError("The address must start with https://.")
    return url


def _origin(url: str) -> tuple[str, str, int]:
    at = urllib.parse.urlsplit(url)
    return at.scheme, (at.hostname or "").lower(), at.port or (443 if at.scheme == "https" else 80)


def _site(host: str | None) -> str:
    return ".".join((host or "").lower().rstrip(".").split(".")[-2:])


def _sites(app: str, url: str) -> set[str]:
    """The addresses that belong to an app."""
    return {_site(urllib.parse.urlsplit(url).hostname), *([CATALOGUE[app]["home"]] if app in CATALOGUE else [])}


# ---------------------------------------------------------------------- HTTP

def _http(url: str, *, data: bytes | None = None, headers: dict[str, str] | None = None, timeout: float = 20) -> tuple[int, Any, bytes]:
    """One request. It never follows a redirect, because a token must not reach another address."""
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "SWARM", **(headers or {})})
    try:
        with accounts._send(req, timeout) as resp:
            return resp.status, resp.headers, _body(resp, timeout)
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.headers, exc.read(65536)
    except (OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        raise Unsure(f"{urllib.parse.urlsplit(url).hostname} could not be reached: {redact(str(reason))[:160]}") from None


def _body(resp: Any, timeout: float) -> bytes:
    """Everything, or for a stream of events, everything up to the answer."""
    end, got, size = time.monotonic() + timeout, [], 0
    stream = "text/event-stream" in (resp.headers.get("Content-Type") or "")
    answered = False
    while True:
        part = resp.readline(65536) if stream else resp.read1(65536)
        if not part:
            break
        got.append(part)
        size += len(part)
        if size > MAX_BYTES:
            raise AppError("The app sent more than SWARM reads at once. Ask for less.")
        if time.monotonic() > end:
            raise Unsure("The app took too long.")
        if stream:
            answered = answered or bool(re.search(rb'"(?:result|error)"\s*:', part))
            if answered and not part.strip():
                if _message(b"".join(got), True, None) is not None:
                    break
                answered = False
    return b"".join(got)


def _message(raw: bytes, stream: bool, wanted: int | None) -> dict[str, Any] | None:
    """The answer in a JSON body or a stream of events. Notices on the way are skipped."""
    texts = [raw.decode("utf-8", "replace")]
    if stream:
        texts = ["\n".join(line[5:].removeprefix(" ") for line in event.split("\n") if line.startswith("data:")) for event in texts[0].replace("\r\n", "\n").split("\n\n")]
    for text in texts:
        try:
            obj = json.loads(text) if text.strip() else None
        except ValueError:
            continue
        if isinstance(obj, dict) and ("result" in obj or "error" in obj) and (wanted is None or obj.get("id") in (wanted, None)):
            return obj
    return None


def _get_json(url: str) -> dict[str, Any] | None:
    status, _, raw = _http(url, headers={"Accept": "application/json"})
    if status != 200:
        return None
    try:
        obj = json.loads(raw)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


# ----------------------------------------------------------------------- MCP

def _head(value: Any) -> str:
    """A value as it may stand in a header."""
    text = str(value).lower() if isinstance(value, bool) else str(value)
    if re.fullmatch(r"[\x21-\x7e](?:[\x20-\x7e]*[\x21-\x7e])?|", text) and not (text.startswith("=?base64?") and text.endswith("?=")):
        return text
    return f"=?base64?{base64.b64encode(text.encode()).decode()}?="


def _mirrored(schema: Any, args: Any) -> dict[str, str]:
    """Arguments that the tool wants repeated in headers."""
    out: dict[str, str] = {}
    for key, prop in ((schema or {}).get("properties") or {}).items() if isinstance(schema, dict) else ():
        value = args.get(key) if isinstance(args, dict) else None
        if not isinstance(prop, dict) or value is None:
            continue
        if isinstance(prop.get("x-mcp-header"), str) and isinstance(value, (str, int, bool)):
            out[f"Mcp-Param-{prop['x-mcp-header']}"] = _head(value)
        elif isinstance(value, dict):
            out.update(_mirrored(prop, value))
    return out


def _headers_fit(schema: Any, inside: bool = True, seen: set[str] | None = None) -> bool:
    """A tool whose header wishes break the rules is left out, as the protocol asks."""
    seen = set() if seen is None else seen
    if isinstance(schema, list):
        return all(_headers_fit(x, False, seen) for x in schema)
    if not isinstance(schema, dict):
        return True
    if "x-mcp-header" in schema:
        name = schema["x-mcp-header"]
        if not inside or not isinstance(name, str) or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name) or name.lower() in seen or schema.get("type") not in ("string", "integer", "boolean"):
            return False
        seen.add(name.lower())
    for key, value in schema.items():
        if key == "properties" and isinstance(value, dict):
            if not all(_headers_fit(v, inside, seen) for v in value.values()):
                return False
        elif isinstance(value, (dict, list)) and not _headers_fit(value, False, seen):
            return False
    return True


def _post(url: str, token: str | None, body: dict[str, Any], headers: dict[str, str], timeout: float) -> tuple[int, Any, dict[str, Any] | None]:
    head = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **headers}
    if token:
        head["Authorization"] = f"Bearer {token}"
    status, got, raw = _http(url, data=json.dumps(body).encode(), headers=head, timeout=timeout)
    return status, got, _message(raw, "text/event-stream" in (got.get("Content-Type") or ""), body.get("id"))


def _hello(app: str, url: str, token: str | None, version: str) -> None:
    """Open a session with a server of an older version."""
    status, head, answer = _post(url, token, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": version, "capabilities": {}, "clientInfo": CLIENT}}, {}, 20)
    _refused(status, head)
    if status != 200 or not answer or not isinstance(answer.get("result"), dict):
        raise AppError(f"The address does not answer like an app that SWARM can use (HTTP {status}).")
    session = {"MCP-Protocol-Version": str(answer["result"].get("protocolVersion") or version)}
    if head.get("Mcp-Session-Id"):
        session["Mcp-Session-Id"] = head["Mcp-Session-Id"]
    _post(url, token, {"jsonrpc": "2.0", "method": "notifications/initialized"}, session, 20)
    _SESSIONS[app] = session


def _refused(status: int, head: Any) -> None:
    if status == 401:
        raise SignIn("The sign-in is no longer valid.", head.get("WWW-Authenticate") or "")
    if status == 403:
        raise AppError("The app does not allow that with this sign-in.")
    if status == 429:
        raise AppError("The app asks SWARM to wait before the next request.")


def _rpc(app: str, url: str, token: str | None, method: str, params: dict[str, Any], *, schema: Any = None, extra: dict[str, str] | None = None, timeout: float = 45) -> dict[str, Any]:
    """One request, in the current form or in the one of older servers, whichever this server speaks."""
    for again in (False, True):
        old = app in _SESSIONS
        number = secrets.randbelow(2 ** 31) + 2
        if old:
            body, head = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}, dict(_SESSIONS[app])
        else:
            meta = {"io.modelcontextprotocol/protocolVersion": MODERN, "io.modelcontextprotocol/clientInfo": CLIENT, "io.modelcontextprotocol/clientCapabilities": {}}
            body = {"jsonrpc": "2.0", "id": number, "method": method, "params": {**params, "_meta": meta}}
            head = {"MCP-Protocol-Version": MODERN, "Mcp-Method": method, **({"Mcp-Name": _head(params["name"])} if "name" in params else {}), **_mirrored(schema, params.get("arguments"))}
        status, got, answer = _post(url, token, body, {**(extra or {}), **head}, timeout)
        _refused(status, got)
        error = (answer or {}).get("error")
        if not isinstance(error, dict):
            error = None
        if status == 200 and answer and isinstance(answer.get("result"), dict):
            return answer["result"]
        code = (error or {}).get("code")
        if not again and old and status == 404:  # the session ended
            _hello(app, url, token, LEGACY)
            continue
        if not again and not old and (code == -32022 or code not in MODERN_ERRORS and (400 <= status < 500 or status == 200 and method == "tools/list")):
            _hello(app, url, token, LEGACY)
            continue
        if error:
            raise AppError(redact(str(error.get("message") or "The app reported an error."))[:600])
        raise AppError(f"The app did not answer as expected (HTTP {status}).")
    raise AppError("The app did not answer as expected.")


# --------------------------------------------------------------------- signing in

def _challenge(header: str, key: str) -> str | None:
    found = re.search(rf'(?i)(?:^|[\s,]){key}\s*=\s*(?:"([^"]*)"|([^\s,]+))', header)
    return (found[1] if found[1] is not None else found[2]) if found else None


def _where(url: str, challenge: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """What the app says about itself, and its sign-in service. Both are checked before they are used."""
    at, local = urllib.parse.urlsplit(url), _local(url)
    root = f"{at.scheme}://{at.netloc}"
    named = _challenge(challenge, "resource_metadata")
    places = [named] if named else [f"{root}/.well-known/oauth-protected-resource{at.path.rstrip('/')}", f"{root}/.well-known/oauth-protected-resource"]
    about = None
    for place in dict.fromkeys(places):
        about = _get_json(check_url(place, local=local))
        if about:
            break
    if not about:
        raise AppError("This app does not say where to sign in. If it gives you a token, use that instead.")
    resource = str(about.get("resource") or "")
    if _origin(resource) != _origin(url) or not (at.path.rstrip("/") + "/").startswith(urllib.parse.urlsplit(resource).path.rstrip("/") + "/"):
        raise AppError("The sign-in information belongs to another address, so SWARM did not use it.")
    servers = about.get("authorization_servers")
    issuer = check_url(servers[0] if isinstance(servers, list) and servers else "", local=local)
    on = urllib.parse.urlsplit(issuer)
    base, path = f"{on.scheme}://{on.netloc}", on.path.rstrip("/")
    for place in ([f"{base}/.well-known/oauth-authorization-server{path}", f"{base}/.well-known/openid-configuration{path}", f"{base}{path}/.well-known/openid-configuration"] if path
                  else [f"{base}/.well-known/oauth-authorization-server", f"{base}/.well-known/openid-configuration"]):
        meta = _get_json(place)
        if meta and str(meta.get("issuer") or "").rstrip("/") == issuer.rstrip("/"):
            for key in ("authorization_endpoint", "token_endpoint"):
                check_url(meta.get(key), local=local)
            if "S256" not in (meta.get("code_challenge_methods_supported") or []):
                raise AppError("This app's sign-in lacks a protection that SWARM needs.")
            return about, meta
    raise AppError("The sign-in service of this app could not be verified.")


def _client(meta: dict[str, Any], redirect: str, local: bool) -> dict[str, Any]:
    """SWARM introduces itself to the sign-in service once, and remembers the answer for that service alone."""
    name = "client-" + hashlib.sha256(f"{meta['issuer']}|{redirect}".encode()).hexdigest()[:24]
    known = _load()["clients"].get(name)
    if known and known.get("issuer") == meta["issuer"]:
        try:
            held = json.loads(accounts.get_secret(name, VAULT_DIR) or "{}")
        except ValueError:
            held = {}
        if held.get("client_id") and not (held.get("client_secret_expires_at") and held["client_secret_expires_at"] < time.time()):
            register_secret(held.get("client_secret"))
            return held
    if not meta.get("registration_endpoint"):
        raise AppError("This app only accepts programs it knows, and SWARM is not one of them yet.")
    status, _, raw = _http(check_url(meta["registration_endpoint"], local=local), headers={"Content-Type": "application/json", "Accept": "application/json"}, data=json.dumps({
        "client_name": "SWARM", "redirect_uris": [redirect], "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"], "token_endpoint_auth_method": "none", "application_type": "native"}).encode())
    try:
        made = json.loads(raw)
    except ValueError:
        made = None
    if status not in (200, 201) or not isinstance(made, dict) or not isinstance(made.get("client_id"), str):
        raise AppError("The app did not accept SWARM for a sign-in." + (f" It said: {redact(str(made.get('error_description') or made.get('error')))[:200]}" if isinstance(made, dict) and made.get("error") else ""))
    held = {k: made.get(k) for k in ("client_id", "client_secret", "client_secret_expires_at", "token_endpoint_auth_method")}
    _store(name, held)
    with _LOCK:
        data = _load()
        data["clients"][name] = {"issuer": meta["issuer"], "redirect": redirect, "at": iso_now()}
        atomic_write_json(FILE, data)
    return held


def _ask_token(endpoint: str, client: dict[str, Any], fields: dict[str, str]) -> dict[str, Any]:
    head = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
    form = {**fields, "client_id": client["client_id"]}
    if client.get("client_secret"):
        if client.get("token_endpoint_auth_method") == "client_secret_post":
            form["client_secret"] = client["client_secret"]
        else:
            pair = ":".join(urllib.parse.quote(client[k], safe="") for k in ("client_id", "client_secret"))
            head["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
    status, _, raw = _http(endpoint, data=urllib.parse.urlencode(form).encode(), headers=head)
    try:
        got = json.loads(raw)
    except ValueError:
        got = None
    if isinstance(got, dict):
        for k in ("access_token", "refresh_token"):
            register_secret(got.get(k) if isinstance(got.get(k), str) else None)
    if status == 200 and isinstance(got, dict) and isinstance(got.get("access_token"), str) and str(got.get("token_type") or "bearer").lower() == "bearer":
        return got
    if isinstance(got, dict) and got.get("error") in ("invalid_grant", "invalid_client"):
        raise SignIn("The sign-in has ended.")
    raise AppError(f"The sign-in service did not answer as expected (HTTP {status}).")


def _begin(app: str, name: str, url: str, redirect: str) -> str:
    """Prepare a sign-in and return the page the owner opens."""
    try:
        _SESSIONS.pop(app, None)
        _rpc(app, url, None, "tools/list", {})
        challenge = ""
    except SignIn as exc:
        challenge = exc.challenge
    except AppError:
        challenge = ""  # some servers answer an unknown caller with another error
    about, meta = _where(url, challenge)
    service = _site(urllib.parse.urlsplit(meta["issuer"]).hostname)
    owner = next((k for k, v in CATALOGUE.items() if service in _sites(k, v["url"])), None)
    if owner and owner != app and service not in _sites(app, url):  # it would get a sign-in that opens the other app
        raise AppError(f"This address wants you to sign in at {_name(owner)}, but it does not belong to {_name(owner)}. SWARM did not go on.")
    client = _client(meta, redirect, _local(url))
    scopes = _challenge(challenge, "scope") or " ".join(s for s in about.get("scopes_supported") or [] if isinstance(s, str))
    if scopes and "offline_access" in (meta.get("scopes_supported") or []) and "offline_access" not in scopes.split():
        scopes += " offline_access"
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    ask = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect, "state": state, "resource": about["resource"],
           "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(), "code_challenge_method": "S256", **({"scope": scopes} if scopes else {})}
    page = meta["authorization_endpoint"] + ("&" if "?" in meta["authorization_endpoint"] else "?") + urllib.parse.urlencode(ask)
    with _LOCK:
        for old in [s for s, w in _WAITING.items() if w["app"] == app or time.monotonic() > w["until"]]:
            del _WAITING[old]
        _WAITING[state] = {"app": app, "name": name, "url": url, "page": page, "verifier": verifier, "client": client, "redirect": redirect, "resource": about["resource"], "issuer": meta["issuer"],
                           "iss_sent": meta.get("authorization_response_iss_parameter_supported") is True, "token_endpoint": meta["token_endpoint"], "revocation_endpoint": meta.get("revocation_endpoint"), "until": time.monotonic() + SIGN_IN_SECONDS}
    return page


def came_back(query: dict[str, list[str]]) -> dict[str, Any]:
    """The browser returned from the app's page. Only an answer to a sign-in that was started here counts, once."""
    one = lambda k: (query.get(k) or [""])[0]  # noqa: E731
    with _LOCK:
        wait = _WAITING.pop(one("state"), None)
    if not wait or time.monotonic() > wait["until"]:
        raise ValueError("This sign-in is out of date. Go back to SWARM and press Connect again.")
    if one("iss") != wait["issuer"] if one("iss") else wait["iss_sent"]:
        raise ValueError("The answer did not come from the service you signed in to, so nothing was connected.")
    if one("error") or not one("code"):
        raise ValueError(f"{wait['name']} was not connected, because the sign-in was not finished.")
    got = _ask_token(wait["token_endpoint"], wait["client"], {"grant_type": "authorization_code", "code": one("code"), "redirect_uri": wait["redirect"], "code_verifier": wait["verifier"], "resource": wait["resource"]})
    held = {**_grant(got, {}), "client": wait["client"], "token_endpoint": wait["token_endpoint"], "revocation_endpoint": wait["revocation_endpoint"], "resource": wait["resource"]}
    return _connected(wait["app"], wait["name"], wait["url"], "sign_in", held)


def _grant(got: dict[str, Any], before: dict[str, Any]) -> dict[str, Any]:
    lasts = got.get("expires_in")
    return {**before, "access_token": got["access_token"], "refresh_token": got.get("refresh_token") or before.get("refresh_token"),
            "expires": time.time() + float(lasts) if isinstance(lasts, (int, float)) or isinstance(lasts, str) and lasts.isdigit() else None}


def _token(app: str, *, renew: str | None = None) -> str | None:
    """The token to use now. renew: this one was refused. One renewal at a time, because each may end the one before."""
    row = _record(app) or {}
    if row.get("way") == "gh":
        return _gh_token()
    with _lock(app):
        held = _tokens(app)
        now = held.get("access_token")
        if not now and row.get("way") != "none":
            raise SignIn("The sign-in could not be read on this PC.")
        late = held.get("expires") and held["expires"] < time.time() + 60
        if not late and (renew is None or renew != now):
            return now
        if not held.get("refresh_token") or not held.get("client"):
            raise SignIn("The sign-in has ended.")
        got = _ask_token(held["token_endpoint"], held["client"], {"grant_type": "refresh_token", "refresh_token": held["refresh_token"], "resource": held["resource"]})
        held = _grant(got, held)
        _store(app, held)
        return held["access_token"]


def _gh() -> str | None:
    """The GitHub program. Windows also looks in the current folder, and one that lies in SWARM's own folder is not trusted."""
    program = shutil.which("gh")
    return program if program and ROOT not in Path(program).resolve().parents else None


def _gh_token() -> str:
    """Asked for at each use and never kept. It stays with the GitHub program."""
    program = _gh()
    if not program:
        raise SignIn("The GitHub command line program is not on this PC any more.")
    try:
        done = subprocess.run([program, "auth", "token", "--hostname", "github.com"], capture_output=True, text=True, timeout=15, env=scrubbed_env(), creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        raise SignIn("The GitHub command line program did not answer.") from None
    token = done.stdout.strip()
    if done.returncode or not re.fullmatch(r"[\x21-\x7e]{20,400}", token):
        raise SignIn("The GitHub command line program is not signed in. Run gh auth login in a terminal first.")
    register_secret(token)
    return token


# ------------------------------------------------------------ connect and disconnect

def _ask(app: str, method: str, params: dict[str, Any], **more: Any) -> dict[str, Any]:
    """A request with the sign-in of this app, renewed once if it is refused."""
    row = _record(app)
    if not row:
        raise AppError(f"{_name(app)} is not connected.")
    extra = {"X-MCP-Readonly": "true"} if app == "github" and row.get("look_only") else None
    try:
        token = _token(app)
        if row.get("older") and app not in _SESSIONS:
            _hello(app, row["url"], token, LEGACY)
        try:
            return _rpc(app, row["url"], token, method, params, extra=extra, **more)
        except SignIn:
            if row.get("way") != "sign_in":
                raise
            return _rpc(app, row["url"], _token(app, renew=token), method, params, extra=extra, **more)
    except SignIn as exc:
        _keep(app, state="signed_out", error=str(exc))
        raise AppError(f"{_name(app)}: {exc} Connect it again under Apps.") from None


def _learn(app: str) -> list[dict[str, Any]]:
    """The tools this app offers, with what the rules need to know about each."""
    out, cursor, seen = [], None, set()
    while len(out) < MAX_TOOLS:
        got = _ask(app, "tools/list", {"cursor": cursor} if cursor else {})
        for t in got.get("tools") or []:
            schema = t.get("inputSchema") if isinstance(t, dict) else None
            if not isinstance(schema, dict) or not isinstance(schema.get("properties") or {}, dict) or not isinstance(schema.get("required") or [], list) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", str(t.get("name"))) or len(json.dumps(schema)) > 60000 or not _headers_fit(schema):
                continue
            hints = t.get("annotations") if isinstance(t.get("annotations"), dict) else {}
            out.append({"name": t["name"], "about": redact(re.sub(r"\s+", " ", str(t.get("description") or t.get("title") or "")))[:300], "schema": schema,
                        "reads": hints.get("readOnlyHint") is True, "destroys": hints.get("readOnlyHint") is not True and hints.get("destructiveHint") is True})
        cursor = got.get("nextCursor")
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            break
        seen.add(cursor)
    _keep(app, tools=out[:MAX_TOOLS], state="connected", error=None, checked_at=iso_now(), older=app in _SESSIONS)
    return out


def _connected(app: str, name: str, url: str, way: str, held: dict[str, Any] | None) -> dict[str, Any]:
    """Keep the sign-in and try it at once. What does not work is not kept, and an older sign-in stays then."""
    with _lock(app):
        before, old = _record(app), accounts.get_secret(app, VAULT_DIR)
        _SESSIONS.pop(app, None)
        if held:
            _store(app, held)
        _keep(app, name=name, url=url, way=way, state="connected", error=None, who=None, older=False, connected_at=iso_now(), look_only=bool((before or {}).get("look_only")), free_reads=bool((before or {}).get("free_reads")))
        try:
            tools = _learn(app)
            if not tools:
                raise AppError(f"{name} answered, but offers nothing that SWARM can use.")
        except AppError as exc:
            _SESSIONS.pop(app, None)
            if before:
                if old:
                    accounts._store_secret(app, old, VAULT_DIR)
                else:
                    (VAULT_DIR / f"{app}.bin").unlink(missing_ok=True)
                with _LOCK:
                    data = _load()
                    data["apps"][app] = before
                    atomic_write_json(FILE, data)
            else:
                _forget(app)
            raise RuntimeError(re.sub(r" Connect it again under Apps\.$", "", str(exc))) from None
        me = CATALOGUE.get(app, {}).get("me")
        if me and any(t["name"] == me and t["reads"] for t in tools):
            try:
                who = json.loads(_said(_ask(app, "tools/call", {"name": me, "arguments": {}}))).get("login")
                _keep(app, who=str(who)[:80] if who else None)
            except (AppError, ValueError, AttributeError):
                pass
    return shown(app)


def connect(body: dict[str, Any], redirect: str) -> dict[str, Any]:
    """{"app"} connects it, or {"sign_in": page} when the owner has to sign in at the app first."""
    app, way, token = str(body.get("id") or ""), str(body.get("way") or ""), str(body.get("token") or "").strip()
    if app:
        if app in CATALOGUE:
            info = CATALOGUE[app]
            name, url, ways = info["name"], info["url"], info["ways"]
        else:
            row = _record(app)
            if not row:
                raise KeyError("That app is not in the list.")
            name, url, ways = row["name"], row["url"], ("sign_in", "token", "none")
    else:
        url, name = check_url(body.get("url")), re.sub(r"\s+", " ", redact(str(body.get("name") or ""))).strip()[:40]
        app = "own-" + hashlib.sha256(url.encode()).hexdigest()[:12]
        name, ways = name or (urllib.parse.urlsplit(url).hostname or "App"), ("sign_in", "token", "none")
        if name.lower() in {v["name"].lower() for v in CATALOGUE.values()}:
            raise ValueError("Give it another name, so that it is not mistaken for the app in the list.")
        if any(r["name"].lower() == name.lower() and k != app for k, r in _load()["apps"].items()):
            raise ValueError("Another app already has that name.")
    if way not in ways:
        raise ValueError(f"{name} cannot be connected that way.")
    if way == "sign_in":
        return {"sign_in": _begin(app, name, url, redirect), "id": app}
    if way == "token":
        if not re.fullmatch(r"[\x21-\x7e]{8,4096}", token):
            raise ValueError("Paste the whole token, without spaces.")
        register_secret(token)
        return {"app": _connected(app, name, url, way, {"access_token": token})}
    if way == "gh":
        _gh_token()
    return {"app": _connected(app, name, url, way, None)}


def _forget(app: str) -> None:
    with _LOCK:
        data = _load()
        data["apps"].pop(app, None)
        atomic_write_json(FILE, data)
    (VAULT_DIR / f"{app}.bin").unlink(missing_ok=True)
    _SESSIONS.pop(app, None)


def disconnect(app: str) -> dict[str, Any]:
    """Delete the sign-in here, and end it at the app where the app offers that."""
    if not _record(app):
        raise KeyError("That app is not connected.")
    with _lock(app):
        held, ended = _tokens(app), False
        if held.get("revocation_endpoint") and held.get("client"):
            try:
                form = {"token": held.get("refresh_token") or held["access_token"], "client_id": held["client"]["client_id"], **({"client_secret": held["client"]["client_secret"]} if held["client"].get("client_secret") else {})}
                ended = _http(check_url(held["revocation_endpoint"], local=_local(held["token_endpoint"])), data=urllib.parse.urlencode(form).encode(), headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=8)[0] == 200
            except (AppError, ValueError):
                pass
        _forget(app)
    return {"removed": True, "ended": ended}


def update(app: str, body: dict[str, Any]) -> dict[str, Any]:
    if not _record(app):
        raise KeyError("That app is not connected.")
    fields = {k: body[k] for k in ("look_only", "free_reads") if isinstance(body.get(k), bool)}
    if app in CATALOGUE:
        fields.pop("free_reads", None)  # its reading is allowed already
    if fields:
        _keep(app, **fields)
    return shown(app)


def test(app: str) -> dict[str, Any]:
    if not _record(app):
        raise KeyError("That app is not connected.")
    try:
        tools = _learn(app)
    except AppError as exc:
        _keep(app, error=str(exc)[:300])
        raise
    return {"ok": True, "message": f"{_name(app)} answered. It offers {len(tools)} actions."}


# ------------------------------------------------------------------ what is shown

def shown(app: str) -> dict[str, Any]:
    info, row = CATALOGUE.get(app), _record(app)
    tools = (row or {}).get("tools") or []
    with _LOCK:
        wait = next((w for w in _WAITING.values() if w["app"] == app and time.monotonic() < w["until"]), None)
    out = {"id": app, "name": _name(app) if info or row else wait["name"] if wait else app, "about": info["about"] if info else (row or wait or {}).get("url"), "own": not info,
           "ways": [w for w in (info["ways"] if info else ("sign_in", "token", "none")) if w != "gh" or _gh()],
           "token_url": (info or {}).get("token_url"), "token_note": (info or {}).get("token_note"),
           "state": row["state"] if row else "off", "sign_in": wait["page"] if wait else None}
    if row:
        out |= {"way": row["way"], "who": row.get("who"), "error": row.get("error"), "look_only": bool(row.get("look_only")), "free_reads": bool(row.get("free_reads")) or bool(info), "connected_at": row.get("connected_at"),
                "reads": [t["name"] for t in tools if t["reads"]], "changes": [t["name"] for t in tools if not t["reads"]]}
    return out


def payload() -> dict[str, Any]:
    with _LOCK:
        begun = [w["app"] for w in _WAITING.values() if time.monotonic() < w["until"]]
    own = [k for k in dict.fromkeys((*_load()["apps"], *begun)) if k not in CATALOGUE]
    return {"apps": [shown(k) for k in (*CATALOGUE, *own)]}


def pull_request(ws: Path, base: str = "main") -> dict[str, Any]:
    """The draft of the Git page, sent through the GitHub connection. The owner sees it in full and allows it first."""
    import auto_swarm_git as git
    import auto_swarm_operator as desktop
    if "github" not in ready():
        raise RuntimeError("Connect GitHub under Apps first.")
    draft = git.pull_request(ws, base)
    if not draft["pushed"]:
        raise RuntimeError("Push the branch first.")
    repo = next((r["github"] for r in git.overview(ws)["remotes"] if r["name"] == "origin" and r["github"]), None)
    if not repo:
        raise RuntimeError("This project is not connected to GitHub.")
    owner, name = repo.split("/")[-2:]
    params = {"app": "github", "tool": "create_pull_request", "since": (_record("github") or {}).get("connected_at"),
              "args": {"owner": owner, "repo": name, "title": draft["title"], "head": draft["branch"], "base": draft["base"], "body": draft["body"]}}
    got = desktop.OPERATOR.request("app_action", params, requester={"role": "owner"}, always_ask=True)
    if got["status"] != "needs_approval":
        raise RuntimeError(got.get("error") or "GitHub did not take it.")
    return {"approval": got["id"]}


# ------------------------------------------------------------------ for the lead

def ready() -> list[str]:
    return [k for k, r in _load()["apps"].items() if r.get("state") == "connected" and r.get("tools")]


def find(wanted: Any) -> str | None:
    low = str(wanted or "").strip().lower()
    return next((k for k in (*CATALOGUE, *_load()["apps"]) if low in (k, _name(k).lower())), None)


def meant(text: str) -> list[str]:
    """The apps a message is about: by any usual word when connected, otherwise only by name."""
    on, out = ready(), []
    for k in dict.fromkeys((*on, *CATALOGUE)):
        info = CATALOGUE.get(k, {})
        if k in on and info:
            hit = re.search(info["words"], text, re.I)
        else:  # "linear" and "notion" are also words, so an app that is not connected is meant only with its capital letter
            hit = re.search(rf"(?<!\w){re.escape(_name(k))}(?!\w)", text, 0 if info.get("word") else re.I)
        if hit:
            out.append(k)
    return out


def _kind(prop: Any) -> str:
    if not isinstance(prop, dict):
        return "any"
    if isinstance(prop.get("enum"), list):
        return "|".join(str(x) for x in prop["enum"][:12])
    kind = prop.get("type")
    kind = next((k for k in kind if k != "null"), "any") if isinstance(kind, list) else kind or "any"
    if kind == "array":
        return f"[{_kind(prop.get('items'))}]"
    if kind == "object" and isinstance(prop.get("properties"), dict):
        return "{" + ", ".join(f"{k}: {_kind(v)}" for k, v in list(prop["properties"].items())[:12]) + "}"
    return str(kind)


def signature(tool: dict[str, Any]) -> str:
    props, must = tool["schema"].get("properties") or {}, tool["schema"].get("required") or []
    args = ", ".join(f"{k}{'' if k in must else '?'}: {_kind(v)}" for k, v in sorted(props.items(), key=lambda x: x[0] not in must))
    return f"{tool['name']}({args})"


def offers(app: str, room: int = 14000) -> str:
    """What the lead may ask this app for."""
    row = _record(app) or {}
    lines, left = [], []
    for t in sorted(row.get("tools") or [], key=lambda t: not t["reads"]):
        if row.get("look_only") and not t["reads"]:
            continue
        line = f"- {signature(t)}{'' if t['reads'] else ' [change]'} {t['about'][:110]}"
        if len(line) <= room:
            room -= len(line)
            lines.append(line)
        else:
            left.append(t["name"])
    only = ' (only looking is allowed: the owner turned on "Only look, never change" for it. If they ask for a change, say that this switch on the Apps page stops it and that they can turn it off there)' if row.get("look_only") else ""
    return f"{_name(app)}{only}:\n" + "\n".join(lines) + (f"\nAlso: {', '.join(left)}" if left else "")


def prompt(text: str, room: int = 14000) -> str:
    """The part about apps in what the lead is told. Without a connected app and without a word about one, there is none."""
    on, about = ready(), meant(text)
    if not on and not about:
        return ""
    now = [k for k in about if k in on]
    lines = [f"CONNECTED APPS: {', '.join(_name(k) for k in on) or 'none'}."]
    if on:
        lines.append('To use one, reply with "do":"app". A "?" means that the argument may be left out. You then see what the app answered. A tool marked [change] waits until the owner allows it.')
        lines += [offers(k, room // len(now)) for k in now]
        if len(now) < len(on):
            lines.append(f'To see what {", ".join(_name(k) for k in on if k not in now)} can do, use "do":"app" with "app" and no "tool".')
    off = [_name(k) for k in about if k not in on]
    if off:
        lines.append(f'Not connected: {", ".join(off)}. If the owner wants something from their own account there, use "do":"app" with its name, and SWARM offers to connect it. You cannot see anything in it now. A public page there is a web page like any other.')
    return "\n\n" + "\n".join(lines)


# ------------------------------------------------------------- one use, for the operator

def _tool(params: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]:
    app = find(params.get("app"))
    row = _record(app) if app else None
    if not row or not app:
        raise ValueError("That app is not connected.")
    if params.get("since") and params["since"] != row.get("connected_at"):
        raise ValueError(f"{row['name']} was connected again after this was asked, maybe with another account. Ask again.")
    tool = next((t for t in row.get("tools") or [] if t["name"] == params.get("tool")), None)
    if not tool:
        raise ValueError(f"{row['name']} has no action with that name.")
    args = params.get("args") if params.get("args") is not None else {}
    if not isinstance(args, dict):
        raise ValueError('"args" must be an object.')
    _fits(tool, args)
    return app, row, tool, args


_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def _fits(tool: dict[str, Any], args: dict[str, Any]) -> None:
    schema, props = tool["schema"], tool["schema"].get("properties") or {}
    missing = [k for k in schema.get("required") or [] if k not in args]
    extra = [k for k in args if k not in props] if props and not isinstance(schema.get("additionalProperties"), dict) and schema.get("additionalProperties") is not True else []
    wrong = []
    for k, v in args.items():
        prop = props.get(k)
        kind = prop.get("type") if isinstance(prop, dict) else None
        if isinstance(kind, str) and kind in _TYPES and (not isinstance(v, _TYPES[kind]) or kind in ("integer", "number") and isinstance(v, bool)):
            wrong.append(k)
        elif isinstance(prop, dict) and isinstance(prop.get("enum"), list) and v not in prop["enum"]:
            wrong.append(k)
    if missing or extra or wrong:
        raise ValueError(" ".join(x for x in (missing and f"Missing: {', '.join(missing)}.", extra and f"Unknown: {', '.join(extra)[:200]}.", wrong and f"Wrong kind of value: {', '.join(wrong)}.") if x) + f" It is used like this: {signature(tool)}")


def _visible(text: str) -> str:
    """Characters that cannot be seen, or that turn the direction of the text, are written out."""
    return "".join(c if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cn", "Zl", "Zp") else f"\\u{ord(c):04x}" for c in text)


def preview(params: dict[str, Any]) -> str:
    """Everything that would be sent, in full: this is what the owner approves."""
    args = params.get("args") if isinstance(params.get("args"), dict) else {}
    rows = []
    for k, v in args.items():
        text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, indent=2 if isinstance(v, (dict, list)) else None)
        k = k.replace("\n", "\\n")
        rows.append(f"{k}:\n  " + text.replace("\n", "\n  ") if "\n" in text else f"{k}: {text}")
    return _visible("\n".join([f"{_name(find(params.get('app')) or str(params.get('app'))[:40])}: {str(params.get('tool'))[:128].replace('_', ' ')}", *rows]))


def level(params: dict[str, Any]) -> tuple[int, str]:
    from auto_swarm_operator import Refused  # it asks this module back
    app, row, tool, args = _tool(params)
    raw = json.dumps(args, ensure_ascii=False)
    if redact(raw) != raw:
        raise Refused("That holds something that looks like a key or a password, so it is not sent to an app.")
    if len(preview(params)) > MAX_SHOWN:
        raise ValueError("That is too long to show to the owner in full. Send less at once.")
    if tool["reads"]:
        if app in CATALOGUE or row.get("free_reads"):
            return 1, f"Reads from {row['name']}"
        return 2, f"Reads from {row['name']}, an app that you added yourself"
    if row.get("look_only"):
        raise Refused(f"\"Only look, never change\" is turned on for {row['name']}. The owner can turn it off on the Apps page.")
    return (3, f"{row['name']} says that this can delete or overwrite something") if tool["destroys"] else (2, f"Changes something in {row['name']}")


def _said(result: dict[str, Any]) -> str:
    parts = []
    for c in result.get("content") or []:
        if not isinstance(c, dict):
            continue
        held = c.get("resource") if isinstance(c.get("resource"), dict) else {}
        parts.append(str(c.get("text") or held.get("text") or "") if c.get("type") in ("text", "resource") else f"{c.get('name') or 'File'}: {c.get('uri')}" if c.get("type") == "resource_link" else f"({c.get('type')} left out)")
    return "\n".join(p for p in parts if p) or (json.dumps(result["structuredContent"], ensure_ascii=False) if result.get("structuredContent") is not None else "")


def use(params: dict[str, Any]) -> dict[str, Any]:
    app, row, tool, args = _tool(params)
    try:
        result = _ask(app, "tools/call", {"name": tool["name"], "arguments": args}, schema=tool["schema"], timeout=60)
    except Unsure as exc:
        raise exc if tool["reads"] else AppError(f"{exc} It is not certain whether this was done. Look in {row['name']} before you try again.") from None
    if result.get("resultType") == "input_required":
        raise AppError(f"{row['name']} asks for more, which SWARM cannot answer yet. Do this step in {row['name']} itself.")
    said = redact(_said(result))
    if result.get("isError"):
        raise AppError(said[:600] or f"{row['name']} could not do that.")
    ours = _sites(app, row["url"])  # an answer may repeat a text by someone else, so only a link into the app itself is offered
    link = None if tool["reads"] else next((x for x in re.findall(r"https://(?!api\.)[^\s\"'<>\\)\]]+", said) if _site(re.split(r"[/?#:@]", x[8:])[0]) in ours and "@" not in x.split("/")[2]), None)
    return {"app": row["name"], "changed": not tool["reads"], "text": said[:MAX_TEXT] + ("\n(The rest was left out.)" if len(said) > MAX_TEXT else ""), "link": link.rstrip(".,;") if link else None}
