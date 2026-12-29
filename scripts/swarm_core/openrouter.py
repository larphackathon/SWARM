"""Optional, tool-free OpenRouter adapter restricted to explicit free models."""
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

MODEL = re.compile(r"[a-z0-9._-]+/[a-z0-9._-]+:free\Z")
ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
KEY_ENDPOINT = "https://openrouter.ai/api/v1/key"

# Published free model pages reviewed for this pilot. Availability can change.
FREE_CANDIDATES = {
    "qwen/qwen3-coder:free": "Coding and tool-use candidate",
    "google/gemma-4-26b-a4b-it:free": "Structured-output candidate",
}
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class OpenRouterError(RuntimeError):
    def __init__(self, category, observation=None, retry_allowed=False):
        super().__init__("OpenRouter " + category + ".")
        self.category = category
        self.observation = observation
        self.retry_allowed = retry_allowed


def retry_observation(headers, now=None):
    """Interpret documented reset milliseconds or Retry-After without guessing."""
    now = now or datetime.now(timezone.utc)
    reset = None
    try:
        raw = headers.get("X-RateLimit-Reset")
        if raw is not None:
            reset = datetime.fromtimestamp(float(raw) / 1000, timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        reset = None
    if reset is None:
        raw = headers.get("Retry-After")
        if raw:
            try:
                reset = now + timedelta(seconds=int(raw)) if str(raw).isdigit() else parsedate_to_datetime(raw)
            except (ValueError, TypeError, OverflowError):
                reset = None
    if reset and (reset.tzinfo is None or not now < reset <= now + timedelta(days=7)):
        reset = None
    observation = {"source": "provider-response", "confidence": "observed", "window": "rate", "hard_limit": True}
    if reset:
        observation["reset_at"] = reset.astimezone(timezone.utc).isoformat()
    return observation


def record_failure(provider, error):
    if isinstance(error, OpenRouterError) and error.observation:
        from . import quota
        quota.observe(provider, error.observation)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise urllib.error.HTTPError(ENDPOINT, 403, "Redirect denied", {}, None)


def usage_snapshot():
    """Explicit non-inference key-usage lookup. Never called by dashboard refresh."""
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError("OpenRouter is unconfigured.")
    req = urllib.request.Request(KEY_ENDPOINT, headers={"Authorization": "Bearer " + key})
    try:
        with urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context())).open(req, timeout=15) as response:
            data = json.load(response)["data"]
    except (OSError, ValueError, KeyError, urllib.error.URLError):
        raise RuntimeError("OpenRouter usage lookup failed.") from None
    limit, remaining = data.get("limit"), data.get("limit_remaining")
    daily = data.get("free_model_daily_requests")
    if isinstance(daily, dict):
        count, left = daily.get("limit"), daily.get("remaining")
        if type(count) is int and type(left) is int and count > 0 and 0 <= left <= count:
            tomorrow = datetime.now(timezone.utc).date() + timedelta(days=1)
            return {"source": "official-api", "confidence": "verified", "window": "daily",
                    "quota_limit": count, "quota_remaining": left, "remaining_percent": 100 * left / count,
                    "reset_at": datetime.combine(tomorrow, datetime.min.time(), timezone.utc).isoformat()}
    window = data.get("limit_reset")
    result = {"source": "official-api", "confidence": "verified",
              "window": window if window in ("daily", "weekly", "monthly") else "unknown"}
    if type(limit) in (int, float) and type(remaining) in (int, float) and limit > 0 and 0 <= remaining <= limit:
        result.update(remaining_percent=100 * remaining / limit, quota_limit=limit,
                      quota_remaining=remaining, currency="USD")
    return result


def complete(model, prompt, timeout=180):
    if not isinstance(model, str) or not MODEL.fullmatch(model) or model not in FREE_CANDIDATES:
        raise PermissionError("OpenRouter requires a reviewed explicit free model.")
    if not isinstance(prompt, str) or not 1 <= len(prompt) <= 262144:
        raise ValueError("Invalid OpenRouter prompt length.")
    if type(timeout) not in (int, float) or not 1 <= timeout <= 180:
        raise ValueError("OpenRouter timeout must be between 1 and 180 seconds.")
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError("OpenRouter is unconfigured.")
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False, "max_tokens": 2048,
            "provider": {"allow_fallbacks": False, "require_parameters": True,
                         "max_price": {"prompt": 0, "completion": 0, "request": 0}}}
    req = urllib.request.Request(ENDPOINT, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    try:
        with opener.open(req, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise OpenRouterError("response too large")
            data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            headers = exc.headers or {}
            raise OpenRouterError("rate limited", retry_observation(headers),
                                  headers.get("X-Should-Retry", "").lower() != "false") from None
        category = {401: "authentication unavailable", 402: "credit limit reached", 404: "model unavailable"}.get(
            exc.code, "provider error")
        raise OpenRouterError(category) from None
    except (TimeoutError, urllib.error.URLError, OSError):
        raise OpenRouterError("transport failed or timed out") from None
    except (ValueError, UnicodeError):
        raise OpenRouterError("invalid response") from None
    if not isinstance(data, dict) or data.get("error") or data.get("model") != model:
        raise OpenRouterError("invalid response or unexpected model identity")
    usage = data.get("usage")
    if not isinstance(usage, dict) or type(usage.get("cost")) not in (int, float) or usage["cost"] != 0:
        raise OpenRouterError("zero cost could not be verified")
    try:
        choice = data["choices"][0]
        if choice.get("finish_reason") != "stop" or choice["message"].get("role", "assistant") != "assistant":
            raise OpenRouterError("incomplete response")
        content = choice["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise OpenRouterError("invalid response content")
        return {"text": content, "models": [data["model"]],
                "usage": {"input_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens"),
                          "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
                          "estimated_cost_usd": usage.get("cost")}}
    except (KeyError, IndexError, TypeError, AttributeError):
        raise OpenRouterError("invalid response") from None
