#!/usr/bin/env python3
"""Which track and weekend features change how well practice predicts results (H08 and per-track).
Per-event Spearman of the main signal vs target, regressed on weekend format and track index fields.
Fit years only (2023-2025); 2026 R1-11 reported as a check of the direction."""
import sys, json
import pandas as pd, numpy as np
import statsmodels.formula.api as smf
OUT = sys.argv[1]
pe = pd.read_csv(f"{OUT}/per_event_signal_rho.csv")
tp = pd.read_csv(f"{OUT}/track_profile_by_year.csv")
pe["held_round"] = pe.event.str[-2:].astype(int)
d = pe.merge(tp, on=["year", "held_round"], how="left", suffixes=("", "_tp"))
res = {}
f = d[d.split == "fit"].copy()
f["street"] = f.circuit.isin(["Monaco", "Monte Carlo", "Baku", "Singapore", "Jeddah", "Las Vegas", "Miami", "Melbourne", "Montreal"]).astype(int)
for tgt in ("fp_best_short_pct__quali_pos", "fp_best_short_pct__finish_rank_cls", "quali_to_finish_rho"):
    m = smf.ols(f"{tgt} ~ sprint_weekend + street + full_throttle_share + longest_straight_m + sigma_median", f).fit()
    res[tgt] = {k: dict(est=round(m.params[k], 4), ci95=[round(x, 4) for x in m.conf_int().loc[k]], p=round(m.pvalues[k], 4)) for k in m.params.index}
    res[tgt]["r2"] = round(m.rsquared, 3); res[tgt]["n"] = int(m.nobs)
m = smf.ols("quali_to_finish_rho ~ onTrack_gains_excl_lap1_pits + sc_deployments + pit_loss_s_median", f).fit()
res["H08_quali_to_finish_vs_racing"] = {k: dict(est=round(m.params[k], 4), ci95=[round(x, 4) for x in m.conf_int().loc[k]], p=round(m.pvalues[k], 4)) for k in m.params.index}
res["H08_quali_to_finish_vs_racing"]["r2"] = round(m.rsquared, 3)
res["mean_rho_by_format_fit"] = f.groupby("sprint_weekend")[["fp_best_short_pct__quali_pos", "fp_best_short_pct__finish_rank_cls", "quali_to_finish_rho"]].mean().round(3).to_dict()
json.dump(res, open(f"{OUT}/track_effects.json", "w"), indent=1)
print(json.dumps(res, indent=1))
