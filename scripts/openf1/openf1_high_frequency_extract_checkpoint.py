#!/usr/bin/env python3
"""
OpenF1 high-frequency extraction checkpoint runner.

Runs the expensive OpenF1 extraction/build stage and uploads a checkpoint before
reporting. In race/post-race mode, if the normal feature mart is empty despite
successful extraction, it invokes a robust public-data fallback feature builder.

Budget semantics (exit codes):
  0  EXTRACTION_CHECKPOINT_COMPLETE - every selected cell is present.
  75 PARTIAL_CHECKPOINT_BUDGET_DEFERRED - this run's own request/time budget ran
     out after new cells were saved; the checkpoint is uploaded so the next run
     resumes. Validation must not run on a partial checkpoint.
  1  FAIL_* - provider/auth/transport HOLD (e.g. HTTP 429), ground-truth HOLD, or
     a budget stop that saved nothing new. These remain actionable failures.
"""

import argparse
import json
import os
import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta

import pandas as pd

THIS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(THIS_DIR))

from openf1_high_frequency_auto_ingest import (  # noqa: E402
    OpenF1Client,
    discover_sessions,
    extract_raw,
    build_feature_mart,
    build_metrics,
    fetch_race_ground_truth,
)

from openf1_feature_fallback import build_feature_mart_fallback  # noqa: E402

EXIT_PARTIAL_BUDGET_DEFERRED = 75
RUN_BUDGET_REASONS = {"run_time_budget_exhausted", "run_request_budget_exhausted"}
GROUND_TRUTH_MODES = {"prerace", "all"}


def budget_reason(client):
    budget = getattr(client, "budget", None)
    return getattr(budget, "block_reason", None)


def classify_extraction(manifest, block_reason):
    """Return (status, exit_code, counts) for an extraction manifest."""
    statuses = manifest["status"].astype(str) if manifest is not None and "status" in manifest.columns else pd.Series(dtype=str)
    counts = {
        "fetched_this_run": int(statuses.isin(["ok", "not_found"]).sum()),
        "reused_from_checkpoint": int((statuses == "skipped_existing").sum()),
        "held_or_failed": int(statuses.str.startswith("failed").sum()),
    }
    if block_reason is None and counts["held_or_failed"] == 0:
        return "EXTRACTION_CHECKPOINT_COMPLETE", 0, counts
    if block_reason in RUN_BUDGET_REASONS and counts["fetched_this_run"] > 0:
        return "PARTIAL_CHECKPOINT_BUDGET_DEFERRED", EXIT_PARTIAL_BUDGET_DEFERRED, counts
    if block_reason in RUN_BUDGET_REASONS:
        return "FAIL_BUDGET_NO_PROGRESS", 1, counts
    return "FAIL_PROVIDER_HOLD", 1, counts


def filter_recent_sessions(sessions: pd.DataFrame, recent_days: int) -> pd.DataFrame:
    if not recent_days or recent_days <= 0 or sessions.empty:
        return sessions
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=recent_days)
    dt_col = None
    for candidate in ["date_end_dt", "date_start_dt"]:
        if candidate in sessions.columns:
            dt_col = candidate
            break
    if dt_col is None:
        return sessions

    def keep_dt(x):
        if x is None or pd.isna(x):
            return False
        if getattr(x, "tzinfo", None) is None:
            x = x.replace(tzinfo=timezone.utc)
        return x >= cutoff

    return sessions[sessions[dt_col].apply(keep_dt)].copy().reset_index(drop=True)


def filter_latest_meeting(sessions: pd.DataFrame) -> pd.DataFrame:
    if sessions.empty or "meeting_key" not in sessions.columns:
        return sessions
    sort_cols = [c for c in ["date_end_dt", "date_start_dt", "meeting_key", "session_key"] if c in sessions.columns]
    ordered = sessions.sort_values(sort_cols).reset_index(drop=True)
    latest_meeting = ordered.iloc[-1]["meeting_key"]
    return ordered[ordered["meeting_key"] == latest_meeting].copy().reset_index(drop=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--mode", choices=["race", "prerace", "all"], required=True)
    p.add_argument("--event-filter", default="")
    p.add_argument("--fetch-mode", choices=["driver_full_session", "chunked_then_fallback"], default="driver_full_session")
    p.add_argument("--output-dir", required=True)
    p.add_argument("--request-sleep", type=float, default=0.35)
    p.add_argument("--warning-threshold", type=float, default=0.80)
    p.add_argument("--strict-threshold", type=float, default=0.90)
    p.add_argument("--recent-days", type=int, default=0)
    p.add_argument("--latest-meeting-only", action="store_true")
    p.add_argument(
        "--max-collection-minutes",
        type=float,
        default=None,
        help="Stricter provider-collection time bound for this process (cannot exceed the accepted 24 minutes).",
    )
    args = p.parse_args()

    output_dir = Path(args.output_dir)
    for sub in ["raw", "features", "metrics", "manifests", "reports"]:
        (output_dir / sub).mkdir(parents=True, exist_ok=True)

    token = os.environ.get("OPENF1_TOKEN", "").strip()
    max_elapsed = None if args.max_collection_minutes is None else args.max_collection_minutes * 60.0
    client = OpenF1Client(token=token, sleep_seconds=args.request_sleep, max_elapsed_seconds=max_elapsed)

    sessions = discover_sessions(client, args.year, args.mode, event_filter=args.event_filter)
    original_session_count = len(sessions)
    sessions = filter_recent_sessions(sessions, args.recent_days)
    after_recent_count = len(sessions)

    if args.latest_meeting_only:
        sessions = filter_latest_meeting(sessions)

    sessions = sessions.reset_index(drop=True)
    sessions.to_csv(output_dir / "manifests" / "completed_sessions_selected.csv", index=False)

    if sessions.empty:
        summary = {
            "status": "NO_COMPLETED_SESSIONS_SELECTED",
            "year": args.year,
            "mode": args.mode,
            "event_filter": args.event_filter,
            "recent_days": args.recent_days,
            "latest_meeting_only": args.latest_meeting_only,
            "original_session_count": original_session_count,
            "after_recent_filter_session_count": after_recent_count,
            "selected_session_count": 0,
            "generated_utc": datetime.now(timezone.utc).isoformat(),
        }
        (output_dir / "manifests" / "extraction_checkpoint_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(json.dumps(summary, indent=2))
        return

    # Ground truth is small (one request per completed race in scope). Fetch it
    # first so a long extraction can never starve it, and fail before spending
    # the provider budget if it is held.
    race_gt = None
    if args.mode in GROUND_TRUTH_MODES:
        meeting_keys = sessions["meeting_key"].dropna().unique().tolist() if "meeting_key" in sessions.columns else None
        try:
            race_gt = fetch_race_ground_truth(client, args.year, meeting_keys=meeting_keys)
        except RuntimeError as exc:
            summary = {
                "status": "FAIL_GROUND_TRUTH_PROVIDER_HOLD",
                "year": args.year,
                "mode": args.mode,
                "reason": str(exc),
                "budget_block_reason": budget_reason(client),
                "selected_session_count": len(sessions),
                "generated_utc": datetime.now(timezone.utc).isoformat(),
            }
            (output_dir / "manifests" / "extraction_checkpoint_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
            print(json.dumps(summary, indent=2))
            raise

    session_drivers, manifest = extract_raw(client, sessions, output_dir, args.fetch_mode)

    fallback_feature_builder_used = False
    normal_feature_rows = 0
    fm = build_feature_mart(output_dir, sessions, session_drivers)
    normal_feature_rows = 0 if fm is None or fm.empty else len(fm)

    if args.mode == "race" and normal_feature_rows == 0:
        print("Normal race-mode feature mart is empty; invoking robust post-race fallback feature builder.")
        fm_fallback = build_feature_mart_fallback(output_dir, sessions, session_drivers)
        if fm_fallback is not None and not fm_fallback.empty:
            fm = fm_fallback
            fallback_feature_builder_used = True

    build_metrics(output_dir, args.mode, fm, client, args.year, race_gt=race_gt)

    policy = {
        "year": args.year,
        "mode": args.mode,
        "event_filter": args.event_filter,
        "fetch_mode": args.fetch_mode,
        "request_sleep": args.request_sleep,
        "warning_threshold": args.warning_threshold,
        "strict_threshold": args.strict_threshold,
        "recent_days": args.recent_days,
        "latest_meeting_only": args.latest_meeting_only,
        "stable_rank_change_allowed": False,
        "fantasy_and_reporting_use": True,
        "checkpoint_before_report": True,
        "postrace_feature_fallback_enabled": True,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
    }
    (output_dir / "openf1_auto_ingest_run_policy.json").write_text(json.dumps(policy, indent=2), encoding="utf-8")

    total_rows = 0
    if manifest is not None and not manifest.empty and "rows" in manifest.columns:
        total_rows = int(pd.to_numeric(manifest["rows"], errors="coerce").fillna(0).sum())

    feature_rows = 0 if fm is None or fm.empty else len(fm)

    block_reason = budget_reason(client)
    status, exit_code, cell_counts = classify_extraction(manifest, block_reason)

    summary = {
        "status": status,
        "budget_block_reason": block_reason,
        "cells_fetched_this_run": cell_counts["fetched_this_run"],
        "cells_reused_from_checkpoint": cell_counts["reused_from_checkpoint"],
        "cells_held_or_failed": cell_counts["held_or_failed"],
        "year": args.year,
        "mode": args.mode,
        "event_filter": args.event_filter,
        "recent_days": args.recent_days,
        "latest_meeting_only": args.latest_meeting_only,
        "original_session_count": original_session_count,
        "after_recent_filter_session_count": after_recent_count,
        "selected_session_count": len(sessions),
        "total_high_frequency_rows": total_rows,
        "normal_feature_rows": int(normal_feature_rows),
        "fallback_feature_builder_used": bool(fallback_feature_builder_used),
        "feature_rows": int(feature_rows),
        "generated_utc": datetime.now(timezone.utc).isoformat(),
    }
    (output_dir / "manifests" / "extraction_checkpoint_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print(json.dumps(summary, indent=2))
    print(f"Checkpoint {status}. Output: {output_dir}")
    if exit_code:
        sys.exit(exit_code)


if __name__ == "__main__":
    main()
