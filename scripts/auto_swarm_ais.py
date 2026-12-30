"""Every AI the owner has, what it is doing now, and what is wrong with it.

Also keeps the owner's choice to start a model on this PC together with SWARM.
Nothing here is guessed: a state comes from the account, the runtime or the last
requests that were really made.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from typing import Any

import auto_swarm as engine
import auto_swarm_antigravity as antigravity
import auto_swarm_copilot as copilot
import auto_swarm_accounts as accounts
import auto_swarm_chat as chat
import auto_swarm_changes as changes
import auto_swarm_claude as claude
import auto_swarm_codex as codex
import auto_swarm_files as files
import auto_swarm_local as local
import auto_swarm_mission as missions
import auto_swarm_providers as providers
import auto_swarm_runtime as runtime
from auto_swarm_base import STATE_DIR, atomic_write_json, read_json

LAUNCH_FILE = STATE_DIR / "launch.json"
RETRY_SECONDS = 60
RETRIES = 15
WHY = {"rate_limited": "it reached its free limit", "timeout": "it took too long", "overloaded": "it is overloaded", "network": "it could not be reached", "auth_failed": "it refused your key",
       "credit_limit": "its credit is used up", "model_unavailable": "the model is not available", "provider_error": "the provider reported an error", "http_error": "the provider reported an error", "invalid_output": "its answer could not be used"}


def _busy(runner: Any, talk: chat.Chat) -> dict[str, tuple[str | None, str]]:
    """Provider -> (seat, what it is doing) for work that is going on at this moment."""
    out: dict[str, tuple[str | None, str]] = {}
    live = runner.mission
    if live and runner.is_running():
        with live.lock:
            rows = [(t["seat"], t["model"], t["doing"]) for t in missions.team(live.r) or [] if t["state"] == "working"]
        for seat, key, doing in rows:
            if key:
                out[key.split(":", 1)[0]] = (seat, doing or "Working")
    for job in list(talk.busy.values()):
        ai = job["ai"]
        if ai:
            provider = "claude" if ai["name"] in claude.MODELS.values() else "codex" if ai["name"] == codex.NAME else "antigravity" if ai["name"] == antigravity.NAME else "copilot" if ai["name"] == copilot.NAME else "local" if ai["name"] == runtime.RUNTIMES["qwen"]["name"] else next((f"pc:{m['model']}" for m in runtime.added() if m["name"] == ai["name"]), None) or job.get("provider")
            if provider:
                out[provider] = ("lead", job["doing"] or "Answering you")
    return out


def _seats(runner: Any) -> dict[str, str]:
    live = runner.mission
    if not live or not runner.is_running():
        return {}
    with live.lock:
        return {str(t["model"]).split(":", 1)[0]: t["seat"] for t in reversed(missions.team(live.r) or []) if t["model"]}


def _fix(label: str, to: str) -> dict[str, str]:
    return {"label": label, "to": to}


def _claude() -> list[dict[str, Any]]:
    s = claude.status()
    if not s["connected"]:
        return []
    state = {"ready": "ready", "resting": "resting", "off": "off", "not_installed": "off"}.get(s["status"], "problem")
    fix = {"signed_out": _fix("How to sign in", "resources"), "blocked": _fix("See the account", "accounts"), "off": _fix("Turn it on", "settings/autonomy"), "not_installed": _fix("How to install it", "resources")}.get(s["status"])
    return [{"id": s["id"], "name": "Claude" if s["id"] == claude.ACCOUNT_ID else s["name"], "model": " and ".join(claude.MODELS[k] for k in claude.LEADS), "place": "cloud", "provider": "claude", "state": state, "why": s["why"], "until": s["resting_until"], "last_ok": s["last_ok"], "fix": fix}]


def _choose(row: dict[str, Any], state: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The Claude models to pick from: through the owner's plan, or through a key of their own that bills. None for every other AI."""
    if row["provider"] == "claude":
        with claude._as(row["id"]):
            return claude.choices()
    if row["provider"] != "anthropic":
        return None
    known = [m for m in (state.get("models") or {}).values() if m.get("provider") == "anthropic"]
    out = []
    for k, name in claude.MODELS.items():
        m = next((m for m in known if f"claude-{k}-" in m["model"]), None)
        rest = (state.get("cooldowns") or {}).get(m["key"]) if m and engine.is_cooled_down(state, m["key"]) else None
        why = row["why"] or "It cannot answer now." if not row["can_answer"] else f"Your key does not offer {name}." if not m else f"It is resting: {WHY.get(str(rest.get('reason')), 'an error')}." if rest else None
        out.append({"id": f"{row['id']}/{k}", "name": name, "model": m["model"] if m else None, "can_answer": why is None, "why": why, "until": rest["until"] if rest else row["until"]})
    return out


def _program(tool: Any, plan: str) -> list[dict[str, Any]]:
    s = tool.status()
    if not s["connected"]:
        return []
    state = {"ready": "ready", "resting": "resting", "not_installed": "off"}.get(s["status"], "problem")
    return [{"id": tool.ACCOUNT_ID, "name": tool.NAME, "model": plan, "place": "cloud", "provider": tool.ACCOUNT_ID.split(":")[1], "state": state, "why": s["why"], "until": s["resting_until"], "last_ok": s["last_ok"],
             "fix": None if state in ("ready", "resting") else _fix("See the account", "accounts")}]


def _own(m: dict[str, Any]) -> dict[str, Any]:
    """A model on this PC that the owner added."""
    s = runtime.added_row(m)
    state = {"ready": "ready", "busy": "working", "starting": "working", "failed": "problem", "missing": "problem"}.get(s["state"], "off")
    return {"id": f"pc:{m['id']}", "name": m["name"], "model": m["model"], "place": "cloud" if m.get("other_pc") else "pc", "provider": f"pc:{m['id']}", "state": state, "why": s["why"], "until": None, "last_ok": None,
            "fix": _fix("Start it" if s["can_start"] else "See local models", "resources/pc") if state in ("off", "problem") else None, "doing": "Starting" if s["state"] == "starting" else "Working" if s["state"] == "busy" else None}


def _reads(row: dict[str, Any], state: dict[str, Any]) -> dict[str, bool | None]:
    """Which kinds of files at least one of its models reads."""
    provider = row["provider"]
    if row["id"].startswith("pc:") and provider.startswith("pc:"):
        metas = [m for m in runtime.added() if m["key"] == provider]
    else:
        metas = [m for m in (state.get("models") or {}).values() if m.get("provider") == provider and m.get("execution_status") in (None, "ready")] or [{"provider": provider}]
    seen = [files.reads(m) for m in metas]
    return {k: True if any(s[k] for s in seen) else None if any(s[k] is None for s in seen) else False for k in files.KINDS}


def _usage(row: dict[str, Any], a: dict[str, Any] | None, state: dict[str, Any], today: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """What is known about how much is used, and who says so. Unknown stays None."""
    limits = [{k: r.get(k) for k in ("name", "unit", "used", "limit", "remaining", "resets_at", "source")} for r in (a or {}).get("limits") or []]
    models = []
    for key, m in (state.get("models") or {}).items():
        if a is None or m.get("provider") != row["provider"] or m.get("router"):
            continue
        used, rest = today.get(f"{row['id']}|{m['model']}"), (state.get("cooldowns") or {}).get(key) if engine.is_cooled_down(state, key) else None
        rest = rest or next(({"until": until, "reason": reason} for left, until, reason in [accounts.model_rest(row["id"], m["model"])] if left), None)
        stats = (state.get("stats") or {}).get(key) or {}
        off = row["state"] in ("off", "problem", "offline")
        models.append({"id": key, "model": m["model"], "name": chat.ai_of(key)["name"], "state": "resting" if rest or row["state"] == "resting" else "problem" if off else "ready", "until": (rest or {}).get("until") or (row["until"] if row["state"] == "resting" else None),
                       "why": WHY.get(str((rest or {}).get("reason")), "it is resting after an error") if rest else None, "today": used, "last_error": stats.get("last_error"), "worked": bool(stats.get("call_ok"))})
    models.sort(key=lambda m: (-(m["today"] or {}).get("requests", 0), not m["worked"], m["state"] != "ready", m["name"]))
    return {"limits": limits, "today": today.get(row["id"]) or {"requests": 0, "tokens": None, "failed": 0}, "models": models[:12], "cost": (a or {}).get("cost") or accounts.cost_of(row["provider"]), "auto_paid": bool((a or {}).get("auto_paid")),
            "limit_reached": row["state"] == "resting" and any(r["remaining"] == 0 for r in limits) or row["state"] == "resting" and "limit" in str(row["why"]), "low": bool(providers.nearly_used((a or {}).get("limits") or []))}


def _local(rid: str) -> dict[str, Any]:
    s = runtime.state(rid)
    state = {"ready": "ready", "busy": "working", "starting": "working", "failed": "problem"}.get(s["state"], "off")
    why = {"starting": "It is starting.", "failed": f"It did not start: {s['error']}", "not_installed": "The model file is not on this PC.", "stopped": "It is not running."}.get(s["state"])
    if s["state"] == "stopped" and s["why_not"]:
        why = f"It is not running and cannot start now. {s['why_not']}"
    return {"id": f"pc:{rid}", "name": s["name"], "model": runtime.RUNTIMES[rid]["model"], "place": "pc", "provider": "local" if rid == "qwen" else rid, "state": state, "why": why, "until": None,
            "last_ok": (s["last_check"] or {}).get("at") if (s["last_check"] or {}).get("ok") else None, "fix": _fix("Start it" if s["can_start"] else "See This PC", "resources/pc") if state in ("off", "problem") else None,
            "doing": "Starting" if s["state"] == "starting" else "Working" if s["state"] == "busy" else None}


def _failing(mine: list[dict[str, Any]]) -> bool:
    """The last 3 requests failed, and that was within the hour. Older failures say nothing about now."""
    if len(mine) < 3 or any(r.get("ok") for r in mine[-3:]):
        return False
    try:
        return datetime.now(timezone.utc) - datetime.fromisoformat(str(mine[-1].get("at"))) < timedelta(hours=1)
    except (ValueError, TypeError):
        return True


def _account(a: dict[str, Any], state: dict[str, Any], ready: dict[str, list[dict[str, Any]]], ledger: list[dict[str, Any]]) -> dict[str, Any]:
    """One connected account: its own state first, then its models, then how the last requests went."""
    mine = [r for r in ledger if r.get("account_id") == a["id"]][-5:]
    last = next((r for r in reversed(mine) if r.get("ok")), None)
    usable = ready.get(a["provider"]) or []
    label = accounts.SUPPORTED_PROVIDERS.get(a["provider"], {}).get("label", a["provider"])
    now, why, until, fix, may_try = "ready", None, None, None, False
    if not a["enabled"]:
        now, why, fix = "off", "Turned off by you.", _fix("Turn it on", "accounts")
    elif a.get("cost") == "paid" and not a["auto_paid"] and a["status"] in ("connected", "untested"):
        may_try, now, why, fix = True, "ready", "It bills for each use, so SWARM uses it only when you choose it. You can allow more under AI accounts.", _fix("See the account", "accounts")
        usable = usable or [m for m in (state.get("models") or {}).values() if m.get("provider") == a["provider"]]
    elif a.get("behind") and a["behind"]["at_limit"]:
        rests = sorted(c["until"] for k, c in (state.get("cooldowns") or {}).items() if k.startswith("freellmapi:") and engine.is_cooled_down(state, k))
        now, why, until = "resting", providers.ALL_USED, a.get("cooldown_until") or (rests[0] if rests else None)
    elif a["status"] == "cooldown" or a.get("cooldown_s"):
        now, why, until = "resting", "It reached a limit and is resting." if str(a.get("cooldown_reason") or "rate_limited") == "rate_limited" else f"It is resting. {a['cooldown_reason']}", a.get("cooldown_until")
    elif a.get("unreachable_s"):
        now, why, fix = "offline", "It cannot be reached." + (" Is FreeLLMAPI running on this PC?" if a["provider"] == "freellmapi" else ""), _fix("Check the account", "accounts")
    elif a["status"] not in ("connected", "untested"):
        now, why, fix = "problem", str(a.get("last_error") or "The last check of this account failed."), _fix("Check the account", "accounts")
    elif not usable:
        rests = sorted((c["until"], c.get("reason") or "") for k, c in (state.get("cooldowns") or {}).items() if k.split(":", 1)[0] == a["provider"] and engine.is_cooled_down(state, k))
        now, until = ("resting", rests[0][0]) if rests else ("problem", None)
        why = "All its free models are resting after a limit or an error." if rests else "None of its free models can be used now."
        fix = None if rests else _fix("See its models", "models")
    elif _failing(mine):
        may_try = True  # the owner may still choose it, or it could never show that it works again
        now, why, fix = "problem", f"The last 3 requests failed: {WHY.get(str(mine[-1].get('error')), 'the provider reported an error')}.", _fix("Check the account", "accounts")
    model = str((last or {}).get("actual_model") or (last or {}).get("requested_model") or (usable[0]["model"] if usable else "")) or None
    return {"id": a["id"], "name": a["name"] if a["source"] == "vault" else label, "model": model, "place": "cloud", "provider": a["provider"], "state": now, "why": why and engine.redact(why)[:300], "until": until,
            "last_ok": a.get("last_ok") or (last or {}).get("at"), "fix": fix, "can_answer": may_try or now == "ready"}


def payload(runner: Any, talk: chat.Chat) -> dict[str, Any]:
    return {"ais": [{k: v for k, v in r.items() if k != "provider"} for r in rows(runner, talk)], "changes": changes.recent()}


def rows(runner: Any, talk: chat.Chat) -> list[dict[str, Any]]:
    state = engine.load_state()
    ready: dict[str, list[dict[str, Any]]] = {}
    for m in engine.rank_models(state):
        ready.setdefault(m["provider"], []).append(m)
    ledger = providers.read_ledger(400)
    behind = providers.behind(state)
    found = {a["id"]: {**a, "limits": providers.limits_of(a), "behind": behind if a["provider"] == "freellmapi" else None} for a in accounts.list_accounts(include_local=False)}
    out = [*_claude(), *_program(codex, "your ChatGPT plan"), *_program(antigravity, "your Google account"), *_program(copilot, "your Copilot plan"), *(_local(rid) for rid in runtime.RUNTIMES if runtime.installed(rid)), *(_own(m) for m in local.load()["models"]),
            *(_account(a, state, ready, ledger) for a in found.values())]
    found.update({p.account_id(): engine.accounts_row(p.account_id()) for p in engine.PLANS.values()})
    busy, seats = _busy(runner, talk), _seats(runner)
    order = {"working": 0, "ready": 1, "resting": 2, "problem": 3, "offline": 4, "off": 5}
    given: set[str] = set()
    for r in out:
        provider = r["provider"]
        r["can_answer"] = r["can_answer"] if "can_answer" in r else r["state"] in ("ready", "working") and r["id"] != "pc:muse" and r.get("doing") != "Starting"
        first = provider not in given and r["state"] != "off"  # of two accounts at one provider, only one is shown as busy
        seat, doing = busy.get(provider, (None, None)) if first else (None, None)
        if first:
            given.add(provider)
        r.update(seat=seat or (seats.get(provider) if first else None), doing=doing or r.get("doing"))
        r["choose"] = _choose(r, state)
        if doing:
            r.update(state="working", why=None, until=None, fix=None)
    today = providers.today()
    for r in out:
        a = found.get(r["id"]) if r["place"] == "cloud" else None
        r.update(_usage(r, a, state, today), reads=_reads(r, state), behind=(a or {}).get("behind"))
    out.sort(key=lambda r: order[r["state"]])
    return out


# -------------------------------------------- a model that starts with SWARM

class Launch:
    """Off unless the owner turns it on. The memory rule stays: without enough free memory SWARM opens and says why."""

    def __init__(self) -> None:
        self.thread: threading.Thread | None = None
        self.ended = threading.Event()
        self.waiting: str | None = None

    @staticmethod
    def setting() -> dict[str, Any]:
        saved = read_json(LAUNCH_FILE, {})
        saved = saved if isinstance(saved, dict) else {}
        can = runtime.files()
        model = saved.get("model") if saved.get("model") in can else next(iter(can), next(iter(runtime.RUNTIMES)))
        return {"on": saved.get("on") is True, "model": model}

    def payload(self) -> dict[str, Any]:
        now = self.setting()
        s = runtime.state(now["model"])
        why = None if s["state"] in ("ready", "busy", "starting") else self.waiting or (s["error"] if s["state"] == "failed" else s["why_not"])
        return {**now, "choices": [{"id": rid, "name": runtime._of(rid)["name"]} for rid in runtime.files()], "found": runtime.found(), "state": s["state"], "why": why}

    def save(self, change: Any) -> None:
        if not isinstance(change, dict) or not isinstance(change.get("on", False), bool) or change.get("model") not in (None, *runtime.files()):
            raise ValueError("Say whether a model starts with SWARM, and which one.")
        now = {**self.setting(), **{k: change[k] for k in ("on", "model") if k in change}}
        atomic_write_json(LAUNCH_FILE, now)
        if now["on"]:
            self.begin()
        else:
            self.waiting = None

    def begin(self) -> None:
        """Called when SWARM opens, and when the owner turns this on. Never holds SWARM up."""
        if self.setting()["on"] and not (self.thread and self.thread.is_alive()):
            self.thread = threading.Thread(target=self._work, daemon=True)
            self.thread.start()

    def _work(self) -> None:
        for turn in range(RETRIES + 1):
            now = self.setting()
            if not now["on"] or self.ended.is_set():
                break
            s = runtime.state(now["model"])
            if s["state"] in ("ready", "busy", "starting"):
                break
            if s["can_start"]:
                try:
                    runtime.start(now["model"])
                    break
                except (RuntimeError, OSError, ValueError) as exc:
                    s["why_not"] = engine.redact(str(exc))[:240]
            self.waiting = f"{s['why_not']} " + ("SWARM tries again every minute." if turn < RETRIES else "SWARM stopped trying. You can start it under AI accounts, This PC.")
            if turn == RETRIES:
                return
            self.ended.wait(RETRY_SECONDS)
        self.waiting = None
