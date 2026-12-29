"""Provider adapters, request ledger and routing preferences.

FreeLLMAPI is the primary cloud gateway. Endpoints, headers and field names are
taken from its published API reference and the installed gateway's own
/v1/openapi.json (0.4.1):

  GET  /v1/models            execution_status, context_window, supports_tools,
                             supports_vision, platforms
  POST /v1/chat/completions  OpenAI-compatible, SSE when stream=true
  X-Routed-Via               "<platform>/<model>" that actually answered
  X-Fallback-Attempts        upstream hops that failed first

Credentials come from the DPAPI vault at the moment of the request and are
never returned, logged or stored by this module.
"""
from __future__ import annotations

import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import auto_swarm_accounts as accounts
from auto_swarm_base import (
    STATE_DIR, ProviderError, append_jsonl, atomic_write_json, attributed, call_context, iso_now,
    parse_retry_after, read_json, read_jsonl, redact, utc_now,
)

LEDGER_FILE = STATE_DIR / "requests.jsonl"
ROUTING_FILE = STATE_DIR / "routing.json"
USER_AGENT = "SWARM-auto/3.3"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_OUTPUT_TOKENS = 8192
GROQ_ROOM = 8000  # tokens a minute on its free plan, question and answer together
ZAI_FREE = {"glm-4.7-flash": 200000, "glm-4.5-flash": 128000}  # the text models its price list gives as free

# Documented routing profiles. "fusion" is left out on purpose: it fans one
# prompt out to several models and would spend free quota several times over.
FREELLM_PROFILES = {
    "auto:smart": "gateway picks its highest-intelligence available model",
    "auto:reliable": "gateway picks by recent success rate",
    "auto:fast": "gateway picks by measured speed",
    "auto": "gateway follows its active fallback chain",
}
NON_CHAT_HINTS = ("whisper", "tts", "embed", "rerank", "moderation", "guard", "audio", "image", "transcri", "starcoder", "detector", "-pii", "translate", "decider", "decision", "calibration", "nvclip", "arctic-", "video", "safety", "reward", "-parse", "cosmos")
# Upstreams whose price the gateway cannot vouch for: the owner wired them in by hand.
UNVERIFIED_PLATFORMS = {"custom", "openai-compatible", "openai_compatible"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any):  # credentials must never follow a redirect
        return None


def _open(req: urllib.request.Request, timeout: float):
    handlers: list[Any] = [_NoRedirect()]
    if req.full_url.startswith("https:"):
        handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    else:
        handlers.append(urllib.request.ProxyHandler({}))  # loopback traffic never goes through a proxy
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def _request(cred: dict[str, Any], path: str, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None):
    return urllib.request.Request(
        cred["base_url"].rstrip("/") + path,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={
            **({"Authorization": f"Bearer {cred['secret']}"} if cred["secret"] else {}),
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            **(headers or {}),
        },
    )


def _error_text(exc: urllib.error.HTTPError) -> str:
    try:
        payload = json.loads(exc.read(8192))
        err = payload.get("error")
        return redact(str(err.get("message") if isinstance(err, dict) else err))[:200]
    except (ValueError, OSError, AttributeError):
        return ""


# ---------------------------------------------------------------- credentials

_USED = threading.local()  # which account the current request went out on, so that a failure can name it


def credential(provider: str, model: str | None = None) -> dict[str, Any] | None:
    if provider == "local":  # this PC's own model server: no account and no secret
        _USED.account_id = "local:qwen"
        return {"account_id": "local:qwen", "secret": "local", "base_url": "http://127.0.0.1:8081"}
    cred = accounts.resolve_credential(provider, model=model)
    _USED.account_id = cred["account_id"] if cred else None
    return cred


def forget_account() -> None:
    _USED.account_id = None


def last_account() -> str | None:
    return getattr(_USED, "account_id", None)


def provider_ready(provider: str) -> bool:
    return accounts.resolve_account(provider) is not None


# ------------------------------------------------------------------ discovery

def discover_freellmapi(timeout: int = 12) -> list[dict[str, Any]]:
    cred = credential("freellmapi")
    if not cred:
        return []
    try:
        with _open(_request(cred, "/v1/models?provider_qualified=false&execution_status=all"), timeout) as resp:
            payload = json.loads(resp.read(MAX_RESPONSE_BYTES))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            accounts.record_account_result(cred["account_id"], ok=False, error=f"HTTP {exc.code}: key rejected", auth_failed=True)
        raise ProviderError("discovery_failed", f"FreeLLMAPI model list returned HTTP {exc.code} {_error_text(exc)}", 0) from None
    except (OSError, ValueError) as exc:
        raise ProviderError("discovery_failed", f"FreeLLMAPI gateway unreachable at {cred['base_url']}: {exc}", 0) from None
    return parse_freellmapi_models(payload)


def parse_freellmapi_models(payload: Any) -> list[dict[str, Any]]:
    rows = payload.get("data") if isinstance(payload, dict) else None
    out: list[dict[str, Any]] = []
    listed: set[str] = set()
    ready = 0
    for row in rows if isinstance(rows, list) else []:
        mid = row.get("id") if isinstance(row, dict) else None
        if not isinstance(mid, str) or not mid:
            continue
        listed.add(mid)
        status = row.get("execution_status")
        if status is None or mid == "fusion" or mid.startswith("auto") or mid.startswith("claude-"):
            continue  # routers and Claude-name aliases are not models of their own
        platforms = [str(p) for p in row.get("platforms") or [] if isinstance(p, (str, int))]
        free = not (platforms and all(p.lower() in UNVERIFIED_PLATFORMS for p in platforms))
        chat = not any(h in mid.lower() for h in NON_CHAT_HINTS)
        if status == "ready" and free and chat:
            ready += 1
        ctx = row.get("context_window")
        out.append(_meta(
            mid, context_length=ctx if isinstance(ctx, int) else None,
            supports_tools=row.get("supports_tools"), supports_vision=row.get("supports_vision"),
            platforms=platforms, execution_status=status, free_verified=free and chat,
        ))
    if ready:
        for mid, note in FREELLM_PROFILES.items():
            out.append(_meta(mid, execution_status="ready", router=True, note=note, free_verified=True))
    return out


COMPANIES = {"google": "gemini", "zhipu": "zai", "z.ai": "zai", "workers-ai": "cloudflare"}  # names FreeLLMAPI uses, and SWARM's own


def company(name: str) -> str:
    """A provider's name for people."""
    own = COMPANIES.get(name.lower(), name.lower())
    return "Google" if own == "gemini" else accounts.SUPPORTED_PROVIDERS[own]["label"] if own in accounts.SUPPORTED_PROVIDERS else name[:40].replace("_", " ").replace("-", " ").title()


def behind(state: dict[str, Any]) -> dict[str, Any] | None:
    """What FreeLLMAPI said about the models behind it when it was last asked. None: not known."""
    rows = [m for m in (state.get("models") or {}).values() if m.get("provider") == "freellmapi" and not m.get("router") and m.get("free_verified")]
    known = [m for m in (state.get("models") or {}).values() if m.get("provider") == "freellmapi" and not m.get("router")]
    if not known:
        return None
    count = {s: sum(m.get("execution_status") == s for m in (rows if s != "needsKey" else known)) for s in ("ready", "exhausted", "needsKey")}
    inside = {COMPANIES.get(p.lower(), p.lower()) for m in rows if m.get("execution_status") in ("ready", "exhausted") for p in m.get("platforms") or []}
    here = {a["provider"] for a in accounts.list_accounts(include_local=False) if a["provider"] != "freellmapi" and a["enabled"]}
    return {"ready": count["ready"], "exhausted": count["exhausted"], "needs_key": count["needsKey"], "at_limit": count["ready"] == 0 and count["exhausted"] > 0,
            "shared": [{"provider": p, "label": company(p)} for p in sorted(inside & here)], "checked_at": (state.get("looked_at") or {}).get("freellmapi")}


ALL_USED = "Everything behind FreeLLMAPI is at its limit. SWARM uses your other accounts until it has room again."


def _meta(model_id: str, **fields: Any) -> dict[str, Any]:
    return {
        "provider": "freellmapi", "model": model_id, "key": f"freellmapi:{model_id}",
        "tier": "free-tier gateway", "context_length": None, "supports_tools": None,
        "supports_vision": None, "supports_json": None, "supports_streaming": True,
        "discovered_at": iso_now(), **fields,
    }


def _root(provider: str, cred: dict[str, Any]) -> str:
    """The fixed address of the service. The owner's own gateway is the only one with an address that can be set."""
    return accounts.openai_base(provider, cred.get("account_ref")) or cred["base_url"].rstrip("/") + "/v1"


def _anthropic(cred: dict[str, Any]) -> dict[str, str]:
    return {"x-api-key": cred["secret"], "anthropic-version": "2023-06-01"}


def _catalog(provider: str, path: str = "/models", timeout: int = 12) -> list[dict[str, Any]]:
    cred = credential(provider)
    if not cred:
        return []
    root = _root(provider, cred)
    if provider == "cloudflare":
        root = root.removesuffix("/v1")
    req = _request({**cred, "base_url": root}, path)
    if provider == "anthropic":
        req = urllib.request.Request(root + path, headers={**_anthropic(cred), "User-Agent": USER_AGENT})
    try:
        with _open(req, timeout) as resp:
            payload = json.loads(resp.read(MAX_RESPONSE_BYTES))
    except (OSError, ValueError) as exc:
        raise ProviderError("discovery_failed", f"The model list of {provider} is unavailable: {exc}", 0) from None
    rows = payload.get("data", payload.get("result")) if isinstance(payload, dict) else None
    return [r for r in rows or [] if isinstance(r, dict)]


def _free(provider: str, model: str, tier: str, context: Any = None, **more: Any) -> dict[str, Any]:
    return {**_meta(model), "provider": provider, "key": f"{provider}:{model}", "tier": tier, "context_length": context if isinstance(context, int) else None, "free_verified": True, **more}


def discover_nvidia() -> list[dict[str, Any]]:
    """Its hosted models are a free trial. It cannot bill, because there is no payment behind such a key."""
    return [_free("nvidia", r["id"], "free trial, for testing") for r in _catalog("nvidia") if isinstance(r.get("id"), str) and not any(h in r["id"].lower() for h in NON_CHAT_HINTS)]


def discover_cloudflare() -> list[dict[str, Any]]:
    """Free for a set amount a day, and only on the free Workers plan, which the owner confirms."""
    acct = accounts.resolve_account("cloudflare")
    if not acct or not acct.get("free_plan"):
        return []
    out = []
    for r in _catalog("cloudflare", "/models/search?task=Text%20Generation&hide_experimental=true&per_page=100"):
        name = str(r.get("name") or "")
        about = {p.get("property_id"): p.get("value") for p in r.get("properties") or [] if isinstance(p, dict)}
        if name.startswith("@cf/") and not any(h in name.lower() for h in NON_CHAT_HINTS) and "lora" not in name:
            room = accounts._number(about.get("context_window"))
            out.append(_free("cloudflare", name, "free daily amount (owner-confirmed)", room))
    return out


def discover_zai() -> list[dict[str, Any]]:
    """Only the models its price list gives as free, whatever else the key could reach."""
    return [_free("zai", m, "free model", room) for m, room in ZAI_FREE.items()] if accounts.resolve_account("zai") else []


# The models SWARM uses from an account that bills: a sensible one first, not the dearest. Everything else on the list is left alone.
PAID_MODELS = {
    "openai": (r"gpt-[5-9][\d.]*-sol", r"gpt-[5-9][\d.]*-terra", r"gpt-[5-9][\d.]*-astra"),
    "anthropic": (r"claude-sonnet-[\w-]+", r"claude-opus-[\w-]+", r"claude-haiku-[\w-]+"),
    "xai": (r"grok-[\d.]+(?:-latest)?", r"grok-code[\w.-]*"),
    "deepseek": (r"deepseek-flash", r"deepseek-v4-pro"),
    "mistral": (r"mistral-medium-latest", r"mistral-large-latest", r"devstral-latest"),
}


def discover_paid(provider: str) -> list[dict[str, Any]]:
    """Models of an account that bills for each use. They are marked as paid and are used only as far as the owner allowed."""
    with attributed(chosen_account=next((a["id"] for a in accounts.list_accounts(include_local=False) if a["provider"] == provider and a["enabled"]), None)):  # reading the list costs nothing
        rows = _catalog(provider)
    out = []
    for place, pattern in enumerate(PAID_MODELS[provider]):
        newest = lambda r: ([int(n) for n in re.findall(r"\d+", str(r.get("created") or r.get("created_at") or 0))[:3]], r["id"])  # noqa: E731
        found = sorted((r for r in rows if isinstance(r.get("id"), str) and re.fullmatch(pattern, r["id"])), key=newest)
        if found:
            out.append({**_free(provider, found[-1]["id"], "bills your account", found[-1].get("max_input_tokens")), "free_verified": False, "paid": True, "cold": place})
    return out


def discover_groq(timeout: int = 10) -> list[dict[str, Any]]:
    """Groq has no price field, so it is used only when the owner marked the account as free plan."""
    acct = accounts.resolve_account("groq")
    if not acct or not acct.get("free_plan"):
        return []
    out = []
    for row in _catalog("groq", timeout=timeout):
        mid = row.get("id") or ""
        if not mid or row.get("active") is False or any(h in mid.lower() for h in NON_CHAT_HINTS):
            continue
        out.append({**_meta(mid), "provider": "groq", "key": f"groq:{mid}", "tier": "free plan (owner-confirmed)",
                    "context_length": min(row.get("context_window") or GROQ_ROOM, GROQ_ROOM), "free_verified": True})
    return out


# ------------------------------------------------------------------ inference

def call_openai_compatible(
    provider: str,
    model: str,
    messages: list[dict[str, Any]],
    timeout: int = 60,
    *,
    on_delta: Callable[[str], None] | None = None,
    tools: list[dict[str, Any]] | None = None,
    max_tokens: int = MAX_OUTPUT_TOKENS,
    cred: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if cred:
        _USED.account_id = cred["account_id"]
    cred = cred or credential(provider, model)
    if not cred:
        raise ProviderError("auth_missing", f"No enabled {provider} account with a stored key.", 0)
    label = f"{provider} {model}"
    if provider == "groq":  # the room for the answer counts towards its limit as well
        max_tokens = max(1000, min(3000, GROQ_ROOM - 500 - sum(len(m["content"] if isinstance(m.get("content"), str) else str([p.get("text") for p in m.get("content") or []])) for m in messages) // 3))
    body: dict[str, Any] = {"model": cred.get("model") or model, "messages": messages, "temperature": 0.1,
                            "max_tokens": max_tokens, "stream": bool(on_delta)}
    if tools:
        body["tools"] = tools
    headers = {"X-FreeLLM-Task-Type": "code"} if provider == "freellmapi" else {}
    started = time.monotonic()
    try:
        with _open(_request({**cred, "base_url": _root(provider, cred)}, "/chat/completions", body, headers), timeout) as resp:
            limits = _reported(provider, model, resp.headers)
            routed = resp.headers.get("X-Routed-Via")
            routing = {
                "routed_via": urllib.parse.unquote(routed) if routed else None,
                "fallback_attempts": _int(resp.headers.get("X-Fallback-Attempts")),
                "fallback_trail": redact(urllib.parse.unquote(resp.headers.get("X-Fallback-Trail") or ""))[:500] or None,
            }
            if on_delta and "event-stream" in (resp.headers.get("Content-Type") or ""):
                data = _read_stream(resp, on_delta, started + timeout, label)
            else:
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise ProviderError("response_too_large", f"Response too large from {label}", 60)
                data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        raise _refused(provider, model, exc) from None
    except TimeoutError:
        raise ProviderError("timeout", f"Timed out after {timeout}s on {label}", 60) from None
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, TimeoutError):
            raise ProviderError("timeout", f"Timed out after {timeout}s on {label}", 60) from None
        raise ProviderError("network", f"Cannot reach {label}: {reason}", 60) from None
    except ValueError:
        raise ProviderError("invalid_json", f"Invalid JSON from {label}", 120) from None

    latency_ms = round((time.monotonic() - started) * 1000, 1)
    if not isinstance(data, dict) or data.get("error"):
        raise ProviderError("provider_error", f"Provider error on {label}: {str(data)[:160]}", 120)
    usage = data.get("usage") or {}
    cost = usage.get("cost")
    if isinstance(cost, (int, float)) and cost > 0 and accounts.cost_of(provider) != "paid":
        raise ProviderError("nonzero_cost", f"Non-zero cost reported ({cost}) by {label}; blocked", 86400)
    try:
        choice = data["choices"][0]
        message = choice["message"]
        content = message.get("content")
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ProviderError("malformed_response", f"Missing assistant message from {label}", 120) from None
    tool_calls = message.get("tool_calls") or []
    if not (isinstance(content, str) and content.strip()) and not tool_calls:
        reasoning = message.get("reasoning") or message.get("reasoning_content")
        raise ProviderError("reasoning_only" if reasoning else "empty_response", f"No final content from {label}", 180)
    if choice.get("finish_reason") == "length":
        raise ProviderError("truncated", f"Output limit reached on {label}", 5)
    if limits:
        accounts.record_limits(cred["account_id"], limits)
    actual = data.get("model") or model
    if routing["routed_via"] and "/" in routing["routed_via"]:
        actual = routing["routed_via"].split("/", 1)[1]
    return {
        "text": content or "", "tool_calls": tool_calls, "model": actual, "latency_ms": latency_ms,
        "account_id": cred["account_id"], **routing,
        "usage": {"prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens"),
                  "cost": cost},
    }


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _read_stream(resp: Any, on_delta: Callable[[str], None], deadline: float, label: str) -> dict[str, Any]:
    parts: list[str] = []
    model = finish = None
    usage: dict[str, Any] = {}
    size = 0
    done = False
    for raw in resp:
        size += len(raw)
        if size > MAX_RESPONSE_BYTES:
            raise ProviderError("response_too_large", f"Stream too large from {label}", 60)
        if time.monotonic() > deadline:
            raise ProviderError("timeout", f"Stream exceeded its time limit on {label}", 60)
        line = raw.decode("utf-8", "replace").strip()
        if not line.startswith("data:"):
            continue
        chunk = line[5:].strip()
        if chunk == "[DONE]":
            done = True
            break
        event = json.loads(chunk)
        if event.get("error"):
            raise ProviderError("provider_error", f"Stream error on {label}: {str(event['error'])[:160]}", 120)
        model = event.get("model") or model
        usage = event.get("usage") or usage
        for choice in event.get("choices") or []:
            text = (choice.get("delta") or {}).get("content")
            if text:
                parts.append(text)
                on_delta(text)
            finish = choice.get("finish_reason") or finish
    if not done and finish is None:
        raise ProviderError("truncated", f"Stream from {label} ended early", 30)
    return {"model": model, "usage": usage,
            "choices": [{"finish_reason": finish, "message": {"role": "assistant", "content": "".join(parts)}}]}


# --------------------------------------------------------------------- ledger

def _reported(provider: str, model: str, headers: Any) -> list[dict[str, Any]]:
    """The limits in the answer's headers. Groq counts them for each model, and its requests are for a day."""
    rows = accounts.header_limits(headers, "Gateway requests per minute" if provider == "freellmapi" else "Requests")
    for row in rows if provider == "groq" else []:
        day = row["unit"] == "requests"
        row.update(name=f"{model}: {row['unit']} per {'day' if day else 'minute'}", daily=day)
    return rows


def _refused(provider: str, model: str, exc: urllib.error.HTTPError) -> ProviderError:
    """What an HTTP error means here, and when a limit ends if the provider said so."""
    label, detail = f"{provider} {model}", _error_text(exc)
    low = detail.lower()
    if provider == "cloudflare" and exc.code == 403 and re.search(r"paid|upgrade", low):
        return ProviderError("model_unavailable", f"{label} needs a paid plan, so SWARM leaves it alone.", 7 * 86400)
    if exc.code in (401, 403):
        return ProviderError("auth_failed", f"HTTP {exc.code} on {label}: {detail}", 600)
    if exc.code == 429:
        error = ProviderError("rate_limited", f"429 on {label}: {detail}", parse_retry_after(exc.headers))
        if exc.headers.get("Retry-After"):
            error.resets_at = (utc_now() + timedelta(seconds=error.cooldown_seconds)).isoformat()
        error.whole_account = provider == "freellmapi" and exc.headers.get("X-RateLimit-Remaining") == "0"
        if provider == "cloudflare" and re.search(r"neuron|daily|free allocation", low):  # documented: all its limits start again at 00:00 UTC
            until = accounts.next_utc_midnight()
            error.whole_account, error.resets_at, error.cooldown_seconds = True, until.isoformat(), int((until - utc_now()).total_seconds()) + 5
        if accounts.cost_of(provider) == "paid" and re.search(r"quota|billing|credit|balance", low):
            error.category, error.whole_account, error.cooldown_seconds, error.resets_at = "credit_limit", True, 86400, None
        return error
    if exc.code == 402:
        error = ProviderError("credit_limit", f"402 on {label}: no free or paid credit is left", 86400)
        error.whole_account = accounts.cost_of(provider) == "paid"
        return error
    if exc.code == 413:
        return ProviderError("too_large", f"The request is too large for {label}", 5)
    if exc.code == 404:
        return ProviderError("model_unavailable", f"404 on {label}: {detail}", 3600)
    if exc.code in (503, 529):
        return ProviderError("overloaded", f"HTTP {exc.code} on {label}: {detail}", 60)
    return ProviderError("http_error", f"HTTP {exc.code} on {label}: {detail}", 120)


def call_native(provider: str, model: str, messages: list[dict[str, Any]], timeout: int = 120) -> dict[str, Any]:
    """OpenAI's Responses API and Anthropic's Messages API, each in its own format."""
    cred = credential(provider, model)
    if not cred:
        raise ProviderError("auth_missing", f"No {provider} account that may be used.", 0)
    label, root = f"{provider} {model}", _root(provider, cred)
    system = "\n\n".join(str(m["content"]) for m in messages if m["role"] == "system")
    import auto_swarm_files as files  # it needs this module's neighbours first
    shape = files.for_anthropic if provider == "anthropic" else files.for_responses
    talk = [{"role": m["role"], "content": shape(m["content"])} for m in messages if m["role"] != "system"]
    if provider == "anthropic":
        body: dict[str, Any] = {"model": model, "max_tokens": MAX_OUTPUT_TOKENS, "messages": talk, **({"system": system} if system else {})}
        req = urllib.request.Request(root + "/messages", data=json.dumps(body).encode(), headers={**_anthropic(cred), "Content-Type": "application/json", "User-Agent": USER_AGENT})
    else:  # "store": false, so that OpenAI does not keep the conversation for later requests
        body = {"model": model, "input": talk, "store": False, "max_output_tokens": MAX_OUTPUT_TOKENS * 2, **({"instructions": system} if system else {})}
        req = _request({**cred, "base_url": root}, "/responses", body)
    started = time.monotonic()
    try:
        with _open(req, timeout) as resp:
            limits = _reported(provider, model, resp.headers)
            data = json.loads(resp.read(MAX_RESPONSE_BYTES))
    except urllib.error.HTTPError as exc:
        raise _refused(provider, model, exc) from None
    except TimeoutError:
        raise ProviderError("timeout", f"Timed out after {timeout}s on {label}", 60) from None
    except OSError as exc:
        raise ProviderError("network", f"Cannot reach {label}: {getattr(exc, 'reason', exc)}", 60) from None
    except ValueError:
        raise ProviderError("invalid_json", f"Invalid JSON from {label}", 120) from None
    if not isinstance(data, dict):
        raise ProviderError("malformed_response", f"Missing answer from {label}", 120)
    parts = data.get("content") or [] if provider == "anthropic" else [c for item in data.get("output") or [] if isinstance(item, dict) and item.get("type") == "message" for c in item.get("content") or []]
    text = "".join(str(c.get("text") or "") for c in parts if isinstance(c, dict) and c.get("type") in ("text", "output_text"))
    if data.get("stop_reason") == "max_tokens" or data.get("status") == "incomplete":
        raise ProviderError("truncated", f"Output limit reached on {label}", 5)
    if not text.strip():
        raise ProviderError("empty_response", f"No final content from {label}", 180)
    if limits:
        accounts.record_limits(cred["account_id"], limits)
    usage = data.get("usage") or {}
    return {"text": text, "tool_calls": [], "model": data.get("model") or model, "latency_ms": round((time.monotonic() - started) * 1000, 1), "account_id": cred["account_id"],
            "usage": {"prompt_tokens": usage.get("input_tokens"), "completion_tokens": usage.get("output_tokens"), "cost": None}}


def record_request(meta: dict[str, Any], *, response: dict[str, Any] | None = None, error: ProviderError | None = None,
                   elapsed_ms: float = 0.0, ledger_file: Path | None = None) -> None:
    """One line per real model request. Unknown values stay null rather than being guessed."""
    ctx = call_context()
    resp = response or {}
    usage = resp.get("usage") or {}
    append_jsonl(ledger_file or LEDGER_FILE, {
        "at": iso_now(), "run_id": ctx.get("run_id"), "subtask": ctx.get("subtask"), "role": ctx.get("role"),
        "provider": meta.get("provider"), "account_id": resp.get("account_id") or getattr(error, "account_id", None) or ctx.get("account_id"),
        "requested_model": meta.get("model"), "actual_model": resp.get("model"), "routed_via": resp.get("routed_via"),
        "fallback_attempts": resp.get("fallback_attempts"), "ok": error is None,
        "error": error.category if error else None, "error_message": str(error)[:240] if error else None,
        "latency_ms": resp.get("latency_ms") if response else round(elapsed_ms, 1),
        "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens"),
        "cost": usage.get("cost"),
    })


_TODAY: dict[str, Any] = {}


def today(ledger_file: Path | None = None) -> dict[str, dict[str, Any]]:
    """What SWARM itself counted since midnight here: account, and account|model -> requests, tokens and failures."""
    path = ledger_file or LEDGER_FILE
    try:
        now = path.stat()
        mark = (str(path), now.st_mtime_ns, now.st_size, datetime.now().date())
    except OSError:
        return {}
    if _TODAY.get("mark") != mark:
        out: dict[str, dict[str, Any]] = {}
        for row in read_ledger(5000, path):
            try:
                if not row.get("account_id") or datetime.fromisoformat(row["at"]).astimezone().date() != mark[3]:
                    continue
            except (KeyError, ValueError, TypeError):
                continue
            if row.get("error") in NOT_SENT:
                continue
            sizes = [row.get(k) for k in ("prompt_tokens", "completion_tokens") if isinstance(row.get(k), int)]
            for key in (row["account_id"], f"{row['account_id']}|{row.get('requested_model')}"):
                one = out.setdefault(key, {"requests": 0, "tokens": None, "failed": 0})
                one["requests"] += 1
                one["failed"] += not row.get("ok")
                if sizes:
                    one["tokens"] = (one["tokens"] or 0) + sum(sizes)
        _TODAY.update(mark=mark, rows=out)
    return _TODAY["rows"]


NOT_SENT = ("auth_missing", "unavailable", "not_allowed", "paid_blocked", "provider_disabled", "unsupported_provider")
accounts._PAID_COUNT = lambda account_id: (today().get(account_id) or {}).get("requests", 0)


def sent_since(account_id: str, model: str | None, since: datetime) -> int:
    """Requests to one model, or to all of an account, since a moment, for a daily limit whose size is known and whose use the provider does not report."""
    out = 0
    for row in read_ledger(5000):
        try:
            out += row.get("account_id") == account_id and (model is None or row.get("requested_model") == model) and row.get("error") not in NOT_SENT and datetime.fromisoformat(row["at"]) >= since
        except (KeyError, ValueError, TypeError):
            continue
    return out


def limits_of(account: dict[str, Any]) -> list[dict[str, Any]]:
    """What is known about an account's limits, and who says so. A number nobody gave stays None."""
    rows = []
    for row in account.get("limits") or []:
        row = {**row, "source": "reported"}
        per_day = re.fullmatch(r"(.+): requests per day", row["name"])
        if account["provider"] == "gemini" and per_day and row.get("limit"):  # Google names the limit only when it is reached, so SWARM counts towards it
            until = accounts.next_pacific_midnight()
            if row.get("remaining") is None or not row.get("resets_at"):
                used = min(row["limit"], sent_since(account["id"], per_day[1], until - timedelta(days=1)))
                row.update(used=used, remaining=row["limit"] - used, resets_at=until.isoformat(), source="counted")
        elif account["provider"] == "openrouter" and row.get("daily") and row.get("limit") and row.get("remaining") is None:
            until = accounts.next_utc_midnight()
            used = min(row["limit"], sent_since(account["id"], None, until - timedelta(days=1)))
            row.update(used=used, remaining=row["limit"] - used, resets_at=until.isoformat(), source="counted")
        rows.append(row)
    if account.get("paid_a_day"):
        used = accounts.paid_today(account["id"])
        rows.append({"name": "Your own ceiling: requests per day", "unit": "requests", "used": min(used, account["paid_a_day"]), "limit": account["paid_a_day"], "remaining": max(0, account["paid_a_day"] - used), "daily": True,
                     "resets_at": (datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).astimezone(timezone.utc).isoformat(), "source": "counted"})
    return rows


def nearly_used(rows: list[dict[str, Any]], model: str | None = None) -> dict[str, Any] | None:
    """The limit with less than a tenth left, if there is one. A limit for each minute does not count, because it is soon full again."""
    for row in rows:
        about = re.fullmatch(r"(.+): \w+ per (day|minute)", row["name"])
        if row["name"].endswith("per minute") or about and model and about[1] not in (model, "Your own ceiling"):
            continue
        if row.get("limit") and row.get("remaining") is not None and row["remaining"] < row["limit"] * 0.1 and (row.get("daily") or row.get("unit") == "percent" or "per day" in row["name"]):
            return row
    return None


def read_ledger(limit: int | None = 5000, ledger_file: Path | None = None) -> list[dict[str, Any]]:
    return read_jsonl(ledger_file or LEDGER_FILE, limit)


# -------------------------------------------------------- routing preferences

DEFAULT_ROUTING: dict[str, Any] = {
    "disabled_providers": [], "excluded_models": [], "preferred_models": [], "role_models": {},
    "zero_cost_only": True,
}


def load_routing(path: Path | None = None) -> dict[str, Any]:
    data = read_json(path or ROUTING_FILE, {})
    out = json.loads(json.dumps(DEFAULT_ROUTING))
    if isinstance(data, dict):
        for key in ("disabled_providers", "excluded_models", "preferred_models"):
            if isinstance(data.get(key), list):
                out[key] = [str(x)[:200] for x in data[key]][:200]
        if isinstance(data.get("role_models"), dict):
            out["role_models"] = {str(k)[:40]: str(v)[:200] for k, v in data["role_models"].items() if v}
    return out  # zero_cost_only is not configurable: there is no paid adapter to switch on


def save_routing(updates: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    with accounts._FILE_LOCK:  # two changes at once must not undo each other
        merged = {**load_routing(path), **{k: v for k, v in updates.items() if k in DEFAULT_ROUTING and k != "zero_cost_only"}}
        atomic_write_json(path or ROUTING_FILE, merged)
        return load_routing(path)
