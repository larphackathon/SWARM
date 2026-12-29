"""Evidence-based specialist eligibility using existing provider qualifications."""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from . import providers, quota, python_benchmark

QUALIFICATION_MAX_AGE = timedelta(days=7)


def evidence_fresh(at, now=None):
    """Qualification evidence must be recent and carry an aware timestamp."""
    try:
        observed = datetime.fromisoformat(at)
        current = now or datetime.now(timezone.utc)
        return observed.tzinfo is not None and timedelta(0) <= current - observed <= QUALIFICATION_MAX_AGE
    except (TypeError, ValueError, OverflowError):
        return False

# Each role requires its own synthetic qualification as well as general skills.
ROLES = {
    "python": ("Senior Python Engineer", "Implement and debug Python modules", ("coding", "debugging"),
               "Return the Python expression that returns an empty list when x is None, otherwise x.", "[]ifxisNoneelsex"),
    "frontend": ("JavaScript and Frontend Engineer", "Implement browser interfaces", ("coding",),
                  "Return the JavaScript expression for the length of array items.", "items.length"),
    "qa": ("QA and Test Automation Engineer", "Design and verify tests", ("tests",),
           "A function returns 4 for input 2 and 9 for input 3. Return the expected value for input 3.", "9"),
    "devops": ("DevOps and Infrastructure Engineer", "Plan repeatable build operations", ("planning",),
               "A build needs compile, test, package in that order. Return the middle step.", "test"),
    "database": ("Database Engineer", "Design queries and migrations", ("coding",),
                 "Return the SQL expression for counting all rows.", "COUNT(*)"),
    "ai-systems": ("AI Systems Engineer", "Design model integration and evaluation", ("reasoning",),
                   "A model answers 18 of 20 examples correctly. Return accuracy as a decimal.", "0.9"),
    "research": ("Research Analyst", "Synthesize supplied evidence", ("research",),
                 "Source A says 12; source B says 14. Return the difference B minus A.", "2"),
    "reviewer": ("Independent Code Reviewer", "Review implementation evidence", ("review",),
                 "A function returns a-b when it should add. Return the corrected expression.", "a+b"),
    "architect": ("Technical Architect", "Evaluate system design", ("architecture",),
                  "A service needs a majority of 5 replicas. Return the minimum majority count.", "3"),
    "documentation": ("Documentation Engineer", "Write accurate operational documentation", ("planning",),
                      "A command requires setup before run. Return the first step.", "setup"),
    "performance": ("Performance and Reliability Engineer", "Analyze performance and reliability", ("analysis",),
                    "A job takes 200 ms then 100 ms. Return the speedup as a number.", "2"),
}

CORE_CASES = {
    "python": tuple((c["prompt"], c["expected"]) for c in python_benchmark.QUALIFICATION_CASES),
    "frontend": (
        ("Return the JavaScript expression for the length of array items.", "items.length"),
        ("Return the DOM property for setting plain text on node.", "node.textContent"),
        ("Return the browser function that schedules a callback for the next animation frame.", "requestAnimationFrame")),
    "qa": (
        ("A function should return x squared. Return the expected result for x=3.", "9"),
        ("A function accepts an empty list. Return the length of the input [].", "0"),
        ("A test expects 5 and receives 4. Return the outcome as pass or fail.", "fail")),
    "database": (
        ("Return the SQL aggregate expression that counts every row.", "COUNT(*)"),
        ("Return the SQL clause name that filters grouped results after aggregation.", "HAVING"),
        ("Return the SQL clause name that sorts rows by a column.", "ORDER BY"),
        ("Return the SQL function expression that substitutes 0 for a null value in x.", "COALESCE(x,0)")),
    "documentation": (
        ("A command requires initialization before running. Return the first step as initialize or run.", "initialize"),
        ("A guide says --verbose was removed. Return keep or remove for that flag in the example.", "remove"),
        ("A command exits 0 on success. Return success or failure for exit 0.", "success"),
        ("A setup guide has a required prerequisite and an optional theme. Return required or optional for the prerequisite.", "required")),
    "performance": (
        ("A job falls from 200 ms to 100 ms. Return the speedup as a number.", "2"),
        ("A service completes 120 requests in 3 seconds. Return requests per second.", "40"),
        ("A run has 5 failures out of 100 requests. Return the failure percentage as a number.", "5"),
        ("Two serial steps take 70 ms and 30 ms. Return total milliseconds.", "100")),
    "devops": (
        ("A build requires compile, test, then package. Return the middle step.", "test"),
        ("A job requires artifact A before B. Return the first artifact.", "A"),
        ("A pipeline has 3 sequential steps of 2 minutes each. Return total minutes.", "6"),
        ("A build failed during tests. Return success or failure for the build.", "failure")),
    "research": (
        ("Source A reports 12 and B reports 14. Return B minus A.", "2"),
        ("A dated 2024 reports blue and B dated 2025 reports green. Return the newer color.", "green"),
        ("Two sources disagree. Return confirmed or disputed for the shared conclusion.", "disputed"),
        ("A sample has 6 positive and 4 negative results. Return the positive fraction as a decimal.", "0.6")),
    "ai-systems": (
        ("A model answers 18 of 20 cases correctly. Return accuracy as a decimal.", "0.9"),
        ("A model answers 7 of 10 cases correctly. Return the number of errors.", "3"),
        ("A prompt uses 900 tokens with a 1000-token limit. Return remaining tokens.", "100"),
        ("A model gives no response. Return success or failure for the request.", "failure")),
    "architect": (
        ("A majority requires more than half of 5 replicas. Return the minimum count.", "3"),
        ("A design has two serial steps of 4 and 6 units. Return total units.", "10"),
        ("A service must retain state after restart. Return persistent or transient.", "persistent"),
        ("Three independent workers each handle 10 jobs. Return total jobs.", "30")),
}


def fingerprint(role):
    """Identify the exact local benchmark used for a qualification."""
    if role not in CORE_CASES:
        return None
    if role == "python":
        return python_benchmark.fingerprint()
    encoded = json.dumps(CORE_CASES[role], ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def evaluate(role, answers):
    """Score fixed text answers without evaluating or executing model output."""
    score = score_answers(role, answers)
    return score is not None and score["complete"] and all(score["case_results"])


def score_answers(role, answers):
    """Return per-case outcomes without retaining raw model responses."""
    if role not in CORE_CASES or not isinstance(answers, list):
        return None
    cases = CORE_CASES[role]
    if role == "python":
        results = [i < len(answers) and python_benchmark.matches(case, answers[i])
                   for i, case in enumerate(python_benchmark.QUALIFICATION_CASES)]
    else:
        results = [i < len(answers) and isinstance(answers[i], str)
                   and "".join(answers[i].split()) == "".join(expected.split())
                   for i, (_, expected) in enumerate(cases)]
    return {"complete": len(answers) == len(cases), "case_results": results,
            "passed": sum(results), "total": len(cases)}


def passing_score(role, score):
    if role not in CORE_CASES or not isinstance(score, dict):
        return False
    count = len(CORE_CASES[role])
    results = score.get("case_results")
    return (score.get("complete") is True and score.get("total") == count
            and score.get("passed") == count and isinstance(results, list)
            and len(results) == count and all(value is True for value in results))


def challenges():
    result = {"role-" + key: (value[2], value[3], value[4]) for key, value in ROLES.items()}
    for key, cases in CORE_CASES.items():
        questions = " ".join(f"{i + 1}. {q}" for i, (q, _) in enumerate(cases))
        result["role-" + key] = (ROLES[key][2], questions +
            " Join answers in order with | and no other text.", "|".join(a for _, a in cases))
    return result


def route_has_current_role_evidence(provider_name, route, role):
    """Fail closed unless the route carries fresh, complete, identity-bound role evidence."""
    if not isinstance(provider_name, str) or not provider_name or role not in CORE_CASES:
        return False
    if not isinstance(route, dict) or route.get("enabled") is not True or route.get("verified") is not True:
        return False
    tag = "role-" + role
    capabilities = route.get("capabilities")
    roles = route.get("roles")
    qualification = route.get("qualification_evidence")
    evaluations = route.get("specialist_evaluations")
    if (not isinstance(capabilities, list) or tag not in capabilities
            or not isinstance(roles, list) or "specialist" not in roles
            or not isinstance(qualification, dict) or not qualification.get(tag)
            or not isinstance(evaluations, dict)):
        return False
    evidence = evaluations.get(role)
    if not isinstance(evidence, dict) or not evidence:
        return False
    observed = evidence.get("observed_models")
    valid = (evidence.get("provider") == provider_name
             and isinstance(route.get("model"), str) and bool(route["model"])
             and evidence.get("model") == route.get("model")
             and evidence.get("benchmark_sha256") == fingerprint(role)
             and evidence.get("case_count") == len(CORE_CASES[role])
             and passing_score(role, evidence.get("score"))
             and evidence_fresh(evidence.get("at"))
             and type(evidence.get("elapsed_ms")) is int and evidence["elapsed_ms"] >= 0
             and isinstance(observed, list) and bool(observed)
             and all(isinstance(model, str) and 1 <= len(model) <= 200 for model in observed))
    if not valid:
        return False
    from .qualification import latest_probe
    last = latest_probe(provider_name, route, tag)
    return not last or last["passed"] or str(last.get("at", "")) < str(evidence.get("at", ""))


def candidates(role, routes, exclude=()):
    if role not in ROLES:
        raise ValueError("Unknown or unavailable specialist role.")
    if role not in CORE_CASES:
        return []  # Single-case smoke checks do not establish specialist qualification.
    _, _, skills, _, _ = ROLES[role]
    tag = "role-" + role
    eligible = {name: route for name, route in routes.items()
                if name not in exclude and route_has_current_role_evidence(name, route, role)}
    try:
        ranked = providers.rank(eligible, "specialist", [*skills, tag])
        if role in CORE_CASES:
            def measured_order(name):
                elapsed = eligible[name]["specialist_evaluations"][role].get("elapsed_ms")
                measured = type(elapsed) is int and elapsed >= 0
                return (not measured, elapsed if measured else 0, ranked.index(name))
            return sorted(ranked, key=measured_order)
        return ranked
    except ValueError:
        return []


def describe(routes):
    result = []
    for key, (title, responsibility, skills, _, _) in ROLES.items():
        chain = candidates(key, routes)
        result.append({"id": key, "title": title, "responsibility": responsibility,
                       "required_capabilities": [*skills, "role-" + key],
                       "eligible_fallback_order": chain,
                       "metrics": {name: {**quota.provider_metrics(name),
                                         "benchmark": routes[name].get("specialist_evaluations", {}).get(key)}
                                   for name in chain},
                       "review": "Review evidence before acceptance. Use a distinct reviewer for high-impact work.",
                       "status": "qualified" if chain else "unqualified"})
    result.append({"id": "security-auditor", "title": "Security Auditor",
                   "status": "unavailable", "eligible_fallback_order": []})
    return result


def qualification_report(routes):
    """Summarize local evidence without contacting a provider."""
    from .paths import RUNTIME
    proofs = {}
    for path in (RUNTIME / "probes").glob("*/evidence.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("provider"), str):
                proofs.setdefault(data["provider"], []).append(data)
        except (OSError, ValueError):
            continue
    result = []
    for role, (title, _, skills, _, _) in ROLES.items():
        eligible = candidates(role, routes)
        entries = []
        for name, route in routes.items():
            tag = "role-" + role
            missing = sorted(set(skills) - set(route.get("capabilities", [])))
            attempts = [p for p in proofs.get(name, []) if p.get("capability") == tag
                        and p.get("model") == route.get("model") and p.get("runtime") == route.get("runtime")]
            latest = max(attempts, key=lambda p: str(p.get("at", "")), default={})
            current = route.get("specialist_evaluations", {}).get(role, {})
            if not latest:
                outcome = "not recorded"
            elif latest.get("verified"):
                outcome = "passed"
            elif latest.get("exit_code") not in (None, 0):
                outcome = "runtime failure"
            elif latest.get("answer_verified") is False:
                outcome = "incorrect or invalid answer"
            elif latest.get("read_tool_observed") is False and route.get("runtime") != "openrouter":
                outcome = "tool evidence missing"
            else:
                outcome = "unsuccessful, cause unknown"
            if name in eligible:
                status = "qualified"
            elif not route.get("enabled") or not route.get("verified"):
                status = "route not enabled or verified"
            elif missing:
                status = "missing general capabilities"
            elif latest and not latest.get("verified"):
                status = "recorded unsuccessful probe"
            elif latest and role in CORE_CASES and latest.get("benchmark_sha256") != fingerprint(role):
                status = "outdated benchmark"
            else:
                status = "missing current role qualification"
            entries.append({"route": name, "runtime": route.get("runtime"), "requested_model": route.get("model"),
                            "status": status, "missing_capabilities": missing,
                            "benchmark_cases": len(CORE_CASES[role]) if role in CORE_CASES else 1,
                            "last_probe_at": latest.get("at"), "last_probe_verified": latest.get("verified"),
                            "probe_outcome": outcome, "live_availability": "unknown",
                            "observed_models": current.get("observed_models") or latest.get("observed_models") or
                            (latest.get("models", []) if route.get("runtime") == "openrouter" else []),
                            "benchmark_elapsed_ms": current.get("elapsed_ms"),
                            "request_metrics": quota.provider_metrics(name),
                            "next_step": "Review existing evidence" if name in eligible else
                            "Qualify missing general capabilities first" if missing else
                            "Obtain owner approval for a current role probe"})
        result.append({"role": role, "title": title, "eligible": eligible, "routes": entries})
    result.append({"role": "security-auditor", "title": "Security Auditor",
                   "eligible": [], "status": "unavailable"})
    return result


def report_markdown(routes):
    report = qualification_report(routes)
    lines = ["# Specialist qualification baseline", "",
             "Generated from local registry and recorded probe evidence. No provider calls were made.",
             "Requested model aliases are not proof of the underlying model. Request metrics cover",
             "all locally recorded requests for a route, not just specialist benchmarks.", "",
             "## Routes", "",
             "| Route | Runtime | Requested model | Recorded requests | Success | Mean latency |",
             "| --- | --- | --- | ---: | --- | --- |"]
    for name, route in routes.items():
        m = quota.provider_metrics(name)
        success = "unknown" if m["success_percent"] is None else str(m["success_percent"]) + "%"
        latency = "unknown" if m["average_latency_ms"] is None else str(m["average_latency_ms"]) + " ms"
        lines.append(f"| {name} | {route.get('runtime')} | {route.get('model')} | {m['recorded_requests']} | {success} | {latency} |")
    lines += ["", "## Role results", "",
              "No live availability, authentication or model inference is established by this report.",
              "A missing role probe is not a failed evaluation. Historical generic capabilities",
              "do not substitute for the role benchmark.", ""]
    for item in report:
        lines += ["### " + item["title"], ""]
        if "routes" not in item:
            lines += ["Unavailable. No qualification is claimed.", ""]
            continue
        lines += [f"Benchmark cases per route: {item['routes'][0]['benchmark_cases'] if item['routes'] else 'unknown'}.", ""]
        lines += ["| Route | Result | Missing general capabilities | Last role probe | Observed model |",
                  "| --- | --- | --- | --- | --- |"]
        for entry in item["routes"]:
            missing = ", ".join(entry["missing_capabilities"]) or "none"
            probe = entry["last_probe_at"] or "none recorded"
            if entry["last_probe_verified"] is not None:
                probe += " (" + entry["probe_outcome"] + ")"
            observed = ", ".join(entry["observed_models"]) or "unknown"
            lines.append(f"| {entry['route']} | {entry['status']} | {missing} | {probe} | {observed} |")
        lines += ["", "Next step for unqualified routes is to obtain evidence for missing general",
                  "capabilities, then request owner approval for the current role probe and",
                  "inspect the result before activation.", ""]
    lines += ["## Interpretation", "",
              "Probe latency is reported in the JSON report when recorded. Missing values",
              "remain unknown. An unsuccessful recorded probe can reflect a runtime failure",
              "or an incorrect answer. Inspect its local evidence to distinguish them.",
              "Use `py scripts/swarm.py specialists report` for the current machine-readable view.", ""]
    return "\n".join(lines)
