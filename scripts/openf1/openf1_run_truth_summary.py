#!/usr/bin/env python3
"""Write one honest run-level outcome for an OpenF1 high-frequency ingest run.

A green Actions badge can mean a resumable partial extraction (exit 75). This
script joins the restore report, the extraction summary and the extraction
inventory into one RUN_TRUTH line (step summary) and manifests/run_truth.json.
The checkpoint artifact (all of OUTPUT_DIR; 60-day retention in the pre-race
workflow, 90-day in full-historical) uploads after this step, so run_truth.json
is retained with the run's other evidence.

Coverage is judged against an expected universe built independently of the rows
being checked: selected sessions x driver roster x endpoints (see
inventory_coverage). Restore lineage only decides how far back the next run
must look. A non-cumulative restore is reported, never hidden.

It also writes the certified resume lineage raw/_resume_lineage.json: the
restore report plus the final cell inventory (count and SHA-256 of sorted
paths) of exactly what the resume artifact will contain. The next restore
trusts `cumulative` only if that inventory matches the artifact's members.

Exit status: 0 normally. 1 if this writer cannot produce its record, or if
extraction claims COMPLETE while the independent inventory shows missing,
duplicate or out-of-universe cells (a contradiction that must not stay green). It never contacts the provider.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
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
# Statuses that mean the provider freshly answered for this cell. A zero-row
# answer with one of these is provider-confirmed empty; skipped_existing is not.
PROVIDER_EMPTY_STATUSES = {"ok", "not_found"}
# Statuses under which a cell file on disk can count: fetched now, or reused
# from a restored checkpoint (the extractor reads the file to record its rows).
PRESENT_STATUSES = {"ok", "skipped_existing"}
# Columns every OpenF1 row of that endpoint carries; identity keys are checked row by row.
REQUIRED_COLUMNS = {
    "car_data": {"date", "session_key", "driver_number", "speed", "rpm", "throttle", "brake", "n_gear"},
    "location": {"date", "session_key", "driver_number", "x", "y", "z"},
}
CONTRADICTING_COVERAGE = {"INVENTORY_INCOMPLETE", "INVENTORY_INCONSISTENT"}
# Extraction statuses whose step exits 0, so the current workflow predicate lets
# the downstream validation job run (unless run truth exits 1 on a contradiction).
VALIDATION_ELIGIBLE_STATUSES = {"EXTRACTION_CHECKPOINT_COMPLETE", "NO_COMPLETED_SESSIONS_SELECTED"}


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


_INT_TEXT = re.compile(r"^[+-]?\d+(?:\.0+)?$")


def _key_int(value):
    """Exact integer for an ID or count, or None. Never rounds or truncates.

    Accepts ints and lossless integer spellings ("9000", "9000.0", 9000.0, as
    CSV and pandas write them). Rejects booleans, fractional, non-finite,
    blank and non-numeric values.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value.is_integer() else None
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):  # numpy scalar
        try:
            return _key_int(value.item())
        except (TypeError, ValueError):
            return None
    text = str(value).strip()
    if not _INT_TEXT.match(text):
        return None
    return int(text.split(".", 1)[0])


def _read_csv(path):
    """Rows of a CSV, [] for a header-less empty file, None if absent or unreadable."""
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))
    except FileNotFoundError:
        return None
    except (OSError, csv.Error, UnicodeDecodeError):
        return None


def verify_cell_content(path, endpoint, session_key, driver_number):
    """Read a raw cell back and check it is the data it claims to be.

    Returns (row_count, problem). problem is None only if the file reads as
    parquet, has the endpoint's required columns, has rows, and every row's
    session_key and driver_number equal the cell's own keys (OpenF1 embeds
    both in car_data and location rows, so identity is checked from content,
    not from the file name).
    """
    import pyarrow.parquet as pq  # ImportError is handled by the caller
    try:
        pf = pq.ParquetFile(path)
        names = set(pf.schema_arrow.names)
    except Exception:  # noqa: BLE001 - unreadable is simply not verified
        return None, "unreadable"
    if not REQUIRED_COLUMNS[endpoint] <= names:
        return pf.metadata.num_rows, "schema_missing_columns"
    rows = pf.metadata.num_rows
    if not rows:
        return 0, "empty_file"
    try:
        table = pf.read(columns=["session_key", "driver_number"])
        sks = set(table.column("session_key").to_pylist())
        dns = set(table.column("driver_number").to_pylist())
    except Exception:  # noqa: BLE001
        return rows, "unreadable"
    def same(values, want):
        return len(values) == 1 and _key_int(next(iter(values))) == want
    if not same(sks, session_key) or not same(dns, driver_number):
        return rows, "identity_mismatch"
    return rows, None


def _present_state(path, rel, key, rows):
    """A file on disk is present only with one consistent manifest row and verified content."""
    ep, sk, dn = key
    if not rows:
        return "missing:file_without_manifest_row"
    if len(rows) > 1:
        return "missing:duplicate_manifest_rows"
    row = rows[0]
    status = str(row.get("status", "")).strip()
    if status not in PRESENT_STATUSES:
        return "missing:status_" + (status.split(":", 1)[0] or "blank").replace(" ", "_")
    if str(row.get("file_path", "")).strip().replace("\\", "/") != f"raw/{rel}":
        return "missing:manifest_path_mismatch"
    read_rows, problem = verify_cell_content(path, ep, sk, dn)
    if problem:
        return "missing:" + problem
    if _key_int(row.get("rows")) != read_rows:
        return "missing:row_count_mismatch"
    return "present"


def _unknown(reason):
    return {"coverage_status": "INVENTORY_UNKNOWN", "coverage_reason": reason, "expected_cells": None,
            "present_cells": None, "confirmed_empty_cells": None, "missing_cells": None,
            "selected_sessions": None, "sessions_without_roster": None, "duplicate_rows": None,
            "out_of_universe_rows": None, "malformed_rows": None, "malformed_selection_rows": None,
            "missing_reasons": None,
            "missing_examples": None, "inventory_sha256": None}


def inventory_coverage(output_dir):
    """Judge coverage against an expected universe built independently of the rows being checked.

    Expected cells = selected sessions (manifests/completed_sessions_selected.csv)
    x that session's driver roster (manifests/session_driver_manifest.csv)
    x CELL_ENDPOINTS. The extraction manifest is only evidence about each cell,
    never the definition of what was expected.

    A cell counts as present only if exactly one manifest row with status ok or
    skipped_existing names its exact path, and the file reads back as parquet
    with the endpoint's required columns, a row count equal to the manifest's,
    and every row's session_key and driver_number equal to the cell's keys. It counts as provider-empty only if exactly one manifest row reports
    rows=0 with a status in PROVIDER_EMPTY_STATUSES (a fresh provider answer);
    skipped_existing, failed or absent rows are missing. A selected session with
    no roster is held, whether discovery failed or returned nobody, because an
    empty roster cannot be told apart from a hidden discovery failure.
    """
    out = Path(output_dir)
    manifests = out / "manifests"
    selection = _read_csv(manifests / "completed_sessions_selected.csv")
    if selection is None:
        return _unknown("no_session_selection_manifest")
    selected, seen = [], set()
    selection_malformed = 0
    for row in selection:
        sk = _key_int(row.get("session_key"))
        if sk is None:
            # A selected session whose key cannot be read exactly would silently shrink
            # the universe. It is counted and holds the verdict (INCONSISTENT).
            selection_malformed += 1
        elif sk not in seen:
            seen.add(sk)
            selected.append(sk)
    if not selected and selection_malformed:
        bad = _unknown(None)
        bad.update(coverage_status="INVENTORY_INCONSISTENT", coverage_reason="malformed_session_selection",
                   selected_sessions=0, malformed_rows=selection_malformed,
                   malformed_selection_rows=selection_malformed)
        return bad
    if not selected:
        empty = _unknown(None)
        empty.update(coverage_status="INVENTORY_EMPTY", coverage_reason="no_sessions_selected",
                     selected_sessions=0, expected_cells=0)
        return empty
    roster_rows = _read_csv(manifests / "session_driver_manifest.csv")
    if roster_rows is None:
        return _unknown("no_session_driver_manifest")
    extraction_rows = _read_csv(manifests / "high_frequency_extraction_manifest.csv")
    if extraction_rows is None:
        return _unknown("no_extraction_manifest")
    try:
        import pyarrow.parquet  # noqa: F401
    except ImportError:
        return _unknown("pyarrow_unavailable_cannot_read_cells")

    roster = {sk: set() for sk in selected}
    malformed, out_of_universe = selection_malformed, 0
    for row in roster_rows:
        sk, dn = _key_int(row.get("session_key")), _key_int(row.get("driver_number"))
        if sk is None or dn is None:
            malformed += 1
        elif sk not in roster:
            out_of_universe += 1
        else:
            roster[sk].add(dn)

    discovery_failed = set()
    evidence = {}
    for row in extraction_rows:
        endpoint = row.get("endpoint")
        sk = _key_int(row.get("session_key"))
        if endpoint == "drivers":
            if sk is not None and str(row.get("status", "")).startswith("failed"):
                discovery_failed.add(sk)
            continue
        if endpoint not in CELL_ENDPOINTS:
            continue
        dn = _key_int(row.get("driver_number"))
        if sk is None or dn is None:
            malformed += 1
            continue
        evidence.setdefault((endpoint, sk, dn), []).append(row)

    expected = [(ep, sk, dn) for sk in selected for dn in sorted(roster[sk]) for ep in sorted(CELL_ENDPOINTS)]
    expected_set = set(expected)
    out_of_universe += sum(len(v) for k, v in evidence.items() if k not in expected_set)
    duplicates = sum(len(v) - 1 for k, v in evidence.items() if k in expected_set and len(v) > 1)

    present = empty = 0
    reasons, examples, states = {}, [], []
    for key in expected:
        ep, sk, dn = key
        rel = f"{ep}/session_key={sk}/driver_number={dn}/chunk_0000.parquet"
        rows = evidence.get(key, [])
        state = None
        path = out / "raw" / rel
        if path.exists():
            state = _present_state(path, rel, key, rows)
        elif (len(rows) == 1 and str(rows[0].get("rows", "")).strip() in {"0", "0.0"}
              and str(rows[0].get("status", "")).strip() in PROVIDER_EMPTY_STATUSES):
            state = "provider_empty"
        elif not rows:
            state = "missing:no_manifest_row"
        else:
            last = str(rows[-1].get("status", "")).strip()
            state = "missing:" + (last.split(":", 1)[0] or "unknown_status").replace(" ", "_")
        states.append(f"{rel}\t{state}")
        if state == "present":
            present += 1
        elif state == "provider_empty":
            empty += 1
        else:
            reasons[state] = reasons.get(state, 0) + 1
            if len(examples) < 20:
                examples.append(rel)

    without_roster = [sk for sk in selected if not roster[sk]]
    missing = sum(reasons.values())
    if missing:
        status = "INVENTORY_INCOMPLETE"
    elif duplicates or out_of_universe or malformed:
        status = "INVENTORY_INCONSISTENT"
    elif without_roster:
        status = "INVENTORY_HOLD_DISCOVERY"
    else:
        status = "INVENTORY_COMPLETE"
    return {
        "coverage_status": status,
        "coverage_reason": None,
        "selected_sessions": len(selected),
        "sessions_without_roster": [
            {"session_key": sk, "discovery": "failed" if sk in discovery_failed else "empty_unexplained"}
            for sk in without_roster],
        "expected_cells": len(expected),
        "present_cells": present,
        "confirmed_empty_cells": empty,
        "missing_cells": missing,
        "missing_reasons": reasons,
        "missing_examples": examples,
        "duplicate_rows": duplicates,
        "out_of_universe_rows": out_of_universe,
        "malformed_rows": malformed,
        "malformed_selection_rows": selection_malformed,
        # Digest of the scoped universe and each cell's state, so a reviewer can
        # recompute exactly what was judged.
        "inventory_sha256": hashlib.sha256("\n".join(sorted(states)).encode("utf-8")).hexdigest(),
    }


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
            # Hard evidence against the COMPLETE claim (cells missing, duplicated or
            # outside the selected universe) must not stay green. Unknown or held
            # discovery is reported but is not proof of loss.
            contradiction = coverage["coverage_status"] in CONTRADICTING_COVERAGE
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
    ext_status = (extraction or {}).get("status")
    conflicts = (restore or {}).get("content_conflicts") or 0
    coverage_verdict = ("VERIFIED" if ext_status == "EXTRACTION_CHECKPOINT_COMPLETE"
                        and coverage["coverage_status"] == "INVENTORY_COMPLETE" and not conflicts else "HOLD")
    validation_eligible = ext_status in VALIDATION_ELIGIBLE_STATUSES and not contradiction
    truth = {
        "run_outcome": outcome,
        # Coverage verdict, not source acceptance. VERIFIED needs extraction COMPLETE,
        # an independently built inventory that is complete, and no restore content
        # conflicts. A non-cumulative restore is an operational recovery state: it is
        # labelled in run_outcome and may still verify only through independent
        # coverage. Source acceptance needs downstream validation, recorded separately
        # by the validation job (manifests/validation_truth.json in the final artifact).
        "coverage_verdict": coverage_verdict,
        "source_acceptance": "NOT_DETERMINED_BY_EXTRACTION",
        "contradiction": contradiction,
        "restore_status": restore_status,
        "restore_cumulative": (restore or {}).get("cumulative"),
        "restore_cumulative_semantics": (restore or {}).get("cumulative_semantics"),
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
        # Eligible = the current workflow predicate will let the validation job start.
        # Whether it ran and passed is only known to that job; see validation_record.
        "validation_eligible": validation_eligible,
        "validation_executed": None,
        "validation_record": "manifests/validation_truth.json (final artifact, written by the validation job)",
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

    line = (f"RUN_TRUTH: {outcome} verdict={truth['coverage_verdict']} restore={restore_status} "
            f"cumulative={truth['restore_cumulative']} coverage={coverage['coverage_status']} "
            f"expected={coverage['expected_cells']} missing={coverage['missing_cells']} "
            f"no_roster={len(coverage['sessions_without_roster'] or [])} dup={coverage['duplicate_rows']} "
            f"out_of_universe={coverage['out_of_universe_rows']} validation_eligible={validation_eligible} "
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
