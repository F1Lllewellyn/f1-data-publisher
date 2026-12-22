"""B01: offline D2 forecast-lock gate contract for the 2026 replay.

Rule (Matt, 2026-12-18 22:01Z, DR-2026-12-18-LOCK-D2 option 1; replay addendum
16mffBnyzX-FUvi2gNfAnPDU66sALdUNe):
  publish deadline = earliest(qualifying-type start, every fantasy-deadline
                     candidate) - 30 min. The qualifying-type session is
                     Qualifying, or Sprint Qualifying on sprint weekends.
  inputs           = this weekend's practice sessions that ENDED BEFORE the
                     deadline (normal weekend FP1-FP3, sprint weekend FP1 only),
                     plus everything from earlier weekends. No qualifying,
                     sprint or same-race outcome data of any kind.
  not ready        = MISSED_DEADLINE, counted in the denominator, never late.

Matt's decisions of 2026-12-19 (DR-2026-12-19-REPLAY-Q1-Q5) applied here:
  * Q1: input cutoff = publish deadline - 30 min (input-freeze buffer),
  * Q2: a session whose real end is unknown is not admitted (scheduled end is
    never used as proof), so the race is MISSED.
Any other fallback, deadline authority or late-data policy is not decided here.

Separate timestamps are kept apart: schedule identity, input cutoff, input
freeze, computation and publication. For the 2026 reconstruction there is no
contemporaneous computation or publication, so those are recorded as null
with publication_claim NONE_RECONSTRUCTION and readiness_demonstrated=false.
Lock bytes contain no wall-clock time, so a re-run gives identical bytes.
"""
import datetime as dt
import math

from replay_common_v1 import EVIDENCE_CLASS, iso, is_sealed, parse_utc

GATE_ID = "lock_d2"
RULE_ID = "DR-2026-12-18-LOCK-D2/option1"
SCHEMA = "replay2026_d2_lock_record_v1"
PUBLISH_MARGIN = dt.timedelta(minutes=30)
# Q1 (Matt, 2026-12-19 13:29Z, "Confirm 30-minute buffer"): inputs must END at least
# 30 min before the publish deadline, so a run always has a fixed processing window.
INPUT_FREEZE_MARGIN = dt.timedelta(minutes=30)
DECISION_ID = "DR-2026-12-19-REPLAY-Q1-Q5"
LOW_LAP_FLAG = 100  # data-quality flag only (e.g. Las Vegas FP1 had 20 laps); never changes admission

ALLOWED_PRACTICE = {False: ("Practice 1", "Practice 2", "Practice 3"), True: ("Practice 1",)}

LOCKED = "LOCKED_RECONSTRUCTED"
MISSED = "MISSED_DEADLINE"
HOLD_ID = "HOLD_IDENTITY_CONFLICT"
SEALED = "SEALED_NOT_RUN"
STATUSES = (LOCKED, MISSED, HOLD_ID, SEALED)


def opportunity_id(season, rnd):
    return f"{season}-R{rnd:02d}-{GATE_ID}"


# R416-1: the observed end is a PROXY (latest valid lap completion seen in
# provider laps), never a certified session end. Every timed lap must be
# well-formed and inside a window around the identified session; any lap that
# is not, or whose end cannot be bounded, makes the end UNPROVEN (fail closed,
# MISSED under Q2). The scheduled end is only a window edge, never proof.
END_EVIDENCE = "OBSERVED_LAST_VALID_LAP_PROXY (not a certified session end)"
PRE_START_TOLERANCE = dt.timedelta(minutes=15)   # laps may not start earlier than scheduled start - 15 min
MAX_OVERRUN = dt.timedelta(hours=3)              # genuine delays allowed up to scheduled end + 3 h
MAX_LAP_SECONDS = 2 * 3600.0                     # longest 2026 dev lap is 3,012 s (red-flag in-lap)


def _finite_positive(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return False
    return math.isfinite(x) and 0 < x <= MAX_LAP_SECONDS


def _aware_utc(text):
    """Parse a provider timestamp that MUST carry an explicit UTC offset."""
    if not isinstance(text, str):
        return None
    try:
        t = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        return None
    return t.astimezone(dt.timezone.utc)


def observe_session_end(session, scheduled_start, scheduled_end):
    """Return {"end", "problems", "n_valid_timed", "n_bounded_by_next_lap"}.

    end is None whenever any problem is found. Rules:
      * driver_number must be one of the session's drivers;
      * a timed lap needs a finite duration in (0, 2 h];
      * its start must parse with an explicit offset and lie in
        [scheduled_start - 15 min, scheduled_end + 3 h], and so must its end;
      * a timed lap with no start is accepted only when the same driver's next
        lap has a valid start (laps are sequential, so that start bounds its end);
      * an untimed lap with a valid in-window start still counts as evidence the
        session was running at that time (lower bound on the end).
    """
    problems = []
    lo, hi = scheduled_start - PRE_START_TOLERANCE, scheduled_end + MAX_OVERRUN
    drivers = {d.get("driver_number") for d in session.get("drivers") or []}
    laps = session.get("laps") or []
    starts = {}
    for lap in laps:
        t = _aware_utc(lap.get("date_start")) if lap.get("date_start") is not None else None
        if t is not None:
            starts[(lap.get("driver_number"), lap.get("lap_number"))] = t
    best, n_valid, n_bounded = None, 0, 0
    for i, lap in enumerate(laps):
        tag = f"lap[{i}] driver {lap.get('driver_number')} lap {lap.get('lap_number')}"
        if lap.get("driver_number") not in drivers:
            problems.append(f"{tag}: driver not in session drivers")
            continue
        raw_st, du = lap.get("date_start"), lap.get("lap_duration")
        st = _aware_utc(raw_st) if raw_st is not None else None
        if raw_st is not None and st is None:
            problems.append(f"{tag}: unparseable or offset-less date_start {raw_st!r}")
            continue
        if st is not None and not (lo <= st <= hi):
            problems.append(f"{tag}: start {iso(st)} outside session window [{iso(lo)}, {iso(hi)}]")
            continue
        if du is None:
            if st is not None:
                best = st if best is None or st > best else best
            continue
        if not _finite_positive(du):
            problems.append(f"{tag}: lap_duration {du!r} not finite and in (0, {MAX_LAP_SECONDS:.0f}] s")
            continue
        if st is None:
            nxt = starts.get((lap.get("driver_number"), (lap.get("lap_number") or 0) + 1))
            if nxt is None or not (lo <= nxt <= hi):
                problems.append(f"{tag}: timed lap without start and no valid next-lap start to bound it")
                continue
            end = nxt
            n_bounded += 1
        else:
            end = st + dt.timedelta(seconds=float(du))
            if end > hi:
                problems.append(f"{tag}: end {iso(end)} after session window end {iso(hi)}")
                continue
        n_valid += 1
        best = end if best is None or end > best else best
    if n_valid == 0 and not problems:
        problems.append("no valid timed lap")
    return {"end": None if problems else best, "problems": problems,
            "n_valid_timed": n_valid, "n_bounded_by_next_lap": n_bounded}


def observed_session_end(session, scheduled_start=None, scheduled_end=None):
    """Back-compatible wrapper: the proxy end, or None when it cannot be proven.

    Without a scheduled window the session's own date_start/date_end are used.
    """
    if scheduled_start is None or scheduled_end is None:
        scheduled_start, scheduled_end = _aware_utc(session.get("date_start")), _aware_utc(session.get("date_end"))
        if scheduled_start is None or scheduled_end is None:
            return None
    return observe_session_end(session, scheduled_start, scheduled_end)["end"]


def fantasy_candidates(official):
    """Every fantasy-deadline candidate on record (confirmed, rule-derived or conflicting).

    The earliest candidate wins automatically (addendum: "if the real deadline
    turns out earlier, the earlier time wins"). A conflicting source therefore
    can only make the deadline earlier, never later.
    """
    out = []
    if official.get("fantasy_lock_utc"):
        out.append({"utc": official["fantasy_lock_utc"], "basis": official["fantasy_lock_basis"],
                    "status": official["fantasy_lock_status"]})
    if "CONFLICT" in (official.get("fantasy_lock_status") or "").upper():
        # Both readings are kept: Sprint start (rule) and Qualifying start (article).
        for k, basis in (("sprint_start_utc", "rule: start of Sprint"), ("gp_qualifying_start_utc", "article: start of Qualifying")):
            if official.get(k):
                out.append({"utc": official[k], "basis": basis, "status": "CONFLICT_CANDIDATE"})
    return out


def compute_gate(cw, practice_sessions=None, roster_report=None, code_config_sha256=None):
    """Return the deterministic lock record for one round.

    cw                 crosswalk record (crosswalk_v1.build_crosswalk)
    practice_sessions  frozen OpenF1 practice sessions of this meeting (None for sealed rounds)
    roster_report      crosswalk_v1.reconcile_roster output (None for sealed rounds)
    code_config_sha256 hash binding of the code/config used; None means not ready
    """
    season, rnd = cw["season"], cw["round"]
    rec = {"schema": SCHEMA, "decision": DECISION_ID, "opportunity_id": opportunity_id(season, rnd), "season": season, "round": rnd,
           "gate": GATE_ID, "rule": RULE_ID, "evidence_class": EVIDENCE_CLASS, "readiness_demonstrated": False,
           "meeting_key": (cw.get("openf1") or {}).get("meeting_key"),
           "event": (cw.get("official") or {}).get("event") or cw["jolpica"]["race_name"],
           "sprint_weekend": cw["jolpica"]["sprint"], "reasons": [], "flags": [], "sessions": []}
    if is_sealed(season, rnd):
        rec.update(status=SEALED, reasons=["2026 R12-23 sealed (DR-2026-12-17-011): metadata only, no inputs read"],
                   timestamps=None)
        return rec
    if cw["identity_status"] != "OK" or cw.get("official") is None:
        rec.update(status=HOLD_ID, reasons=list(cw["blocking_conflicts"]) or ["no official timetable"], timestamps=None)
        return rec
    off = cw["official"]
    q_start = parse_utc(off["quali_type_start_utc"])
    fc = fantasy_candidates(off)
    earliest = min([q_start] + [parse_utc(c["utc"]) for c in fc])
    deadline = earliest - PUBLISH_MARGIN
    cutoff = deadline - INPUT_FREEZE_MARGIN
    rec["timestamps"] = {
        "schedule_identity_source": off["source"],
        "quali_type_session": off["quali_type_session"],
        "quali_type_start_utc": iso(q_start),
        "fantasy_deadline_candidates": fc,
        "deadline_driver": "qualifying-type start" if earliest == q_start else "fantasy deadline",
        "publish_deadline_utc": iso(deadline),
        "input_cutoff_utc": iso(cutoff),
        "input_cutoff_rule": "input must END strictly before publish deadline - 30 min (Q1, DR-2026-12-19-REPLAY-Q1-Q5)",
        "input_freeze_utc": iso(cutoff),
        "computation_utc": None,
        "publish_utc": None,
        "publication_claim": "NONE_RECONSTRUCTION (no contemporaneous 2026 lock exists)",
    }
    allowed = ALLOWED_PRACTICE[bool(cw["jolpica"]["sprint"])]
    sched = {x["session_name"]: x for x in (cw.get("openf1") or {}).get("sessions", [])}
    snap = {}
    for s in practice_sessions or []:
        if s.get("meeting_key") != rec["meeting_key"]:
            rec["reasons"].append(f"snapshot session {s.get('session_key')} has meeting {s.get('meeting_key')} != {rec['meeting_key']}")
            continue
        if s["session_name"] in snap:
            rec["reasons"].append(f"duplicate snapshot session {s['session_name']}")
        snap[s["session_name"]] = s
    for name in allowed:
        sc = sched.get(name)
        row = {"session_name": name, "required": True, "admitted": False}
        if sc is None:
            rec["reasons"].append(f"{name}: not on the official/provider timetable")
            rec["sessions"].append(row)
            continue
        row.update(session_key=sc["session_key"], scheduled_start_utc=sc["date_start"], scheduled_end_utc=sc["date_end"])
        if sc.get("is_cancelled"):
            row.update(required=False, reason="cancelled on timetable; not required")
            rec["sessions"].append(row)
            continue
        s = snap.get(name)
        if s is None:
            row["reason"] = "absent from frozen practice snapshot"
            rec["reasons"].append(f"{name}: required input missing")
        elif s.get("session_key") != sc["session_key"]:
            row["reason"] = f"snapshot session_key {s.get('session_key')} != timetable {sc['session_key']}"
            rec["reasons"].append(f"{name}: session identity mismatch")
        elif _aware_utc(s.get("date_start")) != _aware_utc(sc["date_start"]) or _aware_utc(s.get("date_end")) != _aware_utc(sc["date_end"]):
            row["reason"] = (f"snapshot schedule {s.get('date_start')}..{s.get('date_end')} != timetable "
                             f"{sc['date_start']}..{sc['date_end']}")
            rec["reasons"].append(f"{name}: session identity mismatch (scheduled times)")
        else:
            laps = s.get("laps") or []
            timed = [l for l in laps if l.get("lap_duration") is not None]
            obs = observe_session_end(s, _aware_utc(sc["date_start"]), _aware_utc(sc["date_end"]))
            end = obs["end"]
            row.update(n_laps=len(laps), n_timed_laps=len(timed), n_valid_timed_laps=obs["n_valid_timed"],
                       n_bounded_by_next_lap=obs["n_bounded_by_next_lap"], observed_end_utc=iso(end),
                       end_evidence=END_EVIDENCE if end else "UNPROVEN")
            if obs["problems"]:
                row["end_problems"] = obs["problems"][:10] + ([f"... {len(obs['problems']) - 10} more"] if len(obs["problems"]) > 10 else [])
            if not timed:
                row["reason"] = "empty or untimed payload"
                rec["reasons"].append(f"{name}: no timed laps")
            elif end is None:
                row["reason"] = "session end not proven from valid laps (scheduled end not used as proof)"
                rec["reasons"].append(f"{name}: end time unproven ({len(obs['problems'])} lap problem(s))")
            elif end >= cutoff:
                row["reason"] = f"ended {iso(end)}, not before input cutoff {iso(cutoff)}"
                rec["reasons"].append(f"{name}: ended at/after cutoff")
            else:
                row.update(admitted=True, margin_minutes=round((cutoff - end).total_seconds() / 60, 1))
                if len(timed) < LOW_LAP_FLAG:
                    rec["flags"].append(f"{name}: low lap count {len(timed)} (data-quality flag only)")
        rec["sessions"].append(row)
    # Partial payload check (flag only): proxy entrants with no timed lap in any admitted session.
    if roster_report and roster_report.get("proxy_entrants"):
        nums = {int(x.split()[0].lstrip("#")) for x in roster_report["proxy_entrants"]}
        ran = {int(l["driver_number"]) for s in snap.values() if s.get("session_key") in
               {r.get("session_key") for r in rec["sessions"] if r.get("admitted")}
               for l in (s.get("laps") or []) if l.get("lap_duration") is not None and l.get("driver_number") is not None}
        no_laps = sorted(nums - ran)
        if no_laps and any(r.get("admitted") for r in rec["sessions"]):
            rec["flags"].append(f"partial payload: proxy entrants with no timed lap in admitted practice: {no_laps}")
    if roster_report is None or roster_report.get("status") == "HOLD_ROSTER":
        rec["reasons"].append("entry roster not ready" + (f": {roster_report['holds']}" if roster_report else ""))
    else:
        rec["roster_status"] = roster_report["status"]
        rec["flags"] += [f"roster: {f}" for f in roster_report["flags"]]
    if not code_config_sha256:
        rec["reasons"].append("code/config binding missing")
    else:
        rec["code_config_sha256"] = code_config_sha256
    rec["status"] = MISSED if rec["reasons"] else LOCKED
    rec["admitted_session_keys"] = sorted(r["session_key"] for r in rec["sessions"] if r.get("admitted"))
    return rec


def check_entry_list(forecast_drivers, entry_list):
    """C04 top fix: before lock, the forecast roster must equal the race entry list exactly.

    Catches the legacy defect where FP1 reserve drivers were treated as race
    entrants (45 of 49 R7-R11 legacy locks carried 23-33 drivers). Returns a
    list of problems; any problem means the opportunity is MISSED, not locked.
    The entry list in the 2026 replay is the tagged proxy (race entrants incl. DNS).
    """
    fd, el = list(forecast_drivers), list(entry_list)
    probs = []
    if len(set(fd)) != len(fd):
        probs.append("duplicate driver in forecast roster")
    if len(set(el)) != len(el):
        probs.append("duplicate driver in entry list")
    if set(fd) != set(el) or len(fd) != len(el):
        probs.append(f"forecast roster ({len(fd)}) != entry list ({len(el)}): extra {sorted(set(fd) - set(el))}, "
                     f"missing {sorted(set(el) - set(fd))}")
    return probs


def apply_entry_list_check(record, problems):
    """Return a copy of a LOCKED record demoted to MISSED if the entry-list check failed."""
    if not problems:
        return dict(record, entry_list_check="PASS")
    return dict(record, status=MISSED, entry_list_check="FAIL",
                reasons=list(record.get("reasons", [])) + [f"entry-list check: {p}" for p in problems])


def admitted_sessions(record, practice_sessions):
    keys = set(record.get("admitted_session_keys") or [])
    return [s for s in practice_sessions or [] if s.get("session_key") in keys]


def assert_inputs_before_cutoff(record, input_times):
    """Fail if any input timestamp is at or after the cutoff (addendum test)."""
    cut = parse_utc(record["timestamps"]["input_cutoff_utc"])
    bad = [(k, iso(t)) for k, t in input_times if t is None or t >= cut]
    if bad:
        raise AssertionError(f"{record['opportunity_id']}: inputs at/after cutoff or untimed: {bad}")


def ledger_summary(records, dev_rounds):
    dev = [r for r in records if r["round"] in dev_rounds]
    sealed = [r for r in records if r["status"] == SEALED]
    count = {s: sum(r["status"] == s for r in dev) for s in STATUSES}
    return {"dev_opportunities": len(dev), "dev_status_counts": count,
            "dev_locked": count[LOCKED], "dev_not_locked_in_denominator": len(dev) - count[LOCKED],
            "sealed_rounds_metadata_only": [r["round"] for r in sealed],
            "readiness_demonstrated": False}
