"""Evaluate a frozen Claude-authored holdout against local Qwen only."""
import argparse
import json
import sys

import author_opus_holdout as author
import evaluate_qwen_holdout as evaluator
from swarm_core import local_qualification


def frozen_cases():
    data = author.validate(json.loads((author.DEST / "python_opus_v1.json").read_text(encoding="utf-8")))
    manifest = json.loads((author.DEST / "python_opus_v1.manifest.json").read_text(encoding="utf-8"))
    evidence = json.loads((author.EVIDENCE / "result.json").read_text(encoding="utf-8"))
    prompt = local_qualification.PROMPT_PROFILES["single"]
    if (manifest.get("dataset_sha256") != evaluator.fingerprint(data)
            or evidence.get("status") != "frozen" or evidence.get("model_usage") != [author.MODEL]
            or evidence.get("dataset_sha256") != manifest["dataset_sha256"]
            or evaluator.fingerprint(prompt) != evaluator.FROZEN_PROMPT_SHA):
        raise ValueError("Frozen dataset, author evidence or prompt fingerprint does not match.")
    return data["cases"], manifest, prompt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-local", action="store_true")
    args = parser.parse_args()
    try:
        frozen = frozen_cases()
        print(json.dumps(evaluator.run(frozen, "opus-holdout-reports") if args.run_local else frozen[1], indent=2))
    except (OSError, ValueError, KeyError) as exc:
        print("Holdout unavailable or incomplete: " + type(exc).__name__, file=sys.stderr)
        sys.exit(1)
