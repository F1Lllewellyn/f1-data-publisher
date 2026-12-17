#!/usr/bin/env python3
"""2027 session calendar: verification, capture windows and the arming plan.

The calendar is the only thing that decides when the 2027 live capture runs.
GitHub's cron schedule is not trusted to fire on time (Qatar 2026 captured
0 bytes because every scheduled run started after its session ended), so the
plan below is consumed by a self re-arming dispatch chain instead.

A session is armed only when it is VERIFIED:
  * at least two distinct sources attest it, at least one of them official;
  * every attested local start equals the calendar's local start;
  * every attested UTC start equals the UTC start computed from the venue's
    IANA timezone (this catches daylight-saving mistakes in either direction).
Anything else is UNVERIFIED with a reason code and is never armed; the
backstop reports it as a calendar-health failure before the weekend.

Pure functions only: no network, no provider calls, no credentials.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = dt.timezone.utc
SCHEMA = "f1-2027-session-calendar-v1"
DEFAULT_CALENDAR = (Path(__file__).resolve().parents[2]
                    / "configs/live_capture/f1_2027_session_calendar.json")

# Minutes before the scheduled start that recording opens, and minutes after
# the scheduled start that it closes. Race: 3 h regulation limit + margin.
OPEN_BEFORE_MIN = 15
CLOSE_AFTER_MIN = {
    "fp1": 90, "fp2": 90, "fp3": 90,
    "sprint_qualifying": 105, "sprint": 105,
    "qualifying": 120, "race": 210,
    "drill": 6,
}
CAPTURE_LEAD_MIN = 10        # dispatch capture this long before window opens
WATCHDOG_DELAY_MIN = 30      # check custody this long after window closes
WATCHDOG_VALID_HOURS = 12    # a late chain still runs a missed watchdog
# Second, terminal check of the Drive second copy (Matt 2026-12-17 16:35Z,
# "Add the later check"): long enough after the window for the 45-min relay
# budget, the 60-min copy job and queueing; anything not finished by then is
# reported as a custody failure, independently of the copy run's own alert.
CUSTODY_CHECK_DELAY_MIN = 120
REARM_HORIZON = dt.timedelta(hours=5, minutes=20)   # hosted job limit is 6 h
DORMANT_AFTER = dt.timedelta(days=4)                # backstop cron re-arms


class CalendarError(ValueError):
    """Calendar file is malformed; nothing may be armed from it."""


def iso(value: dt.datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(value) -> dt.datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise CalendarError("UTC_TIMESTAMP_REQUIRED")
    parsed = dt.datetime.fromisoformat(value[:-1] + "+00:00")
    return parsed.astimezone(UTC)


def as_utc(value: dt.datetime) -> dt.datetime:
    if not isinstance(value, dt.datetime) or value.tzinfo is None:
        raise ValueError("NAIVE_CLOCK_REJECTED")
    return value.astimezone(UTC)


def local_to_utc(local_start: str, tz_name: str) -> dt.datetime:
    try:
        zone = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
        raise CalendarError("UNKNOWN_TIMEZONE") from exc
    if not isinstance(local_start, str) or len(local_start) != 16:
        raise CalendarError("LOCAL_START_FORMAT")
    naive = dt.datetime.fromisoformat(local_start)
    aware = naive.replace(tzinfo=zone)
    # Reject wall-clock times that do not exist or are ambiguous (DST gaps).
    roundtrip = aware.astimezone(UTC).astimezone(zone).replace(tzinfo=None)
    other = naive.replace(tzinfo=zone, fold=1)
    if roundtrip != naive or other.utcoffset() != aware.utcoffset():
        raise CalendarError("LOCAL_START_AMBIGUOUS_OR_NONEXISTENT")
    return aware.astimezone(UTC)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load(path=DEFAULT_CALENDAR):
    raw = Path(path).read_bytes()
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CalendarError("CALENDAR_NOT_JSON") from exc
    return doc, sha256_bytes(raw)


def verify_session(event, session, sources):
    """Return a session record with status VERIFIED or UNVERIFIED + reasons."""
    reasons = []
    stype = session.get("session_type")
    if stype not in CLOSE_AFTER_MIN:
        raise CalendarError("UNKNOWN_SESSION_TYPE")
    utc_start = local_to_utc(session.get("local_start"), event.get("timezone"))
    attestations = session.get("attestations")
    if not isinstance(attestations, list):
        raise CalendarError("ATTESTATIONS_REQUIRED")
    seen = set()
    official = False
    for att in attestations:
        name = att.get("source") if isinstance(att, dict) else None
        if name not in sources:
            reasons.append("UNKNOWN_SOURCE")
            continue
        if name in seen:
            reasons.append("DUPLICATE_SOURCE")
            continue
        seen.add(name)
        official = official or sources[name].get("kind") == "official"
        if att.get("local_start") != session.get("local_start"):
            reasons.append("LOCAL_START_CONFLICT:" + name)
        if "utc_start" in att:
            try:
                if parse_utc(att["utc_start"]) != utc_start:
                    reasons.append("UTC_START_CONFLICT:" + name)
            except (CalendarError, ValueError):
                reasons.append("UTC_START_UNPARSEABLE:" + name)
    if len(seen) < 2:
        reasons.append("FEWER_THAN_TWO_SOURCES")
    if not official:
        reasons.append("NO_OFFICIAL_SOURCE")
    window_start = utc_start - dt.timedelta(minutes=OPEN_BEFORE_MIN)
    window_end = utc_start + dt.timedelta(minutes=CLOSE_AFTER_MIN[stype])
    return {
        "session_id": f"{event['event_id']}_{stype}",
        "event_id": event["event_id"],
        "session_type": stype,
        "scheduled_start_utc": iso(utc_start),
        "window_start_utc": iso(window_start),
        "window_end_utc": iso(window_end),
        "status": "UNVERIFIED" if reasons else "VERIFIED",
        "reasons": sorted(set(reasons)),
        "sources": sorted(seen),
    }


def sessions(doc):
    """All sessions, verified or not, sorted by scheduled start."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise CalendarError("CALENDAR_SCHEMA")
    sources = doc.get("sources")
    events = doc.get("events")
    if not isinstance(sources, dict) or not isinstance(events, list):
        raise CalendarError("CALENDAR_SHAPE")
    out, ids = [], set()
    for event in events:
        if not isinstance(event, dict) or not isinstance(event.get("event_id"), str):
            raise CalendarError("EVENT_SHAPE")
        for session in event.get("sessions", []):
            record = verify_session(event, session, sources)
            if record["session_id"] in ids:
                raise CalendarError("DUPLICATE_SESSION_ID")
            ids.add(record["session_id"])
            out.append(record)
    out.sort(key=lambda r: (r["scheduled_start_utc"], r["session_id"]))
    for prev, cur in zip(out, out[1:]):
        if parse_utc(cur["window_start_utc"]) < parse_utc(prev["window_end_utc"]):
            # Overlapping windows mean a data-entry error (wrong day or zone).
            raise CalendarError("OVERLAPPING_WINDOWS:" + cur["session_id"])
    return out


def drill_calendar(anchor: dt.datetime):
    """Synthetic two-session calendar used to prove the chain end to end.

    Drill sessions never touch the provider: the capture step uses a synthetic
    recorder and no credentials when the session type is "drill".
    """
    anchor = as_utc(anchor).replace(second=0, microsecond=0)
    out = []
    for i, offset in enumerate((25, 50)):
        start = anchor + dt.timedelta(minutes=offset)
        out.append({
            "session_id": f"drill_{anchor.strftime('%Y%m%dT%H%MZ')}_{i + 1}",
            "event_id": "drill_" + anchor.strftime("%Y%m%dT%H%MZ"),
            "session_type": "drill",
            "scheduled_start_utc": iso(start),
            "window_start_utc": iso(start - dt.timedelta(minutes=OPEN_BEFORE_MIN)),
            "window_end_utc": iso(start + dt.timedelta(minutes=CLOSE_AFTER_MIN["drill"])),
            "status": "VERIFIED", "reasons": [], "sources": ["DRILL"],
        })
    return out


def actions(records):
    """Every arming action the season needs, in execution order."""
    acts = []
    for r in records:
        if r["status"] != "VERIFIED":
            continue
        ws, we = parse_utc(r["window_start_utc"]), parse_utc(r["window_end_utc"])
        acts.append({"at": ws - dt.timedelta(minutes=CAPTURE_LEAD_MIN),
                     "kind": "capture", "session_id": r["session_id"],
                     "valid_until": we})
        wd = we + dt.timedelta(minutes=WATCHDOG_DELAY_MIN)
        acts.append({"at": wd, "kind": "watchdog", "session_id": r["session_id"],
                     "valid_until": wd + dt.timedelta(hours=WATCHDOG_VALID_HOURS)})
        cc = we + dt.timedelta(minutes=CUSTODY_CHECK_DELAY_MIN)
        acts.append({"at": cc, "kind": "custody_check", "session_id": r["session_id"],
                     "valid_until": cc + dt.timedelta(hours=WATCHDOG_VALID_HOURS)})
    acts.sort(key=action_key)
    return acts


def action_key(act):
    return (iso(act["at"]), act["kind"], act["session_id"])


def cursor_of(act) -> str:
    return "|".join(action_key(act))


def parse_cursor(cursor):
    if not cursor:
        return None
    parts = cursor.split("|")
    if len(parts) != 3:
        raise ValueError("CURSOR_FORMAT")
    parse_utc(parts[0])
    return tuple(parts)


RESTART_LOOKBACK = dt.timedelta(hours=6)


def restart_cursor(now: dt.datetime) -> str:
    """Cursor for a chain restarted by the backstop: skip actions scheduled
    more than six hours ago (their capture windows are closed, and their
    watchdogs already ran on the surviving chain or were reported by it)."""
    return iso(as_utc(now) - RESTART_LOOKBACK) + "|~|~"


def plan(records, now: dt.datetime, cursor: str = ""):
    """Decide the chain's next step. Stateless apart from the cursor.

    The cursor names the last action this chain executed, so re-planning after
    an action never repeats it. Actions the chain is late for are still run
    while they are useful (capture until its window closes, watchdog for 12 h).
    """
    now = as_utc(now)
    last = parse_cursor(cursor)
    for act in actions(records):
        if last is not None and action_key(act) <= last:
            continue
        if now >= act["valid_until"]:
            continue
        if act["at"] - now > DORMANT_AFTER:
            break
        if act["at"] - now > REARM_HORIZON:
            return {"action": "rearm", "at_utc": iso(now + REARM_HORIZON),
                    "cursor": cursor or "", "next_action_utc": iso(act["at"])}
        when = max(act["at"], now)
        return {"action": act["kind"], "at_utc": iso(when),
                "session_id": act["session_id"], "cursor": cursor_of(act),
                "late": now > act["at"]}
    return {"action": "dormant", "at_utc": iso(now), "cursor": cursor or ""}


def health(records, now: dt.datetime, horizon_days: int = 14):
    """Unverified sessions starting within the horizon are a failure."""
    now = as_utc(now)
    limit = now + dt.timedelta(days=horizon_days)
    bad = [r for r in records if r["status"] != "VERIFIED"
           and now <= parse_utc(r["window_end_utc"])
           and parse_utc(r["scheduled_start_utc"]) <= limit]
    return {"status": "FAIL_UNVERIFIED_SESSION_SOON" if bad else "OK",
            "unverified_soon": [{"session_id": r["session_id"],
                                 "scheduled_start_utc": r["scheduled_start_utc"],
                                 "reasons": r["reasons"]} for r in bad]}


def find(records, session_id):
    matches = [r for r in records if r["session_id"] == session_id]
    if len(matches) != 1:
        raise ValueError("UNKNOWN_SESSION_ID")
    return matches[0]


def load_records(calendar_path=DEFAULT_CALENDAR, drill_anchor=None):
    if drill_anchor:
        return drill_calendar(parse_utc(drill_anchor)), "DRILL"
    doc, digest = load(calendar_path)
    return sessions(doc), digest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["verify", "plan", "health"])
    ap.add_argument("--calendar", type=Path, default=DEFAULT_CALENDAR)
    ap.add_argument("--now", default=None, help="UTC override, for drills/tests")
    ap.add_argument("--cursor", default="")
    ap.add_argument("--drill-anchor", default="")
    ap.add_argument("--horizon-days", type=int, default=14)
    args = ap.parse_args(argv)
    now = parse_utc(args.now) if args.now else dt.datetime.now(UTC)
    records, digest = load_records(args.calendar, args.drill_anchor or None)
    if args.command == "verify":
        out = {"calendar_sha256": digest,
               "verified": sum(r["status"] == "VERIFIED" for r in records),
               "unverified": [{"session_id": r["session_id"], "reasons": r["reasons"]}
                              for r in records if r["status"] != "VERIFIED"],
               "sessions": len(records)}
        code = 0
    elif args.command == "plan":
        out = plan(records, now, args.cursor)
        out["calendar_sha256"] = digest
        code = 0
    else:
        out = health(records, now, args.horizon_days)
        code = 0 if out["status"] == "OK" else 2
    print(json.dumps(out, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
