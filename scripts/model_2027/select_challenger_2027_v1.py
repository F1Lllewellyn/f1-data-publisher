#!/usr/bin/env python3
"""Run the pre-registered layer selection for Challenger_2027_v1 (development data only).

Follows PREREGISTRATION_Challenger_2027_v1.md exactly: layers tested once each in
the fixed order, per gate, against the current model; kept only if the paired
event bootstrap one-sided 95% upper bound of (candidate - current) primary Brier
is below 0. Sealed 2026 rounds 12-23 are refused.

Usage:
  python scripts/model_2027/select_challenger_2027_v1.py --snapshot DIR --practice DIR --out OUT_DIR
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import baseline_2027_grid_v1 as base  # noqa: E402
import challenger_2027_v1 as ch  # noqa: E402
import replay_2027_v1 as rp  # noqa: E402
from model2027_data_v1 import (  # noqa: E402
    AVAILABILITY_ASSUMPTIONS, DEV_ROUNDS, DEV_SEASON, EVIDENCE_CLASS, GATES, Snapshot, check_unsealed)


def run(snapshot_dir, practice_dir, out_dir, rounds=DEV_ROUNDS, n_sims=base.N_SIMS):
    snap = Snapshot(snapshot_dir)
    practice = ch.Practice(practice_dir)
    events = snap.events()
    targets = [e for e in events if e.season == DEV_SEASON and e.round in rounds]
    check_unsealed(targets)  # no token: selection may never see sealed rounds
    os.makedirs(out_dir, exist_ok=True)

    def scores(layers, gate):
        out, fcs = {}, []
        for e in targets:
            if layers:
                fc = ch.forecast(e, gate, events, snap.final_standings, layers, practice, n_sims=n_sims)
            else:
                fc = base.forecast(e, gate, events, snap.final_standings, n_sims=n_sims)
            if fc is None:
                continue
            out[e.round] = rp.score_event(fc["probs"], e, fc["order"])  # fails closed on roster mismatch
            fcs.append(fc)
        return out, fcs

    report = {"gates": {}}
    final_forecasts = []
    for gate in GATES:
        current = []
        cur_scores, cur_fcs = scores(current, gate)
        steps = []
        for layer in ch.LAYER_ORDER:
            cand = current + [layer]
            cand_scores, cand_fcs = scores(cand, gate)
            rounds_ = sorted(cur_scores)
            deltas = [cand_scores[r]["primary_brier"] - cur_scores[r]["primary_brier"] for r in rounds_]
            bs = rp.paired_bootstrap(deltas, base.seed_for("select", gate, layer))
            keep = bs is not None and bs["upper95_one_sided"] < 0
            steps.append({"layer": layer, "tested_against": list(current), "bootstrap": bs, "kept": keep,
                          "current_mean_primary": sum(cur_scores[r]["primary_brier"] for r in rounds_) / len(rounds_),
                          "candidate_mean_primary": sum(cand_scores[r]["primary_brier"] for r in rounds_) / len(rounds_),
                          "per_event_delta": dict(zip(rounds_, deltas)),
                          "gammas_last_event": cand_fcs[-1]["params"].get("gammas") if cand_fcs else None})
            if keep:
                current, cur_scores, cur_fcs = cand, cand_scores, cand_fcs
        report["gates"][gate] = {"n_events": len(cur_scores), "final_layers": current, "steps": steps,
                                 "final_mean_primary": sum(s["primary_brier"] for s in cur_scores.values()) / len(cur_scores)}
        final_forecasts += cur_fcs
    report["meta"] = {"model": ch.MODEL_ID, "status": ch.STATUS, "code_commit": rp.git_sha(),
                      "snapshot_manifest_sha256": snap.manifest_sha256,
                      "snapshot_files_sha256": {k: v["sha256"] for k, v in snap.manifest["files"].items()},
                      "practice_manifest_sha256": practice.manifest_sha256,
                      "practice_files_sha256": practice.files_sha256,
                      "baseline_model": base.MODEL_ID, "layer_order": list(ch.LAYER_ORDER),
                      "rounds": sorted(rounds), "scope": "DEVELOPMENT", "evidence_class": EVIDENCE_CLASS,
                      "availability_assumptions": AVAILABILITY_ASSUMPTIONS, "n_sims": n_sims,
                      "preregistration": "scripts/model_2027/PREREGISTRATION_Challenger_2027_v1.md",
                      "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    with open(os.path.join(out_dir, "challenger_selection_report.json"), "w") as f:
        json.dump(report, f, indent=2, sort_keys=True, default=rp._jsonable)
    with open(os.path.join(out_dir, "challenger_final_forecasts.json"), "w") as f:
        json.dump({"meta": report["meta"], "forecasts": final_forecasts}, f, sort_keys=True, default=rp._jsonable)
    for name in ("challenger_selection_report.json", "challenger_final_forecasts.json"):
        with open(os.path.join(out_dir, name), "rb") as f:
            print(name, hashlib.sha256(f.read()).hexdigest())
    return report


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", required=True)
    ap.add_argument("--practice", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sims", type=int, default=base.N_SIMS)
    a = ap.parse_args(argv)
    rep = run(a.snapshot, a.practice, a.out, n_sims=a.sims)
    for gate, g in rep["gates"].items():
        print(gate, "final:", g["final_layers"], round(g["final_mean_primary"], 4))
        for s in g["steps"]:
            print("   ", s["layer"], "kept" if s["kept"] else "dropped",
                  round(s["bootstrap"]["mean"], 4), round(s["bootstrap"]["upper95_one_sided"], 4))


if __name__ == "__main__":
    main()
