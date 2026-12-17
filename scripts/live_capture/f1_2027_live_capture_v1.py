#!/usr/bin/env python3
"""2027 per-session original-bytes capture with distinct custody clocks.

Dispatched by the arming chain (never by cron) about ten minutes before a
VERIFIED session window opens. Records the authenticated live-timing feed for
the whole window, not 5-minute slices, and keeps four clocks apart:

  event_time_utc      when the on-track event happened. Not derivable from the
                      raw feed at capture time; always null here, with
                      event_time_status saying so. A later parser binds it.
  publisher_time_utc  the timestamp the publisher stamped on each message
                      (first/last seen), parsed from the raw lines, or null.
  first_observed_utc  when this recorder first saw bytes on disk; per-offset
                      observations go to observation_checkpoints.csv.
  ingested_utc        when the bytes were hashed and this manifest written.

A capture proves original bytes only: never provider session identity, a
complete source, a forecast, a lock or anything about the stable engine.
Credentials stay in the environment; nothing here prints them.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import f1_2027_calendar_v1 as cal  # noqa: E402

UTC = dt.timezone.utc
SCHEMA = "f1-2027-live-capture-custody-v1"
PACKETS = "original_live_timing_packets.txt"
CHECKPOINTS = "observation_checkpoints.csv"
MANIFEST = "custody_manifest.json"
ADMIT_EARLY_MIN = 30          # capture may start (and wait) this early
POLL_SECONDS = 15
COMPLETE_START_TOLERANCE_S = 120   # runner start-up slack at the window open
PUBLISHER_TS = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)")
CHILD_CODE = (
    "import sys\n"
    "from fastf1.livetiming.client import SignalRClient\n"
    "client=SignalRClient(filename=sys.argv[1],filemode='w',timeout=60)\n"
    "client.start()\n"
)


def now_utc():
    return dt.datetime.now(UTC)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def file_size(path: Path) -> int:
    return path.stat().st_size if path.is_file() and not path.is_symlink() else 0


def signalr_child(raw: Path):
    """Start the authenticated FastF1 recorder as a supervised child."""
    return subprocess.Popen([sys.executable, "-c", CHILD_CODE, str(raw)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env=os.environ.copy())


class DrillChild:
    """Synthetic recorder for drills: no provider, no credentials."""

    def __init__(self, raw: Path, clock=now_utc):
        self.raw, self.clock, self.returncode = raw, clock, None
        raw.write_text("", encoding="utf-8")

    def poll(self):
        stamp = cal.iso(self.clock()).replace("Z", ".000Z")
        with self.raw.open("a", encoding="utf-8") as out:
            out.write(f"['DRILL_SYNTHETIC_NOT_F1', {{}}, '{stamp}']\n")
        return self.returncode

    def terminate(self):
        self.returncode = -15

    def kill(self):
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


def supervise(child, raw: Path, until: dt.datetime, *, clock=now_utc,
              sleep=time.sleep, poll_seconds=POLL_SECONDS):
    """Poll the growing file until the window closes; return observations."""
    checkpoints, last_size, exit_code = [], -1, None
    while True:
        exit_code = child.poll()
        size = file_size(raw)
        observed = clock()
        if size != last_size:
            checkpoints.append((cal.iso(observed), size))
            last_size = size
        if exit_code is not None or observed >= until:
            break
        sleep(min(poll_seconds, max(0.0, (until - observed).total_seconds())))
    timeboxed = exit_code is None
    if timeboxed:
        child.terminate()
        try:
            child.wait(timeout=20)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=20)
        size = file_size(raw)
        if size != last_size:
            checkpoints.append((cal.iso(clock()), size))
    return checkpoints, timeboxed, exit_code


def scan_packets(raw: Path):
    lines, first, last, parsed = 0, None, None, 0
    topics = {}
    if not file_size(raw):
        return {"packet_lines": 0, "publisher_time_first_utc": None,
                "publisher_time_last_utc": None, "publisher_time_parsed_lines": 0,
                "topic_counts": {}}
    with raw.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            lines += 1
            match = re.match(r"\s*\[\s*'([A-Za-z0-9_.]+)'", line)
            topic = match.group(1) if match else "unknown"
            topics[topic] = topics.get(topic, 0) + 1
            stamps = PUBLISHER_TS.findall(line)
            if stamps:
                try:
                    when = dt.datetime.fromisoformat(stamps[-1][:-1] + "+00:00")
                except ValueError:
                    continue
                parsed += 1
                first = when if first is None or when < first else first
                last = when if last is None or when > last else last
    fmt = lambda v: None if v is None else v.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return {"packet_lines": lines, "publisher_time_first_utc": fmt(first),
            "publisher_time_last_utc": fmt(last),
            "publisher_time_parsed_lines": parsed, "topic_counts": topics}


def capture(output, session_id, *, replica="a", calendar_path=cal.DEFAULT_CALENDAR,
            drill_anchor=None, clock=now_utc, sleep=time.sleep, child_factory=None,
            poll_seconds=POLL_SECONDS):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if replica not in {"a", "b", "manual"}:
        raise ValueError("UNKNOWN_REPLICA")
    records, calendar_digest = cal.load_records(calendar_path, drill_anchor)
    record = cal.find(records, session_id)
    drill = record["session_type"] == "drill"
    ws = cal.parse_utc(record["window_start_utc"])
    we = cal.parse_utc(record["window_end_utc"])
    manifest = {
        "schema": SCHEMA, "session_id": session_id, "event_id": record["event_id"],
        "session_type": record["session_type"], "replica": replica, "drill": drill,
        "calendar_sha256": calendar_digest, "calendar_status": record["status"],
        "calendar_reasons": record["reasons"],
        "scheduled_start_utc": record["scheduled_start_utc"],
        "window_start_utc": record["window_start_utc"],
        "window_end_utc": record["window_end_utc"],
        "github_run_id": os.environ.get("GITHUB_RUN_ID"),
        "github_run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "github_sha": os.environ.get("GITHUB_SHA"),
        "dispatched_observed_utc": cal.iso(clock()),
        "session_identity_status": "CALENDAR_CONTEXT_ONLY_NOT_PROVIDER_VERIFIED",
        "event_time_utc": None,
        "event_time_status": "NOT_DERIVED_AT_CAPTURE",
        "publisher_time_first_utc": None, "publisher_time_last_utc": None,
        "first_observed_utc": None, "last_observed_utc": None,
        "ingested_utc": None,
        "recording_started_utc": None, "recording_finished_utc": None,
        "original_packet_bytes": 0, "original_packet_sha256": None, "packet_lines": 0,
        "window_coverage": "NONE",
        "source_complete": False, "production_published": False,
        "forecast_eligible": False, "prediction_locked": False,
        "stable_engine_executed": False, "promotion_allowed": False,
        "reason_codes": [],
    }

    def finish(result, *reasons, code):
        manifest["result"] = result
        manifest["reason_codes"] = sorted(set(manifest["reason_codes"]) | set(reasons))
        manifest["ingested_utc"] = cal.iso(clock())
        (output / MANIFEST).write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n",
                                       encoding="utf-8")
        return manifest, code

    if record["status"] != "VERIFIED":
        return finish("HOLD_SESSION_NOT_VERIFIED", "CALENDAR_UNVERIFIED", code=3)
    arrived = clock()
    if arrived < ws - dt.timedelta(minutes=ADMIT_EARLY_MIN):
        return finish("HOLD_TOO_EARLY", "DISPATCHED_BEFORE_ADMISSION", code=3)
    if arrived >= we:
        # A late duplicate (e.g. a re-armed chain) must not raise a false
        # alarm; the watchdog alone decides whether the window was missed.
        return finish("HOLD_WINDOW_ALREADY_CLOSED", "DISPATCHED_AFTER_WINDOW", code=0)
    if not drill and not (os.environ.get("F1_USERNAME", "").strip()
                          and os.environ.get("F1_PASSWORD", "").strip()):
        return finish("FAIL_AUTH_NOT_CONFIGURED", "F1_AUTH_SECRETS_MISSING", code=2)
    while clock() < ws:
        sleep(min(60.0, (ws - clock()).total_seconds()))
    raw = output / PACKETS
    factory = child_factory or ((lambda p: DrillChild(p, clock)) if drill else signalr_child)
    manifest["recording_started_utc"] = cal.iso(clock())
    try:
        child = factory(raw)
        checkpoints, timeboxed, exit_code = supervise(
            child, raw, we, clock=clock, sleep=sleep, poll_seconds=poll_seconds)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        manifest["recording_finished_utc"] = cal.iso(clock())
        manifest["error_category"] = type(exc).__name__
        return finish("FAIL_RECORDER_ERROR", "RECORDER_EXCEPTION", code=2)
    manifest["recording_finished_utc"] = cal.iso(clock())
    manifest["recorder_exit_code"] = exit_code
    manifest["recorder_timeboxed"] = timeboxed
    with (output / CHECKPOINTS).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["observed_utc", "byte_offset"])
        writer.writerows(checkpoints)
    nonzero = [c for c in checkpoints if c[1] > 0]
    manifest["first_observed_utc"] = nonzero[0][0] if nonzero else None
    manifest["last_observed_utc"] = nonzero[-1][0] if nonzero else None
    size = file_size(raw)
    manifest["original_packet_bytes"] = size
    manifest["original_packet_sha256"] = sha256_file(raw) if size else None
    manifest.update(scan_packets(raw))
    if not size or not manifest["packet_lines"]:
        return finish("FAIL_NO_ORIGINAL_BYTES", "ZERO_BYTES_IN_WINDOW", code=2)
    first = cal.parse_utc(manifest["first_observed_utc"])
    if not ws <= first <= we:
        return finish("FAIL_OBSERVATION_OUTSIDE_WINDOW", "FIRST_OBSERVED_OUTSIDE_WINDOW", code=2)
    # Complete-window success needs recording from (near) the window start
    # until the window end. Anything else keeps its bytes but is PARTIAL and
    # exits non-zero, so it can never be read as a complete capture.
    late = (cal.parse_utc(manifest["recording_started_utc"])
            > ws + dt.timedelta(seconds=COMPLETE_START_TOLERANCE_S))
    if late:
        manifest["reason_codes"].append("RECORDING_STARTED_LATE")
    if not timeboxed:
        # Recorder exited early (auth or disconnect). Keep bytes, flag loudly.
        manifest["reason_codes"].append("RECORDER_EXITED_BEFORE_WINDOW_END")
    pub = manifest["publisher_time_first_utc"]
    if pub is None:
        manifest["reason_codes"].append("NO_PUBLISHER_TIMESTAMPS_PARSED")
    complete = timeboxed and not late
    manifest["window_coverage"] = "COMPLETE_WINDOW" if complete else "PARTIAL_WINDOW"
    result = "CAPTURED_ORIGINAL_BYTES" if complete else "CAPTURED_ORIGINAL_BYTES_PARTIAL"
    return finish(result, code=0 if complete else 2)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--session-id", required=True)
    ap.add_argument("--replica", default="a")
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--calendar", type=Path, default=cal.DEFAULT_CALENDAR)
    ap.add_argument("--drill-anchor", default="")
    args = ap.parse_args(argv)
    try:
        manifest, code = capture(args.output_dir, args.session_id, replica=args.replica,
                                 calendar_path=args.calendar,
                                 drill_anchor=args.drill_anchor or None)
    except (ValueError, OSError) as exc:
        print(json.dumps({"result": "FAIL_CAPTURE_SETUP", "error_category": type(exc).__name__}))
        return 2
    keys = ("result", "session_id", "replica", "drill", "original_packet_bytes",
            "original_packet_sha256", "packet_lines", "first_observed_utc",
            "publisher_time_first_utc", "ingested_utc", "reason_codes")
    print(json.dumps({k: manifest.get(k) for k in keys}, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
