#!/usr/bin/env python3
"""Independent check of one weekend run's locked artifact (offline).

Re-reads everything from disk and checks, without trusting the run's own summary:
  V1 store hash chain and every digest (ScorecardStore.verify);
  V2 lock bytes = digest in the run manifest and in the store ledger;
  V3 every archived raw capture file matches its recorded SHA-256, and the
     normalised session re-derived from those raw bytes matches the frozen input;
  V4 timing: each admitted capture durable before the input cutoff, started at or
     after the scheduled end and after its last lap; deadline and cutoff recomputed
     from the timetable; simulated lock time not after the publish deadline;
  V5 frozen inputs: every file digest in FROZEN_INPUTS.json matches;
  V6 roster: forecast orders = lock roster = entry list (same drivers, no extras);
  V7 determinism: both forecasts recomputed from the frozen inputs equal the locked ones.
Added for Codex R418-3: V0 outer WEEKEND_RUN.json = store-bound RUN_MANIFEST.json; V4a timetable
recomputed from the crosswalk (not the lock's own timestamps); V4d captured set = planned required
set = admitted set; V5b/V5c history, selection, schedule digests and earlier-weekend history
re-derived; V6a entry list identity/field/timing re-checked; V7a gate re-run; V9 code binding.

Usage: python scripts/weekend_2027/verify_weekend_v1.py --out DIR [--report FILE]
Exit code 0: locked and every check passes; 2: a clean MISSED/HOLD/SEALED record; 1: any failure.
"""
import argparse
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import weekend_pipeline_v1 as wp  # noqa: E402
import weekend_sources_v1 as src  # noqa: E402
from weekend_pipeline_v1 import d2, rc, rr  # noqa: E402
from scorecard_store_v1 import ScorecardStore  # noqa: E402


def _load(out_dir, rel):
    with open(os.path.join(out_dir, rel), "rb") as f:
        return f.read()


def verify(out_dir, recompute=True, allow_code_drift=False):
    """Check one weekend run from disk. Timing and identity come from the verified crosswalk, not the lock."""
    checks = []

    def check(cid, ok, detail=""):
        checks.append({"check": cid, "result": "PASS" if ok else "FAIL", "detail": detail})
        return ok

    store = ScorecardStore(os.path.join(out_dir, "store"))
    try:
        store.verify()
        check("V1 store chain and digests", True)
    except Exception as e:  # noqa: BLE001
        check("V1 store chain and digests", False, str(e))
    # V0: the outer receipt must equal the run manifest bound in the store (R418-3).
    man = json.loads(_load(out_dir, "WEEKEND_RUN.json"))
    try:
        inner = json.loads(_load(out_dir, os.path.join("store", "RUN_MANIFEST.json")))
        same = rc.canonical_bytes(inner) == rc.canonical_bytes(man)
    except (OSError, ValueError):
        inner, same = None, False
    check("V0 outer receipt = store run manifest", same, "equal" if same else "WEEKEND_RUN.json differs from store/RUN_MANIFEST.json")
    if inner is not None:
        man = inner  # everything below reads the store-bound manifest only
    oid = man["opportunity_id"]
    lock_bytes = _load(out_dir, os.path.join("store", "locks", f"{oid}.json"))
    lock = json.loads(lock_bytes)
    lock_sha = rc.sha256_bytes(lock_bytes)
    ledger = [json.loads(x) for x in _load(out_dir, os.path.join("store", "LEDGER.jsonl")).splitlines() if x.strip()]
    led_sha = [e["sha256"] for e in ledger if e["kind"] == "locks" and e["opportunity_id"] == oid and e["event"] == "WRITTEN"]
    check("V2 lock digest", lock_sha == man["lock_sha256"] and led_sha == [lock_sha], f"lock {lock_sha[:16]}")
    # V9: the code/config binding re-derived from the recorded file digests and config (R418-3).
    rebound = rc.sha256_bytes(rc.canonical_bytes({"files": man["code_files_sha256"], "config": man["config"]}))
    ok_bind = rebound == man["code_config_binding_sha256"] == lock.get("code_config_sha256")
    now_bind, _ = wp.code_binding(man["config"])
    drift = now_bind != rebound
    check("V9 code/config binding", ok_bind and (allow_code_drift or not drift),
          ("binding re-derived" if ok_bind else "binding differs") + ("; code changed since the run" if drift else
                                                                     "; current code identical"))

    cw, m2r, inputs_sha, firewall, snap, events = wp.history()
    season, rnd = lock["season"], lock["round"]
    plan = wp.plan_weekend(cw[rnd]) if rnd in cw else {"status": "UNKNOWN_ROUND", "timestamps": None}
    if lock["status"] != d2.LOCKED:
        # A MISSED/HOLD/SEALED record is a valid outcome: it must carry reasons and no forecast.
        check("V8 not-locked record is clean", bool(lock.get("reasons")) and "forecasts" not in lock
              and man["final_status"] == lock["status"], f"{lock['status']}: {lock.get('reasons')}")
        if plan.get("timestamps") is not None and lock.get("timestamps") is not None:
            check("V4a timetable recomputed from crosswalk", plan["timestamps"] == lock["timestamps"])
        return finish(checks, lock["status"])

    # V4a: timetable, deadline and cutoff recomputed from the verified crosswalk (not from the lock).
    ts = plan.get("timestamps") or {}
    ok_ts = plan.get("status") == "PLANNED" and ts == lock["timestamps"]
    if ok_ts:
        cutoff, deadline = rc.parse_utc(ts["input_cutoff_utc"]), rc.parse_utc(ts["publish_deadline_utc"])
        earliest = min([rc.parse_utc(ts["quali_type_start_utc"])] + [rc.parse_utc(c["utc"]) for c in ts["fantasy_deadline_candidates"]])
        ok_ts = deadline == earliest - d2.PUBLISH_MARGIN and cutoff == deadline - d2.INPUT_FREEZE_MARGIN
    check("V4a timetable recomputed from crosswalk", ok_ts,
          f"deadline {ts.get('publish_deadline_utc')} cutoff {ts.get('input_cutoff_utc')}" if ok_ts
          else "lock timestamps differ from the crosswalk timetable")
    if not ok_ts:
        return finish(checks, lock["status"])

    frozen_bytes = _load(out_dir, os.path.join("inputs", "FROZEN_INPUTS.json"))
    frozen = json.loads(frozen_bytes)
    check("V5a frozen inputs digest", rc.sha256_bytes(frozen_bytes) == lock["frozen_inputs_sha256"]
          and frozen["timestamps"] == ts and (frozen["season"], frozen["round"]) == (season, rnd))
    layers, selection_sha = rr.challenger_layers()
    expect = {"schedule_inputs_manifest_sha256": inputs_sha, "jolpica_plus_view_sha256": snap.manifest_sha256,
              "challenger_selection_v3_sha256": selection_sha, "code_config_binding_sha256": lock["code_config_sha256"]}
    try:
        wp.verify_frozen(out_dir, frozen, expect)
        check("V5b frozen input files and history digests", True, f"{len(frozen['files'])} files, 3 history digests, binding")
    except rc.IntegrityError as e:
        check("V5b frozen input files and history digests", False, str(e))
    prior = wp.prior_weekends(cw, events, rnd, lock["code_config_sha256"])
    ph = frozen["practice_history"]
    ok_ph = (ph["session_keys"] == prior["session_keys"] and ph["gate_times"] == {str(k): v for k, v in prior["gate_times"].items()}
             and ph["practice_view_manifest_sha256"] == prior["practice_view_manifest_sha256"])
    check("V5c practice history re-derived", ok_ph, f"{len(prior['session_keys'])} earlier sessions")

    # V4d: the captured session set is exactly the planned required set; identity and timing per capture.
    required = {s["session_key"]: s for s in plan["required_practice"] if not s.get("is_cancelled")}
    caps = {c["session_key"]: c for c in lock["captures"]}
    check("V4d session membership", set(caps) == set(required) == set(lock.get("admitted_session_keys") or [])
          and set(frozen["files"]) == set(wp.FROZEN_FILES),
          f"required {sorted(required)} captured {sorted(caps)} admitted {lock.get('admitted_session_keys')}")

    frozen_sessions = {s["session_key"]: s for s in json.loads(_load(out_dir, "inputs/practice_sessions.json"))["sessions"]}
    v3, v4 = [], []
    for key, cap in caps.items():
        raw = {}
        for ep, meta in cap["raw_files"].items():
            b = _load(out_dir, meta["archived_as"])
            raw[ep] = json.loads(b)
            if rc.sha256_bytes(b) != meta["sha256"] or meta["sha256"] != meta["archived_sha256"]:
                v3.append(f"{meta['archived_as']} digest")
        try:
            sess = src.normalise_session(raw["sessions"][0], raw["laps"], raw["stints"], raw["drivers"],
                                         expect_session_key=key, expect_meeting_key=plan["meeting_key"])
        except src.SourceError as e:
            v3.append(f"{key} identity: {e}")
            continue
        if rc.sha256_bytes(rc.canonical_bytes(sess)) != cap["normalised_sha256"]:
            v3.append(f"{key} normalised digest")
        if frozen_sessions.get(key) != sess:
            v3.append(f"{key} frozen session differs from raw capture")
        if key not in required:
            v4.append(f"{key} not a planned session")
            continue
        # Re-run the capture rules against the crosswalk's own session row, not the capture record's copy.
        probs = wp.capture_checks(dict(cap, session=sess), required[key], cutoff, plan["meeting_key"])
        v4 += [f"{key}: {p}" for p in probs]
        if cap.get("scheduled_end_utc") != required[key]["date_end"]:
            v4.append(f"{key} recorded scheduled end {cap.get('scheduled_end_utc')} != crosswalk {required[key]['date_end']}")
        fz = next((x for x in frozen["captures"] if x["session_key"] == key), None)
        if fz is None or fz["normalised_sha256"] != cap["normalised_sha256"] or fz["durable_utc"] != cap["durable_utc"]:
            v4.append(f"{key} frozen capture receipt differs from the lock")
    check("V3 raw captures re-derive the frozen sessions", not v3 and set(frozen_sessions) == set(caps),
          "; ".join(v3) or f"{len(caps)} sessions")
    check("V4b capture identity and timing", not v4, "; ".join(v4) or "identity, C1, C2 and lap evidence pass")
    lock_stage = next(s for s in man["stages"] if s["stage"] == "lock")
    check("V4c lock not after deadline", rc.parse_utc(lock_stage["simulated_lock_utc"]) <= deadline
          and lock_stage.get("sha256") == lock_sha,
          f"simulated lock {lock_stage['simulated_lock_utc']} deadline {ts['publish_deadline_utc']}")

    # V6: entry list identity, field and timing re-checked; roster = forecasts.
    el_bytes = _load(out_dir, "inputs/entry_list.json")
    el = json.loads(el_bytes)
    el_probs = wp.entry_list_check(man["config"]["mode"], el, plan, cw[rnd])
    check("V6a entry list identity", not el_probs and rc.sha256_bytes(el_bytes) == lock.get("entry_list_sha256")
          == frozen["files"]["inputs/entry_list.json"], "; ".join(el_probs) or f"{el['source']['kind']}, {len(el['entries'])} entrants")
    roster = [e["driver_id"] for e in el["entries"]]
    fb, fcx = lock["forecasts"]["baseline"], lock["forecasts"]["challenger"]
    ok = (sorted(roster) == sorted(lock["common_inputs"]["roster"]) == sorted(fb["order"]) == sorted(fcx["order"])
          and set(fb["probs"]) == set(fcx["probs"]) == set(roster))
    check("V6 roster = entry list", ok, f"{len(roster)} entries, source {el['source']['kind']}")

    if recompute:
        # V7: gate re-run on the frozen sessions gives the same admitted set; forecasts recomputed byte-identical.
        sessions = list(frozen_sessions.values())
        fev = wp.ForecastEvent(next(e for e in events if e.season == season and e.round == rnd), el)
        pending = d2.compute_gate(cw[rnd], sessions, {"status": "PENDING", "flags": []}, lock["code_config_sha256"])
        roster_rep = wp.cx.reconcile_roster(fev, d2.admitted_sessions(pending, sessions), frozenset())
        regate = d2.compute_gate(cw[rnd], sessions, roster_rep, lock["code_config_sha256"])
        check("V7a gate re-run", regate["status"] == d2.LOCKED and regate.get("admitted_session_keys") == lock["admitted_session_keys"],
              f"{regate['status']} {regate.get('admitted_session_keys')}")
        _, nb, nc = wp.forecast_from_frozen(out_dir, frozen, events, snap, layers, fb["n_sims"], prior, expect)
        same = rr.jsonable(nb) == fb and rr.jsonable(nc) == fcx
        check("V7 forecasts recomputed from frozen inputs", same, "byte-identical" if same else "differ")
    return finish(checks, lock["status"])


def finish(checks, status):
    return {"schema": "weekend_verify_v1", "all_pass": all(c["result"] == "PASS" for c in checks), "checks": checks,
            "status": status, "locked": status == d2.LOCKED,
            "verified_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--report")
    ap.add_argument("--allow-code-drift", action="store_true",
                    help="for runs made on older code: report, do not fail, when current code differs (V7 still recomputes)")
    a = ap.parse_args(argv)
    rep = verify(a.out, allow_code_drift=a.allow_code_drift)
    if a.report:
        with open(a.report, "w") as f:
            json.dump(rep, f, indent=2, sort_keys=True)
    for c in rep["checks"]:
        print(f"{c['result']:<5} {c['check']}: {c['detail']}")
    if not rep["all_pass"]:
        print("FAILED")
        sys.exit(1)
    print("ALL PASS: locked artifact verified" if rep["locked"] else f"ALL PASS: valid {rep['status']} record (not locked)")
    sys.exit(0 if rep["locked"] else 2)


if __name__ == "__main__":
    main()
