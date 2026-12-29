"""Bounded local Qwen benchmark using the existing loopback bridge."""
import time
import uuid
import json

from . import bridge, python_benchmark, specialists, store


def qualified_route():
    """Build a specialist route only from the latest complete passing local run."""
    reports = []
    for path in (store.RUNTIME / "qualification-reports").glob("*.json"):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            if (isinstance(report, dict) and report.get("provider") == "qwen"
                    and report.get("mode") == "local-live" and report.get("role") == "python"):
                reports.append(report)
        except (OSError, ValueError):
            continue
    if not reports:
        return None
    report = max(reports, key=lambda r: (str(r.get("at", "")), str(r.get("id", ""))))
    if not valid_evidence(report):
        return None
    return {"runtime": "local-qwen", "model": bridge.MODEL, "enabled": True, "verified": True,
            "roles": ["specialist"], "capabilities": ["coding", "debugging", "role-python"],
            "qualification_evidence": {"role-python": report["id"]},
            "specialist_evaluations": {"python": {"provider": "qwen", "model": bridge.MODEL,
                "benchmark_sha256": report["benchmark_sha256"], "case_count": len(specialists.CORE_CASES["python"]),
                "score": report["score"], "elapsed_ms": report["elapsed_ms"], "at": report["at"],
                "observed_models": report["observed_models"]}}}


def valid_evidence(report):
    score = report.get("score")
    batches = report.get("batches", [])
    if not isinstance(batches, list) or not all(isinstance(b, dict) and isinstance(b.get("case_ids"), list)
            and isinstance(b.get("case_results"), list) for b in batches):
        return False
    ids = [case_id for batch in batches for case_id in batch["case_ids"]]
    outcomes = [value for batch in batches for value in batch["case_results"]]
    return (report.get("benchmark_passed") is True and report.get("configured_model") == bridge.MODEL
            and specialists.evidence_fresh(report.get("at"))
            and report.get("observed_models") == [bridge.MODEL] and report.get("response_model") == bridge.MODEL
            and report.get("benchmark_sha256") == specialists.fingerprint("python")
            and type(report.get("elapsed_ms")) is int and report["elapsed_ms"] >= 0
            and specialists.passing_score("python", score)
            and ids == [case["id"] for case in python_benchmark.QUALIFICATION_CASES]
            and outcomes == score["case_results"] and all(batch.get("complete") is True for batch in batches))


def history(limit=10, mode="local-live"):
    reports = []
    for path in (store.RUNTIME / "qualification-reports").glob("*.json"):
        try:
            r = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(r, dict) and r.get("provider") == "qwen" and r.get("mode") == mode:
                reports.append({k: r.get(k) for k in ("id", "at", "configured_model", "response_model", "elapsed_ms", "benchmark_sha256",
                                                     "score", "benchmark_passed", "routing_eligible", "blocker", "prompt_profile")})
        except (OSError, ValueError):
            continue
    return sorted(reports, key=lambda r: str(r.get("at", "")), reverse=True)[:limit]


def runtime_status():
    result = {"id": uuid.uuid4().hex, "at": store.now(), "provider": "qwen",
              "configured_model": bridge.MODEL, "health": "unknown", "models": []}
    try:
        health = bridge.local_request("/health")
        result["health"] = health.get("status", "unknown") if isinstance(health, dict) else "unknown"
        metadata = bridge.local_request("/v1/models")
        rows = metadata.get("data", []) if isinstance(metadata, dict) else []
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict):
                meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
                result["models"].append({"id": row.get("id"), "aliases": row.get("aliases"),
                                         "owned_by": row.get("owned_by"),
                                         "n_params": meta.get("n_params"), "n_ctx": meta.get("n_ctx"),
                                         "ftype": meta.get("ftype")})
    except RuntimeError as exc:
        result["error"] = str(exc)
    path = store.RUNTIME / "qualification-reports" / (result["id"] + ".json")
    store.atomic_json(path, result)
    return {**result, "path": str(path)}


PROMPT_PROFILES = {
    "baseline": None,
    "concise": ("Answer each Python question using the exact names given. For expression requests, "
                "return an expression, not a statement. Return only the requested answer, without "
                "markdown or commentary. Separate answers with | in the given order."),
    "indexed": ("Return a JSON object only. Each key must be the case ID given in the question, "
                "and each value must be the requested answer as a string. Use the exact variable "
                "names given. For expressions return an expression, not an assignment. "
                "Do not include markdown or commentary."),
    "single": ("Answer the one Python question with only the requested answer. Use the exact "
               "variable names given. For an expression return an expression, not an assignment. "
               "No markdown or commentary."),
    "single-contract": ("Read the request literally. Return only the requested Python expression, "
                        "class name, or final value. Preserve the identifiers in the question. "
                        "For expressions omit statement syntax and trailing colons. "
                        "For a requested value calculate it fully. No markdown or explanation."),
}


def failure_analysis(report):
    """Summarize recorded failures without inventing answers for older reports."""
    cases = {c["id"]: c for c in (*python_benchmark.QUALIFICATION_CASES,
                                    *python_benchmark.DEVELOPMENT_CASES)}
    failures = []
    categories = {}
    for batch in report.get("batches", []):
        answers = batch.get("answers", [])
        for index, (case_id, passed) in enumerate(zip(batch.get("case_ids", []), batch.get("case_results", []))):
            if passed or case_id not in cases:
                continue
            case = cases[case_id]
            answer = answers[index] if index < len(answers) else None
            kind = ("request-error" if batch.get("error") else "incomplete-batch" if not batch.get("complete")
                    else "answer-mismatch" if answer is not None else "historical-answer-unavailable")
            categories[case["category"]] = categories.get(case["category"], 0) + 1
            failures.append({"id": case_id, "category": case["category"], "prompt": case["prompt"],
                             "expected": case["expected"], "actual": answer, "type": kind,
                             "batch_elapsed_ms": batch.get("elapsed_ms"), "error": batch.get("error")})
    return {"report_id": report.get("id"), "profile": report.get("prompt_profile"),
            "failure_count": len(failures), "categories": categories, "failures": failures}


def analyze_saved(report_id):
    import re
    if not isinstance(report_id, str) or not re.fullmatch(r"[0-9a-f]{32}", report_id):
        raise ValueError("Invalid report ID.")
    report = json.loads((store.RUNTIME / "qualification-reports" / (report_id + ".json")).read_text(encoding="utf-8"))
    if report.get("provider") != "qwen":
        raise ValueError("Expected a local Qwen report.")
    return failure_analysis(report)


def indexed_answers(content, cases):
    """Extract a complete, unambiguous ID-to-answer response without executing it."""
    def unique_pairs(pairs):
        value = {}
        for key, answer in pairs:
            if key in value:
                raise ValueError("Duplicate case ID.")
            value[key] = answer
        return value
    try:
        data = json.loads(content, object_pairs_hook=unique_pairs)
    except (TypeError, ValueError):
        return None
    if (not isinstance(data, dict) or set(data) != {c["id"] for c in cases}
            or not all(isinstance(v, str) for v in data.values())):
        return None
    return [data[c["id"]] for c in cases]


def evaluate(development=False, profile="baseline"):
    if profile not in PROMPT_PROFILES:
        raise ValueError("Unknown local prompt profile.")
    role = "python"
    cases_all = python_benchmark.DEVELOPMENT_CASES if development else python_benchmark.QUALIFICATION_CASES
    fingerprint = python_benchmark.development_fingerprint() if development else specialists.fingerprint(role)
    result = {"id": uuid.uuid4().hex, "at": store.now(), "provider": "qwen",
              "role": role, "mode": "local-development" if development else "local-live", "configured_model": bridge.MODEL,
              "benchmark_sha256": fingerprint, "prompt_profile": profile, "observed_models": [],
              "response_model": None, "elapsed_ms": None, "score": None,
              "benchmark_passed": False, "routing_eligible": False}
    try:
        metadata = bridge.local_request("/v1/models")
        rows = metadata.get("data", []) if isinstance(metadata, dict) else []
        rows = rows if isinstance(rows, list) else []
        result["observed_models"] = [bridge.MODEL for row in rows
                                     if isinstance(row, dict) and row.get("id") == bridge.MODEL][:1]
        if not result["observed_models"]:
            result["blocker"] = "Configured model not reported by local runtime."
        else:
            started = time.monotonic()
            outcomes, batches = [], []
            result["batches"] = batches
            try:
                batch_size = 1 if profile in ("single", "single-contract") else 4
                for offset in range(0, len(cases_all), batch_size):
                    cases = cases_all[offset:offset + batch_size]
                    if profile == "indexed":
                        question = " ".join(f"{c['id']}: {c['prompt']}" for c in cases)
                    else:
                        question = " ".join(f"{i + 1}. {c['prompt']}" for i, c in enumerate(cases))
                        question += (" Return only the answer." if profile in ("single", "single-contract") else
                                     " Return only answers in order separated by |. No explanation.")
                    batch_start = time.monotonic()
                    error = None
                    try:
                        completion = bridge.complete(question, max_tokens=512, system_prompt=PROMPT_PROFILES[profile])
                        answers = (indexed_answers(completion["text"], cases) if profile == "indexed" else
                                   [completion["text"].strip()] if profile in ("single", "single-contract") else
                                   completion["text"].strip().split("|")) or []
                        result["response_model"] = completion["models"][0]
                    except RuntimeError as exc:
                        answers, error = [], str(exc)
                    complete = len(answers) == len(cases)
                    matches = [complete and python_benchmark.matches(c, answers[i])
                               for i, c in enumerate(cases)]
                    outcomes.extend(matches)
                    batches.append({"case_ids": [c["id"] for c in cases], "complete": complete,
                                    "elapsed_ms": round((time.monotonic() - batch_start) * 1000),
                                    "case_results": matches, "answer_count": len(answers), "error": error,
                                    "answers": [answer[:512] for answer in answers]})
            finally:
                result["elapsed_ms"] = round((time.monotonic() - started) * 1000)
            total = len(cases_all)
            score = {"complete": len(outcomes) == total and all(b["complete"] for b in batches),
                     "case_results": outcomes + [False] * (total - len(outcomes)),
                     "passed": sum(outcomes), "total": total}
            result["score"] = score
            result["benchmark_passed"] = (score["complete"] and score["passed"] == total) if development else specialists.passing_score(role, score)
            if not result["benchmark_passed"]:
                result["blocker"] = "Python benchmark did not pass completely."
            else:
                result["routing_eligible"] = not development and valid_evidence(result)
    except RuntimeError as exc:
        result["blocker"] = str(exc) or "Local Qwen unavailable or returned an invalid response."
    path = store.RUNTIME / "qualification-reports" / (result["id"] + ".json")
    store.atomic_json(path, result)
    return {**result, "path": str(path)}
