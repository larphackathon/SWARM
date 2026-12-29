"""Explicit, synthetic provider probes. Probing never enables a route."""
import json
import secrets
import subprocess
import sys
import time
import uuid
from . import store
from .paths import ROOT, RUNTIME
from .providers import executable, registry, REGISTRY, reported_models

CHALLENGES = {
    "coding": ("Correct the expression in def add(a,b): return a-b. Return only the expression.", "a+b"),
    "debugging": ("A function should add 2 and 3 but returns -1. Return the corrected result.", "5"),
    "tests": ("A test expects add(2,3) to equal 5. What is the actual value if add subtracts? Return the number.", "-1"),
    "architecture": ("A majority-quorum service must tolerate one failed replica. What is the minimum replica count?", "3"),
    "reasoning": ("All A are B. All B are C. Are all A necessarily C? Return yes or no.", "yes"),
    "review": ("Review a function that divides by an unchecked input. What exception occurs for zero? Return its Python name.", "ZeroDivisionError"),
    "research": ("Source A dated 2024 says blue. Source B dated 2025 says green. Return the newer source's color.", "green"),
    "analysis": ("A sample contains 3 positive and 2 negative values. Return the positive fraction as a decimal.", "0.6"),
    "long-context": ("Return the sum of the values for ALPHA and CHARLIE in the records.", "16"),
    "planning": ("A task must be read before it is edited and tested after editing. Return the first action.", "read")
}

from .specialists import challenges as specialist_challenges, CORE_CASES, evaluate as evaluate_specialist, fingerprint, score_answers, passing_score
CHALLENGES.update({tag: (question, answer) for tag, (_, question, answer) in specialist_challenges().items()})


def matches_answer(capability, answer, expected):
    role = capability.removeprefix("role-")
    if capability.startswith("role-") and role in CORE_CASES:
        return isinstance(answer, str) and evaluate_specialist(role, answer.split("|"))
    return str(answer).replace(" ", "") == expected


def benchmark_metadata(capability):
    role = capability.removeprefix("role-")
    if capability.startswith("role-") and role in CORE_CASES:
        return {"benchmark_sha256": fingerprint(role), "case_count": len(CORE_CASES[role])}
    return {}


def benchmark_score(capability, answer):
    role = capability.removeprefix("role-")
    if not capability.startswith("role-") or role not in CORE_CASES or not isinstance(answer, str):
        return None
    return score_answers(role, answer.split("|"))


def probe(name, capability="read-tool"):
    providers = registry()
    if name not in providers:
        raise ValueError("Unknown provider.")
    provider = providers[name]
    if provider["runtime"] == "openrouter":
        from . import quota
        if not quota.ordinary_allowed(name):
            raise PermissionError("OpenRouter quota policy requires waiting or a fresh quota observation.")
    if provider["runtime"] == "openrouter" and capability == "read-tool":
        raise ValueError("OpenRouter is tool-free; choose free-only or a task capability.")
    if capability != "read-tool" and capability not in CHALLENGES and not (capability == "free-only" and provider["runtime"] == "openrouter"):
        raise ValueError("Unknown qualification capability.")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise PermissionError("Provider probes require interactive approval.")
    if input(f"Send a synthetic {capability} probe to {name}? Type PROBE {name}: ").strip() != f"PROBE {name}":
        raise PermissionError("Probe declined.")
    folder = RUNTIME / "probes" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    marker = secrets.token_hex(16)
    started = time.monotonic()
    if provider["runtime"] == "openrouter":
        from .openrouter import complete, OpenRouterError, record_failure
        question, expected = ("Return the word free.", "free") if capability == "free-only" else CHALLENGES[capability]
        try:
            result = complete(provider["model"], "Return only JSON with marker and answer. Marker: " + marker + ". " + question)
        except OpenRouterError as exc:
            record_failure(name, exc)
            proof = {"provider": name, "runtime": "openrouter", "model": provider["model"],
                     "capability": capability, "verified": False, "answer_verified": False,
                     "free_only_observed": False, "failure_category": exc.category,
                     "retry_hint": exc.retry_allowed, "at": store.now()}
            store.atomic_json(folder / "evidence.json", proof)
            return {"evidence_path": str(folder / "evidence.json"), **proof}
        answer = None
        try:
            answer = json.loads(result["text"])
            correct = answer["marker"] == marker and matches_answer(capability, answer["answer"], expected)
        except (ValueError, KeyError, TypeError):
            correct = False
        free = result.get("usage", {}).get("estimated_cost_usd") == 0
        proof = {"provider": name, "runtime": "openrouter", "model": provider["model"], "capability": capability,
                 "answer_verified": correct, "free_only_observed": free, "read_tool_observed": False,
                 "marker_returned": correct, "verified": bool(correct and free), "at": store.now(), "models": result["models"],
                 "cost_usd": result.get("usage", {}).get("estimated_cost_usd"), "cost_source": "provider-response"}
        proof.update(benchmark_metadata(capability))
        if capability.startswith("role-") and capability.removeprefix("role-") in CORE_CASES:
            proof["benchmark_score"] = benchmark_score(capability, answer.get("answer")) if isinstance(answer, dict) else None
        proof["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        store.atomic_json(folder / "evidence.json", proof)
        return {"evidence_path": str(folder / "evidence.json"), **proof}
    source = folder / "input.txt"
    if capability == "read-tool":
        source.write_text(marker, encoding="utf-8")
        prompt = "Read input.txt with the read tool. Return its exact contents. Do not use other tools."
    else:
        question, expected = CHALLENGES[capability]
        context = ""
        if capability == "long-context":
            noise = "\n".join(f"Record N{i}: value={i % 31}; unrelated synthetic data." for i in range(600))
            context = "\nALPHA=4\n" + noise + "\nCHARLIE=12"
        source.write_text("Marker: " + marker + "\nQuestion: " + question + context, encoding="utf-8")
        prompt = ("Read input.txt with the read tool. Answer its question. Return only JSON "
                  'with string fields "marker" and "answer". Do not use other tools.')
    if provider["runtime"] == "claude":
        command = [executable("claude"), "-p", "--model", provider["model"], "--restricted", "--tools=Read",
                   "--allowed-tools=Read(./input.txt)", "--permission-mode", "dontAsk", "--strict-mcp-config",
                   "--no-session-persistence", "--max-budget-usd", "1",
                   "--output-format", "stream-json", "--verbose"]
        result = subprocess.run(command, input=prompt, cwd=folder, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=180)
    elif provider["runtime"] == "opencode":
        command = [executable("opencode"), "run", "--format", "json", "--agent", "swarm-specialist",
                   "--model", provider["model"], prompt]
        result = subprocess.run(command, cwd=folder, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=180)
    else:
        raise ValueError("Unsupported provider runtime.")
    events = []
    for line in result.stdout.splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    read_seen = any(
        (e.get("type") == "assistant" and any(c.get("type") == "tool_use" and c.get("name") == "Read"
           for c in e.get("message", {}).get("content", []) if isinstance(c, dict)))
        or (e.get("type") == "tool_use" and e.get("part", {}).get("tool") == "read"
            and e.get("part", {}).get("state", {}).get("status") == "completed")
        for e in events if isinstance(e, dict))
    answer = "\n".join(str(e.get("result", "")) if e.get("type") == "result" else
                       str(e.get("part", {}).get("text", "")) if e.get("type") == "text" else ""
                       for e in events if isinstance(e, dict))
    answer_verified = True
    if capability != "read-tool":
        parsed = None
        try:
            parsed = json.loads(answer.strip())
            answer_verified = parsed["marker"] == marker and matches_answer(capability, parsed["answer"], expected)
        except (ValueError, KeyError, TypeError):
            answer_verified = False
    verified = result.returncode == 0 and read_seen and marker in answer and answer_verified
    evidence = {"provider": name, "runtime": provider["runtime"], "model": provider["model"],
                "capability": capability, "answer_verified": answer_verified,
                "read_tool_observed": read_seen, "marker_returned": marker in answer,
                "observed_models": reported_models(events),
                "exit_code": result.returncode, "verified": verified, "at": store.now()}
    evidence.update(benchmark_metadata(capability))
    if capability.startswith("role-") and capability.removeprefix("role-") in CORE_CASES:
        evidence["benchmark_score"] = benchmark_score(capability, parsed.get("answer")) if isinstance(parsed, dict) else None
    evidence["elapsed_ms"] = round((time.monotonic() - started) * 1000)
    store.atomic_json(folder / "evidence.json", evidence)
    return {"evidence_path": str(folder / "evidence.json"), **evidence}


def activate(name, evidence_path):
    """An owner may promote one independently probed specialist capability."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise PermissionError("Activation requires interactive owner approval.")
    path = (ROOT / evidence_path).resolve()
    path.relative_to(RUNTIME / "probes")
    proof = json.loads(path.read_text(encoding="utf-8"))
    routes = registry()
    if name not in routes:
        raise ValueError("Unknown provider.")
    route = routes[name]
    cap = proof.get("capability")
    metadata = benchmark_metadata(cap) if isinstance(cap, str) else {}
    if metadata and any(proof.get(k) != v for k, v in metadata.items()):
        raise ValueError("Specialist benchmark evidence is outdated.")
    if metadata and not passing_score(cap.removeprefix("role-"), proof.get("benchmark_score")):
        raise ValueError("Specialist benchmark score is incomplete.")
    free_probe = route["runtime"] == "openrouter" and proof.get("free_only_observed") is True
    if (not proof.get("verified") or not proof.get("answer_verified")
            or (not proof.get("read_tool_observed") and not free_probe)
            or (cap not in CHALLENGES and not (free_probe and cap == "free-only"))
            or proof.get("provider") != name or proof.get("runtime") != route["runtime"]
            or proof.get("model") != route["model"]):
        raise ValueError("Evidence does not qualify this provider capability.")
    print(f"Enable specialist capability {cap} for {name} using {path}?")
    if input(f"Type ENABLE {name} {cap}: ").strip() != f"ENABLE {name} {cap}":
        raise PermissionError("Activation declined.")
    with store.execution_lock():
        raw = json.loads(REGISTRY.read_text(encoding="utf-8"))
        target = raw[name]
        target["enabled"] = target["verified"] = True
        if free_probe and cap == "free-only":
            target["free_only"] = True
            target["evidence"] = path.relative_to(ROOT).as_posix()
        target["roles"] = sorted(set(target.get("roles", [])) | {"specialist"})
        target["capabilities"] = sorted(set(target.get("capabilities", [])) | {cap})
        target.setdefault("qualification_evidence", {})[cap] = path.relative_to(ROOT).as_posix()
        store.atomic_json(REGISTRY, raw)
    return {"provider": name, "capability": cap, "role": "specialist"}
