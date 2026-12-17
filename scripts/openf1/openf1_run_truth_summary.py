#!/usr/bin/env python3
"""Write one honest run-level outcome for an OpenF1 high-frequency ingest run.

A green Actions badge can mean a resumable partial extraction (exit 75). This
script joins the restore report and the extraction summary into a single
RUN_TRUTH line (step summary) and manifests/run_truth.json, so a reader can
tell COMPLETE from DEFERRED_WITH_CHECKPOINT, PROVIDER_429_FAIL, other provider
holds, and restore failures. It never contacts the provider and never changes
the exit status of the job.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from openf1_restore_checkpoint import count_raw_cells  # noqa: E402

RESTORE_BAD = {"RESTORE_UNAVAILABLE", "RESTORE_FAIL", "RESTORED_DEGRADED"}


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def classify(restore, extraction):
    ext_status = (extraction or {}).get("status")
    reason = (extraction or {}).get("budget_block_reason") or (extraction or {}).get("reason") or ""
    if ext_status == "EXTRACTION_CHECKPOINT_COMPLETE":
        outcome = "COMPLETE"
    elif ext_status == "PARTIAL_CHECKPOINT_BUDGET_DEFERRED":
        outcome = "DEFERRED_WITH_CHECKPOINT"
    elif ext_status in {"FAIL_PROVIDER_HOLD", "FAIL_GROUND_TRUTH_PROVIDER_HOLD"}:
        outcome = "PROVIDER_429_FAIL" if "429" in str(reason) else "PROVIDER_HOLD_FAIL"
    elif ext_status == "FAIL_BUDGET_NO_PROGRESS":
        outcome = "BUDGET_NO_PROGRESS_FAIL"
    elif ext_status:
        outcome = str(ext_status)
    else:
        outcome = "EXTRACTION_DID_NOT_REPORT"
    restore_status = (restore or {}).get("status", "RESTORE_NOT_RUN")
    if restore_status in RESTORE_BAD:
        # Restore trouble is reported alongside the extraction outcome, never hidden by it.
        outcome = f"{outcome}+RESTORE_FAIL"
    return outcome, restore_status


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--output-dir", required=True)
    args = p.parse_args(argv)
    out = Path(args.output_dir)
    restore = _load(out / "manifests" / "resume_checkpoint_restore.json")
    extraction = _load(out / "manifests" / "extraction_checkpoint_summary.json")
    outcome, restore_status = classify(restore, extraction)
    truth = {
        "run_outcome": outcome,
        "restore_status": restore_status,
        "restore_cumulative": (restore or {}).get("cumulative"),
        "restored_source_artifacts": [
            {k: c.get(k) for k in ("artifact_id", "source_run_id", "digest", "result", "files_added")}
            for c in (restore or {}).get("candidates", [])
        ],
        "raw_cells_after_restore": (restore or {}).get("raw_cells_after_restore"),
        "raw_cells_final": count_raw_cells(out / "raw"),
        "extraction_status": (extraction or {}).get("status"),
        "budget_block_reason": (extraction or {}).get("budget_block_reason"),
        "cells_fetched_this_run": (extraction or {}).get("cells_fetched_this_run"),
        "cells_reused_from_checkpoint": (extraction or {}).get("cells_reused_from_checkpoint"),
        "cells_held_or_failed": (extraction or {}).get("cells_held_or_failed"),
        "validation_runs": outcome == "COMPLETE",
        "github_run_id": os.environ.get("GITHUB_RUN_ID"),
        "github_sha": os.environ.get("GITHUB_SHA"),
    }
    (out / "manifests").mkdir(parents=True, exist_ok=True)
    (out / "manifests" / "run_truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
    line = (f"RUN_TRUTH: {outcome} restore={restore_status} cells_before={truth['raw_cells_after_restore']} "
            f"cells_after={truth['raw_cells_final']} fetched={truth['cells_fetched_this_run']} "
            f"held={truth['cells_held_or_failed']} block={truth['budget_block_reason']}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
