#!/usr/bin/env python3
"""Write one honest run-level outcome for an OpenF1 high-frequency ingest run.

A green Actions badge can mean a resumable partial extraction (exit 75). This
script joins the restore report, the extraction summary and the extraction
inventory into one RUN_TRUTH line (step summary) and manifests/run_truth.json.
The checkpoint artifact (OUTPUT_DIR, 90-day retention) uploads after this step,
so run_truth.json is retained with the run's other evidence.

Coverage is judged from the extraction inventory, not from restore lineage:
every expected (endpoint, session, driver) cell in
manifests/high_frequency_extraction_manifest.csv must be present on disk or
confirmed empty by the provider. Restore lineage only decides how far back the
next run must look. A non-cumulative restore is reported, never hidden.

It also writes the certified resume lineage raw/_resume_lineage.json: the
restore report plus the final cell inventory (count and SHA-256 of sorted
paths) of exactly what the resume artifact will contain. The next restore
trusts `cumulative` only if that inventory matches the artifact's members.

Exit status: 0 normally. 1 if this writer cannot produce its record, or if
extraction claims COMPLETE while the inventory shows missing cells (an internal
contradiction that must not stay green). It never contacts the provider.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from openf1_restore_checkpoint import (  # noqa: E402
    LINEAGE_FILE,
    MEMBER_RE,
    count_raw_cells,
    inventory_sha256,
)

RESTORE_FAILED = {"RESTORE_UNAVAILABLE", "RESTORE_FAIL", "RESTORED_DEGRADED"}
RESTORE_NONCUMULATIVE = {"RESTORED_NONCUMULATIVE", "RESTORE_NONCUMULATIVE"}
CELL_ENDPOINTS = {"car_data", "location"}


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def raw_cell_paths(raw_dir):
    raw_dir = Path(raw_dir)
    if not raw_dir.exists():
        return []
    rels = (p.relative_to(raw_dir).as_posix() for p in raw_dir.rglob("*.parquet"))
    return sorted(r for r in rels if MEMBER_RE.match(r))


def inventory_coverage(output_dir):
    """Compare the expected cell inventory with what is on disk."""
    path = Path(output_dir) / "manifests" / "high_frequency_extraction_manifest.csv"
    if not path.exists():
        return {"coverage_status": "INVENTORY_UNKNOWN", "expected_cells": None,
                "present_cells": None, "confirmed_empty_cells": None, "missing_cells": None}
    raw = Path(output_dir) / "raw"
    expected = present = empty = missing = 0
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row.get("endpoint") not in CELL_ENDPOINTS:
                continue
            expected += 1
            try:
                sk, dn = int(float(row["session_key"])), int(float(row["driver_number"]))
            except (KeyError, TypeError, ValueError):
                missing += 1
                continue
            cell = raw / row["endpoint"] / f"session_key={sk}" / f"driver_number={dn}" / "chunk_0000.parquet"
            status = str(row.get("status", ""))
            if cell.exists():
                present += 1
            elif not status.startswith("failed") and str(row.get("rows", "")) in {"0", "0.0"}:
                empty += 1  # provider answered with no rows for this cell
            else:
                missing += 1
    if expected == 0:
        status = "INVENTORY_EMPTY"
    else:
        status = "INVENTORY_COMPLETE" if missing == 0 else "INVENTORY_INCOMPLETE"
    return {"coverage_status": status, "expected_cells": expected, "present_cells": present,
            "confirmed_empty_cells": empty, "missing_cells": missing}


def classify(restore, extraction, coverage=None):
    """Return (outcome, restore_status, contradiction)."""
    coverage = coverage or {"coverage_status": "INVENTORY_UNKNOWN"}
    ext_status = (extraction or {}).get("status")
    reason = (extraction or {}).get("budget_block_reason") or (extraction or {}).get("reason") or ""
    contradiction = False
    if ext_status == "EXTRACTION_CHECKPOINT_COMPLETE":
        if coverage["coverage_status"] == "INVENTORY_COMPLETE":
            outcome = "COMPLETE"
        else:
            outcome = "COMPLETE_COVERAGE_UNVERIFIED"
            contradiction = coverage["coverage_status"] == "INVENTORY_INCOMPLETE"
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
    if restore_status in RESTORE_FAILED:
        outcome = f"{outcome}+RESTORE_FAIL"
    elif restore_status in RESTORE_NONCUMULATIVE or (restore and restore.get("cumulative") is False):
        outcome = f"{outcome}+RESTORE_NONCUMULATIVE"
    return outcome, restore_status, contradiction


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--output-dir", required=True)
    args = p.parse_args(argv)
    out = Path(args.output_dir)
    restore = _load(out / "manifests" / "resume_checkpoint_restore.json")
    extraction = _load(out / "manifests" / "extraction_checkpoint_summary.json")
    coverage = inventory_coverage(out)
    outcome, restore_status, contradiction = classify(restore, extraction, coverage)
    cells = raw_cell_paths(out / "raw")
    truth = {
        "run_outcome": outcome,
        # Accepted only when extraction says complete AND the inventory proves it.
        # Restore lineage is reported but does not gate: coverage is verified from
        # the extraction inventory, independent of which checkpoints were restored.
        "acceptance": ("ACCEPTABLE" if (extraction or {}).get("status") == "EXTRACTION_CHECKPOINT_COMPLETE"
                       and coverage["coverage_status"] == "INVENTORY_COMPLETE" else "NOT_ACCEPTED"),
        "contradiction": contradiction,
        "restore_status": restore_status,
        "restore_cumulative": (restore or {}).get("cumulative"),
        "restore_listing_truncated": (restore or {}).get("listing_truncated"),
        "restore_content_conflicts": (restore or {}).get("content_conflicts"),
        "restored_source_artifacts": [
            {k: c.get(k) for k in ("artifact_id", "source_run_id", "digest", "result", "files_added",
                                   "lineage_cumulative")}
            for c in (restore or {}).get("candidates", [])
        ],
        "raw_cells_after_restore": (restore or {}).get("raw_cells_after_restore"),
        "raw_cells_final": len(cells),
        "raw_cells_final_sha256": inventory_sha256(cells),
        **coverage,
        "extraction_status": (extraction or {}).get("status"),
        "budget_block_reason": (extraction or {}).get("budget_block_reason"),
        "cells_fetched_this_run": (extraction or {}).get("cells_fetched_this_run"),
        "cells_reused_from_checkpoint": (extraction or {}).get("cells_reused_from_checkpoint"),
        "cells_held_or_failed": (extraction or {}).get("cells_held_or_failed"),
        "validation_runs": (extraction or {}).get("status") == "EXTRACTION_CHECKPOINT_COMPLETE",
        "github_run_id": os.environ.get("GITHUB_RUN_ID"),
        "github_run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "github_sha": os.environ.get("GITHUB_SHA"),
    }
    (out / "manifests").mkdir(parents=True, exist_ok=True)
    (out / "manifests" / "run_truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")

    # Certified lineage for the resume artifact (replaces the provisional one).
    if restore is not None and (out / "raw").exists():
        lineage = dict(restore)
        lineage.update(final_cells=len(cells), final_cells_sha256=inventory_sha256(cells),
                       written_by="openf1_run_truth_summary", github_run_id=truth["github_run_id"],
                       github_sha=truth["github_sha"])
        (out / "raw" / LINEAGE_FILE).write_text(json.dumps(lineage, indent=2), encoding="utf-8")

    line = (f"RUN_TRUTH: {outcome} acceptance={truth['acceptance']} restore={restore_status} "
            f"cumulative={truth['restore_cumulative']} coverage={coverage['coverage_status']} "
            f"expected={coverage['expected_cells']} missing={coverage['missing_cells']} "
            f"cells_before={truth['raw_cells_after_restore']} cells_after={truth['raw_cells_final']} "
            f"fetched={truth['cells_fetched_this_run']} held={truth['cells_held_or_failed']} "
            f"block={truth['budget_block_reason']}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    print(line)
    if contradiction:
        print("RUN_TRUTH_CONTRADICTION: extraction reported COMPLETE but inventory has missing cells", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
