"""Request one bounded Claude Pro authoring response after checking quota manually."""
import argparse
import ast
import collections
import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from evaluate_qwen_holdout import fingerprint

ROOT = Path(__file__).resolve().parents[1]
REQUEST = ROOT / "benchmarks/authoring/opus_fresh_holdout_request.txt"
DEST = ROOT / "benchmarks/holdouts"
EVIDENCE = ROOT / ".agent-runtime/swarm-v3/opus-authoring"
MODEL = "claude-opus-5-6"


def validate(data):
    if not isinstance(data, dict) or data.get("version") != "python-opus-independent-v1":
        raise ValueError("Unexpected dataset version.")
    cases = data.get("cases")
    if not isinstance(cases, list) or len(cases) != 24:
        raise ValueError("Expected 24 cases.")
    ids, prompts, categories = set(), set(), collections.Counter()
    for case in cases:
        if not isinstance(case, dict) or set(case) != {"id", "category", "prompt", "expected", "scoring"}:
            raise ValueError("Invalid case fields.")
        if not all(isinstance(v, str) and 0 < len(v) <= 1000 for v in case.values()):
            raise ValueError("Invalid case text.")
        if case["id"] in ids or case["prompt"] in prompts or case["scoring"] not in ("expr", "text"):
            raise ValueError("Duplicate case or invalid scoring.")
        if case["scoring"] == "expr":
            ast.parse(case["expected"], mode="eval")
        ids.add(case["id"])
        prompts.add(case["prompt"])
        categories[case["category"]] += 1
    if len(categories) != 8 or set(categories.values()) != {3}:
        raise ValueError("Expected eight categories of three cases.")
    # Compare only after authoring. Prior questions are never sent to Claude.
    from swarm_core import python_benchmark
    from evaluate_qwen_holdout import frozen_cases
    previous = (*python_benchmark.QUALIFICATION_CASES, *python_benchmark.DEVELOPMENT_CASES, *frozen_cases()[0])
    if prompts & {c["prompt"] for c in previous}:
        raise ValueError("Exact prompt overlap with a previous dataset.")
    return data


def write_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quota-confirmed", action="store_true", help="Confirm /usage shows available subscription quota")
    args = parser.parse_args()
    if not args.quota_confirmed:
        parser.error("Verify current subscription quota with Claude /usage first.")
    cli = shutil.which("claude")
    if not cli:
        raise SystemExit("Claude CLI unavailable.")
    status = subprocess.run([cli, "auth", "status", "--json"], capture_output=True, text=True, timeout=30)
    try:
        auth = json.loads(status.stdout)
    except ValueError:
        raise SystemExit("Claude authentication status unavailable.") from None
    if status.returncode or not (auth.get("loggedIn") and auth.get("authMethod") == "claude.ai"
            and auth.get("subscriptionType") == "pro" and auth.get("apiProvider") == "firstParty"):
        raise SystemExit("Expected the existing Claude Pro subscription; no request sent.")
    attempt = EVIDENCE / "attempt.json"
    write_new(attempt, {"at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "requested_model": MODEL,
                        "request_sha256": fingerprint(REQUEST.read_text(encoding="utf-8")), "status": "started"})
    started = time.monotonic()
    evidence = {"requested_model": MODEL, "status": "failed", "model_usage": [], "elapsed_ms": None}
    try:
        with tempfile.TemporaryDirectory(dir=EVIDENCE) as workdir:
            proc = subprocess.run([cli, "-p", "--model", MODEL, "--tools=", "--setting-sources=",
                "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
                "--system-prompt", "Author only the requested evaluation JSON. Do not use tools.",
                "--output-format", "json"], input=REQUEST.read_text(encoding="utf-8"), cwd=workdir,
                capture_output=True, text=True, encoding="utf-8", timeout=300)
        evidence["exit_code"] = proc.returncode
        if proc.returncode:
            raise ValueError("Claude CLI failed; no automatic retry.")
        envelope = json.loads(proc.stdout)
        evidence["model_usage"] = sorted((envelope.get("modelUsage") or {}).keys())
        evidence["usage"] = {k: v for k, v in (envelope.get("usage") or {}).items()
                             if k in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
                             and type(v) in (int, float)}
        cost = envelope.get("total_cost_usd")
        evidence["cli_reported_cost_usd"] = cost if type(cost) in (int, float) else None
        if envelope.get("is_error") or evidence["model_usage"] != [MODEL]:
            raise ValueError("Exact Opus identity or successful completion was not established.")
        data = validate(json.loads(envelope["result"]))
        manifest = {"version": data["version"], "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "dataset_sha256": fingerprint(data), "case_count": len(data["cases"]),
                    "author_model": MODEL, "scoring": "Existing static Python AST or exact text comparison",
                    "request_sha256": fingerprint(REQUEST.read_text(encoding="utf-8"))}
        write_new(DEST / "python_opus_v1.json", data)
        write_new(DEST / "python_opus_v1.manifest.json", manifest)
        evidence.update(status="frozen", dataset_sha256=manifest["dataset_sha256"])
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        evidence["error_type"] = type(exc).__name__
    finally:
        evidence["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        write_new(EVIDENCE / "result.json", evidence)
    print(json.dumps(evidence, indent=2))
    return 0 if evidence["status"] == "frozen" else 1


if __name__ == "__main__":
    sys.exit(main())
