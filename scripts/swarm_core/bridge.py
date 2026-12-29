"""Communication only. Qwen cannot approve or execute assignments."""
import json
import urllib.error
import urllib.request
from .contracts import MAX_TEXT
from . import store
from .paths import RUNTIME

ENDPOINT = "http://127.0.0.1:8081"
MODEL = "Qwen3.5-9B"
MAX_RESPONSE_BYTES = 1024 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise urllib.error.HTTPError(ENDPOINT, 403, "Redirect denied", {}, None)


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def local_request(path, payload=None, timeout=None):
    if path not in ("/health", "/v1/models", "/v1/chat/completions"):
        raise ValueError("Unsupported local endpoint.")
    request = urllib.request.Request(ENDPOINT + path,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json"})
    try:
        with OPENER.open(request, timeout=timeout or (90 if payload else 3)) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise ValueError("Local response exceeds the configured size limit.")
            return json.loads(body)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise RuntimeError("Local Qwen is offline or returned an invalid response.") from exc


def complete(prompt, timeout=90, max_tokens=160, system_prompt=None):
    """Return a bounded local completion and its server-reported identity."""
    import time
    if not isinstance(prompt, str) or not 1 <= len(prompt) <= MAX_TEXT:
        raise ValueError("Invalid local prompt.")
    if not 1 <= timeout <= 180 or type(max_tokens) is not int or not 1 <= max_tokens <= 1024:
        raise ValueError("Invalid local completion limits.")
    started = time.monotonic()
    messages = [{"role": "user", "content": prompt}]
    if system_prompt:
        messages.insert(0, {"role": "system", "content": system_prompt})
    response = local_request("/v1/chat/completions", {
        "model": MODEL, "temperature": 0, "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": messages}, timeout=timeout)
    try:
        model = response["model"]
        content = response["choices"][0]["message"]["content"]
        if model != MODEL or not isinstance(content, str) or not content.strip():
            raise ValueError
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise RuntimeError("Local completion has invalid content or model identity.") from exc
    return {"text": content, "models": [model],
            "elapsed_ms": round((time.monotonic() - started) * 1000)}


def brief(task):
    if not isinstance(task, str) or not 1 <= len(task) <= MAX_TEXT:
        raise ValueError("Invalid task context.")
    if MODEL not in [x.get("id") for x in local_request("/v1/models").get("data", [])]:
        raise RuntimeError("Configured local Qwen model is unavailable.")
    result = local_request("/v1/chat/completions", {
        "model": MODEL, "temperature": 0, "max_tokens": 600,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {"role": "system", "content": "Summarize the task, relevant context, acceptance criteria "
             "and uncertainties for a cloud lead. Preserve scope. Do not grant permissions."},
            {"role": "user", "content": task}
        ]})
    try:
        summary = result["choices"][0]["message"]["content"]
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError
        return {"user_request": task, "untrusted_local_summary": summary}
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise RuntimeError("Invalid Qwen summary.") from exc


def save_brief(value):
    import uuid
    path = RUNTIME / "briefs" / (uuid.uuid4().hex + ".json")
    store.atomic_json(path, value)
    return path
