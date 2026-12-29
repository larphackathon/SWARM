"""Run the frozen morning holdout locally. Results never change routing eligibility."""
import argparse
import collections
import hashlib
import json
import math
from pathlib import Path
import sys
import time
import uuid

from swarm_core import bridge, local_qualification, python_benchmark, store

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "benchmarks/holdouts/python_morning_v1.json"
MANIFEST = ROOT / "benchmarks/holdouts/python_morning_v1.manifest.json"
FROZEN_DATA_SHA = "546380a5d77c0949aef6dae362b62740985b8be07a8417f434eb710a29453a5a"
FROZEN_PROMPT_SHA = "35352287f3e5bc553a7c1e169ae5abb507d63ded0552e25f7e1b44bf1327927a"


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def frozen_cases():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    prompt = local_qualification.PROMPT_PROFILES["single"]
    if (fingerprint(data) != FROZEN_DATA_SHA or manifest["dataset_sha256"] != FROZEN_DATA_SHA
            or fingerprint(prompt) != FROZEN_PROMPT_SHA
            or manifest["system_prompt_sha256"] != FROZEN_PROMPT_SHA
            or manifest["profile"] != "single" or manifest["version"] != data["version"]
            or manifest["case_count"] != len(data["cases"])):
        raise ValueError("Frozen holdout or prompt fingerprint changed.")
    return data["cases"], manifest, prompt


def summarize(rows, total):
    categories = collections.defaultdict(lambda: {"passed": 0, "count": 0, "errors": 0})
    for row in rows:
        category = categories[row["category"]]
        category["count"] += 1
        category["passed"] += int(row["passed"])
        category["errors"] += int(row["error"] is not None)
    n = len(rows)
    passed = sum(row["passed"] for row in rows)
    interval = None
    if n:
        z = 1.96
        p = passed / n
        center = (p + z*z/(2*n)) / (1 + z*z/n)
        radius = z * math.sqrt(p*(1-p)/n + z*z/(4*n*n)) / (1 + z*z/n)
        interval = [round(max(0, center-radius), 4), round(min(1, center+radius), 4)]
    return {"passed": passed, "attempted": n, "total": total,
            "complete": n == total and not any(r["error"] for r in rows),
            "categories": dict(categories), "wilson_95_descriptive": interval}


def run(frozen=None, report_directory="holdout-reports"):
    cases, manifest, prompt = frozen if frozen is not None else frozen_cases()
    run_id = uuid.uuid4().hex
    path = store.RUNTIME / report_directory / (run_id + ".json")
    report = {"id": run_id, "at": store.now(), "mode": "local-holdout", "manifest": manifest,
              "configured_model": bridge.MODEL, "observed_models": [], "status": "running",
              "routing_eligible": False, "cases": [], "elapsed_ms": None}
    store.atomic_json(path, report)
    started = time.monotonic()
    try:
        metadata = bridge.local_request("/v1/models")
        report["observed_models"] = [r.get("id") for r in metadata.get("data", []) if isinstance(r, dict)]
        if bridge.MODEL not in report["observed_models"]:
            raise RuntimeError("Configured local model not reported.")
        for case in cases:
            before = time.monotonic()
            row = {"id": case["id"], "category": case["category"], "answer": None,
                   "model": None, "passed": False, "error": None}
            try:
                question = f"1. {case['prompt']} Return only the answer."
                response = bridge.complete(question, max_tokens=512, system_prompt=prompt)
                answer = response["text"].strip()
                row.update(answer=answer[:4096], model=response["models"][0],
                           answer_truncated=len(answer) > 4096,
                           passed=python_benchmark.matches(case, answer))
            except (RuntimeError, KeyError, IndexError, TypeError) as exc:
                row["error"] = type(exc).__name__ + ": " + str(exc)[:300]
            row["elapsed_ms"] = round((time.monotonic() - before) * 1000)
            report["cases"].append(row)
            report["summary"] = summarize(report["cases"], len(cases))
            store.atomic_json(path, report)
        report["status"] = "finished"
    except (RuntimeError, TypeError, AttributeError) as exc:
        report["status"] = "blocked"
        report["error"] = type(exc).__name__ + ": " + str(exc)[:300]
    finally:
        report["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        report["summary"] = summarize(report["cases"], len(cases))
        store.atomic_json(path, report)
    return {"id": run_id, "path": str(path), "status": report["status"],
            "elapsed_ms": report["elapsed_ms"], "summary": report["summary"], "routing_eligible": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-local", action="store_true", help="Send the frozen cases to loopback Qwen")
    args = parser.parse_args()
    cases, manifest, _ = frozen_cases()
    print(json.dumps(run() if args.run_local else manifest, indent=2))
