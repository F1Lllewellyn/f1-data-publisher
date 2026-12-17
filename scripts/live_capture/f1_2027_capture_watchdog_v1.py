#!/usr/bin/env python3
"""2027 missed-window watchdog and arming-chain backstop.

watchdog  After a session window closes, look for a capture artifact whose
          bytes match its manifest hash and were first observed inside the
          window. No verified replica means FAIL: the job fails (GitHub failure
          email, filtered to F1/Actions-failure in Gmail) and the workflow opens
          an issue. Job success alone is never evidence of capture.
backstop  Run from a low-frequency cron that only needs to be right within
          days, not minutes. If a verified session is within the arming
          horizon and fewer than two arming chains are alive, it names the
          missing chains so the workflow re-arms them, and fails loudly.

Reads the GitHub API with the workflow's GITHUB_TOKEN only; never sends it to
another host and never prints it or raw provider bytes.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import f1_2027_calendar_v1 as cal  # noqa: E402
from f1_2027_live_capture_v1 import MANIFEST, PACKETS, SCHEMA  # noqa: E402

REPO = os.environ.get("GITHUB_REPOSITORY", "F1Lllewellyn/f1-data-publisher")
CAPTURE_WORKFLOW = "f1-2027-live-capture.yml"
ARMER_WORKFLOW = "f1-2027-live-capture-armer.yml"
CHAINS = ("a", "b")
MAX_ZIP = 256 * 1024 * 1024
FALSE_FLAGS = ("source_complete", "production_published", "forecast_eligible",
               "prediction_locked", "stable_engine_executed", "promotion_allowed")


class StripCrossHostToken(urllib.request.HTTPRedirectHandler):
    """Artifact zips redirect to signed storage: never forward the token."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        result = super().redirect_request(req, fp, code, msg, headers, newurl)
        target = urlsplit(newurl)
        if target.scheme != "https" or not target.hostname:
            raise ValueError("UNSAFE_REDIRECT")
        if result is not None and urlsplit(req.full_url).hostname != target.hostname:
            result.remove_header("Authorization")
        return result


def github_get(path, *, token=None):
    token = token or os.environ.get("GH_TOKEN", "")
    if not token:
        raise ValueError("GITHUB_AUTH_UNAVAILABLE")
    url = f"https://api.github.com/repos/{REPO}/{path}"
    request = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28"})
    opener = urllib.request.build_opener(StripCrossHostToken())
    with opener.open(request, timeout=60) as response:
        payload = response.read(MAX_ZIP + 1)
    if len(payload) > MAX_ZIP:
        raise ValueError("ARTIFACT_OVERSIZED")
    return payload


CAPTURE_WORKFLOW_PATH = ".github/workflows/" + CAPTURE_WORKFLOW
MAX_PAGES = 10          # 1,000 runs or artifacts per listing, then say so
WINDOW_FIELDS = ("scheduled_start_utc", "window_start_utc", "window_end_utc")


def paged(fetch, path, key):
    """Read every page of a GitHub listing, bounded. Returns (items, truncated)."""
    items = []
    sep = "&" if "?" in path else "?"
    for page in range(1, MAX_PAGES + 1):
        payload = json.loads(fetch(f"{path}{sep}per_page=100&page={page}"))
        if not isinstance(payload, dict) or not isinstance(payload.get(key), list):
            raise ValueError("CATALOG_MALFORMED")
        items.extend(payload[key])
        if len(payload[key]) < 100:
            return items, False
    return items, True


def parse_artifact_name(name, session_id):
    """f1-2027-capture-<session>-<replica>-<run_id>-<attempt>, exactly."""
    prefix = f"f1-2027-capture-{session_id}-"
    if not isinstance(name, str) or not name.startswith(prefix):
        return None
    parts = name[len(prefix):].split("-")
    if len(parts) != 3 or parts[0] not in {"a", "b", "manual"}:
        return None
    if not (parts[1].isdigit() and parts[2].isdigit()):
        return None
    return {"replica": parts[0], "run_id": int(parts[1]), "attempt": int(parts[2])}


def verify_artifact(zip_bytes, record, run=None, ident=None):
    """Return (ok, reason, complete). Every check must pass; a forged or
    re-labelled manifest fails. A verified PARTIAL capture is ok but not
    complete."""
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            names = archive.namelist()
            manifests = [n for n in names if n.split("/")[-1] == MANIFEST]
            packets = [n for n in names if n.split("/")[-1] == PACKETS]
            if len(manifests) != 1 or len(packets) != 1:
                return False, "ARTIFACT_LAYOUT", False
            manifest = json.loads(archive.read(manifests[0]))
            raw = archive.read(packets[0])
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        return False, "ARTIFACT_UNREADABLE", False
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
        return False, "SCHEMA", False
    if manifest.get("session_id") != record["session_id"]:
        return False, "SESSION_MISMATCH", False
    if any(manifest.get(f) != record[f] for f in WINDOW_FIELDS):
        return False, "WINDOW_MISMATCH", False
    if manifest.get("drill") is not (record["session_type"] == "drill"):
        return False, "DRILL_FLAG_MISMATCH", False
    if run is not None and ident is not None:
        # Bind the manifest to the Actions run and artifact it came from.
        if (run.get("path") != CAPTURE_WORKFLOW_PATH
                or run.get("event") != "workflow_dispatch"
                or (run.get("repository") or {}).get("full_name") != REPO):
            return False, "RUN_NOT_CAPTURE_WORKFLOW", False
        if (ident["run_id"] != run.get("id")
                or str(manifest.get("github_run_id")) != str(run.get("id"))
                or str(manifest.get("github_run_attempt")) != str(ident["attempt"])
                or manifest.get("replica") != ident["replica"]):
            return False, "RUN_IDENTITY_MISMATCH", False
        if manifest.get("github_sha") != run.get("head_sha"):
            return False, "COMMIT_MISMATCH", False
    result = manifest.get("result")
    if result not in {"CAPTURED_ORIGINAL_BYTES", "CAPTURED_ORIGINAL_BYTES_PARTIAL"}:
        return False, "RESULT_NOT_CAPTURED", False
    if any(manifest.get(flag) is not False for flag in FALSE_FLAGS):
        return False, "AUTHORITY_FLAG_SET", False
    if not raw or manifest.get("original_packet_bytes") != len(raw):
        return False, "BYTE_COUNT_MISMATCH", False
    if manifest.get("original_packet_sha256") != hashlib.sha256(raw).hexdigest():
        return False, "SHA256_MISMATCH", False
    if type(manifest.get("packet_lines")) is not int or manifest["packet_lines"] < 1:
        return False, "NO_PACKET_LINES", False
    if manifest.get("event_time_utc") is not None:
        return False, "EVENT_TIME_CLAIMED_AT_CAPTURE", False
    try:
        first = cal.parse_utc(manifest.get("first_observed_utc"))
        ingested = cal.parse_utc(manifest.get("ingested_utc"))
    except (cal.CalendarError, ValueError):
        return False, "CLOCKS_MISSING", False
    ws, we = cal.parse_utc(record["window_start_utc"]), cal.parse_utc(record["window_end_utc"])
    if not ws <= first <= we:
        return False, "FIRST_OBSERVED_OUTSIDE_WINDOW", False
    if ingested < first:
        return False, "INGESTED_BEFORE_OBSERVED", False
    complete = (result == "CAPTURED_ORIGINAL_BYTES"
                and manifest.get("window_coverage") == "COMPLETE_WINDOW")
    if result == "CAPTURED_ORIGINAL_BYTES" and not complete:
        return False, "COVERAGE_LABEL_INCONSISTENT", False
    return True, result, complete


def assess(record, now, *, fetch=github_get):
    now = cal.as_utc(now)
    if now < cal.parse_utc(record["window_end_utc"]):
        return {"status": "HOLD_WINDOW_NOT_CLOSED", "session_id": record["session_id"]}
    since = cal.iso(cal.parse_utc(record["window_start_utc"]) - dt.timedelta(hours=2))
    runs, truncated = paged(fetch, f"actions/workflows/{CAPTURE_WORKFLOW}/runs"
                                   f"?event=workflow_dispatch&created=%3E%3D{since}",
                            "workflow_runs")
    verified, rejected = [], []
    for run in runs:
        run_id = run.get("id") if isinstance(run, dict) else None
        if type(run_id) is not int or run.get("status") != "completed":
            continue
        arts, more = paged(fetch, f"actions/runs/{run_id}/artifacts", "artifacts")
        truncated = truncated or more
        for art in arts:
            ident = parse_artifact_name(art.get("name"), record["session_id"])
            if ident is None or art.get("expired") or type(art.get("id")) is not int:
                continue
            ok, reason, complete = verify_artifact(
                fetch(f"actions/artifacts/{art['id']}/zip"), record, run, ident)
            entry = {"artifact": art["name"], "artifact_id": art["id"], "run_id": run_id,
                     "run_attempt": ident["attempt"], "replica": ident["replica"],
                     "head_sha": run.get("head_sha"), "reason": reason,
                     "complete_window": complete,
                     "artifact_digest": art.get("digest")}
            (verified if ok else rejected).append(entry)
    complete_replicas = sorted({v["replica"] for v in verified if v["complete_window"]})
    partial_replicas = sorted({v["replica"] for v in verified if not v["complete_window"]})
    if complete_replicas:
        status = ("OK_COMPLETE_WINDOW_RETAINED" if len(complete_replicas) >= 2
                  else "OK_COMPLETE_SINGLE_REPLICA")
    elif verified:
        status = "PARTIAL_ORIGINAL_BYTES_RETAINED"
    elif truncated:
        status = "FAIL_CATALOG_TRUNCATED"
    else:
        status = "FAIL_MISSED_CAPTURE_WINDOW"
    return {"status": status, "session_id": record["session_id"],
            "window_start_utc": record["window_start_utc"],
            "window_end_utc": record["window_end_utc"],
            "verified": verified, "rejected": rejected,
            "replicas_complete": complete_replicas, "replicas_partial": partial_replicas,
            "catalog_truncated": truncated,
            "provider_identity": "NOT_VERIFIED_CALENDAR_CONTEXT_ONLY",
            "source_complete": False, "forecast_eligible": False}


def live_chains(runs):
    """Chains with a queued or running armer, read from the run name."""
    alive = set()
    for run in runs:
        if not isinstance(run, dict) or run.get("status") not in {
                "queued", "in_progress", "waiting", "requested", "pending"}:
            continue
        title = run.get("display_title") or ""
        for chain in CHAINS:
            if title == f"F1 2027 armer chain {chain} season":
                alive.add(chain)
    return alive


def backstop(records, now, *, fetch=github_get):
    cursor = cal.restart_cursor(now)
    step = cal.plan(records, now, cursor)
    health = cal.health(records, now)
    out = {"next": step, "restart_cursor": cursor, "calendar_health": health["status"],
           "unverified_soon": health["unverified_soon"], "missing_chains": []}
    if step["action"] != "dormant":
        alive = set()
        for status in ("queued", "in_progress"):
            runs, _ = paged(fetch, f"actions/workflows/{ARMER_WORKFLOW}/runs?status={status}",
                            "workflow_runs")
            alive |= live_chains(runs)
        out["missing_chains"] = [c for c in CHAINS if c not in alive]
    broken = bool(out["missing_chains"])
    out["status"] = ("FAIL_CHAIN_BROKEN_REARMING" if broken
                     else "FAIL_CALENDAR_UNVERIFIED_SOON" if health["status"] != "OK"
                     else "OK")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["watchdog", "backstop"])
    ap.add_argument("--session-id", default="")
    ap.add_argument("--drill-anchor", default="")
    ap.add_argument("--calendar", type=Path, default=cal.DEFAULT_CALENDAR)
    ap.add_argument("--report", type=Path, required=True)
    args = ap.parse_args(argv)
    now = dt.datetime.now(dt.timezone.utc)
    try:
        records, _ = cal.load_records(args.calendar, args.drill_anchor or None)
        if args.command == "watchdog":
            result = assess(cal.find(records, args.session_id), now)
        else:
            result = backstop(records, now)
    except (OSError, ValueError, TypeError, KeyError, urllib.error.HTTPError) as exc:
        # No exception text: API errors can echo request headers.
        result = {"status": "FAIL_WATCHDOG_ERROR", "error_category": type(exc).__name__}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, sort_keys=True))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(f"## F1 2027 capture {args.command}\n\n`{result['status']}`\n")
    # PARTIAL is never green: bytes are kept but the window was not covered.
    return 2 if result["status"].startswith(("FAIL_", "PARTIAL_")) else 0


if __name__ == "__main__":
    sys.exit(main())
