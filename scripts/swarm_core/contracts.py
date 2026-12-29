"""Validate untrusted assignments before storing or executing them."""
import hashlib
import json
import re
from .paths import project_path

MAX_TEXT = 262144


def digest(value: dict) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def assignment(data: dict, providers: dict) -> dict:
    if not isinstance(data, dict) or set(data) - {"version", "goal", "kind", "actions", "provider", "prompt", "capabilities", "free_only", "dependencies"}:
        raise ValueError("Unknown assignment fields.")
    if "dependencies" in data:
        deps = data["dependencies"]
        if (not isinstance(deps, list) or len(deps) > 20 or not all(isinstance(x, str) and re.fullmatch("[0-9a-f]{32}", x) for x in deps)
                or len(set(deps)) != len(deps)):
            raise ValueError("Invalid task dependencies.")
    if (type(data.get("version")) is not int or data["version"] != 1
            or not isinstance(data.get("goal"), str) or not 1 <= len(data["goal"]) <= 500):
        raise ValueError("Assignment requires version 1 and a short goal.")
    if data.get("kind") == "cloud":
        if set(data) - {"free_only", "dependencies"} != {"version", "goal", "kind", "provider", "prompt", "capabilities"}:
            raise ValueError("Cloud assignment fields are invalid.")
        if "free_only" in data and type(data["free_only"]) is not bool:
            raise ValueError("free_only must be a boolean.")
        if (not isinstance(data["capabilities"], list) or not data["capabilities"]
                or not all(isinstance(c, str) for c in data["capabilities"])):
            raise ValueError("Cloud assignment requires capability tags.")
        if not isinstance(data["provider"], str):
            raise ValueError("Provider must be a string.")
        provider = providers.get(data["provider"])
        role_tags = {capability[5:] for capability in data["capabilities"]
                     if capability.startswith("role-")}
        from .specialists import route_has_current_role_evidence
        if (not provider or not provider.get("verified") or not provider.get("enabled")
                or "specialist" not in provider.get("roles", []) or not role_tags
                or not set(data["capabilities"]).issubset(provider.get("capabilities", []))
                or any(not route_has_current_role_evidence(data["provider"], provider, role)
                       for role in role_tags)):
            raise ValueError("Cloud provider lacks current matching specialist qualification.")
        if data.get("free_only") and not provider.get("free_only_verified"):
            raise ValueError("A verified free-only route is required.")
        if not isinstance(data["prompt"], str) or not 1 <= len(data["prompt"]) <= MAX_TEXT:
            raise ValueError("Invalid cloud prompt.")
        from .terminal import redact
        if redact(data["prompt"]) != data["prompt"]:
            raise ValueError("Cloud prompts must not contain recognizable credentials.")
        return data
    if data.get("kind") != "terminal" or set(data) - {"dependencies"} != {"version", "goal", "kind", "actions"}:
        raise ValueError("Invalid terminal assignment fields.")
    actions = data["actions"]
    if not isinstance(actions, list) or not 1 <= len(actions) <= 20:
        raise ValueError("Provide 1 to 20 actions.")
    for action in actions:
        if not isinstance(action, dict):
            raise ValueError("Invalid action.")
        kind = action.get("type")
        if kind == "list" and set(action) == {"type", "path"}:
            if action["path"] != ".":
                project_path(action["path"])
        elif kind == "read" and set(action) == {"type", "path"}:
            project_path(action["path"])
        elif kind == "write" and set(action) == {"type", "path", "content", "expected_sha256"}:
            project_path(action["path"])
            if not isinstance(action["content"], str) or len(action["content"].encode("utf-8")) > MAX_TEXT:
                raise ValueError("Invalid write content.")
            expected = action["expected_sha256"]
            if expected is not None and (not isinstance(expected, str) or not re.fullmatch("[0-9a-f]{64}", expected)):
                raise ValueError("Expected SHA-256 must be null or a lowercase hash.")
        elif kind == "run" and set(action) == {"type", "argv", "timeout"}:
            validate_command(action["argv"])
            if type(action["timeout"]) is not int or not 1 <= action["timeout"] <= 300:
                raise ValueError("Timeout must be 1 to 300 seconds.")
        else:
            raise ValueError("Unknown action or action fields.")
    return data


def validate_command(argv: list) -> None:
    if (not isinstance(argv, list) or not 1 <= len(argv) <= 40
            or not all(isinstance(x, str) and len(x) <= 500 for x in argv)):
        raise ValueError("Command must be an argument array.")
    if argv in (["git", "status", "--short"], ["git", "diff", "--stat"]):
        return
    if len(argv) < 3 or argv[0] != "python" or argv[1] != "-m" or argv[2] not in ("unittest", "pytest"):
        raise PermissionError("Only validation commands and approved read-only Git commands are supported.")
    for arg in argv[3:]:
        if arg in ("discover", "-s", "-p", "-t", "-v", "-q", "-x", "--disable-warnings"):
            continue
        if re.fullmatch(r"[A-Za-z0-9_./* -]+", arg) and not arg.startswith("-"):
            if ".." in arg or arg.startswith("/") or " " in arg:
                raise ValueError("Invalid test argument.")
            continue
        raise ValueError("Invalid test argument.")
