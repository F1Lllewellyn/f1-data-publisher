"""Challenger_2027_v1: baseline plus pre-registered layers (experimental, offline).

See PREREGISTRATION_Challenger_2027_v1.md for every definition used here.
Not stable, not promoted, never wired to live publishing.
"""
import hashlib
import json
import math
import os
import random
import statistics

import baseline_2027_grid_v1 as base
from model2027_data_v1 import assert_no_sealed, available_before, quali_history_before

MODEL_ID = "Challenger_2027_v1"
ENGINE_LANE = "challenger_2027"
STATUS = "EXPERIMENTAL_OFFLINE_NOT_PROMOTED"
LAYER_ORDER = ("team_pace", "pu_reliability", "teammate_gap", "track_affinity")
GAMMA_PRIOR_SD = 1.0
GAMMA_BOUNDS = (-5.0, 5.0)
ROLLING_QUALI_N = 5
PU_PRIOR_OPPORTUNITIES = 22.0
TEAMMATE_K = 5.0
AFFINITY_K = 3.0
DYNAMIC_SEASON = 2026
LONGRUN_MIN_TEAMS = 8   # amendment 1
LONGRUN_CAP_PCT = 5.0   # amendment 1

PU_FAMILY = {
    "mercedes": "mercedes", "mclaren": "mercedes", "williams": "mercedes", "alpine": "mercedes",
    "ferrari": "ferrari", "haas": "ferrari", "cadillac": "ferrari",
    "aston_martin": "honda",
    "red_bull": "rbpt_ford", "rb": "rbpt_ford",
    "audi": "audi",
}
TRACK_TYPE = {}
for _t, _cs in {
    "street": "albert_park baku jeddah madring marina_bay miami monaco vegas villeneuve",
    "high_speed": "americas losail monza red_bull_ring silverstone spa suzuka",
    "technical": "bahrain catalunya hungaroring imola interlagos rodriguez ricard sepang shanghai yas_marina zandvoort",
}.items():
    for _c in _cs.split():
        TRACK_TYPE[_c] = _t


# ------------------------------------------------------------- practice data
class Practice:
    """Frozen OpenF1 practice snapshot, hash-checked, mapped to Jolpica events."""

    def __init__(self, path):
        with open(os.path.join(path, "OPENF1_MANIFEST.json"), "rb") as f:
            raw_man = f.read()
        man = json.loads(raw_man)
        self.manifest_sha256 = hashlib.sha256(raw_man).hexdigest()
        self.files_sha256 = {k: v["sha256"] for k, v in man["files"].items()}
        self.sessions = []
        for name, meta in man["files"].items():
            with open(os.path.join(path, name), "rb") as f:
                raw = f.read()
            if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
                raise RuntimeError(f"{name}: sha256 mismatch with OPENF1_MANIFEST.json")
            self.sessions += json.loads(raw)["sessions"]
        self._cache = {}

    def for_event(self, event, gate_time):
        """Long-run deficit % per constructor from practice sessions that ended before gate_time."""
        from model2027_data_v1 import _dt  # noqa: F401  (same parser family)
        import datetime as dt
        lo = event.race_time - dt.timedelta(days=4)
        code_to_team = {}
        for x in event.entrants:
            code_to_team[x.number] = x.constructor
        per_session = []
        for s in self.sessions:
            start = dt.datetime.fromisoformat(s["date_start"])
            end = dt.datetime.fromisoformat(s["date_end"]) if s.get("date_end") else start + dt.timedelta(hours=1)
            if not (lo <= start <= event.race_time) or end > gate_time:
                continue
            if s.get("session_name") == "Practice 3":  # amendment 1: FP3 is qualifying preparation
                continue
            team_val = {}
            for drv, val in self._driver_longruns(s).items():
                team = code_to_team.get(drv)
                if team:
                    team_val[team] = min(val, team_val.get(team, float("inf")))
            if len(team_val) >= LONGRUN_MIN_TEAMS:
                best = min(team_val.values())
                per_session.append({t: min((v / best - 1) * 100, LONGRUN_CAP_PCT) for t, v in team_val.items()})
        out = {}
        for d in per_session:
            for t, v in d.items():
                out.setdefault(t, []).append(v)
        return {t: sum(v) / len(v) for t, v in out.items()}

    def _driver_longruns(self, s):
        key = s["session_key"]
        if key in self._cache:
            return self._cache[key]
        laps = {}
        for lap in s["laps"]:
            if lap.get("lap_duration"):
                laps[(lap["driver_number"], lap["lap_number"])] = lap
        vals = {}
        for st in s["stints"]:
            d, a, b = st["driver_number"], st.get("lap_start"), st.get("lap_end")
            if a is None or b is None:
                continue
            run = []
            for n in range(a, b):  # drop the stint's last lap (in-lap)
                lap = laps.get((d, n))
                if lap and not lap.get("is_pit_out_lap"):
                    run.append(lap["lap_duration"])
            if len(run) < 5:
                continue
            med = statistics.median(run)
            run = [x for x in run if x <= 1.07 * med]
            if len(run) >= 5:
                vals.setdefault(d, []).extend(run)
        res = {d: statistics.median(v) for d, v in vals.items()}
        self._cache[key] = res
        return res


# ------------------------------------------------------------------ features
def _team_quali_deficit(event):
    if not event.quali:
        return {}
    best = min(event.quali.values())
    team = {}
    for x in event.entrants:
        t = event.quali.get(x.driver)
        if t:
            team[x.constructor] = min(t, team.get(x.constructor, float("inf")))
    return {c: (v / best - 1) * 100 for c, v in team.items()}


def _prior_2026(event, all_events, gate_time, use_quali_time=True):
    evs = [e for e in all_events if e.season == DYNAMIC_SEASON]
    out = quali_history_before(evs, gate_time, event.race_time) if use_quali_time else \
        [e for e in available_before(evs, gate_time) if e.race_time < event.race_time]
    assert_no_sealed(out, "challenger feature history")
    return out


def feat_team_pace(event, gate, all_events, practice):
    gt = event.gate_times[gate]
    comps = {}
    prior = _prior_2026(event, all_events, gt)[-ROLLING_QUALI_N:]
    roll = {}
    for e in prior:
        for c, v in _team_quali_deficit(e).items():
            roll.setdefault(c, []).append(v)
    comps["rolling_quali"] = {c: sum(v) / len(v) for c, v in roll.items()}
    # lock_d2 (DR-2026-12-18-LOCK-D2, replay addendum 16mffBnyzX-FUvi2gNfAnPDU66sALdUNe) replaces post_fp3
    # as the scored practice-data gate; existing gates behave exactly as before.
    if gate in ("post_fp3", "lock_d2", "post_qualifying") and practice is not None:
        comps["weekend_longrun"] = practice.for_event(event, gt)
    if gate == "post_qualifying" and event.quali_available_at <= gt:
        comps["weekend_quali"] = _team_quali_deficit(event)
    out = {}
    for x in event.entrants:
        vals = [c[x.constructor] for c in comps.values() if x.constructor in c]
        out[x.driver] = -(sum(vals) / len(vals)) if vals else 0.0
    return out


def feat_teammate_gap(event, gate, all_events):
    gt = event.gate_times[gate]
    prior = _prior_2026(event, all_events, gt)
    gaps = {}
    for e in prior:
        by_team = {}
        for x in e.entrants:
            if x.driver in e.quali:
                by_team.setdefault(x.constructor, []).append(x.driver)
        for team, ds in by_team.items():
            if len(ds) != 2:
                continue
            a, b = ds
            g = (e.quali[a] / e.quali[b] - 1) * 100
            gaps.setdefault((a, team), []).append(g)
            gaps.setdefault((b, team), []).append(-g)
    out = {}
    for x in event.entrants:
        v = gaps.get((x.driver, x.constructor), [])
        n = len(v)
        out[x.driver] = -(sum(v) / n) * (n / (n + TEAMMATE_K)) if n else 0.0
    return out


def feat_track_affinity(event, gate, all_events):
    gt = event.gate_times[gate]
    ttype = TRACK_TYPE.get(event.circuit)
    prior = _prior_2026(event, all_events, gt)
    allv, typv = {}, {}
    for e in prior:
        for c, v in _team_quali_deficit(e).items():
            allv.setdefault(c, []).append(v)
            if TRACK_TYPE.get(e.circuit) == ttype:
                typv.setdefault(c, []).append(v)
    out = {}
    for x in event.entrants:
        c = x.constructor
        tv = typv.get(c, [])
        if not tv or ttype is None:
            out[x.driver] = 0.0
            continue
        n = len(tv)
        resid = sum(tv) / n - sum(allv[c]) / len(allv[c])
        out[x.driver] = -resid * (n / (n + AFFINITY_K))
    return out


def pu_dnf(event, gate, all_events, p_field):
    gt = event.gate_times[gate]
    prior = [e for e in available_before(all_events, gt) if e.season == DYNAMIC_SEASON]
    assert_no_sealed(prior, "PU reliability history")
    # DR-2026-12-17-017 (C4-A): opportunities are eligible entrants incl. DNS.
    opps, dnfs = {}, {}
    for e in prior:
        for x in e.entrants:
            fam = PU_FAMILY.get(x.constructor, x.constructor)
            opps[fam] = opps.get(fam, 0) + 1
            dnfs[fam] = dnfs.get(fam, 0) + (not x.classified)
    out = {}
    for x in event.entrants:
        fam = PU_FAMILY.get(x.constructor, x.constructor)
        out[x.driver] = (PU_PRIOR_OPPORTUNITIES * p_field + dnfs.get(fam, 0)) / (PU_PRIOR_OPPORTUNITIES + opps.get(fam, 0))
    return out


UTILITY_LAYERS = ("team_pace", "teammate_gap", "track_affinity")


def features(event, gate, all_events, layers, practice):
    f = {}
    if "team_pace" in layers:
        f["team_pace"] = feat_team_pace(event, gate, all_events, practice)
    if "teammate_gap" in layers:
        f["teammate_gap"] = feat_teammate_gap(event, gate, all_events)
    if "track_affinity" in layers:
        f["track_affinity"] = feat_track_affinity(event, gate, all_events)
    return f


# ------------------------------------------------------------------- fitting
def _event_ll(beta, gammas, names, order, feats, event):
    rank = {d: i for i, d in enumerate(order)}
    fin = [x.driver for x in sorted((x for x in event.entrants if x.classified), key=lambda x: x.position)]
    u = []
    for d in fin:
        v = -beta * math.log(rank[d] + 1)
        for g, nm in zip(gammas, names):
            v += g * feats[nm].get(d, 0.0)
        u.append(v)
    ll, tail = 0.0, 0.0
    tails = []
    for v in reversed(u):
        tail += math.exp(v)
        tails.append(tail)
    tails.reverse()
    for j, v in enumerate(u):
        ll += v - math.log(tails[j])
    return ll


def _golden(f, lo, hi, it=40):
    g = (math.sqrt(5) - 1) / 2
    c, d = hi - g * (hi - lo), lo + g * (hi - lo)
    fc, fd = f(c), f(d)
    for _ in range(it):
        if fc > fd:
            hi, d, fd = d, c, fc
            c = hi - g * (hi - lo)
            fc = f(c)
        else:
            lo, c, fc = c, d, fd
            d = lo + g * (hi - lo)
            fd = f(d)
    return (lo + hi) / 2


def fit_gammas(beta, names, train):
    """train: list of (order, feats, event). Penalised ML by coordinate ascent."""
    gam = [0.0] * len(names)
    if not names or not train:
        return gam
    for _ in range(4):
        for i in range(len(names)):
            def obj(x, i=i):
                g = list(gam)
                g[i] = x
                return sum(_event_ll(beta, g, names, o, f, e) for o, f, e in train) - x * x / (2 * GAMMA_PRIOR_SD ** 2)
            gam[i] = _golden(obj, *GAMMA_BOUNDS)
    return [round(g, 6) for g in gam]


# ---------------------------------------------------------------- simulation
def simulate(order, utilities, p_dnf_by_driver, seed, n_sims=base.N_SIMS):
    rng = random.Random(seed)
    n = len(order)
    u = [utilities[d] for d in order]
    pd = [p_dnf_by_driver[d] for d in order]
    win, top3, top10, pos_sum = [0] * n, [0] * n, [0] * n, [0] * n
    for _ in range(n_sims):
        fin, out = [], []
        for i in range(n):
            if rng.random() < pd[i]:
                out.append((rng.random(), i))
            else:
                r = rng.random() or 1e-300
                fin.append((u[i] - math.log(-math.log(r)), i))
        fin.sort(reverse=True)
        out.sort()
        for p, (_, i) in enumerate(fin + out, start=1):
            pos_sum[i] += p
        # DR-2026-12-17-013: only classified finishers can win or place; a
        # non-finisher is a miss even if fewer than K cars finish.
        for p, (_, i) in enumerate(fin, start=1):
            if p == 1:
                win[i] += 1
            if p <= 3:
                top3[i] += 1
            if p <= 10:
                top10[i] += 1
    return {d: {"p_win": win[i] / n_sims, "p_top3": top3[i] / n_sims, "p_top10": top10[i] / n_sims,
                "exp_pos": pos_sum[i] / n_sims} for i, d in enumerate(order)}


def forecast(event, gate, all_events, standings_lookup, layers, practice, n_sims=base.N_SIMS, model_id=MODEL_ID):
    if not event.gate_applicable(gate):
        return None
    params = base.fit_params(event, gate, all_events, standings_lookup)
    beta, p_field = params["beta"], params["p_dnf"]
    names = [l for l in layers if l in UTILITY_LAYERS]
    gt = event.gate_times[gate]
    train = []
    if names:
        for e in available_before(all_events, gt):
            if e.season != DYNAMIC_SEASON or not e.gate_applicable(gate):
                continue  # e.g. sprint weekends have no post_fp3 gate to learn from
            train.append((base.gate_order(e, gate, all_events, standings_lookup),
                          features(e, gate, all_events, names, practice), e))
    assert_no_sealed([e for _, _, e in train], "challenger gamma fit")
    gammas = fit_gammas(beta, names, train)
    order = base.gate_order(event, gate, all_events, standings_lookup)
    feats = features(event, gate, all_events, names, practice)
    util = {}
    for i, d in enumerate(order):
        util[d] = -beta * math.log(i + 1) + sum(g * feats[nm].get(d, 0.0) for g, nm in zip(gammas, names))
    if "pu_reliability" in layers:
        pdnf = pu_dnf(event, gate, all_events, p_field)
    else:
        pdnf = {d: p_field for d in order}
    seed = base.seed_for(model_id, "+".join(layers), event.season, event.round, gate)
    probs = simulate(order, util, pdnf, seed, n_sims)
    params.update({"layers": list(layers), "gammas": dict(zip(names, gammas)),
                   "train_events_layers": [list(e.key) for _, _, e in train]})
    return {"model": model_id, "engine_lane": ENGINE_LANE, "status": STATUS, "season": event.season,
            "round": event.round, "circuit": event.circuit, "gate": gate, "gate_time_utc": gt.isoformat(),
            "order": order, "params": params, "probs": probs, "n_sims": n_sims,
            "features": {nm: {d: round(v, 6) for d, v in feats[nm].items()} for nm in names}}
