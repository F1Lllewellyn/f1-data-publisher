#!/usr/bin/env python3
"""Physics-first tests of competing explanations (fit 2023-2025; 2026 R1-11 reported separately).

P1  Air density -> top speed. Physics: at v_max, P = 1/2 rho CdA v^3, so v ~ (P/(rho CdA))^(1/3).
    If engine power scales as P ~ rho^a, the elasticity d ln v / d ln rho = (a - 1)/3.
    a = 0: turbo fully compensates (e = -1/3); a = 1: power falls with density (e = 0).
    Design: same driver, same weekend, different sessions (removes car, track and wing level).
P2  Tyre degradation: track temperature vs air temperature (sun proxy) vs fuel and compound.
    Physics prior: tyre surface temperature is driven by sliding energy and by contact with
    the track surface, which the sun heats; air temperature acts mainly through convection.
    Design: practice long runs with meeting fixed effects (temperature varies between FP
    sessions and hours inside one weekend); race stints with circuit fixed effects.
P3  Team performance vs air density versus layout: team pace residual (vs its season mean)
    explained by density deviation x team or by layout x team; leave-one-event-out R^2.
All effects reported with cluster-robust (by event) 95% confidence intervals.
"""
import sys, json, os
import numpy as np, pandas as pd
import statsmodels.formula.api as smf

DS, OUT = sys.argv[1], sys.argv[2]
RHO0 = 1.225  # ISA sea-level density kg/m^3
res = {}
w = pd.read_csv(f"{DS}/event_weather.csv")
assert not ((w.year == 2026) & (w.held_round > 11)).any()
w["sigma"] = w.air_density / RHO0
w["event"] = w.year.astype(str) + "-" + w.held_round.astype(str).str.zfill(2)
res["density_by_circuit"] = (w.groupby("circuit").sigma.agg(["median", "min", "max", "count"]).round(4)
                             .sort_values("median").reset_index().to_dict("records"))


def fit(formula, df, cluster="event"):
    df = df.dropna(subset=[c for c in df.columns if c in formula]).copy()
    m = smf.ols(formula, df).fit(cov_type="cluster", cov_kwds={"groups": pd.factorize(df[cluster])[0]})
    return m, df


def coef(m, k):
    ci = m.conf_int().loc[k]
    return dict(estimate=round(float(m.params[k]), 5), ci95=[round(float(ci[0]), 5), round(float(ci[1]), 5)],
                p=round(float(m.pvalues[k]), 4))

# ---------------- P1 top speed vs density (within driver-weekend)
de = pd.read_csv(f"{DS}/driver_event.csv")
rows = []
for _, r in de.iterrows():
    for s in ("fp1", "fp2", "fp3"):
        v = r.get(f"{s}_st_max")
        if pd.notna(v):
            rows.append(dict(year=r.year, held_round=r.held_round, circuit=r.circuit, driver=r.driver, session=s, v=v, split=r.split))
ts = pd.DataFrame(rows)
ts["event"] = ts.year.astype(str) + "-" + ts.held_round.astype(str).str.zfill(2)
ts = ts.merge(w[["event", "session", "sigma", "wind", "track_temp", "rain"]], on=["event", "session"], how="left")
ts = ts[(ts.rain == 0)]
ts["lnv"] = np.log(ts.v); ts["lns"] = np.log(ts.sigma)
ts["dw"] = ts.event + "_" + ts.driver.astype(str)
p1 = {}
for split in ("fit", "check"):
    t = ts[ts.split == split]
    if t.dw.nunique() < 20:
        continue
    m, used = fit("lnv ~ lns + wind + C(session) + C(dw)", t)
    e = coef(m, "lns")
    a = [3 * x + 1 for x in [e["estimate"]] + e["ci95"]]
    p1[split] = dict(elasticity_lnv_lnsigma=e, implied_power_density_exponent_a=dict(estimate=round(a[0], 3), ci95=[round(a[1], 3), round(a[2], 3)]),
                     n_obs=int(m.nobs), n_driver_weekends=int(used.dw.nunique()),
                     within_weekend_sigma_sd=round(float(used.groupby("dw").lns.transform(lambda x: x - x.mean()).std()), 5))
# across-circuit (confounded by wing level / layout): event medians
ev = w[w.session.isin(["q"])].dropna(subset=["field_st_speed_med", "sigma"]).copy()
ev["lnv"] = np.log(ev.field_st_speed_med); ev["lns"] = np.log(ev.sigma)
if len(ev) > 10:
    m = smf.ols("lnv ~ lns + C(year)", ev[ev.split == "fit"]).fit()
    p1["across_circuits_confounded"] = dict(elasticity=coef(m, "lns"), n_events=int(m.nobs),
                                            note="NOT causal: wing level and straight length differ by circuit")
# within-circuit across years (circuit FE + year FE): weather moves density between years
evf = ev[ev.split == "fit"]
if evf.circuit.duplicated().sum() > 10:
    m = smf.ols("lnv ~ lns + C(year) + C(circuit)", evf).fit()
    p1["within_circuit_across_years"] = dict(elasticity=coef(m, "lns"), n_events=int(m.nobs),
        within_circuit_sigma_sd=round(float(evf.groupby("circuit").lns.transform(lambda x: x - x.mean()).std()), 4))
tp_path0 = f"{OUT}/track_profile_by_year.csv"
if os.path.exists(tp_path0):
    tp0 = pd.read_csv(tp_path0)[["year", "held_round", "longest_straight_m", "full_throttle_share", "median_apex_kph"]]
    e2 = evf.merge(tp0, on=["year", "held_round"], how="inner").dropna(subset=["longest_straight_m", "full_throttle_share"])
    if len(e2) > 20:
        m = smf.ols("lnv ~ lns + np.log(longest_straight_m) + full_throttle_share + median_apex_kph + C(year)", e2).fit()
        p1["across_circuits_layout_controlled"] = dict(elasticity=coef(m, "lns"), n_events=int(m.nobs), r2=round(m.rsquared, 3),
            note="layout-controlled; wing level still unobserved (teams add wing at low density, biasing toward 0)")
res["P1_top_speed_vs_density"] = p1

# ---------------- P2 tyre degradation
FUEL_S_PER_LAP = 0.055  # prior: ~0.03 s/kg x ~1.8 kg/lap (published team figures); added back to slope
pr = pd.read_csv(f"{DS}/practice_runs.csv")
pr["event"] = pr.year.astype(str) + "-" + pr.held_round.astype(str).str.zfill(2)
pr = pr[(pr.rain == 0) & pr.compound.isin(["SOFT", "MEDIUM", "HARD"]) & (pr.n >= 6)].copy()
pr["deg"] = pr.deg_s_per_lap + FUEL_S_PER_LAP
pr = pr[pr.deg.between(-0.5, 1.0)]
pr["track_minus_air"] = pr.track_temp - pr.air_temp
p2 = {}
for split in ("fit", "check"):
    t = pr[pr.split == split]
    if len(t) < 50:
        continue
    out = {}
    m, u = fit("deg ~ track_temp + C(compound) + C(event)", t); out["track_temp_only"] = dict(track_temp=coef(m, "track_temp"), r2=round(m.rsquared, 3), n=int(m.nobs))
    m, u = fit("deg ~ air_temp + C(compound) + C(event)", t); out["air_temp_only"] = dict(air_temp=coef(m, "air_temp"), r2=round(m.rsquared, 3))
    m, u = fit("deg ~ track_temp + air_temp + C(compound) + C(event)", t)
    out["both"] = dict(track_temp=coef(m, "track_temp"), air_temp=coef(m, "air_temp"), r2=round(m.rsquared, 3), n=int(m.nobs))
    m, u = fit("deg ~ air_temp + track_minus_air + C(compound) + C(event)", t)
    out["air_plus_solar_proxy"] = dict(air_temp=coef(m, "air_temp"), track_minus_air=coef(m, "track_minus_air"))
    if "sw_rad" in t and t.sw_rad.notna().sum() > 50:
        m, u2 = fit("deg ~ track_temp + air_temp + sw_rad + C(compound) + C(event)", t)
        out["track_air_plus_radiation"] = dict(track_temp=coef(m, "track_temp"), air_temp=coef(m, "air_temp"),
                                               sw_rad_per_100Wm2=dict((k, (v * 100 if isinstance(v, float) else [x * 100 for x in v]) if k != "p" else v) for k, v in coef(m, "sw_rad").items()), n=int(m.nobs))
        m, _ = fit("deg ~ sw_rad + C(compound) + C(event)", t)
        out["radiation_only"] = dict(sw_rad_per_100Wm2=round(float(m.params["sw_rad"]) * 100, 5), p=round(float(m.pvalues["sw_rad"]), 4))
        m, _ = fit("track_minus_air ~ sw_rad + cloud + C(event)", t)
        out["solar_heats_track"] = dict(track_minus_air_per_100Wm2=coef(m, "sw_rad"), r2=round(m.rsquared, 3), n=int(m.nobs))
        out["solar_heats_track"]["track_minus_air_per_100Wm2"] = {k: (round(v * 100, 3) if isinstance(v, float) and k != "p" else ([round(x * 100, 3) for x in v] if isinstance(v, list) else v)) for k, v in out["solar_heats_track"]["track_minus_air_per_100Wm2"].items()}
    within = u.groupby("event")[["track_temp", "air_temp"]].transform(lambda x: x - x.mean())
    out["within_event_corr_track_air"] = round(float(within.corr().iloc[0, 1]), 3)
    out["within_event_sd"] = within.std().round(2).to_dict()
    p2["practice_" + split] = out
rs = pd.read_csv(f"{DS}/race_stints.csv")
rs["event"] = rs.year.astype(str) + "-" + rs.held_round.astype(str).str.zfill(2)
rs = rs[(rs.rain == 0) & rs.compound.isin(["SOFT", "MEDIUM", "HARD"])].copy()
rs["deg"] = rs.deg_s_per_lap + FUEL_S_PER_LAP
rs = rs[rs.deg.between(-0.5, 1.0)]
for split in ("fit", "check"):
    t = rs[rs.split == split]
    if len(t) < 50:
        continue
    out = {}
    m, u = fit("deg ~ track_temp + air_temp + C(compound) + C(circuit)", t)
    out["both_circuit_FE_no_stint_ctrl"] = dict(track_temp=coef(m, "track_temp"), air_temp=coef(m, "air_temp"))
    m, u = fit("deg ~ track_temp + air_temp + lap_start + tyre_age_start + C(compound) + C(circuit)", t)
    out["both_circuit_FE"] = dict(track_temp=coef(m, "track_temp"), air_temp=coef(m, "air_temp"), r2=round(m.rsquared, 3), n=int(m.nobs))
    m, u = fit("deg ~ track_temp + lap_start + tyre_age_start + C(compound) + C(circuit)", t); out["track_only_circuit_FE"] = dict(track_temp=coef(m, "track_temp"), r2=round(m.rsquared, 3))
    if "sw_rad" in t and t.sw_rad.notna().sum() > 50:
        m, _ = fit("deg ~ track_temp + air_temp + sw_rad + lap_start + tyre_age_start + C(compound) + C(circuit)", t)
        out["track_air_plus_radiation"] = dict(track_temp=coef(m, "track_temp"), air_temp=coef(m, "air_temp"), sw_rad=coef(m, "sw_rad"), n=int(m.nobs))
        tt = t.assign(track_minus_air=t.track_temp - t.air_temp)
        m, _ = fit("track_minus_air ~ sw_rad + cloud + C(circuit)", tt)
        out["solar_heats_track"] = dict(sw_rad=coef(m, "sw_rad"), cloud=coef(m, "cloud"), r2=round(m.rsquared, 3), n=int(m.nobs))
    m, u = fit("deg ~ track_temp + I(track_temp**2) + lap_start + tyre_age_start + C(compound) + C(circuit)", t)
    out["quadratic_track_temp"] = dict(lin=coef(m, "track_temp"), quad=coef(m, "I(track_temp ** 2)"))
    m0, _ = fit("deg ~ C(compound)", t); m1, _ = fit("deg ~ C(compound) + C(circuit)", t)
    out["variance_explained"] = dict(compound=round(m0.rsquared, 3), compound_plus_circuit=round(m1.rsquared, 3))
    p2["race_" + split] = out
res["P2_tyre_degradation"] = p2

# ---------------- P3 team pace vs density vs layout
import os
tp_path = f"{OUT}/track_profile_by_year.csv"
if os.path.exists(tp_path) and "q_best_pct" in de:
    tp = pd.read_csv(tp_path)
    q = de.dropna(subset=["q_best_pct"]).copy()
    q = q[q.q_best_pct < 5]  # drop laps that are not representative
    tq = q.groupby(["year", "held_round", "circuit", "constructor", "split"]).q_best_pct.min().reset_index()
    tq = tq.merge(tp[["year", "held_round", "full_throttle_share", "median_apex_kph", "longest_straight_m", "corners_fast_ge200", "sigma_median"]],
                  on=["year", "held_round"], how="inner")
    tq["ty"] = tq.constructor + "_" + tq.year.astype(str)
    tq["event"] = tq.year.astype(str) + "-" + tq.held_round.astype(str).str.zfill(2)
    tq["resid"] = tq.q_best_pct - tq.groupby("ty").q_best_pct.transform("mean")
    for c in ("full_throttle_share", "median_apex_kph", "longest_straight_m", "sigma_median"):
        tq["z_" + c] = (tq[c] - tq[c].mean()) / tq[c].std()
    def loeo(formula, df):
        ss_res = ss_tot = 0.0
        for ev in df.event.unique():
            tr, te = df[df.event != ev], df[df.event == ev]
            te = te[te.ty.isin(tr.ty)]
            if te.empty:
                continue
            m = smf.ols(formula, tr).fit()
            pr_ = m.predict(te)
            ss_res += float(((te.resid - pr_) ** 2).sum()); ss_tot += float((te.resid ** 2).sum())
        return round(1 - ss_res / ss_tot, 4)
    p3 = {}
    for split in ("fit",):
        t = tq[tq.split == split].dropna()
        p3["n_team_events"] = len(t); p3["n_events"] = int(t.event.nunique())
        p3["corr_sigma_vs_layout_across_events"] = t.drop_duplicates("event")[["sigma_median", "full_throttle_share", "median_apex_kph", "longest_straight_m"]].corr().round(3)["sigma_median"].to_dict()
        p3["loeo_r2"] = {
            "density_x_team": loeo("resid ~ 0 + C(ty):z_sigma_median", t),
            "layout_x_team": loeo("resid ~ 0 + C(ty):z_full_throttle_share + C(ty):z_median_apex_kph", t),
            "layout_plus_density_x_team": loeo("resid ~ 0 + C(ty):z_full_throttle_share + C(ty):z_median_apex_kph + C(ty):z_sigma_median", t),
        }
        m = smf.ols("resid ~ 0 + C(ty):z_sigma_median", t).fit()
        p3["team_density_slopes_pct_per_sd"] = {k.split("[")[1].split("]")[0]: dict(est=round(v, 3), p=round(m.pvalues[k], 3)) for k, v in m.params.items()}
        p3["n_team_year_slopes"] = len(m.params); p3["n_slopes_p_lt_0_05"] = int((m.pvalues < 0.05).sum())
        p3["sd_sigma_across_events"] = round(float(t.drop_duplicates("event").sigma_median.std()), 4)
    res["P3_team_pace_density_vs_layout"] = p3
else:
    res["P3_note"] = "needs track_profile_by_year.csv"
json.dump(res, open(f"{OUT}/physics_layers.json", "w"), indent=1, default=float)
print(json.dumps(res, indent=1, default=float)[:6000])
