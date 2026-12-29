"""Structured Cloud Lead requests relayed by the local bridge."""
import json
import time
import sqlite3
import sys
from . import store, workflow
from .providers import registry, select, lead_response


def request_lead(name, provider, prompt):
    from . import quota
    if not quota.ordinary_allowed(name):
        raise PermissionError("Provider quota policy requires a checkpoint or another lead.")
    start, success = time.monotonic(), False
    try:
        result = lead_response(provider, prompt)
        success = True
        return result
    finally:
        try:
            quota.record_request(name, [], (time.monotonic() - start) * 1000, success)
        except (OSError, sqlite3.Error):
            print("SWARM lead telemetry could not be saved.", file=sys.stderr)


def confirm_send(provider, payload):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise PermissionError("Cloud requests require an interactive terminal.")
    print(f"Data to send to {provider}")
    print(payload)
    if input("Type SEND to contact the cloud provider: ").strip() != "SEND":
        raise PermissionError("Cloud request declined.")


def sanitize_prompt(prompt):
    from .terminal import redact
    return redact(prompt)


def plan(task, provider_name=None, context=None, use_qwen=False, parent_id=None):
    routes = registry()
    name = provider_name or select(routes, "lead", ["planning"])
    provider = routes.get(name)
    if (not provider or not provider.get("enabled") or not provider.get("verified") or "lead" not in provider["roles"]
            or "planning" not in provider.get("capabilities", [])):
        raise ValueError("A verified Cloud Lead is required.")
    from . import quota
    if not quota.ordinary_allowed(name):
        raise PermissionError("Provider quota policy requires a checkpoint or another lead.")
    if not isinstance(task, str) or not 1 <= len(task) <= 20000:
        raise ValueError("Task must contain 1 to 20000 characters.")
    capabilities = {key: value["capabilities"] for key, value in routes.items()
                    if value.get("enabled") and value.get("verified") and "specialist" in value.get("roles", [])}
    package = {"user_task": task, "verified_specialists": capabilities}
    if context:
        package["context"] = context
    if parent_id:
        parent = store.load(parent_id)
        store.check_digest(parent)
        if parent["status"] not in ("reviewed", "correction_requested", "failed", "interrupted", "succeeded"):
            raise ValueError("Parent must have execution evidence.")
        from . import continuity
        continuity.checkpoint(parent)
        revision, brief, budget = continuity.render_task(parent_id)
        package["previous_task"] = {"id": parent_id, "revision": revision, "brief": brief,
                                    "verification": continuity.resume(parent_id), "budget": budget}
    if use_qwen:
        from .bridge import brief
        package["untrusted_qwen_brief"] = brief(json.dumps(package, ensure_ascii=False))["untrusted_local_summary"]
    prompt = (
        "You are the SWARM Cloud Lead. Create one bounded assignment for the user task. "
        "Return only JSON. You cannot execute or approve actions. Do not include secrets. "
        'Terminal shape: {"version":1,"kind":"terminal","goal":"...",'
        '"actions":[{"type":"read","path":"relative/file"}]}. '
        'List a directory with {"type":"list","path":"relative/dir"} or path "." for root. '
        'Write actions use {"type":"write","path":"relative/file","content":"...",'
        '"expected_sha256":null} for new files, or an observed hash for existing files. '
        'Run actions use {"type":"run","argv":["python","-m","unittest","discover"],"timeout":120}. '
        'Cloud shape: {"version":1,"kind":"cloud","goal":"...","provider":"auto",'
        '"capabilities":["read-tool"],"prompt":"..."}. '
        "Use cloud assignments only with listed capabilities. Supported commands are "
        "unittest/pytest validation or git status --short / git diff --stat. "
        "Use relative forward-slash paths. For unknown file contents request a read first.\n"
        + json.dumps(package, ensure_ascii=False))
    prompt = sanitize_prompt(prompt)
    confirm_send(name, prompt)
    response = request_lead(name, provider, prompt)
    try:
        value = json.loads(response.strip())
    except (ValueError, TypeError) as exc:
        raise ValueError("Cloud Lead returned invalid assignment JSON.") from exc
    return workflow.submit(value, parent_id=parent_id)


def assess(task_id, provider_name="claude-sonnet"):
    routes = registry()
    provider = routes.get(provider_name)
    if (not provider or not provider.get("enabled") or not provider.get("verified") or "lead" not in provider["roles"]
            or "review" not in provider.get("capabilities", [])):
        raise ValueError("A verified Cloud Lead is required.")
    from . import quota
    if not quota.ordinary_allowed(provider_name):
        raise PermissionError("Provider quota policy requires a checkpoint or another lead.")
    record = store.load(task_id)
    store.check_digest(record)
    if record["status"] not in ("succeeded", "failed", "interrupted"):
        raise ValueError("Only executed or interrupted tasks can be assessed.")
    prompt = ("You are the SWARM Cloud Lead. Review the actual evidence. Return only JSON "
              'with decision "accept" or "correct" and a short note. Do not claim independent '
              "checks that are absent.\n" + json.dumps(record, ensure_ascii=False))
    prompt = sanitize_prompt(prompt)
    confirm_send(provider_name, prompt)
    response = request_lead(provider_name, provider, prompt)
    try:
        review = json.loads(response.strip())
        decision, note = review["decision"], review["note"]
    except (ValueError, TypeError, KeyError) as exc:
        raise ValueError("Cloud Lead returned an invalid review.") from exc
    return workflow.review(task_id, decision, note)
