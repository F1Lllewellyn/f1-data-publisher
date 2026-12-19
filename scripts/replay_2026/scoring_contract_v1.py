"""B06: scoring contract and simulation verification (offline).

Approved semantics this checks (it changes none of them):
  DR-2026-12-17-013  target = classified finish (numeric rank AND finishing status)
  DR-2026-12-17-016  win/top3/top10 = rank among finishers, not official position
  DR-2026-12-17-017  non-finish denominator = every gate entrant incl. DNS
  Consequence: expected top-K mass = E[min(K, finishers)] <= K.

Scores are computed by the existing replay_2027_v1.score_event (primary =
per-driver summed Brier over win/top3/top10; log loss clipped at 1e-6; MAE of
expected position). Nothing here adds a metric; extra non-finish proper scores
or common-random-number designs are proposals only.
"""
import math

import replay_2027_v1 as rp

TARGETS = rp.TARGETS
TOL = 1e-9


class ContractViolation(RuntimeError):
    pass


def validate_forecast(probs, roster, n_sims=None, mc_tol_sd=0.0):
    """Return a list of violations (empty list = contract holds).

    probs   {driver: {p_win, p_top3, p_top10, exp_pos}}
    roster  the gate roster the forecast must cover exactly once each
    """
    v = []
    roster = list(roster)
    n = len(roster)
    if len(set(roster)) != n:
        v.append("duplicate driver in roster")
    missing = sorted(set(roster) - set(probs))
    extra = sorted(set(probs) - set(roster))
    if missing:
        v.append(f"missing drivers (missing is not zero): {missing}")
    if extra:
        v.append(f"drivers not on roster: {extra}")
    keys = [f"p_{t}" for t, _ in TARGETS] + ["exp_pos"]
    sums = {t: 0.0 for t, _ in TARGETS}
    for d in roster:
        p = probs.get(d)
        if p is None:
            continue
        for k in keys:
            if k not in p or p[k] is None:
                v.append(f"{d}: {k} missing (missing is not zero)")
                continue
            x = p[k]
            if not isinstance(x, (int, float)) or isinstance(x, bool) or not math.isfinite(x):
                v.append(f"{d}: {k} not a finite number")
        if any(k not in p or p[k] is None or not isinstance(p[k], (int, float)) or not math.isfinite(p[k]) for k in keys):
            continue
        for t, _ in TARGETS:
            q = p[f"p_{t}"]
            if q < -TOL or q > 1 + TOL:
                v.append(f"{d}: p_{t}={q} outside [0,1]")
            sums[t] += q
        if not (p["p_win"] <= p["p_top3"] + TOL and p["p_top3"] <= p["p_top10"] + TOL):
            v.append(f"{d}: nesting violated win<=top3<=top10 ({p['p_win']}, {p['p_top3']}, {p['p_top10']})")
        if not (1 - TOL <= p["exp_pos"] <= n + TOL):
            v.append(f"{d}: exp_pos {p['exp_pos']} outside [1, {n}]")
    if not missing and not extra:
        for t, k in TARGETS:
            cap = min(k, n)
            slack = mc_tol_sd
            if sums[t] > cap + TOL + slack:
                v.append(f"sum p_{t}={sums[t]:.9f} exceeds min({k}, N)={cap} (top-K mass must be E[min(K, finishers)])")
    return v


def assert_valid(probs, roster, **kw):
    v = validate_forecast(probs, roster, **kw)
    if v:
        raise ContractViolation("; ".join(v))


def mc_standard_error(p, n_sims):
    return math.sqrt(max(p * (1 - p), 0.0) / n_sims) if n_sims else float("nan")


def mc_summary(probs, n_sims):
    """Largest Monte Carlo standard error per target (independent draws per model)."""
    out = {}
    for t, _ in TARGETS:
        out[t] = max((mc_standard_error(p[f"p_{t}"], n_sims) for p in probs.values()), default=0.0)
    return out


def finite_scores(score):
    bad = [k for k, x in score.items() if isinstance(x, float) and not math.isfinite(x)]
    if bad:
        raise ContractViolation(f"non-finite score fields {bad}")
    return score


def common_opportunity_check(rows_a, rows_b, key=("season", "round", "gate")):
    """Baseline and challenger must cover the same opportunities with the same roster and order inputs."""
    ka = {tuple(r[k] for k in key): r for r in rows_a}
    kb = {tuple(r[k] for k in key): r for r in rows_b}
    problems = []
    if set(ka) != set(kb):
        problems.append(f"opportunity sets differ: only_a={sorted(set(ka) - set(kb))} only_b={sorted(set(kb) - set(ka))}")
    for k in sorted(set(ka) & set(kb)):
        a, b = ka[k], kb[k]
        if sorted(a.get("roster", [])) != sorted(b.get("roster", [])):
            problems.append(f"{k}: rosters differ")
        if a.get("gate_order") != b.get("gate_order"):
            problems.append(f"{k}: gate orders differ")
        if a.get("input_binding_sha256") != b.get("input_binding_sha256"):
            problems.append(f"{k}: input bindings differ")
    return problems


def score(probs, event, order):
    return finite_scores(rp.score_event(probs, event, order))


def paired_delta(rows, a="challenger", b="baseline", seed=0):
    deltas = [r[a]["primary_brier"] - r[b]["primary_brier"] for r in rows if a in r and b in r]
    return rp.paired_bootstrap(deltas, seed)


# ------------------------------------------------ Q3 hybrid (Matt, 2026-12-19)
HYBRID_RULE = "DR-2026-12-19-REPLAY-Q1-Q5/Q3-hybrid"
EQUAL_CHANCES = "floor_uniform"  # 2026 replay definition: p_win=1/N, p_top3=3/N, p_top10=10/N, exp_pos=(N+1)/2


def hybrid_scorecard(opps, models, metric="primary_brier"):
    """Headline (all opportunities, a MISSED/HOLD one scored as equal chances) plus locked-only with coverage.

    opps: [{"opportunity_id", "scores": {model: score-dict or None}, "equal_chances": score-dict or None}]
          a model's score is None when that model did not lock the opportunity.
    Headline is the promotion number. Locked-only is reported beside it, with
    coverage; model-vs-model locked-only comparisons use only opportunities
    BOTH models locked.
    """
    out = {"rule": HYBRID_RULE, "equal_chances_definition": EQUAL_CHANCES, "n_opportunities": len(opps), "models": {}}
    for m in models:
        vals, locked = [], []
        for o in opps:
            sc_ = (o["scores"] or {}).get(m)
            if sc_ is not None:
                vals.append(sc_[metric])
                locked.append(sc_[metric])
            elif o.get("equal_chances") is not None:
                vals.append(o["equal_chances"][metric])
            else:
                raise ContractViolation(f"{o['opportunity_id']}: no score and no equal-chances score for {m}")
        out["models"][m] = {"headline_" + metric: sum(vals) / len(vals) if vals else None,
                            "locked_only_" + metric: sum(locked) / len(locked) if locked else None,
                            "n_locked": len(locked), "coverage": f"{len(locked)} of {len(opps)}"}
    pairs = {}
    for i, a in enumerate(models):
        for b in models[i + 1:]:
            both = [o for o in opps if (o["scores"] or {}).get(a) is not None and (o["scores"] or {}).get(b) is not None]
            pairs[f"{b}_minus_{a}"] = {"n_both_locked": len(both), "mean_locked_only": (
                sum(o["scores"][b][metric] - o["scores"][a][metric] for o in both) / len(both)) if both else None}
    out["locked_only_pairs"] = pairs
    return out
