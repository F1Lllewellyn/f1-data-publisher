"""Baseline_2027_Grid_v1: the reference model for 2027 (experimental, offline).

Plain-language summary
  * The only input is an order of drivers known at the gate:
      - post_qualifying: the starting grid (pit-lane starters at the back);
      - pre_weekend / post_fp3: the previous race's official order, then the
        season points order, then last season's final standings, then car number.
  * Finishing order among cars that finish follows a Plackett-Luce model with
    one decay parameter beta: strength = rank ** (-beta) (power law).
    The power-law form was chosen over exp(-beta * (rank - 1)) by likelihood
    on 2022-2025 data: -2775.3 vs -2834.6 over 92 races (pole won 55% of them;
    the exponential form gave pole only ~15%). Selection history, disclosed:
    the exponential form had already been scored on 2026 development rounds
    1-11 (post_qualifying 0.285 vs 0.274 for the power law) before the switch,
    so the choice was not blind to development scores. Rounds 12-23 were not
    scored by either form.
  * Every car has the same chance of not finishing, p_dnf.
  * 10,000 seeded simulations turn that into P(win), P(top 3), P(top 10) and an
    expected finishing position. Only classified finishers can score, so the
    columns sum to at most 1, 3, 10 (exactly the expected number of places
    filled by finishers).

Fitting is rolling-origin (rev 1 P2, kept by rev 4): for each forecast, beta
and p_dnf are fitted only on races whose results were available before the
gate time.
  * beta (grid-to-finish disorder) is treated as static: rev 4 found its level
    held between 2025 and 2026, so it pools 2022 onward.
  * p_dnf is the non-finish risk of an eligible entrant on the gate roster
    (DR-2026-12-17-017, Codex C4-A): the denominator counts every entrant,
    including cars that do not start, so it is not start-conditional
    mechanical reliability. It is dynamic (rev 4 FLAG, 12.9% -> 19.7%): it learns from 2026 only,
    with a neutral Jeffreys Beta(0.5, 0.5) regulariser (DR-2026-12-17-014,
    replacing the earlier one-race 2022-2025 prior). In the 2026 replay this
    makes round 1 use p_dnf = 0.5. Whether sealed 2026 rounds 12-23 may ever
    train 2027 forecasts is not decided here: it is an open item for the 2027
    prospective pre-registration (Matt's decision).
  * A "finisher" (DR-2026-12-17-013) needs a numeric official rank AND a
    finishing status; a retired car with a numeric rank is a non-finisher in
    targets, in the beta fit and in the DNF rate.

Target semantics (DR-2026-12-17-013, Matt, Codex option A; rank rule confirmed
by DR-2026-12-17-016, Codex C3-A): win / top 3 / top 10 mean a finish in
position 1 / <= 3 / <= 10 among finishers. This is rank among finishers, not
necessarily the official F1 classification position: if an official P8 car
retires, the official P11 finisher becomes finisher rank 10 and is a top-10 hit. Retired,
withdrawn, disqualified and other non-classified cars are misses for all three,
whatever their official rank. When fewer than K cars finish, the
expected top-K mass is below K, so P(top 10) sums to E[min(10, finishers)].
The simulation follows the same rule. exp_pos still uses the full official
order (non-classified cars last) as a secondary measure.

This model is NOT stable, NOT promoted, and never wired to live publishing.
"""
import hashlib
import math
import random

from model2027_data_v1 import DEV_SEASON, assert_no_sealed, available_before

MODEL_ID = "Baseline_2027_Grid_v1"
ENGINE_LANE = "baseline_2027"
STATUS = "EXPERIMENTAL_OFFLINE_NOT_PROMOTED"
N_SIMS = 10_000
BETA_BOUNDS = (0.0, 5.0)
DNF_PRIOR_A = 0.5  # Jeffreys prior (DR-2026-12-17-014): neutral, no historical data
DNF_PRIOR_B = 0.5
DYNAMIC_FIRST_SEASON = 2026
STATIC_FIRST_SEASON = 2022


# ----------------------------------------------------------------- orderings
def grid_order(event):
    """Drivers in starting order; pit-lane / no-slot starters after the grid."""
    on_grid = sorted((e for e in event.entrants if e.grid > 0), key=lambda e: e.grid)
    pit = sorted((e for e in event.entrants if e.grid <= 0), key=lambda e: e.number)
    return [e.driver for e in on_grid + pit]


def prior_order(event, all_events, standings_lookup):
    """Pre-weekend order known at the gate, with the pre-registered fallback chain."""
    gate = event.gate_times["pre_weekend"]
    past = [e for e in available_before(all_events, gate) if e.season == event.season]
    assert_no_sealed(past, "pre-weekend order history")
    chain = []
    if past:
        last = past[-1]
        chain.append([x.driver for x in sorted(last.entrants, key=lambda x: x.position)])
        pts = {}
        for e in past:
            for x in e.entrants:
                pts[x.driver] = pts.get(x.driver, 0.0) + _race_points(x.position)
        chain.append([d for d, _ in sorted(pts.items(), key=lambda kv: (-kv[1], kv[0]))])
    chain.append(standings_lookup(event.season - 1))
    roster = {x.driver: x.number for x in event.entrants}
    out = []
    for lst in chain:
        for d in lst:
            if d in roster and d not in out:
                out.append(d)
    for d in sorted(roster, key=lambda d: (roster[d], d)):
        if d not in out:
            out.append(d)
    return out


_POINTS = {1: 25, 2: 18, 3: 15, 4: 12, 5: 10, 6: 8, 7: 6, 8: 4, 9: 2, 10: 1}


def _race_points(pos):
    return _POINTS.get(pos, 0)


def gate_order(event, gate, all_events, standings_lookup):
    if gate == "post_qualifying":
        return grid_order(event)
    return prior_order(event, all_events, standings_lookup)


# ------------------------------------------------------------------- fitting
_LOGR = [math.log(i + 1) for i in range(64)]  # log of 1-based rank


def _pl_loglik(beta, ranked_events):
    """ranked_events: list of lists of gate ranks (0-based) in finishing order of classified cars."""
    ll = 0.0
    for ranks in ranked_events:
        w = [math.exp(_LOGR[r] * -beta) for r in ranks]
        tail = 0.0
        tails = []
        for x in reversed(w):
            tail += x
            tails.append(tail)
        tails.reverse()
        for j, r in enumerate(ranks):
            ll += -beta * _LOGR[r] - math.log(tails[j])
    return ll


def fit_beta(ranked_events):
    """Maximum-likelihood beta by golden-section search (log-likelihood is concave)."""
    if not ranked_events:
        return None
    lo, hi = BETA_BOUNDS
    g = (math.sqrt(5) - 1) / 2
    c, d = hi - g * (hi - lo), lo + g * (hi - lo)
    fc, fd = _pl_loglik(c, ranked_events), _pl_loglik(d, ranked_events)
    for _ in range(60):
        if fc > fd:
            hi, d, fd = d, c, fc
            c = hi - g * (hi - lo)
            fc = _pl_loglik(c, ranked_events)
        else:
            lo, c, fc = c, d, fd
            d = lo + g * (hi - lo)
            fd = _pl_loglik(d, ranked_events)
    return round((lo + hi) / 2, 6)


def finishing_ranks(event, order):
    rank = {d: i for i, d in enumerate(order)}
    fin = sorted((x for x in event.entrants if x.classified), key=lambda x: x.position)
    return [rank[x.driver] for x in fin if x.driver in rank]


def fit_params(event, gate, all_events, standings_lookup):
    """Rolling-origin fit for one (event, gate). Returns params plus the training provenance."""
    gate_time = event.gate_times[gate]
    train = available_before(all_events, gate_time)
    assert_no_sealed(train, "baseline fit")
    static_train = [e for e in train if e.season >= STATIC_FIRST_SEASON]
    ranked = [finishing_ranks(e, gate_order(e, gate, all_events, standings_lookup)) for e in static_train]
    beta = fit_beta(ranked)

    # DR-2026-12-17-014: non-finish risk learns from 2026 only, with a neutral
    # Jeffreys Beta(0.5, 0.5) regulariser and no pre-2026 history.
    # DR-2026-12-17-017 (C4-A): the denominator is every eligible entrant on the
    # roster, including cars that did not start, so p_dnf is the probability of
    # not finishing from the gate roster, not start-conditional reliability.
    dyn = [x for e in train if e.season >= DYNAMIC_FIRST_SEASON for x in e.entrants]
    dnf_n = sum(not x.classified for x in dyn)
    p_dnf = (dnf_n + DNF_PRIOR_A) / (len(dyn) + DNF_PRIOR_A + DNF_PRIOR_B)
    return {
        "beta": beta,
        "p_dnf": round(p_dnf, 6),
        "dnf_prior": "Jeffreys Beta(0.5,0.5), 2026 only; denominator = eligible entrants incl. DNS (non-finish risk, DR-2026-12-17-017)",
        "dnf_opportunities_2026": len(dyn),  # eligible entrants incl. DNS (DR-2026-12-17-017)
        "train_events_static": [list(e.key) for e in static_train],
        "train_events_dynamic": sorted({tuple(e.key) for e in train if e.season >= DYNAMIC_FIRST_SEASON}),
        "latest_result_used_utc": max((e.result_available_at for e in train), default=None),
    }


# ---------------------------------------------------------------- simulation
def seed_for(*parts):
    h = hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()
    return int(h[:16], 16)


def simulate(order, beta, p_dnf, seed, n_sims=N_SIMS):
    """Return {driver: {p_win, p_top3, p_top10, exp_pos}} from seeded PL simulations."""
    rng = random.Random(seed)
    n = len(order)
    base = [-beta * _LOGR[i] for i in range(n)]
    win = [0] * n
    top3 = [0] * n
    top10 = [0] * n
    pos_sum = [0] * n
    for _ in range(n_sims):
        fin, out = [], []
        for i in range(n):
            if rng.random() < p_dnf:
                out.append((rng.random(), i))
            else:
                u = rng.random() or 1e-300
                fin.append((base[i] - math.log(-math.log(u)), i))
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
    return {
        d: {
            "p_win": win[i] / n_sims,
            "p_top3": top3[i] / n_sims,
            "p_top10": top10[i] / n_sims,
            "exp_pos": pos_sum[i] / n_sims,
        }
        for i, d in enumerate(order)
    }


def forecast(event, gate, all_events, standings_lookup, n_sims=N_SIMS):
    if not event.gate_applicable(gate):
        return None
    params = fit_params(event, gate, all_events, standings_lookup)
    order = gate_order(event, gate, all_events, standings_lookup)
    probs = simulate(order, params["beta"], params["p_dnf"], seed_for(MODEL_ID, event.season, event.round, gate), n_sims)
    return {"model": MODEL_ID, "engine_lane": ENGINE_LANE, "status": STATUS, "season": event.season,
            "round": event.round, "circuit": event.circuit, "gate": gate,
            "gate_time_utc": event.gate_times[gate].isoformat(), "order": order, "params": params,
            "probs": probs, "n_sims": n_sims}


assert DEV_SEASON == DYNAMIC_FIRST_SEASON
