#!/usr/bin/env python3
"""Record what the downstream validation job actually did (Codex review B2).

run_truth.json, written in the extraction job, can only say whether validation
is eligible to start. This step runs in the validation job with `if: always()`
and records the real outcomes of the report and validation steps, joined with
the extraction run truth it validated, in manifests/validation_truth.json. The
final artifact uploads OUTPUT_DIR after it. If the validation job is skipped,
no record exists and the job itself shows as skipped.

It changes no gate: the job's pass or fail is still decided by its own steps.
Exit 0 after writing; exit 1 only if the record cannot be written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path


def build(output_dir, report_outcome, validate_outcome, env=None):
    env = os.environ if env is None else env
    run_truth, run_truth_sha256 = None, None
    try:
        raw = (Path(output_dir) / "manifests" / "run_truth.json").read_bytes()
        run_truth_sha256 = hashlib.sha256(raw).hexdigest()
        run_truth = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        pass
    # Bind what was validated to this run, attempt and commit. On a re-run of
    # failed jobs GitHub increments the attempt; the extraction record may come
    # from an earlier attempt of the same run, which is recorded, not hidden.
    rt = run_truth or {}
    same_run = rt.get("github_run_id") is not None and rt.get("github_run_id") == env.get("GITHUB_RUN_ID")
    same_sha = rt.get("github_sha") is not None and rt.get("github_sha") == env.get("GITHUB_SHA")
    executed = validate_outcome in {"success", "failure"}
    return {
        "validation_executed": executed,
        "validation_result": validate_outcome or "unknown",
        "report_step_result": report_outcome or "unknown",
        "validation_passed": report_outcome == "success" and validate_outcome == "success",
        "validated_run_outcome": (run_truth or {}).get("run_outcome"),
        "validated_coverage_verdict": (run_truth or {}).get("coverage_verdict"),
        "validated_inventory_sha256": (run_truth or {}).get("inventory_sha256"),
        "run_truth_found": run_truth is not None,
        "run_truth_sha256": run_truth_sha256,
        "validated_extraction_run_id": rt.get("github_run_id"),
        "validated_extraction_attempt": rt.get("github_run_attempt"),
        "validated_extraction_sha": rt.get("github_sha"),
        "binding": ("SAME_RUN_SAME_COMMIT" if same_run and same_sha else
                    "MISMATCH" if run_truth is not None else "NO_RUN_TRUTH"),
        "github_run_id": env.get("GITHUB_RUN_ID"),
        "github_run_attempt": env.get("GITHUB_RUN_ATTEMPT"),
        "github_sha": env.get("GITHUB_SHA"),
        "github_job": env.get("GITHUB_JOB"),
    }


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--output-dir", required=True)
    p.add_argument("--report-outcome", default="")
    p.add_argument("--validate-outcome", default="")
    args = p.parse_args(argv)
    record = build(args.output_dir, args.report_outcome, args.validate_outcome)
    path = Path(args.output_dir) / "manifests" / "validation_truth.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    line = (f"VALIDATION_TRUTH: executed={record['validation_executed']} result={record['validation_result']} "
            f"passed={record['validation_passed']} run_outcome={record['validated_run_outcome']} "
            f"coverage_verdict={record['validated_coverage_verdict']} binding={record['binding']} "
            f"run={record['github_run_id']} attempt={record['github_run_attempt']} "
            f"extraction_attempt={record['validated_extraction_attempt']}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
