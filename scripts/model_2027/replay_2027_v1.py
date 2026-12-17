#!/usr/bin/env python3
"""As-of replay and scorecard for the 2027 offline models (experimental).

Default scope: 2026 development rounds 1-11, every gate, scored separately.
The sealed block (2026 rounds 12-23) is refused unless the exact one-shot
token is passed; per Matt's 2026-12-17 decision that run is a DIAGNOSTIC only.

Metrics (rev 1 P4/P5):
  primary   = event mean of the per-driver summed Brier score over win/top3/top10
  secondary = log loss per target (probabilities clipped at 1e-6), MAE of the
              expected finishing position
  floors    = uniform (k/N) and pure gate order (1 for the first k, else 0)
  paired event-level bootstrap, 10,000 resamples, gates never pooled.

Usage:
  python scripts/model_2027/replay_2027_v1.py --snapshot DIR --out OUT_DIR [--rounds 1-11]
"""
import argparse
import datetime as dt
import hashlib
import json
import math
import os
import random
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import baseline_2027_grid_v1 as base  # noqa: E402
from model2027_data_v1 import (  # noqa: E402
    AVAILABILITY_ASSUMPTIONS, DEV_SEASON, EVIDENCE_CLASS, GATES, RosterMismatchError, Snapshot,
    check_unsealed, claim_sealed_diagnostic)

TARGETS = (("win", 1), ("top3", 3), ("top10", 10))
EPS = 1e-6
N_BOOT = 10_000


def outcomes(event):
    return {x.driver: x.position for x in event.entrants}


def classified_outcomes(event):
    """DR-2026-12-17-013: only classified finishers can be a hit."""
    return {x.driver: x.classified for x in event.entrants}


def validate_roster(order, probs, event):
    """Fail closed unless the forecast covers exactly the event roster, once each."""
    roster = [x.driver for x in event.entrants]
    problems = []
    if len(set(roster)) != len(roster):
        problems.append("duplicate driver in result roster")
    if order is not None and len(set(order)) != len(order):
        problems.append("duplicate driver in forecast order")
    missing = sorted(set(roster) - set(probs))
    extra = sorted(set(probs) - set(roster))
    if missing:
        problems.append(f"missing from forecast: {missing}")
    if extra:
        problems.append(f"not in roster: {extra}")
    if problems:
        raise RosterMismatchError(f"{event}: " + "; ".join(problems))


def score_event(probs, event, order=None):
    validate_roster(order, probs, event)
    pos = outcomes(event)
    cls = classified_outcomes(event)
    drivers = list(probs)
    n = len(drivers)
    brier_sum = 0.0
    ll = {t: 0.0 for t, _ in TARGETS}
    mae = 0.0
    for d in drivers:
        p = probs[d]
        for t, k in TARGETS:
            y = 1.0 if (cls[d] and pos[d] <= k) else 0.0
            q = p[f"p_{t}"]
            brier_sum += (q - y) ** 2
            qc = min(max(q, EPS), 1 - EPS)
            ll[t] += -(y * math.log(qc) + (1 - y) * math.log(1 - qc))
        mae += abs(p["exp_pos"] - pos[d])
    return {"primary_brier": brier_sum / n, **{f"logloss_{t}": v / n for t, v in ll.items()},
            "mae_pos": mae / n, "n_drivers": n}


def floor_uniform(order):
    n = len(order)
    return {d: {"p_win": 1 / n, "p_top3": 3 / n, "p_top10": 10 / n, "exp_pos": (n + 1) / 2} for d in order}


def floor_order(order):
    return {d: {"p_win": float(i < 1), "p_top3": float(i < 3), "p_top10": float(i < 10), "exp_pos": i + 1.0}
            for i, d in enumerate(order)}


def coherence(probs):
    return {t: round(sum(p[f"p_{t}"] for p in probs.values()), 9) for t, _ in TARGETS}


def paired_bootstrap(deltas, seed, n_boot=N_BOOT):
    """One-sided 95% upper bound and 90% interval of the mean paired event delta."""
    if not deltas:
        return None
    rng = random.Random(seed)
    k = len(deltas)
    means = sorted(sum(deltas[rng.randrange(k)] for _ in range(k)) / k for _ in range(n_boot))
    return {"mean": sum(deltas) / k, "n_events": k, "upper95_one_sided": means[int(0.95 * n_boot) - 1],
            "ci90": [means[int(0.05 * n_boot)], means[int(0.95 * n_boot) - 1]]}


def git_sha():
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True,
                                       cwd=os.path.dirname(os.path.abspath(__file__))).strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def _jsonable(o):
    if isinstance(o, dt.datetime):
        return o.isoformat()
    if isinstance(o, tuple):
        return list(o)
    raise TypeError(type(o))


def run(snapshot_dir, rounds, out_dir, unseal_token=None, n_sims=base.N_SIMS, diag_dir=None):
    snap = Snapshot(snapshot_dir)
    events = snap.events()
    targets = [e for e in events if e.season == DEV_SEASON and e.round in rounds]
    sealed = check_unsealed(targets, unseal_token)
    scope = "SEALED_DIAGNOSTIC_POST_SELECTION_CONTAMINATED" if sealed else "DEVELOPMENT"
    binding = {"model": base.MODEL_ID, "code_commit": git_sha(), "snapshot_manifest_sha256": snap.manifest_sha256,
               "rounds": sorted(rounds), "n_sims": n_sims}
    receipt = None
    if sealed:
        if os.path.exists(out_dir):
            raise RuntimeError(f"sealed diagnostic output dir already exists, refusing to overwrite: {out_dir}")
        receipt = claim_sealed_diagnostic(binding, diag_dir)
    os.makedirs(out_dir, exist_ok=True)
    rows, forecasts = [], []
    for e in targets:
        for gate in GATES:
            fc = base.forecast(e, gate, events, snap.final_standings, n_sims=n_sims)
            if fc is None:
                rows.append({"season": e.season, "round": e.round, "circuit": e.circuit, "gate": gate,
                             "applicable": False})
                continue
            # Leakage check, fail closed: no training result may post-date the gate.
            latest = fc["params"]["latest_result_used_utc"]
            if latest is not None and latest > e.gate_times[gate]:
                raise RuntimeError(f"leakage: {e} {gate} used a result available at {latest}")
            forecasts.append(fc)
            row = {"season": e.season, "round": e.round, "circuit": e.circuit, "gate": gate, "applicable": True,
                   "sprint": e.sprint, "beta": fc["params"]["beta"], "p_dnf": fc["params"]["p_dnf"],
                   "coherence": coherence(fc["probs"])}
            try:
                row["baseline"] = score_event(fc["probs"], e, fc["order"])
                row["floor_uniform"] = score_event(floor_uniform(fc["order"]), e, fc["order"])
                row["floor_order"] = score_event(floor_order(fc["order"]), e, fc["order"])
            except RosterMismatchError as err:
                # Counted as a failed opportunity, never silently dropped or partially scored.
                row = {k: row[k] for k in ("season", "round", "circuit", "gate")}
                row.update(applicable=True, failed=True, failure=str(err))
            rows.append(row)
    summary = {}
    for gate in GATES:
        opp = [r for r in rows if r["gate"] == gate and r["applicable"]]
        gr = [r for r in opp if not r.get("failed")]
        if not opp:
            continue
        s = {"n_opportunities": len(opp), "n_failed": len(opp) - len(gr), "n_events": len(gr),
             "failures": [r["failure"] for r in opp if r.get("failed")]}
        if not gr:
            summary[gate] = s
            continue
        for m in ("baseline", "floor_uniform", "floor_order"):
            s[m] = {k: sum(r[m][k] for r in gr) / len(gr) for k in gr[0][m] if k != "n_drivers"}
        for floor in ("floor_uniform", "floor_order"):
            deltas = [r["baseline"]["primary_brier"] - r[floor]["primary_brier"] for r in gr]
            s[f"baseline_minus_{floor}"] = paired_bootstrap(deltas, base.seed_for("boot", gate, floor))
        summary[gate] = s
    meta = {"model": base.MODEL_ID, "engine_lane": base.ENGINE_LANE, "status": base.STATUS,
            "code_commit": binding["code_commit"], "snapshot_manifest_sha256": snap.manifest_sha256,
            "snapshot_files_sha256": {k: v["sha256"] for k, v in snap.manifest["files"].items()},
            "snapshot_dir": os.path.basename(os.path.normpath(snapshot_dir)),
            "rounds": sorted(rounds), "season": DEV_SEASON, "n_sims": n_sims,
            "scope": scope, "evidence_class": EVIDENCE_CLASS,
            "availability_assumptions": AVAILABILITY_ASSUMPTIONS,
            "gate_definitions": {"pre_weekend": "FP1 start", "post_fp3": "FP3 start + 1 h (none on sprint weekends)",
                                 "post_qualifying": "race start - 30 min"},
            "sealed_receipt": receipt,
            "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    report = {"meta": meta, "summary": summary, "events": rows}
    with open(os.path.join(out_dir, "baseline_replay_scorecard.json"), "w") as f:
        json.dump(report, f, indent=2, sort_keys=True, default=_jsonable)
    with open(os.path.join(out_dir, "baseline_replay_forecasts.json"), "w") as f:
        json.dump({"meta": meta, "forecasts": forecasts}, f, sort_keys=True, default=_jsonable)
    for name in ("baseline_replay_scorecard.json", "baseline_replay_forecasts.json"):
        with open(os.path.join(out_dir, name), "rb") as f:
            print(name, hashlib.sha256(f.read()).hexdigest())
    return report


def _parse_rounds(s):
    lo, _, hi = s.partition("-")
    return tuple(range(int(lo), int(hi or lo) + 1))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--rounds", default="1-11")
    ap.add_argument("--unseal-token", default=None)
    ap.add_argument("--sims", type=int, default=base.N_SIMS)
    a = ap.parse_args(argv)
    rep = run(a.snapshot, _parse_rounds(a.rounds), a.out, a.unseal_token, a.sims)
    for gate, s in rep["summary"].items():
        print(gate, json.dumps({k: (round(v["primary_brier"], 4) if isinstance(v, dict) and "primary_brier" in v else v)
                                for k, v in s.items() if not k.startswith("baseline_minus")}))


if __name__ == "__main__":
    main()
