"""Policy-bounded account broker. Adapters are trusted code, never model commands."""
from contextlib import closing
from dataclasses import dataclass
import json
import re
from typing import Protocol

from . import bridge, continuity, store
from .paths import ROOT

ALIAS = re.compile(r"[a-zA-Z0-9_-]{1,64}\Z")
REASONS = {"owner-request", "connectivity-failure", "degraded"}


class AccountAdapter(Protocol):
    def inspect(self, alias: str) -> bool: ...
    def switch_allowed(self, source: str, target: str, reason: str) -> bool: ...
    def activate(self, alias: str) -> None: ...
    def verify(self, alias: str) -> bool: ...


@dataclass(frozen=True)
class Profile:
    alias: str
    provider: str
    authorized: bool = False
    terms_allow_switch: bool = False


class Broker:
    def __init__(self, profiles=(), adapters=None):
        profiles = tuple(profiles)
        self.profiles = {p.alias: p for p in profiles}
        self.adapters = dict(adapters or {})
        if any(not ALIAS.fullmatch(p.alias) or not ALIAS.fullmatch(p.provider) for p in profiles):
            raise ValueError("Invalid account alias.")

    def _audit(self, event):
        with closing(continuity.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS account_events (id INTEGER PRIMARY KEY, at TEXT NOT NULL, body TEXT NOT NULL)")
            db.execute("INSERT INTO account_events(at,body) VALUES (?,?)", (store.now(), continuity.encode(event)))

    def inspect(self):
        result = []
        for p in self.profiles.values():
            adapter = self.adapters.get(p.provider)
            available = None
            if adapter and p.authorized:
                try:
                    available = bool(adapter.inspect(p.alias))
                except Exception:
                    pass
            result.append({"alias": p.alias, "provider": p.provider, "authorized": p.authorized,
                           "terms_allow_switch": p.terms_allow_switch, "available": available,
                           "adapter_configured": adapter is not None})
        return result

    def validate(self, source, target, reason):
        if not isinstance(reason, str) or reason not in REASONS:
            raise PermissionError("Account switching cannot bypass quota or provider restrictions.")
        a, b = self.profiles.get(source), self.profiles.get(target)
        if not a or not b or source == target or a.provider != b.provider:
            raise PermissionError("Select two preconfigured profiles for the same provider.")
        if not all(p.authorized and p.terms_allow_switch for p in (a, b)):
            raise PermissionError("Standing authorization is missing.")
        if a.provider not in self.adapters:
            raise RuntimeError("No verified provider adapter is configured.")
        return self.adapters[a.provider]

    def switch(self, source, target, reason):
        # Only trusted, preconfigured adapters can implement official workflows.
        with store.execution_lock():
            event = {"source": source if isinstance(source, str) and ALIAS.fullmatch(source) else "invalid",
                     "target": target if isinstance(target, str) and ALIAS.fullmatch(target) else "invalid",
                     "reason": reason if isinstance(reason, str) and reason in REASONS else "rejected-reason"}
            try:
                adapter = self.validate(source, target, reason)
                with closing(continuity.connect()) as db:
                    db.execute("CREATE TABLE IF NOT EXISTS account_events (id INTEGER PRIMARY KEY, at TEXT NOT NULL, body TEXT NOT NULL)")
                    events = [json.loads(r[0]) for r in db.execute("SELECT body FROM account_events ORDER BY id DESC")]
                if any(e.get("result") == "failed" and e.get("previous_verified") is False for e in events):
                    raise PermissionError("An earlier switch requires owner recovery.")
                if not adapter.verify(source):
                    raise PermissionError("The current profile could not be verified.")
                if not adapter.switch_allowed(source, target, reason):
                    raise PermissionError("Provider policy does not permit this switch.")
                if not adapter.inspect(target):
                    raise PermissionError("Target profile is unavailable.")
            except (PermissionError, RuntimeError):
                self._audit({**event, "result": "denied"})
                raise
            self._audit({**event, "result": "authorized"})
            try:
                adapter.activate(target)
                if not adapter.verify(target):
                    raise RuntimeError("Authentication verification failed.")
            except Exception:
                restored = False
                try:
                    adapter.activate(source)
                    restored = bool(adapter.verify(source))
                except Exception:
                    pass
                self._audit({**event, "result": "failed", "previous_verified": restored})
                raise RuntimeError("Switch failed; previous profile " + ("verified." if restored else "requires owner recovery.")) from None
            self._audit({**event, "result": "verified"})
            return {"active_alias": target, "verified": True}

    def advise(self, situation):
        if not isinstance(situation, str) or len(situation) > 500:
            raise ValueError("Use a short, sanitized situation description.")
        inventory = self.inspect()
        if bridge.MODEL not in [m.get("id") for m in bridge.local_request("/v1/models").get("data", [])]:
            raise RuntimeError("Local Qwen is unavailable.")
        response = bridge.local_request("/v1/chat/completions", {"model": bridge.MODEL, "temperature": 0,
            "max_tokens": 300, "chat_template_kwargs": {"enable_thinking": False}, "messages": [
                {"role": "system", "content": "Return JSON with action stay or recommend, target alias or null, and rationale. You cannot authorize a switch."},
                {"role": "user", "content": json.dumps({"inventory": inventory, "situation": situation})}]})
        try:
            value = json.loads(response["choices"][0]["message"]["content"])
            if set(value) != {"action", "target", "rationale"} or value["action"] not in ("stay", "recommend"):
                raise ValueError
            if value["target"] is not None and value["target"] not in self.profiles:
                raise ValueError
            if not isinstance(value["rationale"], str) or len(value["rationale"]) > 1000:
                raise ValueError
            return {**value, "untrusted": True, "executed": False}
        except (KeyError, IndexError, ValueError, TypeError):
            raise ValueError("Qwen returned an invalid account recommendation.") from None

    def coordinate(self, source, reason, situation):
        """Qwen may recommend; deterministic policy authorizes any action."""
        advice = self.advise(situation)
        if advice["action"] == "stay":
            return {"decision": "stay", "advice": advice}
        if not advice["target"]:
            raise ValueError("A recommended target is required.")
        result = self.switch(source, advice["target"], reason)
        return {"decision": "switched", "result": result, "advice": advice}


def configured():
    """Load owner aliases only. Provider adapters require reviewed code."""
    path = ROOT / "config" / "account-policy.local.json"
    if not path.exists():
        return Broker()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or any(not isinstance(p, dict) or set(p) !=
            {"alias", "provider", "authorized", "terms_allow_switch"} or
            type(p["authorized"]) is not bool or type(p["terms_allow_switch"]) is not bool for p in data):
        raise ValueError("Invalid local account policy.")
    return Broker([Profile(**p) for p in data])


def events():
    with closing(continuity.connect()) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='account_events'").fetchone():
            return []
        return [{"at": at, **json.loads(body)} for at, body in
                db.execute("SELECT at,body FROM account_events ORDER BY id DESC LIMIT 100")]
