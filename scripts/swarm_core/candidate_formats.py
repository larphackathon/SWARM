"""Offline request/response formats for future provider integrations.

These codecs do not authenticate, send requests or activate routes.
"""
import re

MODELS = {"groq": ("openai/gpt-oss-20b", "openai/gpt-oss-120b"),
          "gemini": ("gemini-3.1-flash-lite",)}


def request_body(provider, model, prompt, max_output_tokens=256):
    if model not in MODELS.get(provider, ()):
        raise ValueError("Select a documented candidate model.")
    if not isinstance(prompt, str) or not 1 <= len(prompt) <= 20000:
        raise ValueError("Invalid bounded prompt.")
    if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 2048:
        raise ValueError("Invalid output limit.")
    if provider == "groq":
        return {"model": model, "messages": [{"role": "user", "content": prompt}],
                "max_completion_tokens": max_output_tokens, "stream": False}
    return {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": max_output_tokens}}


def response_evidence(provider, payload):
    if not isinstance(payload, dict):
        raise ValueError("Invalid provider response.")
    try:
        if provider == "groq":
            choice = payload["choices"][0]
            if choice.get("finish_reason") != "stop":
                raise ValueError("Incomplete provider response.")
            text, model = choice["message"]["content"], payload.get("model")
            usage = payload.get("usage") or {}
            counts = (usage.get("prompt_tokens"), usage.get("completion_tokens"))
        elif provider == "gemini":
            candidate = payload["candidates"][0]
            if candidate.get("finishReason") != "STOP":
                raise ValueError("Incomplete provider response.")
            parts = candidate["content"]["parts"]
            text = "".join(p["text"] for p in parts if isinstance(p, dict) and
                           isinstance(p.get("text"), str) and not p.get("thought"))
            model = payload.get("modelVersion")
            usage = payload.get("usageMetadata") or {}
            counts = (usage.get("promptTokenCount"), usage.get("candidatesTokenCount"))
        else:
            raise ValueError("Unknown candidate provider.")
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ValueError("Invalid provider response.") from None
    if not isinstance(text, str) or not text:
        raise ValueError("Missing response text.")
    identity = model if isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", model) else None
    counts = [n if type(n) is int and n >= 0 else None for n in counts]
    return {"text": text, "models": [identity] if identity else [],
            "usage": {"input_tokens": counts[0], "output_tokens": counts[1]}}
