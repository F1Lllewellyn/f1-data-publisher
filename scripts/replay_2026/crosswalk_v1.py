"""B03: event identity crosswalk and gate-roster reconciliation (offline).

Identity: each Jolpica 2026 round is matched to exactly one non-cancelled
OpenF1 meeting by race date, then the official formula1.com timetable (frozen
in data/replay_2026/inputs_2026-12-18) is compared with Jolpica and OpenF1.

Authority: official formula1.com > Jolpica > OpenF1. A disagreement on format
or on the qualifying-type start (Q, or SQ on sprint weekends) is a BLOCKING
conflict and the round is HOLD; it is never resolved by picking a source.
Name/label differences between providers (e.g. OpenF1 files round 16 under
country "Bahrain", location "Kuala Lumpur") are recorded as label notes: they
do not change identity when dates and session times agree.

Roster: no official FIA entry list is retained for 2026, so the gate roster
is UNKNOWN_OFFICIAL. The replay uses the official race-result entrant list as
an explicitly tagged PROXY (it includes DNS entrants, DR-2026-12-17-017), and
checks it against drivers observed in pre-cutoff practice. Result rosters are
only ever read for unsealed rounds.
"""
import csv
import io
import json

from replay_common_v1 import DEV_SEASON, SealedDataError, is_sealed, parse_utc, iso

CROSSWALK_VERSION = "replay2026_crosswalk_v1"

PRACTICE_NAMES = ("Practice 1", "Practice 2", "Practice 3")
COUNTRY_ALIASES = {"USA": "United States", "UK": "United Kingdom", "UAE": "United Arab Emirates"}


class CrosswalkError(RuntimeError):
    pass


def load_official_rows(csv_bytes, season=DEV_SEASON):
    rows = {}
    for r in csv.DictReader(io.StringIO(csv_bytes.decode("utf-8"))):
        if int(r["year"]) != season:
            continue
        rnd = int(r["round"])
        if rnd in rows:
            raise CrosswalkError(f"duplicate official row for {season} R{rnd}")
        rows[rnd] = r
    return rows


def _jolpica_times(s):
    def t(k):
        v = s.get(k)
        return parse_utc(f"{v['date']}T{(v.get('time') or '').rstrip('Z') or '00:00:00'}") if v else None
    return {"race": parse_utc(f"{s['date']}T{(s.get('time') or '00:00:00Z').rstrip('Z')}"),
            "qualifying": t("Qualifying"), "sprint_qualifying": t("SprintQualifying"), "sprint": t("Sprint"),
            "fp1": t("FirstPractice")}


def build_crosswalk(schedule, openf1_sessions, official_rows, season=DEV_SEASON):
    """Return {round: record}. Never raises for data conflicts: they become HOLD."""
    meetings = {}
    for s in openf1_sessions:
        if int(s.get("year", season)) != season:
            continue
        meetings.setdefault(s["meeting_key"], []).append(s)
    cancelled = sorted(k for k, ss in meetings.items() if ss and all(x.get("is_cancelled") for x in ss))
    out = {}
    seen_meetings = {}
    for sched in schedule:
        rnd = int(sched["round"])
        jt = _jolpica_times(sched)
        j_sprint = "Sprint" in sched
        rec = {"season": season, "round": rnd, "sealed": is_sealed(season, rnd), "crosswalk_version": CROSSWALK_VERSION,
               "jolpica": {"race_name": sched["raceName"], "circuit_id": sched["Circuit"]["circuitId"],
                           "locality": sched["Circuit"]["Location"]["locality"],
                           "country": sched["Circuit"]["Location"]["country"], "sprint": j_sprint,
                           "race_utc": iso(jt["race"]), "qualifying_utc": iso(jt["qualifying"]),
                           "sprint_qualifying_utc": iso(jt["sprint_qualifying"])},
               "blocking_conflicts": [], "label_notes": []}
        # --- OpenF1 meeting by race date (non-cancelled only)
        cands = []
        for mk, ss in meetings.items():
            if mk in cancelled:
                continue
            races = [x for x in ss if x.get("session_name") == "Race" and not x.get("is_cancelled")]
            if any(parse_utc(x["date_start"]).date() == jt["race"].date() for x in races):
                cands.append(mk)
        if len(cands) != 1:
            rec["blocking_conflicts"].append(f"openf1 meeting match count {len(cands)} for race date {jt['race'].date()}")
            rec["openf1"] = None
        else:
            mk = cands[0]
            if mk in seen_meetings:
                rec["blocking_conflicts"].append(f"openf1 meeting {mk} also matched R{seen_meetings[mk]}")
            seen_meetings[mk] = rnd
            ss = sorted(meetings[mk], key=lambda x: x["date_start"])
            names = [x["session_name"] for x in ss if not x.get("is_cancelled")]
            dup = sorted({n for n in names if names.count(n) > 1})
            if dup:
                rec["blocking_conflicts"].append(f"openf1 meeting {mk} has duplicate sessions {dup}")
            byname = {x["session_name"]: x for x in ss}
            o_sprint = "Sprint Qualifying" in byname
            rec["openf1"] = {"meeting_key": mk, "country_name": ss[0].get("country_name"),
                             "location": ss[0].get("location"), "circuit_short_name": ss[0].get("circuit_short_name"),
                             "sprint": o_sprint,
                             "sessions": [{"session_key": x["session_key"], "session_name": x["session_name"],
                                           "date_start": iso(parse_utc(x["date_start"])),
                                           "date_end": iso(parse_utc(x.get("date_end"))),
                                           "is_cancelled": bool(x.get("is_cancelled"))} for x in ss]}
            if o_sprint != j_sprint:
                rec["blocking_conflicts"].append(f"format: jolpica sprint={j_sprint} openf1 sprint={o_sprint}")
            race_o = [x for x in ss if x["session_name"] == "Race"]
            if race_o and parse_utc(race_o[0]["date_start"]) != jt["race"]:
                rec["label_notes"].append(
                    f"race start: jolpica {iso(jt['race'])} vs openf1 {iso(parse_utc(race_o[0]['date_start']))} "
                    "(not used by the D2 gate; affects only post-qualifying/result-availability heuristics)")
            if rec["openf1"]["country_name"] != COUNTRY_ALIASES.get(rec["jolpica"]["country"], rec["jolpica"]["country"]):
                rec["label_notes"].append(
                    f"country label: jolpica {rec['jolpica']['country']!r} vs openf1 {rec['openf1']['country_name']!r} "
                    f"(location {rec['openf1']['location']!r}); identity kept by date and session times")
        # --- official timetable
        off = official_rows.get(rnd)
        if off is None:
            rec["blocking_conflicts"].append("no official formula1.com timetable row")
            rec["official"] = None
        else:
            o_fmt_sprint = off["format"].strip().lower() == "sprint"
            rec["official"] = {"event": off["event"], "format": off["format"],
                               "quali_type_session": off["quali_type_session"],
                               "quali_type_start_utc": iso(parse_utc(off["quali_type_start_utc"])),
                               "gp_qualifying_start_utc": iso(parse_utc(off["gp_qualifying_start_utc"])),
                               "sprint_start_utc": iso(parse_utc(off["sprint_start_utc"])),
                               "fantasy_lock_utc": iso(parse_utc(off["fantasy_lock_utc"])),
                               "fantasy_lock_basis": off["fantasy_lock_basis"],
                               "fantasy_lock_status": off["fantasy_lock_status"],
                               "source": off["session_times_source"]}
            if o_fmt_sprint != j_sprint:
                rec["blocking_conflicts"].append(f"format: official {off['format']} vs jolpica sprint={j_sprint}")
            expected_qt = "Sprint Qualifying" if o_fmt_sprint else "Qualifying"
            if off["quali_type_session"] != expected_qt:
                rec["blocking_conflicts"].append(f"official quali_type_session {off['quali_type_session']!r} != {expected_qt!r}")
            # Compare the qualifying-type start across all three sources.
            q_off = parse_utc(off["quali_type_start_utc"])
            q_j = jt["sprint_qualifying"] if j_sprint else jt["qualifying"]
            q_o = None
            if rec.get("openf1"):
                nm = "Sprint Qualifying" if o_fmt_sprint else "Qualifying"
                hit = [x for x in rec["openf1"]["sessions"] if x["session_name"] == nm and not x["is_cancelled"]]
                q_o = parse_utc(hit[0]["date_start"]) if len(hit) == 1 else None
            for label, v in (("jolpica", q_j), ("openf1", q_o)):
                if v is None:
                    rec["blocking_conflicts"].append(f"{label} has no qualifying-type start")
                elif v != q_off:
                    rec["blocking_conflicts"].append(
                        f"qualifying-type start: official {iso(q_off)} vs {label} {iso(v)}")
            if "CONFLICT" in off["fantasy_lock_status"].upper():
                rec["label_notes"].append(f"fantasy lock source conflict: {off['fantasy_lock_basis']}")
            if off["event"].split()[0].lower() not in (rec["jolpica"]["race_name"].lower() + " " +
                                                       rec["jolpica"]["country"].lower()):
                rec["label_notes"].append(f"event label: official {off['event']!r} vs jolpica {rec['jolpica']['race_name']!r}")
        rec["identity_status"] = "HOLD_IDENTITY_CONFLICT" if rec["blocking_conflicts"] else "OK"
        out[rnd] = rec
    out_meta = {"cancelled_openf1_meetings": cancelled,
                "unmatched_openf1_meetings": sorted(k for k in meetings if k not in seen_meetings and k not in cancelled)}
    return out, out_meta


# --------------------------------------------------------------- roster
def practice_roster(sessions):
    """Drivers listed in the given (already admitted, pre-cutoff) practice sessions."""
    seen = {}
    for s in sessions:
        for d in s.get("drivers") or []:
            seen.setdefault(int(d["driver_number"]), {"acronym": d.get("name_acronym"), "team": d.get("team_name"),
                                                     "sessions": []})["sessions"].append(s["session_name"])
    return seen


def reconcile_roster(event, admitted_sessions, prior_numbers=frozenset()):
    """Compare the result-entrant PROXY roster with pre-cutoff practice evidence.

    Never called for a sealed round (raises). Returns a report with status:
      ROSTER_PROXY_CONSISTENT   every proxy entrant was seen in admitted practice
      ROSTER_PROXY_FLAGGED      consistent enough to run, flags listed
      HOLD_ROSTER               duplicate/empty/structurally invalid roster
    """
    if is_sealed(event.season, event.round):
        raise SealedDataError(f"roster reconciliation refused for sealed {event.season} R{event.round}")
    entrants = list(event.entrants)
    flags, holds = [], []
    nums = [x.number for x in entrants]
    ids = [x.driver for x in entrants]
    if not entrants:
        holds.append("empty proxy roster")
    if len(set(nums)) != len(nums):
        holds.append("duplicate car number in proxy roster")
    if len(set(ids)) != len(ids):
        holds.append("duplicate driver id in proxy roster")
    if any(n <= 0 for n in nums):
        holds.append("car number missing in proxy roster")
    teams = {}
    for x in entrants:
        teams.setdefault(x.constructor, []).append(x.driver)
    odd = {t: len(v) for t, v in teams.items() if len(v) != 2}
    if odd:
        flags.append(f"constructors without exactly two entrants: {odd}")
    pr = practice_roster(admitted_sessions)
    not_seen = sorted(x.driver for x in entrants if x.number not in pr)
    unseen_and_new = sorted(x.driver for x in entrants if x.number not in pr and x.number not in prior_numbers)
    practice_only = sorted(f"#{n} {v['acronym']} ({v['team']})" for n, v in pr.items() if n not in set(nums))
    if not_seen:
        flags.append(f"proxy entrants not seen in admitted practice: {not_seen}")
    if unseen_and_new:
        flags.append(f"proxy entrants never seen before the cutoff (no practice, no earlier race): {unseen_and_new}")
    if practice_only:
        flags.append(f"practice-only drivers (reserve/FP1 stand-ins, not race entrants): {practice_only}")
    if not admitted_sessions:
        flags.append("no admitted practice session: roster unverified")
    status = "HOLD_ROSTER" if holds else ("ROSTER_PROXY_FLAGGED" if flags else "ROSTER_PROXY_CONSISTENT")
    return {"season": event.season, "round": event.round, "status": status,
            "roster_source": "PROXY_OFFICIAL_RESULT_ENTRANTS_INCL_DNS",
            "official_gate_roster": "UNKNOWN_OFFICIAL (no FIA entry list retained)",
            "n_proxy_entrants": len(entrants), "holds": holds, "flags": flags,
            "proxy_entrants": sorted(f"#{x.number} {x.driver} ({x.constructor})" for x in entrants)}


def dump(obj):
    return json.dumps(obj, indent=2, sort_keys=True, default=str)
