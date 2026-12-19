#!/usr/bin/env python3
"""Signal strength study: which pre-lock practice signals predicted results.

Fit set = 2023-2025, check set = 2026 held rounds 1-11 (rounds 12-23 sealed, never loaded).
For each signal and target, per-event Spearman correlation (sign: positive = signal predicts
better result), averaged over events, 95% CI by bootstrap over events.
Targets: quali_pos, finish rank among classified finishers, DNF (AUC).
Also partial (incremental) correlation over a prior-form baseline, and a blended model
fitted on 2023-2025 only and scored on 2026 R1-11.
"""
import sys, json
import numpy as np, pandas as pd
from scipy.stats import spearmanr, rankdata

DS, OUT = sys.argv[1], sys.argv[2]
rng = np.random.default_rng(20261219)
d = pd.read_csv(f"{DS}/driver_event.csv")
assert not ((d.year == 2026) & (d.held_round > 11)).any(), "sealed rounds present"
d["event"] = d.year.astype(str) + "-" + d.held_round.astype(str).str.zfill(2)
d = d.sort_values(["year", "held_round"])
d["finish_rank_cls"] = d[d.classified == 1].groupby("event").finish_pos.rank()
d["dnf"] = 1 - d.classified
# prior form: mean quali position over the previous 3 events (same driver), any season
d["prior_q3"] = d.groupby("driver").quali_pos.transform(lambda s: s.shift(1).rolling(3, min_periods=1).mean())
d["prior_team_q3"] = d.groupby("constructor").quali_pos.transform(lambda s: s.shift(2).rolling(6, min_periods=2).mean())
d["prior_dnf_team"] = d.groupby("constructor").dnf.transform(lambda s: s.shift(2).rolling(10, min_periods=4).mean())
# team-mate practice gap
d["tm_short_gap"] = d.fp_best_short_pct - d.groupby(["event", "constructor"]).fp_best_short_pct.transform("mean")
d["fp_laps_low"] = -d.fp_min_laps_ratio  # fewer laps than field = higher risk

# signals: (column, sign) sign=+1 means larger value -> worse result (positions grow)
SIG = {
    "fp1_short_pct": 1, "fp2_short_pct": 1, "fp3_short_pct": 1, "fp_best_short_pct": 1, "fp_last_short_pct": 1,
    "fp1_long_pct": 1, "fp2_long_pct": 1, "fp_best_long_pct": 1, "fp_deg_med": 1, "fp_st_max": -1,
    "fp_s1_pct": 1, "fp_s2_pct": 1, "fp_s3_pct": 1, "fp_total_laps": -1, "fp_min_laps_ratio": -1,
    "fp3_minus_fp2_short": 1, "tm_short_gap": 1, "prior_q3": 1, "prior_team_q3": 1,
}
TGT = {"quali_pos": "qualifying position", "finish_rank_cls": "finish rank (classified)"}


def per_event(df, col, tgt):
    out = []
    for ev, g in df.groupby("event"):
        g = g[[col, tgt]].dropna()
        if len(g) >= 8 and g[col].nunique() > 2:
            out.append(spearmanr(g[col], g[tgt])[0])
    return np.array(out)


def boot_ci(x, n=2000):
    if len(x) < 3:
        return (np.nan, np.nan)
    m = [rng.choice(x, len(x)).mean() for _ in range(n)]
    return tuple(np.percentile(m, [2.5, 97.5]))


def partial_rho(df, col, tgt, ctrl="prior_q3"):
    out = []
    for ev, g in df.groupby("event"):
        g = g[[col, tgt, ctrl]].dropna()
        if len(g) < 8 or g[col].nunique() < 3:
            continue
        r = {k: rankdata(g[k]) for k in (col, tgt, ctrl)}
        def res(a, b):
            A = np.c_[np.ones(len(b)), b]
            return a - A @ np.linalg.lstsq(A, a, rcond=None)[0]
        out.append(np.corrcoef(res(r[col], r[ctrl]), res(r[tgt], r[ctrl]))[0, 1])
    return np.array(out)


def auc(score, y):
    s, y = np.asarray(score, float), np.asarray(y, int)
    ok = ~np.isnan(s)
    s, y = s[ok], y[ok]
    if y.sum() == 0 or y.sum() == len(y):
        return np.nan, 0
    r = rankdata(s)
    return (r[y == 1].sum() - y.sum() * (y.sum() + 1) / 2) / (y.sum() * (len(y) - y.sum())), int(y.sum())


rows = []
for split in ("fit", "check"):
    ds = d[d.split == split]
    for strata, dd in [("all", ds), ("street", ds[ds.street == 1]), ("permanent", ds[ds.street == 0]),
                       ("sprint_weekend", ds[ds.sprint_weekend == 1]), ("normal_weekend", ds[ds.sprint_weekend == 0])]:
        for col, sg in SIG.items():
            if col not in dd:
                continue
            for tgt in TGT:
                x = sg * per_event(dd, col, tgt)
                lo, hi = boot_ci(x)
                px = sg * partial_rho(dd, col, tgt) if col not in ("prior_q3",) else np.array([])
                plo, phi = boot_ci(px)
                rows.append(dict(split=split, strata=strata, signal=col, target=tgt, n_events=len(x),
                                 mean_rho=round(np.nanmean(x), 3) if len(x) else np.nan, ci_lo=round(lo, 3), ci_hi=round(hi, 3),
                                 partial_rho_vs_prior=round(np.nanmean(px), 3) if len(px) else np.nan,
                                 partial_ci_lo=round(plo, 3), partial_ci_hi=round(phi, 3),
                                 coverage=round(dd[col].notna().mean(), 3)))
res = pd.DataFrame(rows)
res.to_csv(f"{OUT}/signal_strength.csv", index=False)

# DNF: AUC of reliability-type signals
dn = []
for split in ("fit", "check"):
    ds = d[d.split == split]
    for col, sg in [("fp_min_laps_ratio", -1), ("fp_total_laps", -1), ("prior_dnf_team", 1), ("fp_best_long_pct", 1), ("prior_q3", 1)]:
        a, k = auc(sg * ds[col], ds.dnf)
        dn.append(dict(split=split, signal=col, auc=round(a, 3), n=int(ds[col].notna().sum()), dnfs=k))
pd.DataFrame(dn).to_csv(f"{OUT}/dnf_signals.csv", index=False)

# blended model: fit on 2023-2025 (rank-normalised within event), score on 2026 R1-11
feats = ["fp_best_short_pct", "fp_last_short_pct", "fp_best_long_pct", "fp_st_max", "tm_short_gap", "prior_q3", "prior_team_q3"]
def ranks(df):
    X = pd.DataFrame(index=df.index)
    for f in feats:
        r = df.groupby("event")[f].rank(pct=True)
        X[f] = r.fillna(0.5)
    return X
fit = d[d.split == "fit"].dropna(subset=["quali_pos"])
Xf = ranks(fit); yf = fit.groupby("event").quali_pos.rank(pct=True)
A = np.c_[np.ones(len(Xf)), Xf.values]
lam = 1.0
beta = np.linalg.solve(A.T @ A + lam * np.eye(A.shape[1]), A.T @ yf.values)
chk = d[d.split == "check"].dropna(subset=["quali_pos"])
model = {"features": feats, "beta": dict(zip(["intercept"] + feats, np.round(beta, 4).tolist()))}
def score(df, pred):
    tmp = df.assign(pred=pred)
    out = {}
    for tgt in TGT:
        x = per_event(tmp, "pred", tgt)
        out[tgt] = dict(mean_rho=round(float(np.mean(x)), 3), ci=[round(v, 3) for v in boot_ci(x)], n_events=len(x))
    return out
Xc = ranks(chk)
model["check_blend"] = score(chk, np.c_[np.ones(len(Xc)), Xc.values] @ beta)
model["check_prior_only"] = score(chk, Xc["prior_q3"].values)
model["check_fp_best_short_only"] = score(chk, Xc["fp_best_short_pct"].values)
# leave-one-year-out inside fit
loyo = {}
for y in (2023, 2024, 2025):
    tr, te = fit[fit.year != y], fit[fit.year == y]
    Xt, Xe = ranks(tr), ranks(te)
    At = np.c_[np.ones(len(Xt)), Xt.values]
    b = np.linalg.solve(At.T @ At + lam * np.eye(At.shape[1]), At.T @ tr.groupby("event").quali_pos.rank(pct=True).values)
    loyo[y] = score(te, np.c_[np.ones(len(Xe)), Xe.values] @ b)
model["leave_one_year_out_fit"] = loyo
json.dump(model, open(f"{OUT}/blend_model.json", "w"), indent=1)
# per-circuit table: per-event rho of the main signals (fit years and 2026 check shown separately)
pc = []
for ev, g in d.groupby("event"):
    row = dict(event=ev, year=int(g.year.iloc[0]), circuit=g.circuit.iloc[0], split=g.split.iloc[0], sprint_weekend=int(g.sprint_weekend.iloc[0]))
    for col in ("fp_best_short_pct", "fp_best_long_pct", "prior_q3"):
        for tgt in TGT:
            x = g[[col, tgt]].dropna()
            row[f"{col}__{tgt}"] = round(spearmanr(x[col], x[tgt])[0], 3) if len(x) >= 8 else np.nan
    x = g[["quali_pos", "finish_rank_cls"]].dropna()
    row["quali_to_finish_rho"] = round(spearmanr(x.quali_pos, x.finish_rank_cls)[0], 3) if len(x) >= 8 else np.nan
    pc.append(row)
pd.DataFrame(pc).to_csv(f"{OUT}/per_event_signal_rho.csv", index=False)
print(res[(res.strata == "all") & (res.target == "quali_pos")].sort_values(["split", "mean_rho"], ascending=[False, False]).to_string())
print(json.dumps(model, indent=1))
