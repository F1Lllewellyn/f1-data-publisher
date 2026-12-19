#!/usr/bin/env python3
"""Track profile index: one row per circuit layout version (circuit x year, merged into one
version when the derived geometry matches the previous year within tolerance).

Every field carries its provenance in track_profile_fields.csv. Geometry is DERIVED from the
3 fastest qualifying laps (OpenF1 car_data ~3.7 Hz + location); values are medians over laps
with the spread across laps as a precision check. Line spread (a lower bound on usable track
width) comes from race location traces of 3 cars. Environment fields come from OpenF1 weather.
Pit-lane loss, safety-car/VSC/red-flag counts and on-track position changes come from the race.
"""
import gzip, json, math, os, sys, glob
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import track_geometry as tg

RAW, DS, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
RHO0 = 1.225


def jl(p):
    with gzip.open(p) as f:
        return json.load(f)


def ts(s):
    return pd.Timestamp(s).timestamp()


def line_spread(ref_xy, traces):
    """lateral offsets of other traces from a reference lap line, per 10 m of the reference"""
    from scipy.spatial import cKDTree
    tree = cKDTree(ref_xy)
    d = np.diff(ref_xy, axis=0); d = np.vstack([d, d[-1:]])
    nrm = np.c_[-d[:, 1], d[:, 0]] / (np.linalg.norm(d, axis=1)[:, None] + 1e-9)
    offs = [[] for _ in range(len(ref_xy))]
    for tr in traces:
        dist, idx = tree.query(tr, distance_upper_bound=25)
        ok = np.isfinite(dist)
        for p, i in zip(tr[ok], idx[ok]):
            offs[i].append(float(np.dot(p - ref_xy[i], nrm[i])))
    spread = []
    for i in range(0, len(offs), 2):  # 5 m grid -> every 10 m
        o = sum(offs[i:i + 2], [])
        if len(o) >= 30:
            spread.append(np.percentile(o, 99) - np.percentile(o, 1))
    return np.array(spread)


ses_all = {y: jl(f"{RAW}/openf1/{y}/sessions.json.gz") for y in (2023, 2024, 2025, 2026) if os.path.exists(f"{RAW}/openf1/{y}/sessions.json.gz")}
w = pd.read_csv(f"{DS}/event_weather.csv")
rows, corners_out = [], []
for y, ses in ses_all.items():
    held = json.load(open(f"{RAW}/held_rounds_{y}.json"))
    for mk_s, rnd in sorted(held.items(), key=lambda kv: kv[1]):
        mk = int(mk_s); mdir = f"{RAW}/openf1/{y}/m{mk}"
        if not os.path.exists(f"{mdir}/trk_q0_car_data.json.gz"):
            continue
        ms = [s for s in ses if s["meeting_key"] == mk]
        race = next(s for s in ms if s["session_name"] == "Race")
        geo, cl, ref = [], [], None
        for k in range(3):
            try:
                car, loc = jl(f"{mdir}/trk_q{k}_car_data.json.gz"), jl(f"{mdir}/trk_q{k}_location.json.gz")
                lap = json.load(open(f"{mdir}/trk_q{k}_lap.json"))
            except FileNotFoundError:
                continue
            t0, t1 = ts(lap["date_start"]), ts(lap["date_start"]) + lap["lap_duration"]
            car = [r for r in car if t0 <= ts(r["date"]) <= t1]
            loc = [r for r in loc if t0 <= ts(r["date"]) <= t1]
            g = tg.geometry(car, loc)
            if g is None:
                continue
            geo.append(g[0]); cl.append(g[1])
            if ref is None:
                sc = g[0]["xy_scale_m_per_unit"]
                ref = (np.array([[r["x"], r["y"]] for r in sorted(loc, key=lambda r: r["date"])], float), sc)
        if not geo:
            continue
        G = pd.DataFrame(geo)
        row = dict(year=y, held_round=rnd, meeting_key=mk, circuit=race["circuit_short_name"], location=race["location"],
                   country=race["country_name"], circuit_key=race["circuit_key"], laps_used=len(G))
        for c in G.columns:
            row[c] = float(G[c].median())
        row["lap_length_spread_m"] = float(G.lap_length_m.max() - G.lap_length_m.min())
        row["corners_n_spread"] = int(G.corners_n.max() - G.corners_n.min())
        for c in cl[0]:
            corners_out.append(dict(year=y, circuit=row["circuit"], **c))
        # line spread (usable-width lower bound) from race traces
        if ref is not None:
            # densify reference to ~5 m
            rxy, sc = ref
            seg = np.linalg.norm(np.diff(rxy, axis=0), axis=1) * sc
            s = np.r_[0, np.cumsum(seg)]
            grid = np.arange(0, s[-1], 5.0)
            R = np.c_[np.interp(grid, s, rxy[:, 0]), np.interp(grid, s, rxy[:, 1])] * sc
            traces = []
            for f in glob.glob(f"{mdir}/trk_race_loc_d*.json.gz"):
                L = jl(f)
                if L:
                    traces.append(np.array([[r["x"], r["y"]] for r in L], float) * sc)
            if traces:
                sp = line_spread(R, traces)
                if len(sp):
                    row["line_spread_median_m"] = round(float(np.median(sp)), 1)
                    row["line_spread_p10_m"] = round(float(np.percentile(sp, 10)), 1)
                    row["line_spread_p90_m"] = round(float(np.percentile(sp, 90)), 1)
        # race control: SC, VSC, red flags
        rc = glob.glob(f"{mdir}/s{race['session_key']}_race_control.json.gz")
        if rc:
            msgs = jl(rc[0])
            txt = [(m.get("message") or "").upper() for m in msgs]
            row["sc_deployments"] = sum(("SAFETY CAR DEPLOYED" in t) and ("VIRTUAL" not in t) for t in txt)
            row["vsc_deployments"] = sum("VIRTUAL SAFETY CAR DEPLOYED" in t for t in txt)
            row["red_flags"] = sum((m.get("flag") == "RED") for m in msgs)
            row["track_limit_deletions"] = sum("DELETED" in t and "TRACK LIMITS" in t for t in txt)
        # pit-lane loss: in-lap + out-lap - 2 x driver median green lap (green-flag race laps)
        lp = f"{mdir}/s{race['session_key']}_laps.json.gz"
        if os.path.exists(lp):
            laps = jl(lp)
            by = {}
            for l in laps:
                by.setdefault(l["driver_number"], {})[l["lap_number"]] = l
            losses = []
            for dn, L in by.items():
                good = [l["lap_duration"] for l in L.values() if l.get("lap_duration") and not l.get("is_pit_out_lap")]
                if len(good) < 10:
                    continue
                medg = float(np.median(good))
                for n, l in L.items():
                    if l.get("is_pit_out_lap") and n > 1 and (n - 1) in L and l.get("lap_duration") and L[n - 1].get("lap_duration"):
                        loss = l["lap_duration"] + L[n - 1]["lap_duration"] - 2 * medg
                        if 10 < loss < 45:
                            losses.append(loss)
            if losses:
                row["pit_loss_s_median"] = round(float(np.median(losses)), 2)
                row["pit_loss_n"] = len(losses)
        # on-track position changes per lap (excl. lap 1 window and pit-affected cars)
        pp = glob.glob(f"{mdir}/s{race['session_key']}_position.json.gz")
        if pp and os.path.exists(lp):
            pos = sorted(jl(pp[0]), key=lambda r: r["date"])
            pit_t = []
            for dn, L in by.items():
                for n, l in L.items():
                    if l.get("is_pit_out_lap") and l.get("date_start"):
                        pit_t.append((dn, ts(l["date_start"])))
            start = ts(race["date_start"])
            lap1_end = start + 360
            last = {}
            changes = 0
            for r in pos:
                t = ts(r["date"]); dn = r["driver_number"]
                if dn in last and r["position"] < last[dn] and t > lap1_end:
                    if not any(abs(t - pt) < 150 for d2, pt in pit_t):
                        changes += 1
                last[dn] = r["position"]
            row["onTrack_gains_excl_lap1_pits"] = changes
        # environment from sessions of this weekend
        we = w[(w.year == y) & (w.held_round == rnd)]
        row["sigma_median"] = round(float((we.air_density / RHO0).median()), 4)
        row["sigma_min"] = round(float((we.air_density / RHO0).min()), 4)
        row["sigma_max"] = round(float((we.air_density / RHO0).max()), 4)
        row["pressure_hpa_median"] = float(we.pressure.median())
        row["altitude_m_from_pressure"] = round(44330.0 * (1 - (float(we.pressure.median()) / 1013.25) ** (1 / 5.255)), 0)
        for c in ("air_temp", "track_temp", "humidity", "wind"):
            row[f"{c}_min"], row[f"{c}_max"] = float(we[c].min()), float(we[c].max())
        row["track_minus_air_median"] = float(we.track_minus_air.median())
        row["any_rain_sessions"] = int(we.rain.sum())
        # track evolution proxy: FP1 best -> qualifying best (mixes fuel/program; not pure rubber)
        b = we.set_index("session").session_best_lap
        if "fp1" in b and "q" in b and pd.notna(b["fp1"]) and pd.notna(b["q"]):
            row["fp1_to_q_best_gain_pct"] = round(100 * (1 - b["q"] / b["fp1"]), 2)
        rows.append(row)
        print("profile", y, rnd, row["circuit"], row.get("lap_length_m"), row.get("corners_n"), row.get("line_spread_median_m"), flush=True)

P = pd.DataFrame(rows).sort_values(["circuit", "year"])
# layout versions: new version when derived lap length moves > 1.0% or corner count by >= 2 vs previous year
ver, vid = [], {}
for c, g in P.groupby("circuit"):
    prev, k = None, 0
    for i, r in g.iterrows():
        if prev is None or abs(r.lap_length_m / prev.lap_length_m - 1) > 0.01 or abs(r.corners_n - prev.corners_n) >= 2:
            k += 1
        vid[i] = f"{c.replace(' ', '_')}_v{k}"
        prev = r
P["layout_version"] = pd.Series(vid)
P.to_csv(f"{OUT}/track_profile_by_year.csv", index=False)
num = P.select_dtypes("number").columns.difference(["year", "held_round", "meeting_key", "circuit_key"])
V = P.groupby(["layout_version", "circuit"]).agg({**{c: "median" for c in num}, "year": lambda s: ",".join(map(str, sorted(s)))}).reset_index()
V.to_csv(f"{OUT}/track_profile_index.csv", index=False)
pd.DataFrame(corners_out).to_csv(f"{OUT}/track_corners.csv", index=False)
print("versions", len(V), "rows", len(P))
