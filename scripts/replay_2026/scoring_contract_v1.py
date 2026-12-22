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

from replay_common_v1 import canonical_bytes, sha256_bytes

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


def _finite_metric(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def hybrid_scorecard(opps, models, expected_ids, metric="primary_brier"):
    """Headline (all opportunities, a MISSED/HOLD one scored as equal chances) plus locked-only with coverage.

    opps: [{"opportunity_id", "status", "scores": {model: score-dict}, "equal_chances": score-dict}]
          a model is absent from "scores" when it did not lock the opportunity.
    expected_ids: the exact opportunity whitelist fixed BEFORE any model ran
          (R416-3). Duplicate, omitted, unknown or extra ids raise; so does a
          non-finite metric or a missing equal-chances score. An opportunity can
          therefore not be dropped, double counted or skipped at discretion.
    Headline is the promotion number. Locked-only is reported beside it, with
    coverage; model-vs-model locked-only comparisons use only opportunities
    BOTH models locked. Both views are always reported together.
    """
    expected = list(expected_ids)
    if len(set(expected)) != len(expected):
        raise ContractViolation("expected opportunity ids contain duplicates")
    if not expected:
        raise ContractViolation("empty expected opportunity whitelist")
    seen = [o.get("opportunity_id") for o in opps]
    dup = sorted({x for x in seen if seen.count(x) > 1})
    if dup:
        raise ContractViolation(f"duplicate opportunities: {dup}")
    missing, extra = sorted(set(expected) - set(seen)), sorted(set(seen) - set(expected))
    if missing or extra:
        raise ContractViolation(f"opportunity set != whitelist: omitted {missing}, unknown/extra {extra}")
    by_id = {o["opportunity_id"]: o for o in opps}
    for oid in expected:
        o = by_id[oid]
        ec = o.get("equal_chances")
        if not isinstance(ec, dict) or not _finite_metric(ec.get(metric)):
            raise ContractViolation(f"{oid}: equal-chances {metric} missing or not finite (HOLD)")
        for m, sc_ in (o.get("scores") or {}).items():
            if m not in models:
                raise ContractViolation(f"{oid}: score for unknown model {m}")
            if not isinstance(sc_, dict) or not _finite_metric(sc_.get(metric)):
                raise ContractViolation(f"{oid}: {m} {metric} missing or not finite")
    out = {"rule": HYBRID_RULE, "equal_chances_definition": EQUAL_CHANCES, "n_opportunities": len(expected),
           "expected_opportunity_ids_sha256": sha256_bytes(canonical_bytes(sorted(expected))), "models": {}}
    for m in models:
        vals, locked = [], []
        for oid in expected:
            o = by_id[oid]
            sc_ = (o.get("scores") or {}).get(m)
            if sc_ is not None:
                vals.append(sc_[metric])
                locked.append(sc_[metric])
            else:
                vals.append(o["equal_chances"][metric])
        out["models"][m] = {"headline_" + metric: sum(vals) / len(vals),
                            "locked_only_" + metric: sum(locked) / len(locked) if locked else None,
                            "n_locked": len(locked), "n_scored_as_equal_chances": len(vals) - len(locked),
                            "coverage": f"{len(locked)} of {len(expected)}"}
    pairs = {}
    for i, a in enumerate(models):
        for b in models[i + 1:]:
            both = [by_id[x] for x in expected
                    if (by_id[x].get("scores") or {}).get(a) is not None and (by_id[x].get("scores") or {}).get(b) is not None]
            full = [((by_id[x].get("scores") or {}).get(b) or by_id[x]["equal_chances"])[metric]
                    - ((by_id[x].get("scores") or {}).get(a) or by_id[x]["equal_chances"])[metric] for x in expected]
            pairs[f"{b}_minus_{a}"] = {
                "n_both_locked": len(both),
                "mean_locked_only": (sum(o["scores"][b][metric] - o["scores"][a][metric] for o in both) / len(both)) if both else None,
                "mean_full_denominator": sum(full) / len(full)}
    out["locked_only_pairs"] = pairs
    return out
