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


def verify(out_dir, recompute=True):
    checks = []

    def check(cid, ok, detail=""):
        checks.append({"check": cid, "result": "PASS" if ok else "FAIL", "detail": detail})
        return ok

    with open(os.path.join(out_dir, "WEEKEND_RUN.json")) as f:
        man = json.load(f)
    store = ScorecardStore(os.path.join(out_dir, "store"))
    try:
        store.verify()
        check("V1 store chain and digests", True)
    except Exception as e:  # noqa: BLE001
        check("V1 store chain and digests", False, str(e))
    oid = man["opportunity_id"]
    with open(os.path.join(out_dir, "store", "locks", f"{oid}.json"), "rb") as f:
        lock_bytes = f.read()
    lock = json.loads(lock_bytes)
    lock_sha = rc.sha256_bytes(lock_bytes)
    with open(os.path.join(out_dir, "store", "LEDGER.jsonl"), "rb") as f:
        ledger = [json.loads(x) for x in f if x.strip()]
    led_sha = [e["sha256"] for e in ledger if e["kind"] == "locks" and e["opportunity_id"] == oid and e["event"] == "WRITTEN"]
    check("V2 lock digest", lock_sha == man["lock_sha256"] and led_sha == [lock_sha], f"lock {lock_sha[:16]}")
    if lock["status"] != d2.LOCKED:
        # A MISSED/HOLD/SEALED record is a valid outcome: it must carry reasons and no forecast.
        check("V8 not-locked record is clean", bool(lock.get("reasons")) and "forecasts" not in lock
              and man["final_status"] == lock["status"], f"{lock['status']}: {lock.get('reasons')}")
        return finish(checks, lock["status"])

    ts = lock["timestamps"]
    cutoff, deadline = rc.parse_utc(ts["input_cutoff_utc"]), rc.parse_utc(ts["publish_deadline_utc"])
    earliest = min([rc.parse_utc(ts["quali_type_start_utc"])] + [rc.parse_utc(c["utc"]) for c in ts["fantasy_deadline_candidates"]])
    check("V4a deadline recomputed", deadline == earliest - d2.PUBLISH_MARGIN and cutoff == deadline - d2.INPUT_FREEZE_MARGIN,
          f"deadline {ts['publish_deadline_utc']} cutoff {ts['input_cutoff_utc']}")

    with open(os.path.join(out_dir, "inputs", "FROZEN_INPUTS.json"), "rb") as f:
        frozen_bytes = f.read()
    frozen = json.loads(frozen_bytes)
    check("V5a frozen inputs digest", rc.sha256_bytes(frozen_bytes) == lock["frozen_inputs_sha256"])
    bad = []
    for rel, sha in frozen["files"].items():
        with open(os.path.join(out_dir, rel), "rb") as f:
            if rc.sha256_bytes(f.read()) != sha:
                bad.append(rel)
    check("V5b frozen input files", not bad, f"mismatch {bad}" if bad else f"{len(frozen['files'])} files")

    with open(os.path.join(out_dir, "inputs", "practice_sessions.json")) as f:
        frozen_sessions = {s["session_key"]: s for s in json.load(f)["sessions"]}
    v3, v4 = [], []
    for cap in lock["captures"]:
        raw = {}
        for ep, meta in cap["raw_files"].items():
            with open(os.path.join(out_dir, meta["archived_as"]), "rb") as f:
                b = f.read()
            raw[ep] = json.loads(b)
            if rc.sha256_bytes(b) != meta["sha256"] or meta["sha256"] != meta["archived_sha256"]:
                v3.append(f"{meta['archived_as']} digest")
        sess = src.normalise_session(raw["sessions"][0], raw["laps"], raw["stints"], raw["drivers"])
        if rc.sha256_bytes(rc.canonical_bytes(sess)) != cap["normalised_sha256"]:
            v3.append(f"{cap['session_key']} normalised digest")
        if frozen_sessions.get(cap["session_key"]) != sess:
            v3.append(f"{cap['session_key']} frozen session differs from raw capture")
        durable, start = src.parse_utc(cap["durable_utc"]), src.parse_utc(cap["capture_utc"])
        last_lap = d2.observed_session_end(sess)
        if not durable < cutoff:
            v4.append(f"{cap['session_key']} durable {cap['durable_utc']} not before cutoff")
        if start < src.parse_utc(cap["scheduled_end_utc"]):
            v4.append(f"{cap['session_key']} capture before scheduled end")
        if last_lap is None or last_lap > start:
            v4.append(f"{cap['session_key']} last lap {rc.iso(last_lap)} not before capture start")
        if last_lap is not None and not last_lap < cutoff:
            v4.append(f"{cap['session_key']} session ended at/after cutoff")
    check("V3 raw captures re-derive the frozen sessions", not v3 and set(frozen_sessions) == {c["session_key"] for c in lock["captures"]},
          "; ".join(v3) or f"{len(lock['captures'])} sessions")
    check("V4b capture timing", not v4, "; ".join(v4) or "all captures durable before cutoff and complete")
    lock_stage = next(s for s in man["stages"] if s["stage"] == "lock")
    check("V4c lock not after deadline", rc.parse_utc(lock_stage["simulated_lock_utc"])
          <= deadline, f"simulated lock {lock_stage['simulated_lock_utc']} deadline {ts['publish_deadline_utc']}")

    with open(os.path.join(out_dir, "inputs", "entry_list.json")) as f:
        el = json.load(f)
    roster = [e["driver_id"] for e in el["entries"]]
    fb, fcx = lock["forecasts"]["baseline"], lock["forecasts"]["challenger"]
    ok = (sorted(roster) == sorted(lock["common_inputs"]["roster"]) == sorted(fb["order"]) == sorted(fcx["order"])
          and set(fb["probs"]) == set(fcx["probs"]) == set(roster))
    check("V6 roster = entry list", ok, f"{len(roster)} entries, source {el['source']['kind']}")

    if recompute:
        cw, m2r, inputs_sha, firewall, snap, events = wp.history()
        layers, _ = rr.challenger_layers()
        prior = wp.prior_weekends(cw, events, frozen["round"], lock["code_config_sha256"])
        _, nb, nc = wp.forecast_from_frozen(out_dir, frozen, events, snap, layers, fb["n_sims"], prior)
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
    a = ap.parse_args(argv)
    rep = verify(a.out)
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
