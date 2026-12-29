"""Provider adapters. Only explicitly verified routes can be selected."""
import json
import os
import re
import shutil
import subprocess
from .paths import ROOT, RUNTIME

REGISTRY = ROOT / "config" / "swarm-providers.json"


def registry():
    source = REGISTRY if REGISTRY.exists() else ROOT / "config" / "swarm-providers.example.json"
    routes = json.loads(source.read_text(encoding="utf-8"))
    for name, route in routes.items():
        evidence = route.get("evidence", "")
        allowed = set()
        free_observed = False
        route["specialist_evaluations"] = {}
        try:
            if evidence.startswith(".agent-runtime/"):
                base = RUNTIME / "probes"
            elif evidence.startswith("config/provider-evidence/"):
                base = ROOT / "config" / "provider-evidence"
            else:
                raise ValueError("Missing provider evidence.")
            path = (ROOT / evidence).resolve()
            path.relative_to(base)
            proof = json.loads(path.read_text(encoding="utf-8"))
            if not (proof.get("verified") and proof.get("provider") == name
                    and proof.get("model") == route.get("model")
                    and proof.get("runtime") == route.get("runtime")):
                raise ValueError("Invalid provider evidence.")
            allowed.update(proof.get("scope", []))
            free_observed = proof.get("free_only_observed") is True
            if proof.get("read_tool_observed") and proof.get("marker_returned"):
                allowed.add(proof.get("capability", "read-tool"))
        except (OSError, ValueError, AttributeError):
            route["verified"] = False
            route["enabled"] = False
        for capability, evidence in route.get("qualification_evidence", {}).items():
            try:
                path = (ROOT / evidence).resolve()
                path.relative_to(RUNTIME / "probes")
                proof = json.loads(path.read_text(encoding="utf-8"))
                if not (proof.get("verified") and proof.get("answer_verified")
                        and proof.get("capability") == capability and proof.get("provider") == name
                        and proof.get("model") == route.get("model")
                        and proof.get("runtime") == route.get("runtime")
                        and (proof.get("read_tool_observed") is True or
                             (route.get("runtime") == "openrouter" and proof.get("free_only_observed") is True))):
                    raise ValueError("Invalid qualification.")
                if capability.startswith("role-"):
                    from .specialists import CORE_CASES, fingerprint, passing_score, evidence_fresh
                    role = capability.removeprefix("role-")
                    if role in CORE_CASES:
                        models = proof.get("observed_models") or proof.get("models", [])
                        if (not evidence_fresh(proof.get("at")) or proof.get("benchmark_sha256") != fingerprint(role)
                                or proof.get("case_count") != len(CORE_CASES[role])
                                or not passing_score(role, proof.get("benchmark_score"))
                                or not isinstance(models, list) or not models
                                or not all(isinstance(m, str) and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", m) for m in models)
                                or type(proof.get("elapsed_ms")) is not int or proof["elapsed_ms"] < 0
                                or (route.get("runtime") == "openrouter" and models != [route.get("model")])):
                            raise ValueError("Specialist benchmark evidence is outdated.")
                        route["specialist_evaluations"][role] = {
                            "provider": name, "model": route["model"],
                            "benchmark_sha256": proof["benchmark_sha256"],
                            "case_count": proof["case_count"], "at": proof.get("at"),
                            "elapsed_ms": proof["elapsed_ms"], "score": proof.get("benchmark_score"),
                            "observed_models": proof.get("observed_models", proof.get("models", []))}
                allowed.add(capability)
                if capability == "free-only" and proof.get("free_only_observed") is True:
                    free_observed = True
            except (OSError, ValueError):
                allowed.discard(capability)
        route["capabilities"] = [c for c in route.get("capabilities", []) if c in allowed]
        from .openrouter import FREE_CANDIDATES
        route["free_only_verified"] = bool(free_observed and route.get("runtime") == "openrouter" and route.get("free_only") is True
            and "free-only" in allowed and isinstance(route.get("model"), str) and route["model"] in FREE_CANDIDATES)
        if "lead" not in allowed:
            route["roles"] = [r for r in route.get("roles", []) if r != "lead"]
    if "qwen" not in routes:
        from .local_qualification import qualified_route
        local = qualified_route()
        if local:
            routes["qwen"] = local
    return routes


def executable(name):
    found = shutil.which(name + (".cmd" if os.name == "nt" else ""))
    if not found:
        raise RuntimeError(f"{name} CLI is not installed or on PATH.")
    return found


RATING_KEYS = ("quality", "reliability", "latency", "context", "privacy", "cost")


def claude_usage(data):
    usage = data.get("usage") or {}
    return {"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
            "cached_tokens": usage.get("cache_read_input_tokens"),
            "estimated_cost_usd": data.get("total_cost_usd")}


def reported_models(events):
    """Return identities actually present in structured runtime events."""
    models = []
    for event in events:
        if not isinstance(event, dict):
            continue
        for item in (event, event.get("part"), event.get("message")):
            if not isinstance(item, dict):
                continue
            model, provider = item.get("modelID") or item.get("model"), item.get("providerID")
            if not isinstance(model, str):
                continue
            identity = f"{provider}/{model}" if isinstance(provider, str) else model
            if re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", identity) and identity not in models:
                models.append(identity)
    return models


def rank(providers, role, capabilities, priorities=(), minimums=None, free_only=False):
    from . import health, quota, store
    history = quota.requests() if (store.RUNTIME / "continuity.sqlite3").exists() else []
    required = set(capabilities)
    role_tags = {c[5:] for c in required if isinstance(c, str) and c.startswith("role-")}
    from .specialists import route_has_current_role_evidence
    candidates = []
    for name, p in providers.items():
        # Generic capabilities never qualify a specialist: each requested role needs its own evidence.
        if role == "specialist" and not (role_tags and all(
                route_has_current_role_evidence(name, p, tag) for tag in role_tags)):
            continue
        if (p.get("enabled") and p.get("verified") and role in p.get("roles", [])
                and required.issubset(p.get("capabilities", [])) and quota.ordinary_allowed(name)
                and (not free_only or p.get("free_only_verified"))):
            r = p.get("ratings", {})
            if any(r.get(k, 0) < v for k, v in (minimums or {}).items()):
                continue
            # Operator-maintained estimates, 1–5. Higher means more suitable.
            score = sum(r.get(k, 0) * (2 if k in priorities else 1) for k in RATING_KEYS)
            observations = [row for row in history if row["provider"] == name]
            observed_health = health.summarize(observations)
            if observed_health["state"] in ("observed healthy", "degraded"):
                score += 2 * observed_health["success_percent"] / 100
                if observed_health["state"] == "degraded":
                    score -= 2
            candidates.append((-score, name))
    if not candidates:
        raise ValueError("No verified enabled provider matches the requested role and capabilities.")
    return [name for _, name in sorted(candidates)]


def select(providers, role, capabilities, priorities=(), minimums=None, free_only=False):
    return rank(providers, role, capabilities, priorities, minimums, free_only)[0]


def lead_command(provider, prompt=None, interactive=True):
    runtime, model = provider["runtime"], provider["model"]
    if runtime == "claude":
        rules = ["Read", "Glob", "Grep", "Write(./.agent-inbox/*.json)"]
        for tool in ("Bash", "PowerShell"):
            rules.append(f"{tool}(py scripts/swarm.py providers)")
            for operation in ("submit", "status", "execute", "review", "brief", "providers", "route"):
                rules.append(f"{tool}(py scripts/swarm.py {operation} *)")
        cmd = [executable("claude"), "--agent", "swarm-cloud-lead", "--model", model,
               "--permission-mode", "manual", "--strict-mcp-config",
               "--tools=Read,Glob,Grep,Write,Bash,PowerShell", "--allowed-tools=" + ",".join(rules),
               "--disallowed-tools=Read(./.env*),Read(./**/.env*),Read(./**/*.pem),Read(./**/*.key),Read(./.git/**),Read(./.ssh/**),Read(./.aws/**)"]
        if not interactive:
            cmd += ["-p", "--output-format", "json", "--no-session-persistence"]
        if prompt:
            cmd.append(prompt)
        return cmd
    if runtime == "opencode":
        if interactive:
            raise ValueError("Use OpenCode with the swarm-cloud-lead profile and the selected model.")
        raise ValueError("Use the OpenCode interactive integration for lead sessions.")
    raise ValueError("Unsupported provider runtime.")


def lead_response(provider, prompt, timeout=180):
    """Ask a verified lead for structured data without granting native tools."""
    if provider["runtime"] == "claude":
        cmd = [executable("claude"), "-p", "--model", provider["model"], "--agent", "swarm-cloud-lead",
               "--tools=", "--strict-mcp-config", "--no-session-persistence", "--output-format", "json",
               "--max-budget-usd", "1"]
        result = subprocess.run(cmd, input=prompt, cwd=ROOT, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
        data = json.loads(result.stdout)
        if result.returncode or data.get("is_error"):
            raise RuntimeError("Cloud Lead request failed.")
        return data["result"]
    if provider["runtime"] == "opencode":
        import uuid
        folder = RUNTIME / "requests" / uuid.uuid4().hex
        folder.mkdir(parents=True)
        path = folder / "request.txt"
        path.write_text(prompt, encoding="utf-8")
        cmd = [executable("opencode"), "run", "--format", "json", "--agent", "swarm-planner",
               "--model", provider["model"], "--file", str(path), "Respond to the attached request."]
        result = subprocess.run(cmd, cwd=folder, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
        if result.returncode:
            raise RuntimeError("OpenCode Cloud Lead request failed.")
        events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
        return "\n".join(e.get("part", {}).get("text", "") for e in events if e.get("type") == "text")
    raise ValueError("Unsupported Cloud Lead runtime.")


def consult(provider, prompt, capabilities, timeout=180, provider_name=None):
    """Send the approved prompt after rechecking the named route's role evidence.

    Read-tool routes receive one isolated input file.
    """
    from .specialists import route_has_current_role_evidence
    role_tags = {c[5:] for c in capabilities if isinstance(c, str) and c.startswith("role-")}
    current = registry().get(provider_name) if provider_name else None
    if (not current or not role_tags or current.get("runtime") != provider.get("runtime")
            or current.get("model") != provider.get("model")
            or not all(route_has_current_role_evidence(provider_name, current, role) for role in role_tags)):
        raise PermissionError("Provider is disabled or lacks current matching specialist qualification.")
    provider = current
    if provider["runtime"] == "local-qwen":
        if "read-tool" in capabilities:
            raise ValueError("Local Qwen completion does not provide read tools.")
        from .bridge import complete
        return {**complete(prompt, timeout=timeout, max_tokens=1024), "usage": None}
    if provider["runtime"] == "local-muse":
        if not (provider.get("enabled") is True and provider.get("verified") is True):
            raise PermissionError("Muse is disabled until provider evidence is verified.")
        if "read-tool" in capabilities:
            raise ValueError("Muse local completion does not provide read tools.")
        from .muse import complete
        return {**complete(prompt, timeout=min(timeout, 180), max_tokens=512), "usage": None}
    if provider["runtime"] == "openrouter":
        if "read-tool" in capabilities or not provider.get("free_only_verified"):
            raise PermissionError("OpenRouter requires a verified free-only, tool-free route.")
        from .openrouter import complete
        return complete(provider["model"], prompt, timeout)
    if "read-tool" in capabilities:
        import uuid
        folder = RUNTIME / "requests" / uuid.uuid4().hex
        folder.mkdir(parents=True)
        (folder / "request.txt").write_text(prompt, encoding="utf-8")
        instruction = "Read request.txt using the read tool and respond to the request."
        if provider["runtime"] == "claude":
            cmd = [executable("claude"), "-p", "--model", provider["model"], "--restricted",
                   "--tools=Read", "--allowed-tools=Read(./request.txt)",
                   "--permission-mode", "dontAsk", "--strict-mcp-config",
                   "--no-session-persistence", "--output-format", "json", "--max-budget-usd", "1"]
            result = subprocess.run(cmd, input=instruction, cwd=folder, capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", timeout=timeout)
            data = json.loads(result.stdout)
            if result.returncode or data.get("is_error"):
                raise RuntimeError("Claude specialist request failed.")
            return {"text": data.get("result", ""), "models": list(data.get("modelUsage", {})), "usage": claude_usage(data)}
        if provider["runtime"] == "opencode":
            cmd = [executable("opencode"), "run", "--format", "json", "--agent", "swarm-specialist",
                   "--model", provider["model"], instruction]
            result = subprocess.run(cmd, cwd=folder, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=timeout)
            if result.returncode:
                raise RuntimeError("OpenCode specialist request failed.")
            events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
            return {"text": "\n".join(e.get("part", {}).get("text", "") for e in events
                                      if e.get("type") == "text"), "models": reported_models(events)}
        raise ValueError("Unsupported provider runtime.")
    if provider["runtime"] == "claude":
        cmd = [executable("claude"), "-p", "--model", provider["model"], "--tools=",
               "--strict-mcp-config", "--no-session-persistence", "--output-format", "json",
               "--max-budget-usd", "1"]
        result = subprocess.run(cmd, input=prompt, cwd=ROOT, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
        if result.returncode:
            raise RuntimeError("Claude specialist request failed.")
        data = json.loads(result.stdout)
        if data.get("is_error"):
            raise RuntimeError("Claude specialist returned an error.")
        return {"text": data.get("result", ""), "models": list(data.get("modelUsage", {})), "usage": claude_usage(data)}
    if provider["runtime"] == "opencode":
        # Attach a local prompt file so untrusted text never becomes a shell argument.
        import uuid
        path = RUNTIME / "requests" / (uuid.uuid4().hex + ".txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(prompt, encoding="utf-8")
        cmd = [executable("opencode"), "run", "--format", "json", "--agent", "swarm-specialist",
               "--model", provider["model"], "--file", str(path), "Respond to the attached request."]
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=timeout)
        if result.returncode:
            raise RuntimeError("OpenCode specialist request failed.")
        events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
        return {"text": "\n".join(e.get("part", {}).get("text", "") for e in events if e.get("type") == "text"),
                "models": reported_models(events)}
    raise ValueError("Unsupported provider runtime.")
