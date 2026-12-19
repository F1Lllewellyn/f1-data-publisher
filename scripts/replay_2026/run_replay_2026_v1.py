#!/usr/bin/env python3
"""Offline 2026 replay at the D2 lock gate (B01-B06 wired together).

EXPERIMENTAL_OFFLINE_NOT_PROMOTED. Development scope only: 2026 rounds 1-11.
Rounds 12-23 appear in the opportunity ledger as SEALED_NOT_RUN (metadata
only); their results, qualifying and practice data are never opened.

Every output is RETROSPECTIVE_RECONSTRUCTION with readiness_demonstrated=false:
no 2026 forecast was computed or published at the time.

Usage:
  python scripts/replay_2026/run_replay_2026_v1.py --out DIR [--sims 10000] [--no-provenance]
  python scripts/replay_2026/run_replay_2026_v1.py --build-view DIR   # one-off, writes a new dated view
"""
import argparse
import datetime as dt
import json
import os
import platform
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import replay_common_v1 as rc  # noqa: E402
import crosswalk_v1 as cx  # noqa: E402
import d2_gate_v1 as d2  # noqa: E402
import firewall_v1 as fw  # noqa: E402
import scoring_contract_v1 as sc  # noqa: E402
from scorecard_store_v1 import ScorecardStore  # noqa: E402

import baseline_2027_grid_v1 as base  # noqa: E402
import challenger_2027_v1 as ch  # noqa: E402
import replay_2027_v1 as rp  # noqa: E402
from model2027_data_v1 import Snapshot  # noqa: E402

REPO = rc.REPO
JOLPICA = os.path.join(REPO, "data/model_2027/snapshots/jolpica_2026-12-17")
PRACTICE = os.path.join(REPO, "data/model_2027/snapshots/openf1_practice_2026-12-17")
INPUTS = os.path.join(REPO, "data/replay_2026/inputs_2026-12-18")
VIEW = os.path.join(REPO, "data/replay_2026/dev_view_2026-12-19")
SELECTION_V3 = os.path.join(REPO, "data/model_2027/runs/2026-12-17_challenger_selection_dev_r1-11_v3/challenger_selection_report.json")
CODE_FILES = sorted(
    [os.path.join(REPO, "scripts/replay_2026", f) for f in os.listdir(os.path.join(REPO, "scripts/replay_2026")) if f.endswith(".py")]
    + [os.path.join(REPO, "scripts/model_2027", f) for f in os.listdir(os.path.join(REPO, "scripts/model_2027")) if f.endswith(".py")])


def git_sha():
    try:
        return subprocess.check_output(["git", "-C", REPO, "rev-parse", "HEAD"], text=True).strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def jsonable(o):
    return json.loads(json.dumps(o, default=rp._jsonable))


def load_crosswalk():
    files, inputs_sha = rc.load_manifested_dir(INPUTS)
    sched = Snapshot(JOLPICA).load("schedule_2026.json")  # pre-season schedule metadata, hash-checked
    cw, meta = cx.build_crosswalk(sched, json.loads(files["of2026.json"]), cx.load_official_rows(files["lock_timing_2026_2027.csv"]))
    m2r = {v["openf1"]["meeting_key"]: r for r, v in cw.items() if v["identity_status"] == "OK" and v.get("openf1")}
    return cw, meta, m2r, inputs_sha


def code_binding(config):
    files = {os.path.relpath(p, REPO): rc.sha256_file(p) for p in CODE_FILES}
    return rc.sha256_bytes(rc.canonical_bytes({"files": files, "config": config})), files


def challenger_layers():
    with open(SELECTION_V3) as f:
        rep = json.load(f)
    return rep["gates"]["post_fp3"]["final_layers"], rc.sha256_file(SELECTION_V3)


def run(out_dir, n_sims=base.N_SIMS, with_provenance=True):
    t0, cpu0 = time.perf_counter(), time.process_time()
    if os.path.exists(out_dir) and os.listdir(out_dir):
        raise SystemExit(f"{out_dir} exists and is not empty: runs are never overwritten")
    os.makedirs(out_dir, exist_ok=True)
    cw, cw_meta, m2r, inputs_sha = load_crosswalk()
    firewall = fw.Firewall(m2r)
    snap = fw.DevViewSnapshot(JOLPICA, os.path.join(VIEW, "jolpica"))
    events = snap.events()
    firewall.guard_events([e for e in events if e.season == rc.DEV_SEASON], "event construction")
    ev_by_round = {e.round: e for e in events if e.season == rc.DEV_SEASON}
    sessions, practice_view_sha = fw.load_practice_view(VIEW)
    by_meeting = {}
    for s in sessions:
        firewall.guard_meeting(s["meeting_key"], "practice retrieval")
        by_meeting.setdefault(s["meeting_key"], []).append(s)
    layers, selection_sha = challenger_layers()
    config = {"gate": d2.GATE_ID, "rule": d2.RULE_ID, "n_sims": n_sims, "baseline": base.MODEL_ID,
              "challenger": ch.MODEL_ID, "challenger_layers": layers,
              "challenger_layers_source": "v3 post_fp3 selection report (carried, NOT re-selected at lock_d2)",
              "seeds": "baseline_2027_grid_v1.seed_for(model, layers, season, round, gate)"}
    binding, code_files = code_binding(config)

    # ---- B01/B03: gate ledger for all 23 rounds
    records, rosters = [], {}
    prior_numbers = set()
    for rnd in sorted(cw):
        c = cw[rnd]
        if rc.is_sealed(rc.DEV_SEASON, rnd):
            records.append(d2.compute_gate(c))
            continue
        mk = (c.get("openf1") or {}).get("meeting_key")
        ps = by_meeting.get(mk, [])
        pending = d2.compute_gate(c, ps, {"status": "PENDING", "flags": []}, binding)
        adm = d2.admitted_sessions(pending, ps)
        ev = ev_by_round.get(rnd)
        roster = cx.reconcile_roster(ev, adm, frozenset(prior_numbers)) if ev else None
        rosters[rnd] = roster
        rec = d2.compute_gate(c, ps, roster, binding)
        if rec["status"] == d2.LOCKED:
            d2.assert_inputs_before_cutoff(rec, [(f"session {r['session_key']}", rc.parse_utc(r["observed_end_utc"]))
                                                 for r in rec["sessions"] if r.get("admitted")])
            ev.gate_times[d2.GATE_ID] = rc.parse_utc(rec["timestamps"]["input_cutoff_utc"])
        records.append(rec)
        if ev:
            prior_numbers |= {x.number for x in ev.entrants}

    # ---- challenger practice: only sessions admitted by the gate of their own round
    practice = ch.Practice(os.path.join(VIEW, "openf1_practice"))
    admitted_keys = {k for r in records for k in r.get("admitted_session_keys", [])}
    practice.sessions = [s for s in practice.sessions if s["session_key"] in admitted_keys]

    # ---- forecasts, contract checks, scores
    store = ScorecardStore(os.path.join(out_dir, "store"))
    rows, opps = [], []

    def equal_chances(ev):
        # Q3 hybrid: a race a model did not lock is scored as equal chances for every entrant.
        order = sorted(x.driver for x in ev.entrants)
        return sc.score(rp.floor_uniform(order), ev, order)

    for rec in records:
        if rec["status"] != d2.LOCKED:
            store.put_lock(rec)
            if rec["round"] in rc.DEV_ROUNDS and rec["status"] != d2.SEALED and rec["round"] in ev_by_round:
                opps.append({"opportunity_id": rec["opportunity_id"], "status": rec["status"], "scores": {},
                             "equal_chances": equal_chances(ev_by_round[rec["round"]])})
            elif rec["round"] in rc.DEV_ROUNDS and rec["status"] != d2.SEALED:
                opps.append({"opportunity_id": rec["opportunity_id"], "status": rec["status"], "scores": {}, "equal_chances": None})
            continue
        ev = ev_by_round[rec["round"]]
        cut = ev.gate_times[d2.GATE_ID]
        fb = base.forecast(ev, d2.GATE_ID, events, snap.final_standings, n_sims=n_sims)
        fcx = ch.forecast(ev, d2.GATE_ID, events, snap.final_standings, layers, practice, n_sims=n_sims)
        roster = [x.driver for x in ev.entrants]
        problems = d2.check_entry_list(fb["order"], roster) + d2.check_entry_list(fcx["order"], roster)
        rec = d2.apply_entry_list_check(rec, sorted(set(problems)))
        if rec["status"] != d2.LOCKED:  # one lock per stage: a failed check is MISSED, never re-locked
            store.put_lock(rec)
            opps.append({"opportunity_id": rec["opportunity_id"], "status": rec["status"], "scores": {},
                         "equal_chances": equal_chances(ev)})
            continue
        for name, fc in (("baseline", fb), ("challenger", fcx)):
            lr = fc["params"]["latest_result_used_utc"]
            if lr is not None and lr >= cut:
                raise RuntimeError(f"leakage: {rec['opportunity_id']} {name} used a result available {lr}")
            firewall.guard_feature_window([tuple(k) for k in fc["params"]["train_events_dynamic"]], f"{name} fit history")
            firewall.guard_feature_window([tuple(k) for k in fc["params"].get("train_events_layers", [])], f"{name} layer fit")
            sc.assert_valid(fc["probs"], roster)
        if fb["order"] != fcx["order"]:
            raise RuntimeError(f"{rec['opportunity_id']}: baseline and challenger gate orders differ")
        lock = dict(rec, forecasts={"baseline": jsonable(fb), "challenger": jsonable(fcx)},
                    common_inputs={"roster": roster, "gate_order": fb["order"], "input_binding_sha256": binding})
        lock_sha = store.put_lock(lock)
        srow = {"season": ev.season, "round": ev.round, "gate": d2.GATE_ID, "sprint": ev.sprint,
                "roster": roster, "gate_order": fb["order"], "input_binding_sha256": binding, "lock_sha256": lock_sha,
                "baseline": sc.score(fb["probs"], ev, fb["order"]),
                "challenger": sc.score(fcx["probs"], ev, fcx["order"]),
                "floor_uniform": sc.score(rp.floor_uniform(fb["order"]), ev, fb["order"]),
                "floor_order": sc.score(rp.floor_order(fb["order"]), ev, fb["order"]),
                "mc_max_se": {"baseline": sc.mc_summary(fb["probs"], n_sims), "challenger": sc.mc_summary(fcx["probs"], n_sims)}}
        store.put_score(rec["opportunity_id"], srow)
        rows.append(srow)
        opps.append({"opportunity_id": rec["opportunity_id"], "status": rec["status"],
                     "scores": {"baseline": srow["baseline"], "challenger": srow["challenger"]},
                     "equal_chances": equal_chances(ev)})
    common = sc.common_opportunity_check([dict(r, gate=r["gate"]) for r in rows], [dict(r) for r in rows])

    # ---- summary
    led = d2.ledger_summary(records, rc.DEV_ROUNDS)
    summ = {"ledger": led, "n_scored": len(rows), "common_opportunity_problems": common,
            "hybrid": sc.hybrid_scorecard(opps, ["baseline", "challenger"]),
            "note": "Q3 hybrid (Matt 2026-12-19): 'hybrid' headline counts every development opportunity, a MISSED/HOLD "
                    "one scored as equal chances; it is the promotion number. The per-model means below are locked-only "
                    "and are reported beside it with coverage."}
    if rows:
        for m in ("baseline", "challenger", "floor_uniform", "floor_order"):
            summ[m] = {k: sum(r[m][k] for r in rows) / len(rows) for k in rows[0][m] if k != "n_drivers"}
        summ["challenger_minus_baseline"] = sc.paired_delta(rows, "challenger", "baseline", base.seed_for("boot", "lock_d2", "cmb"))
        summ["baseline_minus_floor_order"] = sc.paired_delta(rows, "baseline", "floor_order", base.seed_for("boot", "lock_d2", "bfo"))
        summ["baseline_minus_floor_uniform"] = sc.paired_delta(rows, "baseline", "floor_uniform", base.seed_for("boot", "lock_d2", "bfu"))
        for kind in ("normal", "sprint"):
            sub = [r for r in rows if r["sprint"] == (kind == "sprint")]
            if sub:
                summ[f"{kind}_weekends"] = {"n": len(sub), **{m: sum(r[m]["primary_brier"] for r in sub) / len(sub)
                                                             for m in ("baseline", "challenger", "floor_order")}}
    summ["labels"] = {"scope": "DEVELOPMENT_R1-11", "evidence_class": rc.EVIDENCE_CLASS, "readiness_demonstrated": False,
                      "confirmatory": False, "status": rc.STATUS,
                      "caveat": "in-sample development: v3 layers were selected on these rounds at post_fp3; not evidence of improvement"}

    # ---- side artifacts
    def dump(name, obj):
        with open(os.path.join(out_dir, name), "w") as f:
            json.dump(obj, f, indent=2, sort_keys=True, default=str)
    dump("crosswalk_2026.json", {"rounds": cw, "meta": cw_meta})
    dump("d2_opportunity_ledger.json", {"records": [{k: v for k, v in r.items() if k != "forecasts"} for r in records],
                                         "summary": led})
    dump("roster_reconciliation_r1-11.json", rosters)
    dump("scorecard_summary.json", summ)
    dump("firewall_log.json", {"log": firewall.log, "allowed": sum(x["allowed"] for x in firewall.log),
                               "refused": sum(not x["allowed"] for x in firewall.log)})
    dump("loader_trace.json", fw.trace_loaders(CODE_FILES))
    prov = None
    if with_provenance:
        import provenance_manifest_v1 as pm
        cut = {r["round"]: rc.parse_utc(r["timestamps"]["input_cutoff_utc"]) for r in records if r.get("timestamps")}
        tt = {r: [x for x in (c.get("openf1") or {}).get("sessions", [])] for r, c in cw.items()}
        res = pm.build(REPO, "HEAD", m2r, cut, tt)
        pm.write_outputs(res, os.path.join(out_dir, "provenance"))
        prov = res["summary"]
    verify = store.verify()
    t1, cpu1 = time.perf_counter(), time.process_time()
    try:
        import resource
        peak_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except Exception:  # noqa: BLE001
        peak_kb = None
    manifest = {"schema": "replay2026_run_manifest_v1", "code_commit": git_sha(), "code_files_sha256": code_files,
                "code_config_binding_sha256": binding, "config": config,
                "inputs": {"schedule_inputs_manifest_sha256": inputs_sha, "jolpica_manifest_plus_view_sha256": snap.manifest_sha256,
                           "practice_view_manifest_sha256": practice_view_sha, "challenger_selection_v3_sha256": selection_sha},
                "environment": {"python": sys.version.split()[0], "platform": platform.platform()},
                "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "computation_note": "computation time recorded here only; lock bytes carry none, so re-runs are byte-identical",
                "profile": {"elapsed_s": round(t1 - t0, 2), "cpu_s": round(cpu1 - cpu0, 2), "peak_rss_kb": peak_kb},
                "store_verify": verify, "provenance_summary": prov}
    store.write_run_manifest(manifest)
    store.verify()
    return summ, manifest


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--sims", type=int, default=base.N_SIMS)
    ap.add_argument("--no-provenance", action="store_true")
    ap.add_argument("--build-view")
    a = ap.parse_args(argv)
    if a.build_view:
        _, _, m2r, _ = load_crosswalk()
        jm, pm_ = fw.build_dev_view(JOLPICA, PRACTICE, a.build_view, m2r, rc.DEV_ROUNDS)
        print(json.dumps({"jolpica": jm["lineage"], "practice": pm_["lineage"]}, indent=1, default=str))
        return
    summ, man = run(a.out, a.sims, not a.no_provenance)
    print(json.dumps({k: summ.get(k) for k in ("ledger", "n_scored", "baseline", "challenger", "challenger_minus_baseline")},
                     indent=1, default=str))
    print("profile", man["profile"])


if __name__ == "__main__":
    main()
