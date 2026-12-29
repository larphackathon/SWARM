"""Multi-account AI provider manager with Windows DPAPI credential storage.

Never stores API keys in plain text JSON, logs, run records, or frontend responses.
On Windows, encrypts keys per-user using CryptProtectData / CryptUnprotectData.
Keys in Windows variables (OPENROUTER_API_KEY, GEMINI_API_KEY, GROQ_API_KEY) and
models that run on this PC appear only after the owner said yes to each of them
(auto_swarm_setup). SWARM never changes or shows those keys.
"""
from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import ssl
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import auto_swarm_autonomy as autonomy
import auto_swarm_setup as setup
from auto_swarm_base import atomic_write_json, call_context, port_open, register_secret, replace_with_retry

ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = ROOT / ".auto-swarm"
ACCOUNTS_FILE = STATE_DIR / "accounts.json"
VAULT_DIR = STATE_DIR / "vault"
PREFS_FILE = STATE_DIR / "preferences.json"

# The FreeLLMAPI desktop app serves its gateway here; the self-hosted server defaults to 3001.
FREELLMAPI_DEFAULT_URL = "http://127.0.0.1:31415"

_BILLS = "This bills your own account for each use. It stays out of the work until you allow it, and SWARM stops at a number of requests a day that you can set."
_NO_WORD = "Its terms say nothing that allows several accounts, so SWARM treats them as one."
# key_url, free, note and rules are shown when the owner adds an account. The rules were read on 29 December 2026.
# second_account: "allowed" may take over on a limit, which no provider's terms clearly permit today. "backup_only" may take over only when the
# first key is refused or unreachable. "by_hand" is used only when the owner switches to it. "one_only" means one account.
SUPPORTED_PROVIDERS: dict[str, dict[str, Any]] = {
    "freellmapi": {"label": "FreeLLMAPI Gateway", "auth": "api_key", "env": None, "base_url": FREELLMAPI_DEFAULT_URL, "key_url": None,
                   "recommended": True, "app": "freellmapi",
                   "free": "One key for the free models of many companies. It is a separate open source app that runs on your PC. You add your own free keys there, and it moves to the next company when one is at its limit.",
                   "note": "If the same Google, OpenRouter or other account is connected both there and here, both share one limit. That is not extra free use.",
                   "get": [{"label": "Microsoft Store", "url": "https://apps.microsoft.com/detail/9PBN6G8K2B7F"}, {"label": "GitHub", "url": "https://github.com/tashfeenahmed/freellmapi/releases/latest"}],
                   "rules": {"text": "The rules of each company behind it still apply. Use one account at each company, not several at the same one.", "url": "https://github.com/tashfeenahmed/freellmapi"}},
    "openrouter": {"label": "OpenRouter", "auth": "api_key", "env": "OPENROUTER_API_KEY", "key_url": "https://openrouter.ai/settings/keys",
                   "free": "50 free requests a day. SWARM uses only its free models.", "second_account": "one_only",
                   "rules": {"text": "Its terms forbid several accounts for getting around limits. A second key of the same account is fine as a backup.", "url": "https://openrouter.ai/terms"}},
    "gemini": {"label": "Google Gemini", "auth": "api_key", "env": "GEMINI_API_KEY", "key_url": "https://aistudio.google.com/apikey",
               "free": "A free tier with a daily limit for each model. It starts again at midnight Pacific time.",
               "note": "Use a project without billing. Google may use free requests to improve its products.",
               "rules": {"text": "Limits count for each project, and its terms forbid getting around them.", "url": "https://developers.google.com/terms"}},
    "groq": {"label": "Groq", "auth": "api_key", "env": "GROQ_API_KEY", "key_url": "https://console.groq.com/keys", "needs_free_plan": True,
             "free": "Very fast, with small limits. Good for short answers.",
             "rules": {"text": "Its policy forbids several accounts for getting around limits.", "url": "https://console.groq.com/docs/legal/ai-policy"}},
    "nvidia": {"label": "NVIDIA", "auth": "api_key", "env": None, "key_url": "https://build.nvidia.com/settings/api-keys",
               "free": "A free trial with large, strong models.", "note": "For development and testing only. Do not send confidential or personal data.",
               "rules": {"text": _NO_WORD, "url": "https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf"}},
    "cloudflare": {"label": "Cloudflare Workers AI", "auth": "api_key", "env": None, "key_url": "https://dash.cloudflare.com/profile/api-tokens", "needs_free_plan": True,
                   "needs_account_ref": "Cloudflare account ID", "free": "10,000 neurons a day, which is its own measure of work. It starts again at 00:00 UTC.",
                   "note": "Use an account on the free Workers plan. On the paid plan extra use costs money.",
                   "rules": {"text": "Its terms forbid getting around usage limits.", "url": "https://www.cloudflare.com/terms/"}},
    "zai": {"label": "Z.ai", "auth": "api_key", "env": None, "key_url": "https://z.ai/manage-apikey/apikey-list",
            "free": "Two free GLM Flash models. SWARM uses only those two.",
            "rules": {"text": _NO_WORD, "url": "https://docs.z.ai/legal-agreement/terms-of-use"}},
    "claude": {"label": "Claude Code", "auth": "login", "env": None, "cost": "plan", "install_url": "https://code.claude.com/docs/en/setup", "free": None,
               "how": "Install Claude Code, run claude in a terminal and sign in with your own Claude plan. SWARM never sees the password or the sign-in.",
               "note": "SWARM uses only a plan sign-in, never one that bills for each use.", "second_account": "by_hand",
               "rules": {"text": "You can keep several of your own sign-ins and switch between them yourself. SWARM does not switch by itself when one reaches its limit.", "url": "https://code.claude.com/docs/en/authentication"}},
    "codex": {"label": "Codex", "auth": "login", "env": None, "cost": "plan", "install_url": "https://learn.chatgpt.com/docs/codex/cli", "free": None,
              "how": "Install Codex, run codex login in a terminal and sign in with your own ChatGPT account. SWARM never sees the password or the sign-in.",
              "note": "SWARM uses only a ChatGPT sign-in, never one that bills for each use.", "second_account": "one_only", "rules": {"text": "One sign-in on this PC, the one Codex itself uses.", "url": None}},
    "antigravity": {"label": "Google Antigravity", "auth": "login", "env": None, "cost": "plan", "install_url": "https://antigravity.google/docs/cli", "free": None, "second_account": "one_only",
              "how": "Install the Antigravity command line program, run agy in a terminal and sign in with your own Google account. SWARM never sees the password or the sign-in.",
              "note": "It answers only messages you send to it. Google may use what you send to improve its products, and people there may read it, unless you change that in Antigravity's settings. Do not send confidential things.",
              "rules": {"text": "One Google account. SWARM never uses it by itself.", "url": "https://antigravity.google/terms"}},
    "copilot": {"label": "GitHub Copilot", "auth": "login", "env": None, "cost": "plan", "install_url": "https://docs.github.com/en/copilot/how-tos/set-up/install-copilot-cli", "free": None, "second_account": "one_only",
              "how": "Install the Copilot command line program, run copilot login in a terminal and sign in with your own GitHub account. SWARM never sees the password or the sign-in.",
              "note": "It answers only messages you send to it. Each one uses AI credits of your Copilot plan. To rule out extra costs, set the budget for extra use to 0 in your GitHub billing settings.",
              "rules": {"text": "One GitHub account for each person. SWARM never uses it by itself.", "url": "https://docs.github.com/en/site-policy/github-terms/github-terms-of-service"}},
    "openai": {"label": "OpenAI", "auth": "api_key", "env": None, "cost": "paid", "key_url": "https://platform.openai.com/api-keys", "free": None, "note": _BILLS,
               "rules": {"text": "Limits count for the whole organization, and its terms forbid getting around them.", "url": "https://openai.com/policies/row-terms-of-use/"}},
    "anthropic": {"label": "Anthropic API", "auth": "api_key", "env": None, "cost": "paid", "key_url": "https://platform.claude.com/settings/keys", "free": None, "note": _BILLS,
               "rules": {"text": "Limits count for the whole organization, so SWARM treats several keys as one.", "url": "https://platform.claude.com/docs/en/api/rate-limits"}},
    "xai": {"label": "xAI Grok", "auth": "api_key", "env": None, "cost": "paid", "key_url": "https://console.x.ai", "free": None, "note": _BILLS,
               "rules": {"text": "SWARM could not read its terms, so it treats several accounts as one.", "url": "https://x.ai/legal/terms-of-service-enterprise"}},
    "deepseek": {"label": "DeepSeek", "auth": "api_key", "env": None, "cost": "paid", "key_url": "https://platform.deepseek.com/api_keys", "free": None, "note": _BILLS,
               "rules": {"text": "Its terms say nothing that allows several accounts, so SWARM treats them as one.", "url": "https://cdn.deepseek.com/policies/en-US/deepseek-open-platform-terms-of-service.html"}},
    "mistral": {"label": "Mistral", "auth": "api_key", "env": None, "cost": "paid", "key_url": "https://console.mistral.ai/api-keys", "free": None, "note": _BILLS,
               "rules": {"text": "Its terms say nothing that allows several accounts, so SWARM treats them as one.", "url": "https://legal.mistral.ai/terms/commercial-terms-of-service"}},
    "ollama": {"label": "Ollama (Local)", "auth": "local", "env": None},
    "muse": {"label": "Muse (Local)", "auth": "local", "env": None},
}
# Services that speak the OpenAI format, and where.
OPENAI_STYLE = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com/v1", "xai": "https://api.x.ai/v1", "deepseek": "https://api.deepseek.com", "mistral": "https://api.mistral.ai/v1",
                "groq": "https://api.groq.com/openai/v1", "nvidia": "https://integrate.api.nvidia.com/v1", "zai": "https://api.z.ai/api/paas/v4", "cloudflare": "https://api.cloudflare.com/client/v4/accounts/{ref}/ai/v1"}


PAID_A_DAY = 50  # requests a day to an account that bills for each use, unless the owner sets another number


def cost_of(provider: str) -> str:
    """"free", "plan" (a subscription the owner already pays) or "paid" (bills for each use)."""
    return SUPPORTED_PROVIDERS.get(provider, {}).get("cost", "free")


def may_pool(provider: str) -> bool:
    """Whether a second account may go on when the first one reached its limit."""
    return SUPPORTED_PROVIDERS.get(provider, {}).get("second_account") == "allowed"


def catalogue() -> dict[str, dict[str, Any]]:
    """What the owner needs to know to add an account."""
    return {k: {"label": v["label"], "auth": v["auth"], "env": v["env"], "connectable": v["auth"] in ("api_key", "login"), "cost": v.get("cost", "free"), "connect": "login" if v["auth"] == "login" else "key",
                "install_url": v.get("install_url"), "how": v.get("how"), "key_url": v.get("key_url"), "free": v.get("free"), "note": v.get("note"),
                "needs_free_plan": bool(v.get("needs_free_plan")), "needs_account_ref": v.get("needs_account_ref"), "recommended": bool(v.get("recommended")), "get": v.get("get"), "second_account": v.get("second_account", "backup_only"),
                "rules": v.get("rules"), **({"base_url": v["base_url"]} if v.get("base_url") else {})} for k, v in SUPPORTED_PROVIDERS.items()}


def openai_base(provider: str, account_ref: str | None) -> str | None:
    where = OPENAI_STYLE.get(provider)
    return where and where.replace("{ref}", account_ref or "")


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _mask_key(secret: str) -> str:
    if not secret:
        return ""
    if len(secret) <= 6:
        return "***"
    return f"•••{secret[-4:]}"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_protect(data: bytes) -> bytes:
    if os.name != "nt":
        # Non-Windows fallback: clearly marked obfuscation (this workspace is Windows 11).
        return b"B64:" + base64.b64encode(data)
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = _DATA_BLOB(len(data), buf)
    blob_out = _DATA_BLOB()
    ok = crypt32.CryptProtectData(ctypes.byref(blob_in), "SWARM-API-KEY", None, None, None, 0, ctypes.byref(blob_out))
    if not ok:
        raise RuntimeError("Windows DPAPI encryption failed.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _dpapi_unprotect(blob: bytes) -> bytes:
    if blob.startswith(b"B64:"):
        return base64.b64decode(blob[4:])
    if os.name != "nt":
        raise RuntimeError("DPAPI blob cannot be decrypted on non-Windows host.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(blob, len(blob))
    blob_in = _DATA_BLOB(len(blob), buf)
    blob_out = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out))
    if not ok:
        raise RuntimeError("Windows DPAPI decryption failed.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


_atomic_json_write = atomic_write_json
_FILE_LOCK = threading.RLock()


def normalize_base_url(provider: str, value: str | None) -> str | None:
    """Accept http only on loopback, https elsewhere, and nothing carrying credentials."""
    default = SUPPORTED_PROVIDERS.get(provider, {}).get("base_url")
    if not default:
        return None
    url = (value or default).strip().rstrip("/")
    if url.endswith("/v1"):
        url = url[:-3].rstrip("/")
    parsed = urllib.parse.urlparse(url)
    try:
        parsed.port
    except ValueError:
        raise ValueError("Base URL has an invalid port.") from None
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Base URL must not contain credentials, a query or a fragment.")
    loopback = parsed.hostname in ("127.0.0.1", "localhost", "::1")
    if not parsed.hostname or not (parsed.scheme == "https" or (parsed.scheme == "http" and loopback)):
        raise ValueError("Base URL must be http://127.0.0.1:PORT or an https:// address.")
    return url


def load_accounts_raw(accounts_file: Path = ACCOUNTS_FILE) -> dict[str, Any]:
    if not accounts_file.exists():
        return {"version": 1, "accounts": [], "cooldowns": {}}
    try:
        data = json.loads(accounts_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"version": 1, "accounts": [], "cooldowns": {}}
        data.setdefault("accounts", [])
        data.setdefault("cooldowns", {})
        return data
    except (OSError, ValueError):
        return {"version": 1, "accounts": [], "cooldowns": {}}


def save_accounts_raw(data: dict[str, Any], accounts_file: Path = ACCOUNTS_FILE) -> None:
    _atomic_json_write(accounts_file, data)


def _entries(data: dict[str, Any], account_id: str) -> list[dict[str, Any]]:
    """An account from an environment variable has its counts kept in the file, never its key."""
    if account_id.startswith("env:"):
        return [data.setdefault("environment", {}).setdefault(account_id, {})]
    return data["accounts"]


def _store_secret(account_id: str, secret: str, vault_dir: Path = VAULT_DIR) -> None:
    vault_dir.mkdir(parents=True, exist_ok=True)
    enc = _dpapi_protect(secret.encode("utf-8"))
    target = vault_dir / f"{account_id}.bin"
    fd, tmp_name = tempfile.mkstemp(dir=vault_dir, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(enc)
            fh.flush()
            os.fsync(fh.fileno())
        replace_with_retry(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def get_secret(account_id: str, vault_dir: Path = VAULT_DIR) -> str | None:
    if account_id.startswith("env:"):
        return setup.key_from_windows(account_id.split(":", 1)[1])
    blob_path = vault_dir / f"{account_id}.bin"
    if not blob_path.exists():
        return None
    try:
        secret = _dpapi_unprotect(blob_path.read_bytes()).decode("utf-8")
        register_secret(secret)
        return secret
    except Exception:
        return None


def _account_cooldown_s(cooldowns: dict[str, Any], account_id: str) -> tuple[int, str | None, str | None]:
    info = cooldowns.get(account_id)
    if not info:
        return 0, None, None
    try:
        until = datetime.fromisoformat(info["until"])
        rem = max(0, int((until - datetime.now(timezone.utc)).total_seconds()))
        return rem, (info.get("until") if rem > 0 else None), (info.get("reason") if rem > 0 else None)
    except (KeyError, ValueError, TypeError):
        return 0, None, None


def model_rest(account_id: str, model: str) -> tuple[int, str | None, str | None]:
    """Whether one model rests on this account: seconds left, until when and why."""
    return _account_cooldown_s(load_accounts_raw(ACCOUNTS_FILE).get("cooldowns") or {}, f"{account_id}|{model}")


def mark_account_cooldown(account_id: str, seconds: int, reason: str, accounts_file: Path = ACCOUNTS_FILE) -> None:
    with _FILE_LOCK:
        data = load_accounts_raw(accounts_file)
        until = datetime.now(timezone.utc) + timedelta(seconds=max(5, min(seconds, 8 * 86400)))
        data.setdefault("cooldowns", {})[account_id] = {"until": until.isoformat(), "reason": reason[:160]}
        save_accounts_raw(data, accounts_file)


def rest_model(account_id: str, model: str, seconds: int, reason: str, accounts_file: Path = ACCOUNTS_FILE) -> None:
    """The provider limited one model on this account; its other models can still answer."""
    mark_account_cooldown(f"{account_id}|{model}", seconds, reason, accounts_file)


def mark_unreachable(account_id: str, seconds: int, reason: str, accounts_file: Path = ACCOUNTS_FILE) -> None:
    """A broken connection says nothing about limits, so it never rests the other accounts of the provider."""
    mark_account_cooldown(f"down:{account_id}", seconds, reason, accounts_file)


def record_limits(account_id: str, limits: list[dict[str, Any]] | None = None, *, credit: dict[str, Any] | None = None,
                  auth_expires_at: str | None = None, accounts_file: Path = ACCOUNTS_FILE) -> None:
    """Keep what the provider itself reported. A value it did not report stays None."""
    with _FILE_LOCK:
        data = load_accounts_raw(accounts_file)
        for a in _entries(data, account_id):
            if a.get("id", account_id) != account_id:
                continue
            now = _iso_now()
            seen = {row["name"]: row for row in a.get("limits") or []}
            for row in limits or []:
                seen[row["name"]] = {"unit": "requests", "used": None, "limit": None, "remaining": None, "resets_at": None, "source": None, **row, "at": now}
            a["limits"] = list(seen.values())[-12:]
            if credit:
                a["credit"] = {"remaining": None, "used": None, "limit": None, "currency": None, "source": None, **credit, "at": now}
            if auth_expires_at:
                a["auth_expires_at"] = auth_expires_at
            save_accounts_raw(data, accounts_file)
            return


def _fresh_limits(rows: Any) -> list[dict[str, Any]]:
    """After its reset a limit is full again, but how full is not known until the provider says so."""
    out = []
    for row in rows or []:
        try:
            over = bool(row.get("resets_at")) and datetime.fromisoformat(row["resets_at"]) <= datetime.now(timezone.utc)
        except (ValueError, TypeError):
            over = False
        out.append({**row, "used": None, "remaining": None, "resets_at": None} if over else row)
    return out


def _shared_fields(data: dict[str, Any], account_id: str, provider: str, saved: dict[str, Any]) -> dict[str, Any]:
    own = bool(saved.get("own_limits")) and may_pool(provider)
    return {"cost": cost_of(provider), "auto_paid": saved.get("auto_paid") is True, "paid_a_day": int(saved.get("paid_a_day") or PAID_A_DAY) if cost_of(provider) == "paid" else None,
            "kind": "gateway" if provider == "freellmapi" else "api", "own_limits": own, "limit_group": account_id if own else provider,
            "limits": _fresh_limits(saved.get("limits")), "credit": saved.get("credit"), "auth_expires_at": saved.get("auth_expires_at"),
            "last_checked": saved.get("last_checked"), "unreachable_s": _account_cooldown_s(data.get("cooldowns") or {}, f"down:{account_id}")[0]}


def _group_rests(data: dict[str, Any], group: list[dict[str, Any]], model: str | None = None) -> int:
    """Seconds until the limit these accounts share allows a request again."""
    cooling = data.get("cooldowns") or {}
    names = [a["id"] for a in group] + ([f"{a['id']}|{model}" for a in group] if model else [])
    return max((_account_cooldown_s(cooling, n)[0] for n in names), default=0)


def list_accounts(accounts_file: Path = ACCOUNTS_FILE, include_local: bool = True) -> list[dict[str, Any]]:
    data = load_accounts_raw(accounts_file)
    cooldowns = data.get("cooldowns") or {}
    out: list[dict[str, Any]] = []

    # 1. User-connected vault accounts (never include raw secrets).
    for acc in data.get("accounts") or []:
        rem, until, reason = _account_cooldown_s(cooldowns, acc["id"])
        out.append({
            "id": acc["id"],
            "name": acc.get("name") or acc["id"],
            "provider": acc.get("provider"),
            "base_url": acc.get("base_url"),
            "account_ref": acc.get("account_ref"),
            "free_plan": bool(acc.get("free_plan", False)),
            "auth_method": acc.get("auth_method") or "api_key",
            "source": "vault",
            "storage": "Windows DPAPI" if os.name == "nt" else "local-encoded",
            "masked_key": acc.get("masked_key") or "",
            "enabled": bool(acc.get("enabled", True)),
            "is_default": bool(acc.get("is_default", False)),
            "status": "cooldown" if rem > 0 else (acc.get("status") or "connected"),
            "quota_note": "Quota information unavailable.",
            "cooldown_s": rem,
            "cooldown_until": until,
            "cooldown_reason": reason,
            "requests": int(acc.get("requests") or 0),
            "failures": int(acc.get("failures") or 0),
            "last_ok": acc.get("last_ok"),
            "last_error": acc.get("last_error"),
            "created_at": acc.get("created_at"),
            "removable": True,
            **_shared_fields(data, acc["id"], acc.get("provider") or "", acc),
        })

    # 2. Implicit environment-variable accounts (read-only metadata only).
    for prov_id, info in SUPPORTED_PROVIDERS.items():
        aid, env_name, val = f"env:{prov_id}", setup.key_variable(prov_id), setup.key_from_windows(prov_id)
        if not val:
            continue
        rem, until, reason = _account_cooldown_s(cooldowns, aid)
        seen = (data.get("environment") or {}).get(aid) or {}
        out.append({
            "id": aid,
            "name": f"{info['label']} (Environment)",
            "provider": prov_id,
            "auth_method": "env_api_key",
            "source": "environment",
            "storage": f"env:{env_name}",
            "masked_key": _mask_key(val),
            "enabled": True,
            "is_default": not any(a["provider"] == prov_id and a["is_default"] for a in out),
            "status": "cooldown" if rem > 0 else (seen.get("status") or "connected"),
            "quota_note": "Quota information unavailable.",
            "cooldown_s": rem,
            "cooldown_until": until,
            "cooldown_reason": reason,
            "requests": int(seen.get("requests") or 0),
            "failures": int(seen.get("failures") or 0),
            "last_ok": seen.get("last_ok"),
            "last_error": seen.get("last_error"),
            "created_at": None,
            "removable": True,
            **_shared_fields(data, aid, prov_id, seen),
        })
    for a in out:
        if a["status"] in ("connected", "untested"):
            if a["unreachable_s"]:
                a["status"] = "unreachable"
            elif _group_rests(data, [b for b in out if b["limit_group"] == a["limit_group"]]):
                a["status"] = "resting"  # another account that shares its limits reached them

    if not include_local:
        return out

    # 3. Models on this PC (status only; auto_swarm_runtime starts and stops them).
    servers = (("ollama", "Ollama (Local)", 11434), ("qwen", "Qwen 3.5 9B (Local)", 8081), ("muse", "Muse GGUF (Local)", 8082))
    servers = tuple(s for s in servers if setup.allowed(f"pc:{s[0]}"))
    with ThreadPoolExecutor(3) as pool:  # a closed port takes a quarter second to answer, so ask all at once
        listening = dict(zip((p for *_, p in servers), pool.map(port_open, (p for *_, p in servers))))
    for local_id, label, port in servers:
        online = False
        try:
            url = f"http://127.0.0.1:{port}/api/tags" if local_id == "ollama" else f"http://127.0.0.1:{port}/health"
            if listening[port]:
                with urllib.request.urlopen(url, timeout=0.6):
                    online = True
        except Exception:
            online = False
        out.append({
            "id": f"local:{local_id}",
            "name": label,
            "provider": "local" if local_id == "qwen" else local_id,
            "auth_method": "local_loopback",
            "source": "local",
            "storage": f"127.0.0.1:{port}",
            "masked_key": "no key required",
            "enabled": online,
            "is_default": False,
            "status": "connected" if online else "offline",
            "quota_note": "Runs on this PC.",
            "cooldown_s": 0,
            "cooldown_until": None,
            "cooldown_reason": None,
            "last_ok": None,
            "last_error": None if online else "Not running.",
            "created_at": None,
            "removable": False,
            "kind": "local", "own_limits": True, "limit_group": f"local:{local_id}", "limits": [], "credit": None, "auth_expires_at": None, "last_checked": None, "unreachable_s": 0,
        })
    return out


def connect_account(
    name: str,
    provider: str,
    api_key: str,
    *,
    is_default: bool = False,
    base_url: str | None = None,
    free_plan: bool = False,
    account_ref: str | None = None,
    accounts_file: Path = ACCOUNTS_FILE,
    vault_dir: Path = VAULT_DIR,
) -> dict[str, Any]:
    name = (name or "").strip()[:60]
    provider = (provider or "").strip().lower()
    api_key = (api_key or "").strip()
    if not name:
        raise ValueError("Account name is required.")
    if provider not in SUPPORTED_PROVIDERS or SUPPORTED_PROVIDERS[provider]["auth"] != "api_key":
        raise ValueError(f"Unsupported API-key provider: {provider}")
    if len(api_key) < 8:
        raise ValueError("API key looks too short.")
    base_url = normalize_base_url(provider, base_url)
    account_ref = (account_ref or "").strip().lower() or None
    if SUPPORTED_PROVIDERS[provider].get("needs_account_ref"):
        if not re.fullmatch(r"[0-9a-f]{32}", account_ref or ""):
            raise ValueError(f"The {SUPPORTED_PROVIDERS[provider]['needs_account_ref']} is missing or not complete. It has 32 letters and digits.")
    else:
        account_ref = None

    acc_id = f"{provider}-{uuid.uuid4().hex[:8]}"
    _store_secret(acc_id, api_key, vault_dir=vault_dir)

    with _FILE_LOCK:
        data = load_accounts_raw(accounts_file)
        if is_default:
            for a in data["accounts"]:
                if a.get("provider") == provider:
                    a["is_default"] = False
        entry = {
            "id": acc_id,
            "name": name,
            "provider": provider,
            "auth_method": "api_key",
            "masked_key": _mask_key(api_key),
            "enabled": True,
            "is_default": bool(is_default),
            "base_url": base_url,
            "account_ref": account_ref,
            "free_plan": bool(free_plan),
            "status": "untested",
            "last_ok": None,
            "last_error": None,
            "created_at": _iso_now(),
        }
        data["accounts"].append(entry)
        save_accounts_raw(data, accounts_file)
    return entry


def replace_credential(
    account_id: str,
    api_key: str,
    *,
    accounts_file: Path = ACCOUNTS_FILE,
    vault_dir: Path = VAULT_DIR,
) -> dict[str, Any]:
    api_key = (api_key or "").strip()
    if len(api_key) < 8:
        raise ValueError("API key looks too short.")
    with _FILE_LOCK:
        data = load_accounts_raw(accounts_file)
        target = next((a for a in data["accounts"] if a["id"] == account_id), None)
        if not target:
            raise KeyError("Account not found or not editable.")
        _store_secret(account_id, api_key, vault_dir=vault_dir)
        target.update(masked_key=_mask_key(api_key), status="untested", last_error=None)
        data["cooldowns"].pop(account_id, None)
        save_accounts_raw(data, accounts_file)
        return dict(target)


def update_account(
    account_id: str,
    *,
    name: str | None = None,
    base_url: str | None = None,
    free_plan: bool | None = None,
    enabled: bool | None = None,
    is_default: bool | None = None,
    own_limits: bool | None = None,
    auto_paid: bool | None = None,
    paid_a_day: int | None = None,
    accounts_file: Path = ACCOUNTS_FILE,
) -> dict[str, Any]:
    with _FILE_LOCK:
        if auto_paid is not None or paid_a_day is not None:
            data = load_accounts_raw(accounts_file)
            target = next((a for a in data["accounts"] if a["id"] == account_id), None)
            if not target or cost_of(target.get("provider") or "") != "paid":
                raise ValueError("Only an account that bills for each use has this setting.")
            if auto_paid is not None:
                target["auto_paid"] = auto_paid is True
            if paid_a_day is not None:
                if isinstance(paid_a_day, bool) or not isinstance(paid_a_day, int) or not 1 <= paid_a_day <= 5000:
                    raise ValueError("Choose between 1 and 5000 requests a day.")
                target["paid_a_day"] = paid_a_day
            save_accounts_raw(data, accounts_file)
        return _update_account(account_id, name, base_url, free_plan, enabled, is_default, own_limits, accounts_file)


def _update_account(account_id: str, name: str | None, base_url: str | None, free_plan: bool | None, enabled: bool | None,
                    is_default: bool | None, own_limits: bool | None, accounts_file: Path) -> dict[str, Any]:
    data = load_accounts_raw(accounts_file)
    provider = account_id.split(":", 1)[1] if account_id.startswith("env:") else next((a.get("provider") for a in data["accounts"] if a["id"] == account_id), "")
    if own_limits and provider and not may_pool(provider):
        rules = SUPPORTED_PROVIDERS.get(provider, {}).get("rules") or {}
        raise ValueError(f"A second account here cannot take over when a limit is reached. {rules.get('text') or ''} SWARM moves on to another provider instead.")
    if account_id.startswith("env:") and own_limits is not None:  # the one thing the owner can say about a key SWARM only reads
        entry = _entries(data, account_id)[0]
        entry["own_limits"] = bool(own_limits)
        save_accounts_raw(data, accounts_file)
        return {"id": account_id, **entry}
    target = next((a for a in data["accounts"] if a["id"] == account_id), None)
    if not target:
        raise KeyError("Account not found or not editable.")
    if own_limits is not None:
        target["own_limits"] = bool(own_limits)
    if name is not None and name.strip():
        target["name"] = name.strip()[:60]
    if enabled is not None:
        target["enabled"] = bool(enabled)
    if free_plan is not None:
        target["free_plan"] = bool(free_plan)
    if base_url is not None:
        new_url = normalize_base_url(target["provider"], base_url)
        near = lambda u: urllib.parse.urlparse(u or "").hostname in ("127.0.0.1", "localhost", "::1")  # noqa: E731
        if urllib.parse.urlparse(new_url or "").netloc != urllib.parse.urlparse(target.get("base_url") or "").netloc and not (near(new_url) and near(target.get("base_url"))):
            raise ValueError("A saved key is never sent to a new address. Remove this account and connect it again with the new address and its key.")
        if new_url != target.get("base_url"):
            target.update(base_url=new_url, status="untested")
    if is_default is True:
        for a in data["accounts"]:
            if a.get("provider") == target["provider"]:
                a["is_default"] = False
        target["is_default"] = True
    save_accounts_raw(data, accounts_file)
    return {k: v for k, v in target.items()}


def disconnect_account(
    account_id: str,
    *,
    accounts_file: Path = ACCOUNTS_FILE,
    vault_dir: Path = VAULT_DIR,
) -> bool:
    if account_id.startswith("env:"):  # the key stays in Windows; SWARM stops reading it
        known = setup.allowed(account_id)
        if known:
            setup.answer(account_id, False)
        return known
    data = load_accounts_raw(accounts_file)
    before = len(data["accounts"])
    data["accounts"] = [a for a in data["accounts"] if a["id"] != account_id]
    data.get("cooldowns", {}).pop(account_id, None)
    if len(data["accounts"]) == before:
        return False
    blob_path = vault_dir / f"{account_id}.bin"
    if blob_path.exists():
        blob_path.unlink()
    save_accounts_raw(data, accounts_file)
    return True


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any):  # a key must never follow a redirect to another address
        return None


def _send(req: urllib.request.Request, timeout: float) -> Any:
    secure = req.full_url.startswith("https:")
    return urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()) if secure else urllib.request.ProxyHandler({})).open(req, timeout=timeout)


def test_account(
    account_id: str,
    *,
    accounts_file: Path = ACCOUNTS_FILE,
    vault_dir: Path = VAULT_DIR,
) -> dict[str, Any]:
    """Perform a lightweight, non-inference auth/connectivity check."""
    secret = get_secret(account_id, vault_dir=vault_dir)
    prov = account_id.split(":", 1)[1] if account_id.startswith("env:") else account_id.split("-", 1)[0]
    if prov in ("ollama", "muse", "local"):
        return {"ok": False, "provider": prov, "message": "Use local runtime status check."}
    limits: list[dict[str, Any]] = []
    credit = expires = None
    dead = False
    if not secret:
        return {"ok": False, "provider": prov, "message": "Stored credential missing."}

    try:
        if prov == "freellmapi":
            entry = next((a for a in load_accounts_raw(accounts_file)["accounts"] if a["id"] == account_id), {})
            base = normalize_base_url(prov, entry.get("base_url"))
            req = urllib.request.Request(f"{base}/v1/models?available=true", headers={"Authorization": f"Bearer {secret}"})
            with _send(req, 10) as resp:
                ok = resp.status == 200 and isinstance(json.loads(resp.read()).get("data"), list)
                limits = header_limits(resp.headers, "Gateway requests per minute")
        elif prov == "openrouter":
            req = urllib.request.Request("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {secret}"})
            with _send(req, 10) as resp:
                ok = resp.status == 200
                limits, credit, expires = openrouter_allowance(json.loads(resp.read()).get("data") or {})
        elif prov == "gemini":
            req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models", headers={"x-goog-api-key": secret})
            with _send(req, 10) as resp:
                ok = resp.status == 200
        elif prov in OPENAI_STYLE:
            entry = next((a for a in load_accounts_raw(accounts_file)["accounts"] if a["id"] == account_id), {})
            base, headers = openai_base(prov, entry.get("account_ref")), {"Authorization": f"Bearer {secret}", "User-Agent": "SWARM-auto/3.3"}
            if prov == "anthropic":
                headers = {"x-api-key": secret, "anthropic-version": "2023-06-01"}
            if prov == "cloudflare":
                req = urllib.request.Request(f"{base.removesuffix('/v1')}/models/search?per_page=1", headers=headers)
            elif prov == "nvidia":  # its model list is public, so only an empty request, which generates nothing, says whether the key is good
                req = urllib.request.Request(f"{base}/chat/completions", data=b'{"model":"z-ai/glm-5.3-flash","messages":[]}', headers={**headers, "Content-Type": "application/json"})
            else:
                req = urllib.request.Request(f"{base}/models", headers=headers)
            try:
                with _send(req, 15) as resp:
                    ok = resp.status == 200
            except urllib.error.HTTPError as exc:
                if prov != "nvidia" or exc.code not in (400, 404, 422):
                    raise
                ok = True  # the key was accepted and the empty request was not
        else:
            return {"ok": False, "provider": prov, "message": "Unsupported provider."}
        msg = "Authentication verified (no inference sent)." if ok else "Unexpected HTTP status."
    except urllib.error.HTTPError as exc:
        ok = False
        msg = f"The provider refused this key (HTTP {exc.code})." if exc.code in (400, 401, 403) else f"The provider did not accept the test (HTTP {exc.code}). Try again later."
        dead = exc.code not in (400, 401, 403)
    except Exception:
        ok, dead = False, True
        msg = "The provider could not be reached."

    with _FILE_LOCK:
        data = load_accounts_raw(accounts_file)
        for a in _entries(data, account_id):
            if a.get("id", account_id) == account_id:
                a["last_checked"] = _iso_now()
                if not dead:  # a server that did not answer says nothing about the key
                    a["status"] = "connected" if ok else "error"
                if ok:
                    data["cooldowns"].pop(f"down:{account_id}", None)
                    a["last_ok"] = _iso_now()
                    a["last_error"] = None
                else:
                    a["last_error"] = msg
        save_accounts_raw(data, accounts_file)
    if dead:
        mark_unreachable(account_id, 60, msg, accounts_file)
    if limits or credit or expires:
        record_limits(account_id, limits, credit=credit, auth_expires_at=expires, accounts_file=accounts_file)
        if any(row.get("daily") and row.get("remaining") == 0 for row in limits):
            mark_account_cooldown(account_id, int((next_utc_midnight() - datetime.now(timezone.utc)).total_seconds()) + 5, "Daily free requests are used up", accounts_file)
    return {"ok": ok, "provider": prov, "message": msg}


def next_utc_midnight() -> datetime:
    return datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)


def next_pacific_midnight(now: datetime | None = None) -> datetime:
    """When Google's daily limits start again. Windows has no time zone data for Python, so the American rule is written out."""
    now = now or datetime.now(timezone.utc)
    sunday = lambda month, nth: (lambda first: first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1)))(datetime(now.year, month, 1, tzinfo=timezone.utc))  # noqa: E731
    offset = lambda t: timedelta(hours=-7 if sunday(3, 2) + timedelta(hours=10) <= t < sunday(11, 1) + timedelta(hours=9) else -8)  # noqa: E731
    there = (now + offset(now)).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    return there - offset(there + timedelta(hours=8))


def _number(value: Any) -> float | int | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else number


def _reset_time(value: Any) -> str | None:
    """Providers send an epoch in seconds or milliseconds, or a duration such as 2m59.5s."""
    number = _number(value)
    try:
        if number is not None:
            return datetime.fromtimestamp(number / 1000 if number > 1e11 else number, timezone.utc).isoformat() if number > 1e9 else None
        parts = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m(?!s))?(?:([\d.]+)s)?(?:([\d.]+)ms)?", str(value or ""))
        if not value or not parts:
            return None
        h, m, s, ms = (float(x or 0) for x in parts.groups())
        return (datetime.now(timezone.utc) + timedelta(hours=h, minutes=m, seconds=s, milliseconds=ms)).isoformat()
    except (ValueError, OverflowError, OSError):
        return None


def header_limits(headers: Any, name: str) -> list[dict[str, Any]]:
    """Limits from the usual response headers. Nothing reported gives an empty list."""
    rows = []
    for suffix, label, unit in (("", name, "requests"), ("-Requests", f"{name} (requests)", "requests"), ("-Tokens", f"{name} (tokens)", "tokens")):
        limit, left = _number(headers.get(f"X-RateLimit-Limit{suffix}")), _number(headers.get(f"X-RateLimit-Remaining{suffix}"))
        if limit is not None and left is not None:
            rows.append({"name": label, "unit": unit, "limit": limit, "remaining": left, "used": max(0, limit - left),
                         "resets_at": _reset_time(headers.get(f"X-RateLimit-Reset{suffix}")), "source": "response headers"})
    return rows


def openrouter_allowance(info: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any] | None, str | None]:
    """From https://openrouter.ai/api/v1/key: the free requests of the day, the key's own credit limit and its expiry."""
    source, daily = "openrouter.ai/api/v1/key", info.get("free_model_daily_requests")
    limits = [{"name": "Free model requests today", "daily": True, **{k: _number(daily.get(k)) for k in ("used", "limit", "remaining")}, "resets_at": next_utc_midnight().isoformat(), "source": source}] if isinstance(daily, dict) else []
    credit = {"used": _number(info.get("usage")), "limit": _number(info.get("limit")), "remaining": _number(info.get("limit_remaining")), "currency": "USD", "source": source}
    return limits, credit, info.get("expires_at") if isinstance(info.get("expires_at"), str) else None


def paid_today(account_id: str) -> int:
    """Requests sent to this account since midnight here, whether they worked or not."""
    return _PAID_COUNT(account_id)


def _PAID_COUNT(account_id: str) -> int:  # replaced by the provider module, which keeps the list of requests
    return 0


def resolve_account(provider: str, accounts_file: Path = ACCOUNTS_FILE, model: str | None = None) -> dict[str, Any] | None:
    """Choose the account to use for a provider, or for one of its models.

    The default account wins. When its key is rejected or its connection is down,
    any other account may take over. When it reached a limit, a second account at
    the same provider stays out, because the providers forbid getting around their
    limits that way: the work moves to another provider.
    """
    data = load_accounts_raw(accounts_file)
    everyone = [a for a in list_accounts(accounts_file, include_local=False) if a["provider"] == provider]
    candidates = [a for a in everyone if a["enabled"]]
    candidates.sort(key=lambda a: (not a["is_default"], a["source"] != "vault", a["created_at"] or "", a["id"]))
    if cost_of(provider) == "paid":  # money is spent only where the owner allowed it, or chose this account for the message
        chosen = call_context().get("chosen_account")
        candidates = [a for a in candidates if (a["auto_paid"] or a["id"] == chosen) and paid_today(a["id"]) < a["paid_a_day"]]
    if autonomy.mode("account_switching") == "off":
        candidates = candidates[:1]
    for a in candidates:
        if a["status"] != "error" and not a["unreachable_s"] and not _group_rests(data, [b for b in everyone if b["limit_group"] == a["limit_group"]], model):
            return a
    return None


def note_failure(account_id: str, provider: str, model: str, category: str, message: str, seconds: int, *, whole_account: bool = False,
                 accounts_file: Path = ACCOUNTS_FILE) -> bool:
    """Record what went wrong on this account. True when another account can take the same request now."""
    record_account_result(account_id, ok=False, error=message, auth_failed=category == "auth_failed", accounts_file=accounts_file)
    if category == "rate_limited":
        if whole_account:
            mark_account_cooldown(account_id, seconds, category, accounts_file)
        else:
            rest_model(account_id, model, seconds, category, accounts_file)
    elif category == "network":
        mark_unreachable(account_id, 60, message, accounts_file)
    elif category != "auth_failed":
        return False
    other = resolve_account(provider, accounts_file, model)
    return bool(other and other["id"] != account_id)


def pick_best_account(provider: str, accounts_file: Path = ACCOUNTS_FILE) -> dict[str, Any] | None:
    return resolve_account(provider, accounts_file)


def resolve_credential(provider: str, accounts_file: Path = ACCOUNTS_FILE, vault_dir: Path = VAULT_DIR, model: str | None = None) -> dict[str, Any] | None:
    """Decrypt a key for one request. Backend only: the result must never be serialized."""
    account = resolve_account(provider, accounts_file, model)
    if not account:
        return None
    secret = get_secret(account["id"], vault_dir=vault_dir)
    if not secret:
        return None
    return {"account_id": account["id"], "secret": secret, "base_url": account.get("base_url"), "account_ref": account.get("account_ref")}


def record_account_result(account_id: str, *, ok: bool, error: str | None = None, auth_failed: bool = False,
                          accounts_file: Path = ACCOUNTS_FILE) -> None:
    if account_id.startswith("local:"):
        return
    with _FILE_LOCK:
        data = load_accounts_raw(accounts_file)
        for a in _entries(data, account_id):
            if a.get("id", account_id) != account_id:
                continue
            a["requests"] = int(a.get("requests") or 0) + 1
            if ok:
                a.update(status="connected", last_ok=_iso_now(), last_error=None)
            else:
                a["failures"] = int(a.get("failures") or 0) + 1
                a["last_error"] = (error or "request failed")[:160]
                if auth_failed:
                    a["status"] = "error"
            save_accounts_raw(data, accounts_file)
            return


def load_preferences(prefs_file: Path = PREFS_FILE) -> dict[str, Any]:
    defaults = {"theme": "dark", "accent": "violet", "density": "comfortable", "last_workspace": ""}
    if not prefs_file.exists():
        return defaults
    try:
        data = json.loads(prefs_file.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            defaults.update({k: v for k, v in data.items() if k in defaults})
    except (OSError, ValueError):
        pass
    return defaults


def save_preferences(updates: dict[str, Any], prefs_file: Path = PREFS_FILE) -> dict[str, Any]:
    with _FILE_LOCK:
        prefs = load_preferences(prefs_file)
        if updates.get("theme") in ("dark", "light", "system"):
            prefs["theme"] = updates["theme"]
        if updates.get("accent") in ("violet", "cyan", "emerald", "blue"):
            prefs["accent"] = updates["accent"]
        if updates.get("density") in ("comfortable", "compact"):
            prefs["density"] = updates["density"]
        if isinstance(updates.get("last_workspace"), str):
            prefs["last_workspace"] = updates["last_workspace"][:300]
        _atomic_json_write(prefs_file, prefs)
        return prefs
