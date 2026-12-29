"""Standalone SWARM autonomous AI engineering prototype.

Features:
- Dynamic free-model discovery (OpenRouter :free zero-price, Gemini free-tier when
  GEMINI_API_KEY is set, Groq if GROQ_API_KEY is set, optional already-running Ollama).
- Strict zero-cost enforcement on OpenRouter (allow_fallbacks: false, max_price: 0).
- Secret redaction in logs, run records, errors, and UI responses.
- Lightweight multi-agent roles: Mainlead (control/report) -> Orchestrator
  (plan/route/coordinate/verify) -> Specialists (developer, qa-tester, code-reviewer).
- Real-time structured event stream for interactive UI + persistent run history.
- Bounded self-healing loop: plan -> write -> compile/test -> failure analysis ->
  automatic model switching -> repair -> re-test -> optional independent review.
- Cancellation support via threading.Event.
"""
from __future__ import annotations

import argparse
import difflib
import functools
import json
import os
import py_compile
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import auto_swarm_accounts as accounts  # noqa: E402
import auto_swarm_autonomy as autonomy  # noqa: E402
import auto_swarm_changes as changes  # noqa: E402
import auto_swarm_claude as claude  # noqa: E402
import auto_swarm_codex as codex  # noqa: E402
import auto_swarm_files as files  # noqa: E402
import auto_swarm_antigravity as antigravity  # noqa: E402
import auto_swarm_copilot as copilot  # noqa: E402
import auto_swarm_providers as providers  # noqa: E402
import auto_swarm_runtime as runtime  # noqa: E402
from auto_swarm_base import (  # noqa: E402
    SECRET_RE, ProviderError, atomic_write_json, attributed, call_context, iso_now, parse_retry_after as _parse_retry_after,
    redact, scrubbed_env, utc_now,
)

ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = ROOT / ".auto-swarm"
STATE_FILE = STATE_DIR / "state.json"
RUNS_DIR = STATE_DIR / "runs"
LOCKS_DIR = STATE_DIR / "locks"

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
OLLAMA_TAGS_URL = "http://127.0.0.1:11434/api/tags"
OLLAMA_CHAT_URL = "http://127.0.0.1:11434/api/chat"

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_WORKSPACE_FILES = 35
MAX_FILE_BYTES = 262144  # as large as an AI may write, or its own work would be invisible to it
MAX_WRITE_BYTES = 262144
LONG_ANSWER = 32768  # tokens
DEFAULT_TIMEOUT = 60
DEFAULT_TEST_TIMEOUT = 60

IGNORE_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache", ".mypy_cache", ".auto-swarm"}
FORBIDDEN_NAMES = {".git", ".env", ".ssh", ".aws", "id_rsa", "id_ed25519"}
NON_CHAT_HINTS = ("lyria", "whisper", "tts", "embed", "rerank", "diffusion", "dall-e", "flux", "imagen", "moderation", "audio", "robotics", "computer-use")
FREE_MODEL_RE = re.compile(r"^[a-z0-9._-]+/[a-z0-9._-]+:free$")

# Cold-start ordering only (actual evidence always overrides).
COLD_START_PREFERRED = (
    "gemini-flash-latest",
    "gemini-3.5-flash",
    "z-ai/glm-5.3:free",
    "z-ai/glm-5.3-flash",
    "minimaxai/minimax-m3.1-flash",
    "moonshotai/kimi-k3.1-pro",
    "openai/gpt-oss-120b",
    "@cf/openai/gpt-oss-120b",
    "qwen/qwen3.8-27b",
    "glm-4.7-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
    "nvidia/nemotron-3.5-super-vl:free",
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "nvidia/nemotron-3.5-lightning:free",
)

GEMINI_FREE_RE = re.compile(r"^gemini-(?:(?:3(?:\.\d+)?)-flash(?:-lite)?|flash(?:-lite)?-latest)$")

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise urllib.error.HTTPError(args[0].full_url, 403, "Redirect denied", {}, None)


def default_state() -> dict[str, Any]:
    return {
        "version": 2,
        "updated_at": None,
        "models": {},      # key -> model metadata
        "stats": {},       # key -> performance stats
        "cooldowns": {},   # key -> {"until": iso, "reason": str}
    }


def load_state(state_file: Path = STATE_FILE) -> dict[str, Any]:
    if not state_file.exists():
        return default_state()
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        base = default_state()
        base.update(data if isinstance(data, dict) else {})
        return base
    except (OSError, ValueError):
        return default_state()


def save_state(state: dict[str, Any], state_file: Path = STATE_FILE) -> None:
    state["updated_at"] = iso_now()
    atomic_write_json(state_file, state)


def model_key(provider: str, model_id: str) -> str:
    return f"{provider}:{model_id}"


def _gemini_credential(model: str | None = None) -> dict[str, Any] | None:
    return providers.credential("gemini", model)


def provider_availability() -> dict[str, bool]:
    return {
        "freellmapi": providers.provider_ready("freellmapi"),
        "openrouter": providers.provider_ready("openrouter"),
        "gemini": _gemini_credential() is not None,
        **{p: providers.provider_ready(p) for p in accounts.OPENAI_STYLE},  # one that bills is ready only as far as the owner allowed
        "ollama": False,  # Updated when discovered
        "local": runtime.ready(),
        "pc": any(runtime.ready(m["model"]) for m in runtime.added()),
    }


def _is_zero_price(value: Any) -> bool:
    if value is None:
        return True
    try:
        return float(value) == 0.0
    except (TypeError, ValueError):
        return False


def is_free_openrouter_model(entry: dict[str, Any]) -> bool:
    model_id = entry.get("id", "")
    if not isinstance(model_id, str) or not model_id:
        return False
    if model_id.startswith("~") or model_id == "openrouter/free":
        return False
    if not FREE_MODEL_RE.fullmatch(model_id):
        return False
    low = model_id.lower()
    if any(hint in low for hint in NON_CHAT_HINTS):
        return False
    pricing = entry.get("pricing") or {}
    return (
        _is_zero_price(pricing.get("prompt"))
        and _is_zero_price(pricing.get("completion"))
        and _is_zero_price(pricing.get("request"))
    )


def _http_opener(https: bool = True):
    handlers: list[Any] = [NoRedirect()]
    if https:
        handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    return urllib.request.build_opener(*handlers)


def discover_openrouter(timeout: int = 15) -> list[dict[str, Any]]:
    req = urllib.request.Request(OPENROUTER_MODELS_URL, headers={"User-Agent": "SWARM-auto/2.0"})
    try:
        with _http_opener(https=True).open(req, timeout=timeout) as resp:
            payload = json.load(resp)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise ProviderError("discovery_failed", f"OpenRouter catalog unavailable: {exc}", cooldown_seconds=0) from None
    models: list[dict[str, Any]] = []
    for entry in payload.get("data", []):
        if not isinstance(entry, dict) or not is_free_openrouter_model(entry):
            continue
        mid = entry["id"]
        ctx = entry.get("context_length")
        arch = entry.get("architecture") or {}
        modality = str(arch.get("modality") or "")
        if "->" in modality and "text" not in modality.split("->", 1)[1]:
            continue
        params = entry.get("supported_parameters") or []
        models.append({
            "provider": "openrouter",
            "model": mid,
            "key": model_key("openrouter", mid),
            "free_verified": True,
            "tier": "zero-cost",
            "context_length": ctx if isinstance(ctx, int) else None,
            "supports_tools": "tools" in params if isinstance(params, list) else False,
            "supports_json": "response_format" in params if isinstance(params, list) else False,
            "inputs": [str(x) for x in arch.get("input_modalities") or []] or None,
            "discovered_at": iso_now(),
        })
    return models


def discover_gemini(timeout: int = 12) -> list[dict[str, Any]]:
    cred = _gemini_credential()
    if not cred:
        return []
    req = urllib.request.Request(
        GEMINI_MODELS_URL,
        headers={"User-Agent": "SWARM-auto/2.0", "x-goog-api-key": cred["secret"]},
    )
    try:
        with _http_opener(https=True).open(req, timeout=timeout) as resp:
            payload = json.load(resp)
    except urllib.error.HTTPError as exc:
        raise ProviderError("discovery_failed", f"Gemini discovery HTTP {exc.code}", cooldown_seconds=0) from None
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise ProviderError("discovery_failed", f"Gemini catalog unavailable: {redact(str(exc))}", cooldown_seconds=0) from None
    models: list[dict[str, Any]] = []
    for entry in payload.get("models", []):
        name = entry.get("name", "")
        if not name.startswith("models/"):
            continue
        mid = name.removeprefix("models/")
        low = mid.lower()
        methods = entry.get("supportedGenerationMethods") or []
        if "generateContent" not in methods:
            continue
        if any(hint in low for hint in NON_CHAT_HINTS):
            continue
        # Stick to current non-preview, non-tts, non-image Flash free-tier models.
        if not GEMINI_FREE_RE.fullmatch(mid):
            continue
        ctx = entry.get("inputTokenLimit")
        models.append({
            "provider": "gemini",
            "model": mid,
            "key": model_key("gemini", mid),
            "free_verified": True,
            "tier": "free-tier",
            "context_length": ctx if isinstance(ctx, int) else None,
            "supports_tools": True,
            "supports_json": True,
            "discovered_at": iso_now(),
        })
    return models


def discover_ollama(timeout: int = 2) -> list[dict[str, Any]]:
    req = urllib.request.Request(OLLAMA_TAGS_URL, headers={"User-Agent": "SWARM-auto/2.0"})
    try:
        with _http_opener(https=False).open(req, timeout=timeout) as resp:
            payload = json.load(resp)
    except (OSError, ValueError, urllib.error.URLError):
        return []
    models: list[dict[str, Any]] = []
    for entry in payload.get("models", []):
        mid = entry.get("name")
        if not isinstance(mid, str) or not mid:
            continue
        models.append({
            "provider": "ollama",
            "model": mid,
            "key": model_key("ollama", mid),
            "free_verified": True,
            "tier": "local-free",
            "context_length": None,
            "supports_tools": False,
            "supports_json": True,
            "discovered_at": iso_now(),
        })
    return models


def _sources() -> dict[str, Callable[[], list[dict[str, Any]]]]:
    return {"freellmapi": providers.discover_freellmapi, "groq": providers.discover_groq, "openrouter": discover_openrouter,
            "nvidia": providers.discover_nvidia, "cloudflare": providers.discover_cloudflare, "zai": providers.discover_zai,
            **{p: functools.partial(providers.discover_paid, p) for p in providers.PAID_MODELS}}


def discover_provider(provider: str) -> list[dict[str, Any]]:
    return ({**_sources(), "gemini": discover_gemini}[provider])()


def discover_all(state: dict[str, Any], include_ollama: bool = True, include_gemini: bool = True) -> dict[str, Any]:
    found: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    sources = list(_sources().items())
    if include_gemini:
        sources.append(("gemini", discover_gemini))
    if include_ollama:
        sources += [("ollama", discover_ollama), ("local", runtime.discover)]
    for provider, discover in sources:
        try:
            found.update({m["key"]: m for m in discover()})
        except ProviderError as exc:  # a catalog that is down for a moment does not mean its models are gone
            errors.append(str(exc))
            found.update({k: m for k, m in (state.get("models") or {}).items() if m.get("provider") == provider})
    if found:
        state["models"] = found
    else:
        state.setdefault("models", {})
    return {"discovered": len(found), "errors": errors, "models": list(found.values())}


def look_for_models() -> bool:
    """Find the models of accounts that have none yet, for example keys that were already in Windows on the first start."""
    known = {m.get("provider") for m in (load_state().get("models") or {}).values()}
    connected = {p for p, on in provider_availability().items() if on} | {a["provider"] for a in accounts.list_accounts(include_local=False) if a["enabled"] and a["cost"] == "paid"}
    if connected - {"local", "pc", "ollama"} <= known:
        return False
    found: dict[str, Any] = {}
    discover_all(found)
    state = load_state()  # read again, because looking takes a while
    new = {k: m for k, m in found["models"].items() if m["provider"] not in known}
    if new:
        state.setdefault("models", {}).update(new)
        save_state(state)
    return bool(new)


def is_cooled_down(state: dict[str, Any], key: str, now: datetime | None = None) -> bool:
    info = (state.get("cooldowns") or {}).get(key)
    if not info:
        return False
    now = now or utc_now()
    try:
        until = datetime.fromisoformat(info["until"])
        return until.tzinfo is not None and now < until
    except (KeyError, ValueError, TypeError):
        return False


def cooldown_remaining_s(state: dict[str, Any], key: str) -> int:
    info = (state.get("cooldowns") or {}).get(key)
    if not info:
        return 0
    try:
        until = datetime.fromisoformat(info["until"])
        return max(0, int((until - utc_now()).total_seconds()))
    except (KeyError, ValueError, TypeError):
        return 0


def set_cooldown(state: dict[str, Any], key: str, seconds: int, reason: str) -> None:
    if seconds <= 0:
        return
    until = utc_now() + timedelta(seconds=min(seconds, 86400))
    state.setdefault("cooldowns", {})[key] = {"until": until.isoformat(), "reason": redact(reason)[:200]}


def record_outcome(
    state: dict[str, Any],
    key: str,
    *,
    latency_ms: float,
    call_ok: bool,
    task_passed: bool | None = None,
    error_category: str | None = None,
    role: str | None = None,
) -> None:
    stats = state.setdefault("stats", {}).setdefault(key, {
        "calls": 0,
        "call_ok": 0,
        "errors": 0,
        "task_attempts": 0,
        "task_passed": 0,
        "avg_latency_ms": None,
        "last_latency_ms": None,
        "last_error": None,
        "last_used_at": None,
        "roles": {},
    })
    stats["calls"] += 1
    if call_ok:
        stats["call_ok"] += 1
        stats["last_latency_ms"] = round(latency_ms, 1)
        prev = stats["avg_latency_ms"]
        stats["avg_latency_ms"] = round(latency_ms if prev is None else (prev * 0.7 + latency_ms * 0.3), 1)
    else:
        stats["errors"] += 1
        stats["last_error"] = error_category or "error"
    if task_passed is not None:
        stats["task_attempts"] += 1
        if task_passed:
            stats["task_passed"] += 1
        if role:
            rstats = stats.setdefault("roles", {}).setdefault(role, {"attempts": 0, "passed": 0})
            rstats["attempts"] += 1
            if task_passed:
                rstats["passed"] += 1
    stats["last_used_at"] = iso_now()


def _model_reason(meta: dict[str, Any], stats: dict[str, Any], role: str | None, preferred: str | None) -> str:
    if preferred and (meta.get("model") == preferred or meta.get("key") == preferred):
        return "explicitly preferred"
    attempts = stats.get("task_attempts", 0)
    passed = stats.get("task_passed", 0)
    if attempts > 0 and passed > 0:
        rinfo = (stats.get("roles") or {}).get(role or "", {})
        if rinfo.get("passed", 0) > 0:
            role_word = "proven for" if rinfo["passed"] * 2 >= rinfo["attempts"] else "used before for"
            return f"{role_word} {role} ({rinfo['passed']}/{rinfo['attempts']} passed)"
        return f"{'proven' if passed * 2 >= attempts else 'used before'} overall ({passed}/{attempts} passed)"
    if meta.get("router"):
        return f"FreeLLMAPI routing: {meta.get('note')}"
    if meta.get("provider") == "freellmapi":
        return "ready on the FreeLLMAPI gateway"
    if meta.get("provider") == "ollama":
        return "local zero-cost runtime"
    if may_bill(meta):
        return "your own paid account, after the free ones"
    if meta.get("provider") == "gemini":
        return "free-tier Gemini fallback"
    return "available zero-cost candidate"


def size_class(model: str) -> int:
    """2 normal, 1 light, 0 too small for planning or code. Judged from the name, because gateways list hundreds of tiny models."""
    name = model.lower()
    size, active = re.search(r"(?<![a-z\d.])(\d+(?:\.\d+)?)b(?![a-z\d])", name), re.search(r"(?<![a-z\d])[ae](\d+(?:\.\d+)?)b(?![a-z\d])", name)
    if (size and float(size[1]) < 14) or re.search(r"uncensored|roleplay|-rp-|stheno|calibration|robotics", name) or (not size and active):
        return 0
    return 1 if (active and float(active[1]) < 5) or re.search(r"nano|(?<![a-z])mini(?!max)|lite|tiny|haiku", name) else 2


MAKERS = re.compile(r"(?i)^(?:@cf/)?(?:google|openai|anthropic|meta|meta-llama|qwen|alibaba|deepseek|deepseek-ai|z-ai|zai-org|moonshotai|minimax|minimaxai|mistralai|nvidia|x-ai|microsoft|cohere|prime-intellect)/")


def known_maker(meta: dict[str, Any]) -> bool:
    """False for a community copy of a model, whose quality nobody vouches for."""
    model = str(meta.get("model") or "")
    return "/" not in model or bool(MAKERS.match(model))


def may_bill(meta: dict[str, Any]) -> bool:
    return bool(meta.get("paid")) and accounts.cost_of(str(meta.get("provider"))) == "paid"


def answers_well(stats: dict[str, Any]) -> float:
    """How often a model answered at all, less when it takes over a minute. Half is assumed for one hardly used."""
    calls, ok, took = stats.get("calls") or 0, stats.get("call_ok") or 0, stats.get("avg_latency_ms")
    return round((ok + 1) / (calls + 2) - (0.3 if isinstance(took, (int, float)) and took > 60000 else 0), 1)


LEAD_WORK = ("mainlead", "reviewer", "code-reviewer")


def _record_of(stats: dict[str, Any], roles: tuple[str, ...]) -> tuple[int, int]:
    rows = [(stats.get("roles") or {}).get(r) or {} for r in roles]
    return sum(int(r.get("passed") or 0) for r in rows), sum(int(r.get("attempts") or 0) for r in rows)


_LED: dict[str, tuple[float, list[str]]] = {}


def _led_successfully() -> dict[str, int]:
    """How often each model led or reviewed a mission that then succeeded, from the mission records themselves."""
    count: dict[str, int] = {}
    for path in RUNS_DIR.glob("*.json") if RUNS_DIR.exists() else []:
        try:
            changed = path.stat().st_mtime
            if _LED.get(str(path), (None,))[0] != changed:
                r = json.loads(path.read_text(encoding="utf-8"))
                good = r.get("kind") == "mission" and r.get("status") == "succeeded"
                _LED[str(path)] = (changed, sorted({w["model_key"] for w in r.get("workers") or [] if w.get("role") in LEAD_WORK and w.get("model_key")}) if good else [])
        except (OSError, ValueError, AttributeError, TypeError):
            continue
        for key in _LED[str(path)][1]:
            count[key] = count.get(key, 0) + 1
    return count


def rank_leads(state: dict[str, Any], *, exclude: set[str] | None = None, preferred_model: str | None = None, need_tokens: int = 0) -> list[dict[str, Any]]:
    """Who should lead when Claude cannot: judged by planning and review results, then by size and room for the whole project.

    What a model achieved as a specialist does not count here. Good code is not good judgement.
    """
    out = []
    routing, led = providers.load_routing(), _led_successfully()
    chosen = preferred_model or routing["role_models"].get("mainlead")
    for place, meta in enumerate(rank_models(state, exclude=exclude, preferred_model=preferred_model, role="mainlead", need_tokens=need_tokens)):
        good, all_tried = _record_of((state.get("stats") or {}).get(meta["key"], {}), LEAD_WORK)
        passed = max(good, led.get(meta["key"], 0))
        tried = passed + max(0, all_tried - good)
        profile = list(providers.FREELLM_PROFILES).index(meta["model"]) if meta.get("router") else 9
        size, room = size_class(str(meta.get("model") or "")), meta.get("context_length") or 0
        picked = bool(chosen and chosen in (meta["key"], meta.get("model")))
        proven = round((passed + 1) / (tried + 2), 2) if tried else 0.5
        router = bool(meta.get("router") or re.search(r"(?:^|[-/])(?:auto|router)$", str(meta.get("model") or "")))
        if router:  # the gateway may pick another model every time, a small one too, so its record says little about the next answer
            size, proven = 1, min(proven, 0.5)
        if size < 2:  # a few good results on easy work do not put a light model before the strong ones
            proven = min(proven, 0.5)
        well = answers_well((state.get("stats") or {}).get(meta["key"], {}))
        why = ("You chose this lead" if picked else f"Planning and review record: {passed} of {tried} passed" if tried and proven >= 0.5
               else f"Mixed planning and review record, {passed} of {tried} passed, and nothing better is free" if tried
               else "No planning record yet. " + (f"The {providers.FREELLM_PROFILES[meta['model']]}" if meta.get("router") else "Largest suitable model available" if size == 2 else "The only suitable model available"))
        out.append(((not picked, may_bill(meta), (well < 0.5) + (well < 0.2), router, -proven, -size, not known_maker(meta), profile, -well, -min(room, 262144), place), {**meta, "selection_reason": why}))
    return [m for _, m in sorted(out, key=lambda x: x[0])]


def rank_models(
    state: dict[str, Any],
    *,
    exclude: set[str] | None = None,
    preferred_model: str | None = None,
    role: str | None = None,
    require_keys: bool = True,
    need_tokens: int = 0,
    complex_task: bool = False,
) -> list[dict[str, Any]]:
    """Usable models, best first. need_tokens leaves out models that cannot hold the whole request."""
    exclude = exclude or set()
    here = {m["key"]: m for m in runtime.added() if runtime.ready(m["model"])}  # the owner's own models count while they run
    if here or any(k.startswith("pc:") for k in state.get("models") or {}):
        state["models"] = {**{k: m for k, m in (state.get("models") or {}).items() if m.get("provider") != "pc"}, **here}
    ready = provider_availability() if require_keys else {}
    ready["ollama"] = True
    routing = providers.load_routing()
    if role and not preferred_model:
        preferred_model = routing["role_models"].get(role)
    short = _short_accounts() if require_keys else set()
    owner_only = set(routing["preferred_models"]) | set(routing["role_models"].values()) | {preferred_model} if autonomy.mode("model_selection") == "off" else None
    candidates: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for key, meta in (state.get("models") or {}).items():
        if key in exclude or is_cooled_down(state, key):
            continue
        if not meta.get("free_verified") and not may_bill(meta):
            continue
        prov = meta.get("provider")
        if require_keys and not ready.get(prov):
            continue
        if prov in routing["disabled_providers"] or key in routing["excluded_models"]:
            continue
        if meta.get("execution_status") not in (None, "ready"):
            continue  # the gateway itself says a request would fail right now
        if need_tokens and meta.get("context_length") and meta["context_length"] < need_tokens:
            continue  # it could not hold the request, so it would fail or answer from half of it
        if owner_only is not None and not {key, meta.get("model")} & owner_only:
            continue
        stats = (state.get("stats") or {}).get(key, {})
        attempts = stats.get("task_attempts", 0)
        passed = stats.get("task_passed", 0)
        calls = stats.get("calls", 0)
        errors = stats.get("errors", 0)
        avg_ms = stats.get("avg_latency_ms")
        last_err = stats.get("last_error")

        is_preferred = 2 if (preferred_model and (meta.get("model") == preferred_model or key == preferred_model)) else (
            1 if key in routing["preferred_models"] else 0)
        pass_rate = (passed + 0.5) / (attempts + 1.0)
        error_rate = errors / calls if calls else 0.0
        # Results in this very role say more than results elsewhere. Two or more count.
        role_passed, role_tried = _record_of(stats, (role,)) if role else (0, 0)
        fits_role = round((role_passed + 0.5) / (role_tried + 1.0) - 0.5, 2) if role_tried >= 2 else 0.0
        size = size_class(str(meta.get("model") or ""))
        # Penalize models that previously only returned reasoning or 404.
        bad_history_penalty = 1 if last_err in ("reasoning_only", "model_unavailable", "http_error") and passed == 0 else 0
        # FreeLLMAPI is the primary gateway; its routers lead because they already know live health.
        primary = 2 if meta.get("router") else (1 if prov == "freellmapi" else 0)
        local_bonus = 1 if prov in ("ollama", "local") else 0
        try:
            cold_rank = (list(providers.FREELLM_PROFILES).index(meta["model"]) if meta.get("router")
                         else COLD_START_PREFERRED.index(meta.get("model", "")))
        except ValueError:
            cold_rank = len(COLD_START_PREFERRED)
        speed_score = -(avg_ms if isinstance(avg_ms, (int, float)) else 20000.0)
        score = (
            is_preferred,
            not may_bill(meta),  # what costs money comes after everything that does not
            -bad_history_penalty,
            -1 if attempts >= 3 and passed == 0 else 0,
            size if complex_task or passed == 0 else 2,  # results outweigh the name, except for the hardest work
            fits_role,
            not (attempts >= 3 and passed * 2 < attempts),  # mostly failed: behind the untried, whoever provides it
            prov not in short,  # keep the last requests of a daily allowance for when nothing else is left
            primary,
            local_bonus,
            round(pass_rate, 3),
            -round(error_rate, 3),
            -cold_rank,
            speed_score,
            meta.get("context_length") or 0,
        )
        enriched = {**meta, "selection_reason": _model_reason(meta, stats, role, preferred_model)}
        candidates.append((score, enriched))
    candidates.sort(key=lambda item: item[0], reverse=True)
    return [meta for _, meta in candidates]


def _short_accounts() -> set[str]:
    """Providers whose account reports that under a tenth of its daily free requests is left."""
    short = set()
    for a in accounts.list_accounts(include_local=False):
        if providers.nearly_used([r for r in providers.limits_of(a) if r.get("daily") and ": " not in r["name"]]):
            short.add(a["provider"])
    return short


def _limit_reached(exc: urllib.error.HTTPError, model: str) -> ProviderError:
    """Read a 429 properly: which limit it was, when it ends, and whether it covers the whole account."""
    try:
        said = json.loads(exc.read(16384))
        error = said.get("error") if isinstance(said, dict) else (said[0].get("error") if isinstance(said, list) and said else None)
        error = error if isinstance(error, dict) else {}
    except (ValueError, OSError, AttributeError):
        error = {}
    seconds, note, limits = _parse_retry_after(exc.headers), "", []
    meta = error.get("metadata") if isinstance(error.get("metadata"), dict) else {}
    told = {str(k).lower(): v for k, v in (meta.get("headers") or {}).items()} if isinstance(meta.get("headers"), dict) else {}
    today_over, ends = False, None
    whole = "free-models-per" in str(error.get("message") or "")
    if whole:
        until = accounts._reset_time(told.get("x-ratelimit-reset"))
        if until:
            seconds = max(5, int((datetime.fromisoformat(until) - utc_now()).total_seconds()))
        limit = accounts._number(told.get("x-ratelimit-limit"))
        daily = "per-day" in str(error.get("message"))
        if not until and daily:  # documented: the free requests of a day start again at 00:00 UTC
            until = accounts.next_utc_midnight().isoformat()
            seconds = int((accounts.next_utc_midnight() - utc_now()).total_seconds()) + 5
        ends = until
        note = "; the daily free requests are used up" if daily else "; too many free requests this minute"
        if limit is not None:
            limits = [{"name": "Free model requests today" if daily else "Free model requests per minute", "daily": daily, "limit": limit, "remaining": 0, "used": limit,
                       "resets_at": until, "source": "429 answer"}]
    for d in error.get("details") or []:
        if not isinstance(d, dict):
            continue
        if str(d.get("retryDelay") or "").endswith("s"):
            seconds = max(5, int(accounts._number(d["retryDelay"][:-1]) or seconds) + 1)
        for v in d.get("violations") or []:
            if isinstance(v, dict) and v.get("quotaId"):
                per_day, tokens = "PerDay" in v["quotaId"], "Token" in v["quotaId"]
                limit = accounts._number(v.get("quotaValue"))
                note = f"; its free {'tokens' if tokens else 'requests'} {'for today' if per_day else 'per minute'} are used up"
                limits.append({"name": f"{model}: {'tokens' if tokens else 'requests'} per {'day' if per_day else 'minute'}", "unit": "tokens" if tokens else "requests",
                               "limit": limit, "remaining": 0, "used": limit, "daily": per_day,
                               "resets_at": (accounts.next_pacific_midnight() if per_day else utc_now() + timedelta(seconds=seconds)).isoformat(), "source": "429 answer"})
                today_over = today_over or per_day
    if today_over:  # the short retry hint that comes with it does not help. Documented: a day ends at midnight Pacific time
        ends = accounts.next_pacific_midnight().isoformat()
        seconds = int((accounts.next_pacific_midnight() - utc_now()).total_seconds()) + 5
    out = ProviderError("rate_limited", f"429 rate limited on {model}{note}", cooldown_seconds=seconds)
    out.whole_account = whole
    out.resets_at = ends
    used = providers.last_account()
    if limits and used:
        accounts.record_limits(used, limits)
    return out


def call_openrouter(model: str, messages: list[dict[str, str]], timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    cred = providers.credential("openrouter", model)
    if not cred:
        raise ProviderError("auth_missing", "No OpenRouter key is configured.", cooldown_seconds=0)
    if not FREE_MODEL_RE.fullmatch(model):
        raise ProviderError("paid_blocked", f"Refusing non-free model ID: {model}", cooldown_seconds=86400)
    body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "max_tokens": 12288,
        "temperature": 0.1,
        "provider": {
            "allow_fallbacks": False,
            "max_price": {"prompt": 0, "completion": 0, "request": 0},
        },
    }
    if any(p.get("type") == "file" for m in messages if isinstance(m["content"], list) for p in m["content"]):
        body["plugins"] = [{"id": "file-parser", "pdf": {"engine": "native"}}]  # without this it may choose a reader that costs money
    req = urllib.request.Request(
        OPENROUTER_CHAT_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cred['secret']}",
            "User-Agent": "SWARM-auto/2.0",
        },
    )
    started = time.monotonic()
    try:
        with _http_opener(https=True).open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ProviderError("response_too_large", "Response exceeded 2 MiB limit.", cooldown_seconds=60)
            data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise _limit_reached(exc, model) from None
        if exc.code == 401:
            raise ProviderError("auth_failed", "401 authentication failed on OpenRouter", cooldown_seconds=600) from None
        if exc.code == 402:
            raise ProviderError("credit_limit", f"402 credit limit on {model}", cooldown_seconds=1800) from None
        if exc.code == 404:
            raise ProviderError("model_unavailable", f"404 model unavailable: {model}", cooldown_seconds=3600) from None
        if exc.code in (500, 502, 503, 504, 529):
            raise ProviderError("overloaded", f"HTTP {exc.code} from OpenRouter on {model}", cooldown_seconds=45) from None
        raise ProviderError("http_error", f"HTTP {exc.code} from OpenRouter on {model}", cooldown_seconds=300) from None
    except (TimeoutError, urllib.error.URLError, OSError):
        raise ProviderError("timeout", f"Network/timeout error on {model}", cooldown_seconds=120) from None
    except (ValueError, UnicodeError):
        raise ProviderError("invalid_json", f"Invalid JSON response from {model}", cooldown_seconds=180) from None

    latency_ms = round((time.monotonic() - started) * 1000, 1)
    if not isinstance(data, dict) or data.get("error"):
        err = data.get("error") if isinstance(data, dict) else "non-object response"
        raise ProviderError("provider_error", f"Provider error on {model}: {str(err)[:160]}", cooldown_seconds=180)
    usage = data.get("usage") or {}
    cost = usage.get("cost")
    if isinstance(cost, (int, float)) and cost != 0:
        raise ProviderError("nonzero_cost", f"Non-zero cost reported ({cost}) for {model}; blocked.", cooldown_seconds=86400)
    try:
        message = data["choices"][0]["message"]
        content = message.get("content")
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ProviderError("malformed_response", f"Missing assistant content from {model}", cooldown_seconds=120) from None
    if not isinstance(content, str) or not content.strip():
        if message.get("reasoning") or message.get("reasoning_content"):
            raise ProviderError(
                "reasoning_only",
                f"Model {model} returned reasoning without final content (finish_reason={data['choices'][0].get('finish_reason')})",
                cooldown_seconds=900,
            )
        raise ProviderError("empty_response", f"Empty response from {model}", cooldown_seconds=180)
    return {
        "text": content,
        "model": data.get("model") or model,
        "latency_ms": latency_ms,
        "usage": {
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "cost": cost,
        },
        "account_id": cred["account_id"],
    }


def call_gemini(model: str, messages: list[dict[str, str]], timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    cred = _gemini_credential(model)
    if not cred:
        raise ProviderError("auth_missing", "No Gemini key is configured.", cooldown_seconds=0)
    if not GEMINI_FREE_RE.fullmatch(model):
        raise ProviderError("paid_blocked", f"Refusing non-free-tier Gemini model: {model}", cooldown_seconds=86400)
    system_parts = [m["content"] for m in messages if m.get("role") == "system"]
    contents = []
    for m in messages:
        if m.get("role") == "system":
            continue
        role = "model" if m.get("role") == "assistant" else "user"
        contents.append({"role": role, "parts": files.for_gemini(m["content"])})
    body: dict[str, Any] = {
        "contents": contents,
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": LONG_ANSWER, "responseMimeType": "application/json"},
    }
    if system_parts:
        body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
    url = f"{GEMINI_MODELS_URL}/{model}:generateContent"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "SWARM-auto/2.0", "x-goog-api-key": cred["secret"]},
    )
    started = time.monotonic()
    try:
        with _http_opener(https=True).open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ProviderError("response_too_large", "Gemini response exceeded 2 MiB.", cooldown_seconds=60)
            data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise _limit_reached(exc, model) from None
        if exc.code in (401, 403):
            raise ProviderError("auth_failed", f"HTTP {exc.code} authentication failed on Gemini", cooldown_seconds=600) from None
        if exc.code == 404:
            raise ProviderError("model_unavailable", f"404 model unavailable: Gemini {model}", cooldown_seconds=3600) from None
        if exc.code in (500, 502, 503, 504, 529):
            raise ProviderError("overloaded", f"HTTP {exc.code} from Gemini {model}", cooldown_seconds=45) from None
        raise ProviderError("http_error", f"HTTP {exc.code} from Gemini {model}", cooldown_seconds=300) from None
    except (TimeoutError, urllib.error.URLError, OSError):
        raise ProviderError("timeout", f"Network/timeout error on Gemini {model}", cooldown_seconds=120) from None
    except (ValueError, UnicodeError):
        raise ProviderError("invalid_json", f"Invalid JSON from Gemini {model}", cooldown_seconds=180) from None

    latency_ms = round((time.monotonic() - started) * 1000, 1)
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))
    except (KeyError, IndexError, TypeError):
        raise ProviderError("malformed_response", f"Missing content from Gemini {model}", cooldown_seconds=120) from None
    if not text.strip():
        raise ProviderError("empty_response", f"Empty response from Gemini {model}", cooldown_seconds=120)
    usage = data.get("usageMetadata") or {}
    return {
        "text": text,
        "model": model,
        "latency_ms": latency_ms,
        "usage": {
            "prompt_tokens": usage.get("promptTokenCount"),
            "completion_tokens": usage.get("candidatesTokenCount"),
            "cost": None,  # Google reports no price, and SWARM cannot see whether billing is on
        },
        "account_id": cred["account_id"],
    }


def call_ollama(model: str, messages: list[dict[str, str]], timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    body = {"model": model, "messages": messages, "stream": False, "options": {"temperature": 0.1}}
    req = urllib.request.Request(
        OLLAMA_CHAT_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    started = time.monotonic()
    try:
        with _http_opener(https=False).open(req, timeout=timeout) as resp:
            data = json.load(resp)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise ProviderError("ollama_error", f"Ollama request failed for {model}: {exc}", cooldown_seconds=120) from None
    latency_ms = round((time.monotonic() - started) * 1000, 1)
    content = ((data.get("message") or {}).get("content") or "").strip()
    if not content:
        raise ProviderError("empty_response", f"Empty response from Ollama {model}", cooldown_seconds=60)
    return {"text": content, "model": model, "latency_ms": latency_ms, "usage": {"cost": 0}}


PLANS = {"claude": claude, "codex": codex, "antigravity": antigravity, "copilot": copilot}  # programs with their own sign-in
ASKED_ONLY = {"antigravity": antigravity, "copilot": copilot}  # these answer only what the owner sends to them
ON_PC = ("local", "pc")


def call_model(meta: dict[str, Any], messages: list[dict[str, str]], timeout: int = DEFAULT_TIMEOUT,
               on_delta: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Send one request to the model's own provider and record what actually happened."""
    started = time.monotonic()
    providers.forget_account()
    try:
        resp = _dispatch(meta, messages, timeout, on_delta)
    except ProviderError as exc:
        exc.account_id = exc.account_id or PLANS[meta["provider"]].account_id() if meta["provider"] in PLANS else providers.last_account()
        if exc.account_id and meta["provider"] not in (*PLANS, *ON_PC):
            exc.try_other_account = accounts.note_failure(exc.account_id, meta["provider"], meta["model"], exc.category, str(exc), exc.cooldown_seconds, whole_account=exc.whole_account)
        providers.record_request(meta, error=exc, elapsed_ms=(time.monotonic() - started) * 1000)
        _tell_stopped(meta, exc)
        raise
    if resp.get("account_id") and meta["provider"] not in (*PLANS, *ON_PC):
        accounts.record_account_result(resp["account_id"], ok=True)
    providers.record_request(meta, response=resp)
    resp["changes"] = _tell_answered(meta, resp)
    return resp


def _scope() -> str | None:
    """The piece of work that this request belongs to, so that whoever carries it on can be named."""
    ctx = call_context()
    return ctx.get("scope") or (f"{ctx['run_id']}|{ctx.get('subtask')}" if ctx.get("run_id") else None)


def _tell_stopped(meta: dict[str, Any], exc: ProviderError) -> None:
    cancel = call_context().get("cancel")
    if not exc.account_id or cancel is not None and cancel.is_set():
        return
    plan, until = meta["provider"] in PLANS, exc.resets_at
    if plan and exc.category == "rate_limited":
        now = PLANS[meta["provider"]].status()
        until = now["resting_until"] if now.get("until_known", True) else None
    try:
        changes.ran_out(exc.account_id, exc.category, scope=_scope(), until=until, whole=exc.whole_account or plan and exc.category == "rate_limited")
    except OSError:
        pass  # the record of changes must not stop the work


def _tell_answered(meta: dict[str, Any], resp: dict[str, Any]) -> list[dict[str, Any]]:
    """Who took over with this answer, and whether the account that gave it is nearly used up."""
    aid = resp.get("account_id")
    if not aid or not _scope():
        return []
    try:
        out = changes.answered(aid, scope=_scope())
        row = accounts_row(aid)
        full = providers.nearly_used(row["limits"], meta["model"]) if row else None
        if full:
            told = changes.low(aid, until=full.get("resets_at"), reason=f"less than 10% is left of {full['name']}", next_up=lambda: next_in_line(meta["provider"]))
            out += [told] if told else []
        if meta["provider"] in PLANS and PLANS[meta["provider"]].status()["status"] == "resting":  # it answered, and with that it reached its line
            changes.ran_out(aid, "rate_limited", scope=None, until=PLANS[meta["provider"]].status()["resting_until"], whole=True, reason="your plan is nearly used up, and SWARM leaves the rest to you")
        return out
    except OSError:
        return []


def accounts_row(account_id: str) -> dict[str, Any] | None:
    """One account with every limit that is known about it."""
    plan = next((p.account() for p in PLANS.values() if p.account_id() == account_id), None)
    if plan:
        return {**plan, "limits": [{**r, "source": "reported"} for r in plan["limits"]]}
    row = next((a for a in accounts.list_accounts(include_local=False) if a["id"] == account_id), None)
    return {**row, "limits": providers.limits_of(row)} if row else None


def next_in_line(provider: str) -> str | None:
    """The account that would carry on if this provider stopped now."""
    for m in (*claude.leads()[:1], *codex.leads(), *rank_leads(load_state())):
        if m["provider"] != provider:
            if m["provider"] in PLANS:
                return PLANS[m["provider"]].account_id()
            if m["provider"] in ON_PC:
                return "local:qwen" if m["provider"] == "local" else m["key"]
            return (accounts.resolve_account(m["provider"], model=m["model"]) or {}).get("id")
    return None


def _dispatch(meta: dict[str, Any], messages: list[dict[str, str]], timeout: int,
              on_delta: Callable[[str], None] | None = None) -> dict[str, Any]:
    prov = meta["provider"]
    if prov == "claude":  # the owner's own plan, not a free route: it has its own permission and its own limits
        return claude.call(meta["model"], messages, timeout=timeout, on_delta=on_delta)
    if prov == "codex":
        return codex.call(messages, timeout=timeout)
    if prov in ASKED_ONLY:
        return ASKED_ONLY[prov].call(messages, timeout=timeout)
    if accounts.cost_of(prov) == "paid" and not providers.provider_ready(prov):  # checked for every request, whoever chose the model
        raise ProviderError("paid_blocked", f"{prov} bills for each use, and you have not allowed that or today's number of requests is reached.", cooldown_seconds=0)
    if not meta.get("free_verified") and not may_bill(meta):
        raise ProviderError("paid_blocked", f"{meta.get('key')} is not verified free; refused.", cooldown_seconds=86400)
    if prov in providers.load_routing()["disabled_providers"]:
        raise ProviderError("provider_disabled", f"The owner switched {prov} off in Models & Routing.", cooldown_seconds=0)
    if prov in ("openai", "anthropic"):
        return providers.call_native(prov, meta["model"], messages, timeout=timeout)
    if prov == "freellmapi" or prov in accounts.OPENAI_STYLE:
        # A finished app is often longer than the usual limit, and an answer that is cut off is lost. Gemini may write this much.
        room = {"max_tokens": LONG_ANSWER} if str(meta["model"]).startswith("gemini-") and (meta.get("context_length") or 0) >= 200000 else {}
        return providers.call_openai_compatible(prov, meta["model"], messages, timeout=timeout, on_delta=on_delta, **room)
    if prov == "openrouter":
        return call_openrouter(meta["model"], messages, timeout=timeout)
    if prov == "gemini":
        return call_gemini(meta["model"], messages, timeout=timeout)
    if prov == "local":
        return runtime.call(meta["model"], messages, timeout=timeout, on_delta=on_delta)
    if prov == "pc":
        return runtime.call_added(meta["model"], messages, timeout=timeout, on_delta=on_delta)
    if prov == "ollama":
        return call_ollama(meta["model"], messages, timeout=timeout)
    raise ProviderError("unsupported_provider", f"Unsupported provider: {prov}", cooldown_seconds=3600)


def safe_rel_path(value: str, workspace: Path) -> Path:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value or value.startswith("/"):
        raise ValueError(f"Invalid relative path: {value!r}")
    parts = value.split("/")
    if any(p in ("", ".", "..") or p.endswith((" ", ".")) for p in parts):
        raise ValueError(f"Forbidden path component in {value!r}")
    low_parts = [p.lower() for p in parts]
    if any(p in FORBIDDEN_NAMES or p.startswith(".env") or p.endswith((".pem", ".key", ".pfx", ".p12")) for p in low_parts):
        raise PermissionError(f"Protected filename refused: {value!r}")
    if value.lower().startswith("scripts/swarm") or value.lower().startswith("scripts/start-qwen"):
        raise PermissionError(f"SWARM protected core path refused: {value!r}")
    resolved_ws = workspace.resolve()
    target = (resolved_ws.joinpath(*parts)).resolve()
    target.relative_to(resolved_ws)
    return target


def snapshot_workspace(workspace: Path) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    if not workspace.exists():
        return snapshot
    resolved_ws = workspace.resolve()
    for root, dirs, files in os.walk(resolved_ws):
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS)
        for fname in sorted(files):
            fpath = Path(root) / fname
            rel = fpath.relative_to(resolved_ws).as_posix()
            if len(snapshot) >= MAX_WORKSPACE_FILES:
                return snapshot
            try:
                if fpath.stat().st_size > MAX_FILE_BYTES:
                    continue
                body = fpath.read_text(encoding="utf-8", errors="replace")
                if len(body) > 32768 and "\0" in body[:4096]:
                    continue  # a picture or another program's file
                snapshot[rel] = body
            except OSError:
                continue
    return snapshot


def detect_project_profile(workspace_files: dict[str, str], goal: str) -> dict[str, Any]:
    names = list(workspace_files.keys())
    has_py = any(n.endswith(".py") for n in names) or "python" in goal.lower()
    has_js = any(n.endswith((".js", ".ts", ".html", ".css")) for n in names)
    if any(n in ("pytest.ini", "conftest.py") for n in names) or "pytest" in goal.lower():
        framework = "pytest"
    elif has_py or not has_js:
        framework = "unittest"
    else:
        framework = "none"
    if has_py and has_js:
        role = "general-eng"
    elif has_js and not has_py:
        role = "frontend-dev"
    else:
        role = "python-dev"
    return {
        "language": "python" if has_py or not has_js else "javascript",
        "test_framework": framework,
        "primary_role": role,
        "existing_files": len(names),
    }


def extract_json_object(text: str) -> dict[str, Any]:
    stripped = text.strip()
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    for match in re.finditer(r"```(?:json)?\s*\n(.*?)```", stripped, flags=re.DOTALL | re.IGNORECASE):
        try:
            parsed = json.loads(match.group(1).strip())
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            continue
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        body = stripped[start:end + 1]
        try:
            parsed = json.loads(body)
        except ValueError as exc:
            # Code inside JSON often has lone backslashes (\\d) or raw line breaks. Keep them literally; structure must still be valid.
            fixed = re.sub(r'\\(["\\/bfnrt]|u[0-9a-fA-F]{4})|\\', lambda m: m.group(0) if m.group(1) else r"\\", body)
            try:
                parsed = json.loads(fixed, strict=False)
            except ValueError:
                # A stray brace or remark after a complete answer is harmless. A second object is not: it may contradict the first.
                try:
                    parsed, stop = json.JSONDecoder(strict=False).raw_decode(fixed)
                except ValueError:
                    raise exc from None
                if "{" in fixed[stop:]:
                    raise exc from None
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("No valid JSON object found in model response.")


def validate_test_argv(argv: Any) -> list[str]:
    if not isinstance(argv, list) or len(argv) < 3 or not all(isinstance(x, str) and x for x in argv):
        raise ValueError("tests must be an argv list like ['python', '-m', 'unittest', 'discover', '-v'].")
    if argv[0] not in ("python", "python3") or argv[1] != "-m" or argv[2] not in ("unittest", "pytest"):
        raise ValueError("Only python -m unittest or python -m pytest commands are allowed.")
    for arg in argv[3:]:
        if ".." in arg or ":" in arg or arg.startswith("/"):
            raise ValueError(f"Unsafe test argument: {arg!r}")
    return argv


def parse_agent_plan(raw_text: str) -> dict[str, Any]:
    obj = extract_json_object(raw_text)
    files = obj.get("files") or []
    patches = obj.get("patches") or []
    if not isinstance(files, list) or not isinstance(patches, list):
        raise ValueError("'files' and 'patches' must be lists.")
    if not files and not patches:
        raise ValueError("Plan must contain at least one entry in 'files' or 'patches'.")
    if len(files) + len(patches) > 25:
        raise ValueError("Too many file/patch entries (max 25).")
    cleaned_files: list[dict[str, str]] = []
    for entry in files:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str) or not isinstance(entry.get("content"), str):
            raise ValueError("Each file entry must have string 'path' and 'content'.")
        if len(entry["content"].encode("utf-8")) > MAX_WRITE_BYTES:
            raise ValueError(f"File too large: {entry['path']}")
        cleaned_files.append({"path": entry["path"], "content": entry["content"]})
    cleaned_patches: list[dict[str, str]] = []
    for entry in patches:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("path"), str)
            or not isinstance(entry.get("target"), str)
            or not entry["target"]
            or not isinstance(entry.get("replacement"), str)
        ):
            raise ValueError("Each patch entry must have string 'path', non-empty 'target', and 'replacement'.")
        cleaned_patches.append({
            "path": entry["path"],
            "target": entry["target"],
            "replacement": entry["replacement"],
        })
    tests_raw = obj.get("tests") or ["python", "-m", "unittest", "discover", "-v"]
    tests = validate_test_argv(tests_raw)
    return {
        "plan": str(obj.get("plan") or "")[:1500],
        "steps": [str(s)[:300] for s in (obj.get("steps") or [])[:12]] if isinstance(obj.get("steps"), list) else [],
        "files": cleaned_files,
        "patches": cleaned_patches,
        "tests": tests,
        "summary": str(obj.get("summary") or "")[:1500],
    }


def parse_review_response(raw_text: str) -> dict[str, Any]:
    obj = extract_json_object(raw_text)
    verdict = str(obj.get("verdict") or "pass").lower()
    if verdict not in ("pass", "needs_fix"):
        verdict = "pass"
    issues = []
    for item in (obj.get("critical_issues") or [])[:10]:
        if isinstance(item, str) and item.strip():
            issues.append(item.strip()[:400])
    suggestions = []
    for item in (obj.get("suggestions") or [])[:10]:
        if isinstance(item, str) and item.strip():
            suggestions.append(item.strip()[:300])
    return {
        "verdict": "needs_fix" if verdict == "needs_fix" and issues else "pass",
        "critical_issues": issues,
        "suggestions": suggestions,
        "summary": str(obj.get("summary") or "")[:600],
    }


def build_messages(goal: str, workspace_files: dict[str, str], failure_context: str | None = None, profile: dict[str, Any] | None = None) -> list[dict[str, str]]:
    system = (
        "You are an autonomous software engineering agent inside SWARM. "
        "Respond with ONLY a single valid JSON object (no extra text) matching this exact schema:\n"
        "{\n"
        '  "plan": "short clear plan",\n'
        '  "steps": ["step 1", "step 2"],\n'
        '  "files": [{"path": "relative/posix/path.py", "content": "complete file contents"}],\n'
        '  "patches": [{"path": "existing/file.py", "target": "exact unique snippet", "replacement": "new snippet"}],\n'
        '  "tests": ["python", "-m", "unittest", "discover", "-v"],\n'
        '  "summary": "short summary of changes"\n'
        "}\n"
        "Rules:\n"
        "- For new files, use 'files'. For small edits to existing files, prefer 'patches' (exact unique target) to preserve unrelated code.\n"
        "- Keep code and tests concise, clean, and well-structured (no unnecessary boilerplate docstrings).\n"
        "- Include complete, runnable file contents (never ellipses or TODO stubs).\n"
        "- Prefer Python standard library only so code runs with zero installs.\n"
        "- Always include real unit tests named test_*.py using unittest (or pytest if requested).\n"
        "- Keep CLI/UI apps runnable and clean. Ensure imports match filenames.\n"
        "- Paths must be relative POSIX paths inside the workspace."
    )
    parts = [f"TASK:\n{goal}"]
    if profile:
        parts.append(f"DETECTED PROJECT PROFILE: language={profile['language']}, test_framework={profile['test_framework']}, role={profile['primary_role']}")
    if workspace_files:
        parts.append("CURRENT WORKSPACE FILES:")
        for rel, content in sorted(workspace_files.items()):
            parts.append(f"--- {rel} ---\n{content[:12000]}")
    else:
        parts.append("CURRENT WORKSPACE FILES: (empty directory)")
    if failure_context:
        parts.append(
            "PREVIOUS ATTEMPT FAILED. Diagnose the root cause and return the corrected JSON (use 'patches' for small edits):\n"
            + failure_context[:6000]
        )
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n\n".join(parts)}]


def unified_diff_map(before_files: dict[str, str], after_files: dict[str, str], changed_rels: list[str], max_chars: int = 8000) -> dict[str, str]:
    """Produce readable unified diffs for created/modified files."""
    diffs: dict[str, str] = {}
    for rel in changed_rels:
        old = before_files.get(rel, "").splitlines(keepends=True)
        new = after_files.get(rel, "").splitlines(keepends=True)
        if old == new:
            continue
        lines = list(difflib.unified_diff(old, new, fromfile=f"a/{rel}", tofile=f"b/{rel}", n=3))
        text = "".join(lines)
        if len(text) > max_chars:
            text = text[:max_chars] + "\n... [diff truncated]\n"
        diffs[rel] = redact(text)
    return diffs


def classify_failure(test_result: dict[str, Any]) -> str:
    """Classify test or compile failure for structured repair diagnostics."""
    if test_result.get("exit_code") == 0:
        return "none"
    if test_result.get("exit_code") == -1:
        return "timeout"
    blob = ((test_result.get("stdout") or "") + "\n" + (test_result.get("stderr") or "")).lower()
    if "py_compile" in " ".join(test_result.get("argv") or []) or "syntaxerror" in blob or "indentationerror" in blob:
        return "syntax"
    if "importerror" in blob or "modulenotfounderror" in blob:
        return "import"
    if "assertionerror" in blob or "fail:" in blob:
        return "assertion"
    if "httperror" in blob or "status code" in blob or "404" in blob or "500" in blob:
        return "http_api"
    if "traceback" in blob or "exception" in blob or "error:" in blob:
        return "runtime"
    return "other"


def mainlead_review_plan(
    goal: str,
    plan: dict[str, Any],
    profile: dict[str, Any],
    existing_files: dict[str, str],
) -> dict[str, Any]:
    """Deterministic Mainlead supervisory review of an Orchestrator/Specialist plan."""
    concerns: list[str] = []
    files = plan.get("files") or []
    patches = plan.get("patches") or []
    touched = [e["path"] for e in files] + [e["path"] for e in patches]

    # Check if existing project is being heavily overwritten instead of patched.
    overwrites = [e["path"] for e in files if e["path"] in existing_files]
    if overwrites and not patches:
        concerns.append(f"Full overwrite of existing file(s): {', '.join(overwrites[:5])}; verify unrelated behavior is preserved.")

    # Check if goal implies tests/validation and test files exist or are planned.
    goal_low = goal.lower()
    has_existing_tests = any("test" in k.lower() for k in existing_files)
    touches_tests = any("test" in p.lower() for p in touched)
    if ("test" in goal_low or "feature" in goal_low or "bug" in goal_low) and not (has_existing_tests or touches_tests):
        concerns.append("No test file is present or planned for this change.")

    # Reject completely empty plans.
    if not touched:
        return {"approved": False, "mode": "single-specialist", "concerns": ["Plan proposes no file edits or patches."], "summary": "Plan rejected: no changes proposed."}

    # Decide single vs multi-specialist coordination.
    has_backend = any(p.endswith(".py") for p in touched) or profile.get("language") == "python"
    has_frontend = any(p.endswith((".html", ".css", ".js", ".ts")) for p in touched)
    mode = "multi-specialist" if (has_backend and has_frontend) else "single-specialist"
    summary = f"Approved ({mode}); {len(touched)} file action(s)" + (f", {len(concerns)} note(s)." if concerns else ".")
    return {"approved": True, "mode": mode, "concerns": concerns, "summary": summary}


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            code = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(handle)
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _lock_is_active(lock_file: Path) -> bool:
    """Return True if lockfile belongs to a live process; remove stale locks."""
    if not lock_file.exists():
        return False
    try:
        raw = lock_file.read_text(encoding="utf-8").strip()
        if raw.startswith("{"):
            info = json.loads(raw)
            pid = int(info.get("pid") or 0)
            if pid > 0 and _is_pid_alive(pid):
                return True
            lock_file.unlink(missing_ok=True)
            return False
        # Legacy timestamp-only lockfile: treat as stale if older than 15 minutes.
        started = datetime.fromisoformat(raw)
        if started.tzinfo is not None and (utc_now() - started) < timedelta(minutes=15):
            return True
        lock_file.unlink(missing_ok=True)
        return False
    except (OSError, ValueError, TypeError):
        return False


def detect_interrupted_runs(runs_dir: Path = RUNS_DIR, locks_dir: Path = LOCKS_DIR) -> list[dict[str, Any]]:
    """Find runs left in running/interrupted state without an active lockfile."""
    if not runs_dir.exists():
        return []
    found: list[dict[str, Any]] = []
    for path in sorted(runs_dir.glob("*.json"), reverse=True)[:50]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        status = data.get("status")
        run_id = data.get("id") or path.stem
        lock_file = locks_dir / f"{run_id}.lock"
        if status in ("running", "interrupted") and not _lock_is_active(lock_file):
            found.append({
                "id": run_id,
                "status": "interrupted" if status == "running" else status,
                "stage": data.get("stage"),
                "workspace": data.get("workspace"),
                "goal": (data.get("goal") or "")[:120],
                "attempts_done": len(data.get("attempts") or []),
                "files_written": data.get("files_written") or [],
                "resumable": bool(data.get("workspace")) and status != "cancelled",
                "checkpoint": data.get("checkpoint"),
            })
    return found


def build_review_messages(goal: str, workspace_files: dict[str, str], test_output: str, diffs: dict[str, str] | None = None) -> list[dict[str, str]]:
    system = (
        "You are an independent SWARM code reviewer. Examine the implementation for real bugs, "
        "broken imports, missing edge cases, security mistakes, or untested requirements. "
        "Do NOT block on subjective style preferences. Respond with ONLY valid JSON:\n"
        "{\n"
        '  "verdict": "pass" or "needs_fix",\n'
        '  "critical_issues": ["only real functional/security bugs"],\n'
        '  "suggestions": ["optional non-blocking improvements"],\n'
        '  "summary": "1-2 sentence review summary"\n'
        "}"
    )
    parts = [f"ORIGINAL TASK:\n{goal}"]
    if diffs:
        parts.append("UNIFIED DIFFS:")
        for rel, dtext in sorted(diffs.items()):
            parts.append(f"--- diff {rel} ---\n{dtext[:8000]}")
    parts.append("IMPLEMENTATION FILES:")
    for rel, content in sorted(workspace_files.items()):
        parts.append(f"--- {rel} ---\n{content[:16000]}")
    parts.append(f"TEST OUTPUT:\n{test_output[:4000]}")
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n\n".join(parts)}]


def apply_patches(workspace: Path, patches: list[dict[str, str]]) -> list[str]:
    """Apply exact, unambiguous search/replace patches to existing files and verify."""
    if not patches:
        return []
    modified: list[str] = []
    # Validate all targets first so a failure doesn't partially apply.
    planned: list[tuple[str, Path, str, str]] = []
    staged: dict[Path, str] = {}
    for entry in patches:
        rel = entry["path"]
        target_path = safe_rel_path(rel, workspace)
        if not target_path.exists():
            raise FileNotFoundError(f"Patch target file does not exist: {rel}")
        current = staged.get(target_path)
        if current is None:
            current = target_path.read_text(encoding="utf-8")
        count = current.count(entry["target"])
        if count == 0:
            raise ValueError(f"Patch target text not found in {rel}.")
        if count > 1:
            first = entry["target"].strip().splitlines()[:1] or [""]
            places = [line.strip()[:160] for line in current.splitlines() if first[0] in line][:6]
            raise ValueError(f"Patch target text is ambiguous ({count} matches) in {rel}. Send one patch for each place, each with enough of its line to be unique. The places: " + " | ".join(places))
        updated = current.replace(entry["target"], entry["replacement"], 1)
        staged[target_path] = updated
        planned.append((rel, target_path, entry["replacement"], updated))

    written_paths: set[Path] = set()
    for rel, target_path, _, _ in planned:
        if target_path in written_paths:
            continue
        expected_full = staged[target_path]  # with every edit to this file, not only the first
        fd, tmp_name = tempfile.mkstemp(dir=target_path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(expected_full)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, target_path)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        # Re-read modified file to confirm exact write.
        reread = target_path.read_text(encoding="utf-8")
        if reread != expected_full.replace("\r\n", "\n").replace("\r", "\n"):
            raise IOError(f"Post-write verification failed for {rel}.")
        written_paths.add(target_path)
        modified.append(rel)
    return modified


def apply_files(workspace: Path, files: list[dict[str, str]]) -> dict[str, list[str]]:
    workspace.mkdir(parents=True, exist_ok=True)
    resolved = [(entry["path"], safe_rel_path(entry["path"], workspace), entry["content"]) for entry in files]
    created: list[str] = []
    modified: list[str] = []
    for rel, target, content in resolved:
        existed = target.exists()
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, target)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        (modified if existed else created).append(rel)
    return {"created": created, "modified": modified}


def compile_check_python(workspace: Path, rel_paths: list[str]) -> list[str]:
    errors: list[str] = []
    for rel in rel_paths:
        if not rel.endswith(".py"):
            continue
        target = workspace / rel
        if not target.exists():
            continue
        try:
            py_compile.compile(str(target), doraise=True)
        except py_compile.PyCompileError as exc:
            errors.append(f"{rel}: {exc.msg}")
    return errors


def _parse_test_counts(output: str) -> dict[str, int | None]:
    ran = None
    failed = None
    m_ran = re.search(r"Ran\s+(\d+)\s+tests?\s+in", output)
    if m_ran:
        ran = int(m_ran.group(1))
        m_fail = re.search(r"failures=(\d+)", output)
        m_err = re.search(r"errors=(\d+)", output)
        failed = (int(m_fail.group(1)) if m_fail else 0) + (int(m_err.group(1)) if m_err else 0)
        return {"total": ran, "passed": max(0, ran - failed), "failed": failed}
    m_p = re.search(r"(\d+)\s+passed", output)
    m_f = re.search(r"(\d+)\s+failed", output)
    if m_p or m_f:
        p = int(m_p.group(1)) if m_p else 0
        f = int(m_f.group(1)) if m_f else 0
        return {"total": p + f, "passed": p, "failed": f}
    return {"total": None, "passed": None, "failed": None}


def run_tests(workspace: Path, argv: list[str], timeout: int = DEFAULT_TEST_TIMEOUT) -> dict[str, Any]:
    cmd = [sys.executable] + argv[1:]
    env = scrubbed_env()  # generated tests must not be able to read API keys
    started = time.monotonic()
    try:
        proc = subprocess.run(
            cmd, cwd=workspace, shell=False, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, env=env,
        )
        combined = proc.stdout + "\n" + proc.stderr
        counts = _parse_test_counts(combined)
        return {
            "argv": argv,
            "exit_code": proc.returncode,
            "stdout": redact(proc.stdout)[:16384],
            "stderr": redact(proc.stderr)[:16384],
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
            **counts,
        }
    except subprocess.TimeoutExpired:
        return {
            "argv": argv,
            "exit_code": -1,
            "stdout": "",
            "stderr": f"Test command timed out after {timeout}s.",
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
            "total": None,
            "passed": None,
            "failed": None,
        }


def run_task(
    goal: str,
    workspace: Path,
    *,
    state: dict[str, Any],
    max_attempts: int = 6,
    preferred_model: str | None = None,
    enable_review: bool = True,
    caller: Callable[..., dict[str, Any]] = call_model,
    timeout: int = DEFAULT_TIMEOUT,
    test_timeout: int = DEFAULT_TEST_TIMEOUT,
    runs_dir: Path = RUNS_DIR,
    state_file: Path = STATE_FILE,
    locks_dir: Path = LOCKS_DIR,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: threading.Event | None = None,
    existing_record: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if existing_record is not None:
        record = existing_record
        run_id = record["id"]
        record["status"] = "running"
        record["resumable"] = False
        record["finished_at"] = None
    else:
        run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
        record = {
            "id": run_id,
            "goal": goal,
            "workspace": str(workspace),
            "started_at": iso_now(),
            "finished_at": None,
            "status": "running",
            "stage": "task_received",
            "resumable": False,
            "checkpoint": None,
            "hierarchy": {
                "mainlead": "deterministic-supervisory",
                "orchestrator": "deterministic-router",
                "specialists_used": [],
            },
            "profile": None,
            "files_inspected": [],
            "plan": None,
            "plan_steps": [],
            "mainlead_plan_review": None,
            "selected_model": None,
            "last_repair_model": None,
            "switches": [],
            "attempts": [],
            "files_created": [],
            "files_modified": [],
            "files_written": [],
            "diffs": {},
            "failure_classification": None,
            "final_test": None,
            "review": None,
            "reported_cost": 0.0,
            "cost_complete": True,
            "events": [],
            "summary": None,
        }

    locks_dir.mkdir(parents=True, exist_ok=True)
    lock_file = locks_dir / f"{run_id}.lock"
    if _lock_is_active(lock_file):
        raise RuntimeError(f"Run {run_id} is already executing (lockfile present).")
    lock_file.write_text(json.dumps({"pid": os.getpid(), "started_at": iso_now()}), encoding="utf-8")

    def emit(event_type: str, message: str, *, role: str = "orchestrator", model: str | None = None, data: dict[str, Any] | None = None):
        ev = {
            "at": iso_now(),
            "type": event_type,
            "role": role,
            "model": model,
            "message": redact(message)[:400],
        }
        if data:
            ev["data"] = data
        record["stage"] = event_type
        record["events"].append(ev)
        if on_event:
            try:
                on_event(ev)
            except Exception:
                pass

    def save_checkpoint(stage: str):
        record["checkpoint"] = {
            "stage": stage,
            "at": iso_now(),
            "attempts_done": len(record["attempts"]),
            "files_written": list(record["files_written"]),
        }

    def check_cancelled() -> bool:
        if cancel_event and cancel_event.is_set():
            record["status"] = "cancelled"
            record["resumable"] = False
            record["summary"] = "Task cancelled by owner."
            emit("task_cancelled", "Execution cancelled by owner.", role="mainlead")
            return True
        return False

    def add_specialist(role: str, model_k: str):
        entry = {"role": role, "model": model_k}
        if entry not in record["hierarchy"]["specialists_used"]:
            record["hierarchy"]["specialists_used"].append(entry)

    def track_cost(usage: dict[str, Any] | None):
        if not isinstance(usage, dict) or usage.get("cost") is None:
            record["cost_complete"] = False
            return
        try:
            record["reported_cost"] = round(record["reported_cost"] + float(usage["cost"]), 6)
        except (TypeError, ValueError):
            record["cost_complete"] = False

    def persist_run() -> str:
        run_file = runs_dir / f"{run_id}.json"
        atomic_write_json(run_file, record)
        record["record_path"] = str(run_file)
        return str(run_file)

    try:
        ws_before = snapshot_workspace(workspace)
        record["files_inspected"] = sorted(ws_before.keys())
        profile = detect_project_profile(ws_before, goal)
        record["profile"] = profile
        if existing_record is not None:
            emit("task_resumed", f"Resuming run {run_id} from checkpoint ({len(ws_before)} current file(s)).", role="mainlead")
        else:
            emit("task_received", f"Objective received: {goal[:120]}", role="mainlead")
        emit(
            "workspace_inspected",
            f"Detected {profile['language']} project ({profile['test_framework']}), {profile['existing_files']} existing file(s).",
            role="orchestrator",
            data=profile,
        )
        save_checkpoint("workspace_inspected")
        persist_run()

        excluded: set[str] = {a.get("model_key") for a in record["attempts"] if a.get("error") and a.get("model_key")}
        failure_context: str | None = None
        if record.get("final_test") and record["final_test"].get("exit_code", 0) != 0:
            ft = record["final_test"]
            failure_context = (
                f"Previous test failed ({classify_failure(ft)}): {' '.join(ft.get('argv') or [])}\n"
                f"STDOUT:\n{ft.get('stdout', '')}\nSTDERR:\n{ft.get('stderr', '')}"
            )
        elif record.get("review") and record["review"].get("verdict") == "needs_fix" and record["review"].get("critical_issues"):
            failure_context = "Independent code review found critical issues:\n- " + "\n- ".join(record["review"]["critical_issues"])
        last_model_key: str | None = record.get("selected_model")
        primary_role = profile["primary_role"]
        all_created: set[str] = set(record.get("files_created") or [])
        all_modified: set[str] = set(record.get("files_modified") or [])
        all_diffs: dict[str, str] = dict(record.get("diffs") or {})
        review_done = bool(record.get("review") and record["review"].get("verdict") in ("pass", "needs_fix"))
        start_attempt = len(record["attempts"]) + 1
        last_test_result: dict[str, Any] | None = record.get("final_test")
        last_coder_key: str | None = record.get("selected_model")

        def run_final_review(exclude_keys: set[str], test_res: dict[str, Any] | None, *, label: str) -> dict[str, Any]:
            nonlocal review_done
            review_candidates = rank_models(state, exclude=exclude_keys, role="code-reviewer")
            if not review_candidates:
                rev_skip = {
                    "verdict": "skipped",
                    "reviewer_model": None,
                    "summary": "Review skipped: no eligible independent free model available.",
                    "critical_issues": [],
                    "suggestions": [],
                }
                record["review"] = rev_skip
                emit("review_result", rev_skip["summary"], role="code-reviewer")
                return rev_skip
            rev_meta = review_candidates[0]
            rev_key = rev_meta["key"]
            review_done = True
            emit("review_started", f"Requesting {label} from {rev_key}...", role="code-reviewer", model=rev_key)
            test_blob = ""
            if test_res:
                test_blob = f"EXIT CODE: {test_res.get('exit_code')}\n{test_res.get('stdout', '')}\n{test_res.get('stderr', '')}"
            try:
                rev_resp = caller(
                    rev_meta,
                    build_review_messages(goal, snapshot_workspace(workspace), test_blob, diffs=all_diffs),
                    timeout=min(timeout, 60),
                )
                track_cost(rev_resp.get("usage"))
                rev_data = parse_review_response(rev_resp["text"])
                rev_data["reviewer_model"] = rev_key
                record["review"] = rev_data
                add_specialist("code-reviewer", rev_key)
                record_outcome(state, rev_key, latency_ms=rev_resp.get("latency_ms") or 0, call_ok=True, role="code-reviewer")
                save_state(state, state_file)
                emit("review_result", f"Review verdict: {rev_data['verdict']} ({len(rev_data['critical_issues'])} critical issue(s)).", role="code-reviewer", model=rev_key, data=rev_data)
                return rev_data
            except (ProviderError, ValueError) as exc:
                rev_skip = {
                    "verdict": "skipped",
                    "reviewer_model": rev_key,
                    "summary": f"Review skipped ({rev_key}): {redact(str(exc))[:200]}",
                    "critical_issues": [],
                    "suggestions": [],
                }
                record["review"] = rev_skip
                emit("review_result", rev_skip["summary"], role="code-reviewer", model=rev_key)
                return rev_skip

        for attempt_no in range(start_attempt, max_attempts + 1):
            if check_cancelled():
                break
            is_repair = failure_context is not None
            candidates = rank_models(state, exclude=excluded, preferred_model=preferred_model if attempt_no == start_attempt else None, role=primary_role)
            if not candidates:
                record["status"] = "blocked"
                record["resumable"] = True
                record["summary"] = "No eligible free models available (all failed or cooled down)."
                emit("task_blocked", record["summary"], role="orchestrator")
                break
            meta = candidates[0]
            key = meta["key"]
            reason = meta.get("selection_reason") or "best available free model"
            if last_model_key and last_model_key != key:
                record["switches"].append({"attempt": attempt_no, "from": last_model_key, "to": key, "reason": "fallback" if not is_repair else "repair-switch"})
                emit("model_switched", f"Switched {last_model_key} -> {key}", role="orchestrator", model=key)
            last_model_key = key
            record["selected_model"] = key
            add_specialist(primary_role, key)

            stage_label = "repair_started" if is_repair else "planning_started"
            emit("model_selected", f"Selected {key} ({reason}) for {primary_role}.", role="orchestrator", model=key)
            emit(stage_label, f"Attempt {attempt_no}/{max_attempts}: {'repairing previous failure' if is_repair else 'planning and implementing'}.", role=primary_role, model=key)
            emit("model_request_started", f"Calling {key}...", role=primary_role, model=key)
            persist_run()

            ws_files = snapshot_workspace(workspace)
            messages = build_messages(goal, ws_files, failure_context, profile=profile)
            attempt_info: dict[str, Any] = {
                "attempt": attempt_no,
                "kind": "repair" if is_repair else "implement",
                "role": primary_role,
                "model_key": key,
                "provider": meta["provider"],
                "model": meta["model"],
                "selection_reason": reason,
                "started_at": iso_now(),
            }
            try:
                resp = caller(meta, messages, timeout=timeout)
                attempt_info["latency_ms"] = resp.get("latency_ms")
                attempt_info["usage"] = resp.get("usage")
                track_cost(resp.get("usage"))
                emit("model_response_received", f"Response from {key} in {resp.get('latency_ms')} ms.", role=primary_role, model=key)
            except ProviderError as exc:
                attempt_info["error"] = f"{exc.category}: {exc}"
                record["attempts"].append(attempt_info)
                record_outcome(state, key, latency_ms=0, call_ok=False, error_category=exc.category, role=primary_role)
                set_cooldown(state, key, exc.cooldown_seconds, exc.category)
                excluded.add(key)
                save_state(state, state_file)
                emit("error_detected", f"{key} failed ({exc.category}): {exc}", role="orchestrator", model=key)
                save_checkpoint("provider_error")
                persist_run()
                continue

            if check_cancelled():
                break

            try:
                plan = parse_agent_plan(resp["text"])
            except (ValueError, PermissionError) as exc:
                attempt_info["error"] = f"invalid_plan: {exc}"
                record["attempts"].append(attempt_info)
                record_outcome(state, key, latency_ms=resp.get("latency_ms") or 0, call_ok=True, task_passed=False, error_category="invalid_plan", role=primary_role)
                failure_context = f"Your previous output could not be parsed: {exc}"
                excluded.add(key)
                save_state(state, state_file)
                emit("error_detected", f"Invalid plan from {key}: {exc}", role="orchestrator", model=key)
                save_checkpoint("invalid_plan")
                persist_run()
                continue

            # Mainlead supervisory plan review before writing any files.
            plan_check = mainlead_review_plan(goal, plan, profile, ws_files)
            record["mainlead_plan_review"] = plan_check
            emit("plan_reviewed", f"Mainlead plan review: {plan_check['summary']}", role="mainlead", model=key, data=plan_check)
            if not plan_check["approved"]:
                attempt_info["error"] = "plan_rejected: " + plan_check["summary"]
                record["attempts"].append(attempt_info)
                failure_context = "Mainlead rejected the plan: " + "; ".join(plan_check["concerns"])
                excluded.add(key)
                save_checkpoint("plan_rejected")
                persist_run()
                continue

            record["plan"] = plan["plan"]
            record["plan_steps"] = plan["steps"]

            try:
                applied = apply_files(workspace, plan["files"]) if plan["files"] else {"created": [], "modified": []}
                patched = apply_patches(workspace, plan["patches"]) if plan["patches"] else []
                for rel in patched:
                    if rel not in applied["modified"]:
                        applied["modified"].append(rel)
            except (ValueError, PermissionError, OSError) as exc:
                attempt_info["error"] = f"write_failed: {exc}"
                record["attempts"].append(attempt_info)
                record_outcome(state, key, latency_ms=resp.get("latency_ms") or 0, call_ok=True, task_passed=False, error_category="write_failed", role=primary_role)
                failure_context = f"File write/patch rejected: {exc}"
                save_state(state, state_file)
                emit("error_detected", f"File write/patch rejected: {exc}", role="orchestrator", model=key)
                save_checkpoint("write_failed")
                persist_run()
                continue

            ws_after = snapshot_workspace(workspace)
            all_created.update(applied["created"])
            all_modified.update(applied["modified"])
            written = applied["created"] + applied["modified"]
            step_diffs = unified_diff_map(ws_before, ws_after, sorted(all_created | all_modified))
            all_diffs.update(step_diffs)
            record["files_created"] = sorted(all_created)
            record["files_modified"] = sorted(all_modified)
            record["files_written"] = sorted(all_created | all_modified)
            record["diffs"] = all_diffs
            if patched:
                attempt_info["patches_applied"] = patched
            emit(
                "files_written",
                f"Wrote {len(written)} file(s)" + (f" ({len(patched)} patched)" if patched else "") + f": {', '.join(written)}",
                role=primary_role,
                model=key,
                data={**applied, "patched": patched},
            )
            save_checkpoint("files_written")

            compile_errors = compile_check_python(workspace, written)
            if compile_errors:
                test_result = {
                    "argv": ["python", "-m", "py_compile"],
                    "exit_code": 1,
                    "stdout": "",
                    "stderr": "\n".join(compile_errors),
                    "elapsed_ms": 0.0,
                    "total": len(written),
                    "passed": max(0, len(written) - len(compile_errors)),
                    "failed": len(compile_errors),
                }
                emit("test_result", f"Syntax/compile check failed: {compile_errors[0]}", role="qa-tester", data=test_result)
            else:
                emit("tests_started", f"Running {' '.join(plan['tests'])}", role="qa-tester")
                test_result = run_tests(workspace, plan["tests"], timeout=test_timeout)
                emit(
                    "test_result",
                    f"Tests {'PASSED' if test_result['exit_code'] == 0 else 'FAILED'} (exit {test_result['exit_code']}, {test_result['elapsed_ms']} ms).",
                    role="qa-tester",
                    data={"exit_code": test_result["exit_code"], "total": test_result.get("total"), "passed": test_result.get("passed"), "failed": test_result.get("failed")},
                )
            add_specialist("qa-tester", "local-python-runner")

            fclass = classify_failure(test_result)
            record["failure_classification"] = None if fclass == "none" else fclass
            last_test_result = test_result
            last_coder_key = key

            passed = test_result["exit_code"] == 0
            attempt_info.update({
                "plan": plan["plan"],
                "files_written": written,
                "test_exit_code": test_result["exit_code"],
                "test_elapsed_ms": test_result["elapsed_ms"],
                "failure_class": fclass,
            })
            record["attempts"].append(attempt_info)
            record["final_test"] = test_result
            record_outcome(state, key, latency_ms=resp.get("latency_ms") or 0, call_ok=True, task_passed=passed, role=primary_role)
            save_state(state, state_file)
            save_checkpoint("tested")

            if passed:
                if is_repair:
                    record["last_repair_model"] = key
                if enable_review and not review_done and not check_cancelled():
                    rev_data = run_final_review({key} | excluded, test_result, label="independent review")
                    if rev_data["verdict"] == "needs_fix" and attempt_no < max_attempts:
                        failure_context = "Independent code review found critical issues:\n- " + "\n- ".join(rev_data["critical_issues"])
                        excluded.add(key)
                        save_checkpoint("review_needs_fix")
                        persist_run()
                        continue
                record["status"] = "succeeded"
                record["resumable"] = False
                record["summary"] = plan["summary"] or plan["plan"] or "All tests passed."
                save_checkpoint("completed")
                emit("final_verification", "All tests passed and verification completed.", role="mainlead", model=key)
                emit("task_completed", record["summary"], role="mainlead", model=key)
                break

            failure_context = (
                f"Test failure classified as '{fclass}' (exit {test_result['exit_code']}): {' '.join(test_result['argv'])}\n"
                f"STDOUT:\n{test_result['stdout']}\nSTDERR:\n{test_result['stderr']}"
            )
            emit("error_detected", f"Test failure ({fclass}); switching to another model for repair.", role="orchestrator", model=key)
            excluded.add(key)
            save_checkpoint("awaiting_repair")
            persist_run()

        if record["status"] == "running":
            record["status"] = "failed"
            record["resumable"] = True
            if last_test_result and last_test_result.get("exit_code") == 0 and (record.get("review") or {}).get("verdict") == "needs_fix":
                record["summary"] = f"Tests passed, but independent review requested fixes after {len(record['attempts'])} attempt(s)."
            else:
                record["summary"] = f"Tests did not pass after {len(record['attempts'])} attempt(s)."
            # Always run bounded final independent review even after repair budget is exhausted.
            if enable_review and not review_done and not check_cancelled():
                run_final_review({last_coder_key} if last_coder_key else set(), last_test_result, label="final post-budget review")
            save_checkpoint("failed")
            emit("task_failed", record["summary"], role="mainlead")
    finally:
        record["finished_at"] = iso_now()
        persist_run()
        try:
            if lock_file.exists():
                lock_file.unlink()
        except OSError:
            pass
    return record


def resume_task(
    run_id: str,
    *,
    state: dict[str, Any],
    extra_attempts: int = 3,
    enable_review: bool = True,
    caller: Callable[..., dict[str, Any]] = call_model,
    timeout: int = DEFAULT_TIMEOUT,
    test_timeout: int = DEFAULT_TEST_TIMEOUT,
    runs_dir: Path = RUNS_DIR,
    state_file: Path = STATE_FILE,
    locks_dir: Path = LOCKS_DIR,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Safely resume an interrupted, blocked, or failed run without repeating completed edits."""
    run_file = runs_dir / f"{run_id}.json"
    if not run_file.exists():
        raise FileNotFoundError(f"Run not found: {run_id}")
    record = json.loads(run_file.read_text(encoding="utf-8"))
    if record.get("status") == "succeeded":
        raise ValueError(f"Run {run_id} already succeeded; refusing duplicate execution.")
    if record.get("status") == "cancelled":
        raise ValueError(f"Run {run_id} was cancelled; submit a new task instead.")
    workspace = Path(record["workspace"])
    if not workspace.exists():
        raise FileNotFoundError(f"Workspace no longer exists: {workspace}")
    new_max = len(record.get("attempts") or []) + max(1, min(extra_attempts, 6))
    return run_task(
        record["goal"],
        workspace,
        state=state,
        max_attempts=new_max,
        enable_review=enable_review,
        caller=caller,
        timeout=timeout,
        test_timeout=test_timeout,
        runs_dir=runs_dir,
        state_file=state_file,
        locks_dir=locks_dir,
        on_event=on_event,
        cancel_event=cancel_event,
        existing_record=record,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SWARM standalone autonomous AI engineering prototype")
    sub = parser.add_subparsers(dest="command", required=True)

    p_disc = sub.add_parser("discover", help="Discover live free models (OpenRouter, Gemini free-tier, Ollama)")
    p_disc.add_argument("--no-ollama", action="store_true")
    p_disc.add_argument("--no-gemini", action="store_true")

    sub.add_parser("models", help="Show discovered free models and current ranking")
    sub.add_parser("stats", help="Show observed performance stats per model")
    sub.add_parser("runs", help="List recent autonomous runs")
    sub.add_parser("interrupted", help="List interrupted or resumable runs")

    p_res = sub.add_parser("resume", help="Resume an interrupted, blocked, or failed run from its checkpoint")
    p_res.add_argument("run_id")
    p_res.add_argument("--extra-attempts", type=int, default=3)
    p_res.add_argument("--no-review", action="store_true")

    p_run = sub.add_parser("run", help="Execute an engineering task end-to-end with automatic free-model fallback")
    p_run.add_argument("goal", help="Natural-language engineering task")
    p_run.add_argument("--workspace", help="Target directory (defaults to a new folder under .auto-swarm/workspaces/)")
    p_run.add_argument("--max-attempts", type=int, default=6)
    p_run.add_argument("--model", help="Preferred model ID (must still be verified free)")
    p_run.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    p_run.add_argument("--test-timeout", type=int, default=DEFAULT_TEST_TIMEOUT)
    p_run.add_argument("--no-review", action="store_true", help="Skip optional second-model review")
    p_run.add_argument("--discover", action="store_true", help="Refresh free model catalog before running")

    p_ui = sub.add_parser("ui", help="Launch the local interactive SWARM web interface")
    p_ui.add_argument("--port", type=int, default=8780)

    args = parser.parse_args(argv)
    state = load_state()

    if args.command == "ui":
        import auto_swarm_ui
        return auto_swarm_ui.serve(port=args.port)

    if args.command == "discover":
        result = discover_all(state, include_ollama=not args.no_ollama, include_gemini=not args.no_gemini)
        save_state(state)
        print(json.dumps({
            "discovered": result["discovered"],
            "errors": result["errors"],
            "providers": {
                "openrouter": sum(1 for m in result["models"] if m["provider"] == "openrouter"),
                "gemini": sum(1 for m in result["models"] if m["provider"] == "gemini"),
                "ollama": sum(1 for m in result["models"] if m["provider"] == "ollama"),
            },
            "ranked_top": [m["key"] for m in rank_models(state)[:10]],
        }, indent=2))
        return 0 if result["discovered"] > 0 else 1

    if args.command == "models":
        ranked = rank_models(state, require_keys=False)
        cooldowns = state.get("cooldowns") or {}
        stats = state.get("stats") or {}
        rows = []
        for m in ranked:
            s = stats.get(m["key"], {})
            rows.append({
                "key": m["key"],
                "provider": m.get("provider"),
                "tier": m.get("tier"),
                "context": m.get("context_length"),
                "calls": s.get("calls", 0),
                "task_passed": s.get("task_passed", 0),
                "task_attempts": s.get("task_attempts", 0),
                "avg_latency_ms": s.get("avg_latency_ms"),
                "reason": m.get("selection_reason"),
            })
        cooled = {k: {"reason": v.get("reason"), "remaining_s": cooldown_remaining_s(state, k)}
                  for k, v in cooldowns.items() if is_cooled_down(state, k)}
        print(json.dumps({"available": rows, "cooled_down": cooled}, indent=2))
        return 0

    if args.command == "stats":
        print(json.dumps(state.get("stats") or {}, indent=2))
        return 0

    if args.command == "interrupted":
        print(json.dumps(detect_interrupted_runs(), indent=2))
        return 0

    if args.command == "resume":
        result = resume_task(
            args.run_id,
            state=state,
            extra_attempts=args.extra_attempts,
            enable_review=not args.no_review,
        )
        print(json.dumps({
            "id": result["id"],
            "status": result["status"],
            "attempts": len(result["attempts"]),
            "files_modified": result["files_modified"],
            "test_exit_code": (result.get("final_test") or {}).get("exit_code"),
            "review_verdict": (result.get("review") or {}).get("verdict"),
            "summary": result["summary"],
        }, indent=2))
        return 0 if result["status"] == "succeeded" else 1

    if args.command == "runs":
        if not RUNS_DIR.exists():
            print("[]")
            return 0
        items = []
        for path in sorted(RUNS_DIR.glob("*.json"), reverse=True)[:20]:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                items.append({
                    "id": data.get("id"),
                    "status": data.get("status"),
                    "selected_model": data.get("selected_model"),
                    "attempts": len(data.get("attempts") or []),
                    "goal": (data.get("goal") or "")[:80],
                })
            except (OSError, ValueError):
                continue
        print(json.dumps(items, indent=2))
        return 0

    if args.command == "run":
        if args.discover or not state.get("models"):
            discover_all(state)
            save_state(state)
        if args.workspace:
            ws = Path(args.workspace).resolve()
        else:
            ws = STATE_DIR / "workspaces" / (datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6])
        result = run_task(
            args.goal,
            ws,
            state=state,
            max_attempts=max(1, min(args.max_attempts, 12)),
            preferred_model=args.model,
            enable_review=not args.no_review,
            timeout=max(10, min(args.timeout, 180)),
            test_timeout=max(10, min(args.test_timeout, 300)),
        )
        print(json.dumps({
            "id": result["id"],
            "status": result["status"],
            "workspace": result["workspace"],
            "selected_model": result["selected_model"],
            "last_repair_model": result.get("last_repair_model"),
            "switches": result["switches"],
            "attempts": len(result["attempts"]),
            "files_created": result["files_created"],
            "files_modified": result["files_modified"],
            "test_exit_code": (result.get("final_test") or {}).get("exit_code"),
            "review_verdict": (result.get("review") or {}).get("verdict"),
            "reported_cost": result["reported_cost"],
            "summary": result["summary"],
            "record_path": result.get("record_path"),
        }, indent=2))
        return 0 if result["status"] == "succeeded" else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
