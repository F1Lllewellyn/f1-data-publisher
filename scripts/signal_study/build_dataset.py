#!/usr/bin/env python3
"""Build the practice-to-result dataset for the signal discovery study.

Input: raw store from capture_openf1_jolpica.py. Output (CSV) into OUT:
  driver_event.csv   one row per driver per race weekend: pre-lock practice signals + targets
  practice_runs.csv  one row per practice long run (>=5 clean laps) with weather at run time
  race_stints.csv    one row per race stint (>=8 clean laps) with weather at run time
  event_weather.csv  one row per session with weather medians and air density
Pre-lock rule (D2): only practice sessions that END before the earliest of
qualifying / sprint qualifying count as pre-lock signals.
"""
import csv, glob, gzip, json, math, os, sys, statistics as st
from collections import defaultdict
from datetime import datetime

RAW, OUT = sys.argv[1], sys.argv[2]
os.makedirs(OUT, exist_ok=True)
FP = {"Practice 1": "fp1", "Practice 2": "fp2", "Practice 3": "fp3"}
SQ = {"Sprint Qualifying", "Sprint Shootout"}
STREET = {"Monaco", "Baku", "Singapore", "Jeddah", "Las Vegas", "Miami", "Melbourne", "Montreal", "Madrid"}


def jl(p):
    with gzip.open(p) as f:
        return json.load(f)


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else None


def med(x):
    x = [v for v in x if v is not None]
    return st.median(x) if x else None


def slope(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    return None if sxx == 0 else sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx


def density(t_c, p_hpa, rh):
    if None in (t_c, p_hpa, rh):
        return None
    tk = t_c + 273.15
    es = 6.1078 * 10 ** (7.5 * t_c / (t_c + 237.3))
    pv = rh / 100 * es
    return ((p_hpa - pv) * 100) / (287.058 * tk) + (pv * 100) / (461.495 * tk)


def weather_at(wx, t):
    """nearest weather sample (OpenF1 ~1/min) to time t"""
    if not wx or t is None:
        return {}
    best = min(wx, key=lambda w: abs(w["_t"] - t))
    return best if abs(best["_t"] - t) < 900 else {}


def stint_runs(laps, stints, min_clean):
    """yield (driver, compound, [(tyre_age, lap_time, t)]) clean-lap runs"""
    by_drv = defaultdict(list)
    for l in laps:
        by_drv[l["driver_number"]].append(l)
    for s in stints:
        d = s["driver_number"]
        ls = [l for l in by_drv.get(d, []) if s.get("lap_start") and s.get("lap_end")
              and s["lap_start"] <= l["lap_number"] <= s["lap_end"]
              and not l.get("is_pit_out_lap") and l.get("lap_duration")]
        if len(ls) < min_clean:
            continue
        m = st.median(l["lap_duration"] for l in ls)
        # representative laps: within -3%/+2.5% of the stint median (drops push laps,
        # cool-down laps, in-laps and yellow-flag laps)
        clean = [l for l in ls if m * 0.97 <= l["lap_duration"] <= m * 1.025]
        if len(clean) < min_clean:
            continue
        age0 = s.get("tyre_age_at_start") or 0
        pts = [(age0 + l["lap_number"] - s["lap_start"], l["lap_duration"], ts(l["date_start"])) for l in clean]
        yield d, (s.get("compound") or "UNKNOWN").upper(), pts, s


def load_solar(year, mk):
    p = f"{RAW}/openmeteo/{year}/m{mk}_hourly.json.gz"
    if not os.path.exists(p):
        return None
    h = jl(p).get("hourly") or {}
    if "time" not in h:
        return None
    t = [ts(x + ":00+00:00") for x in h["time"]]
    return t, h


def solar_at(sol, t):
    """linear interpolation of hourly reanalysis at time t (hourly values are means over the preceding hour)"""
    if sol is None or t is None:
        return {}
    tt, h = sol
    out = {}
    for k, name in (("shortwave_radiation", "sw_rad"), ("direct_radiation", "dir_rad"), ("diffuse_radiation", "dif_rad"), ("cloud_cover", "cloud")):
        v = h.get(k)
        if not v:
            continue
        for i in range(len(tt) - 1):
            if tt[i] <= t + 1800 <= tt[i + 1] and v[i] is not None and v[i + 1] is not None:
                f = (t + 1800 - tt[i]) / (tt[i + 1] - tt[i])
                out[name] = v[i] + f * (v[i + 1] - v[i])
                break
    return out


def jolpica_races(year):
    out = {}
    for kind in ("results", "qualifying", "sprint"):
        for p in sorted(glob.glob(f"{RAW}/jolpica/{year}/*{kind}*.json.gz")):
            for r in jl(p)["MRData"]["RaceTable"]["Races"]:
                key = r["date"]
                e = out.setdefault(key, {"name": r["raceName"], "round": r["round"], "circuit": r["Circuit"]["circuitId"],
                                         "res": {}, "q": {}, "spr": {}})
                if kind == "results":
                    for x in r.get("Results", []):
                        e["res"][int(x["number"])] = x
                elif kind == "qualifying":
                    for x in r.get("QualifyingResults", []):
                        e["q"][int(x["number"])] = x
                else:
                    for x in r.get("SprintResults", []):
                        e["spr"][int(x["number"])] = x
    return out


driver_rows, run_rows, rstint_rows, wx_rows = [], [], [], []
for year in (2023, 2024, 2025, 2026):
    if not os.path.exists(f"{RAW}/held_rounds_{year}.json"):
        continue
    sessions = jl(f"{RAW}/openf1/{year}/sessions.json.gz")
    held = json.load(open(f"{RAW}/held_rounds_{year}.json"))
    jr = jolpica_races(year)
    for mk_s, rnd in sorted(held.items(), key=lambda kv: kv[1]):
        mk = int(mk_s)
        mdir = f"{RAW}/openf1/{year}/m{mk}"
        if not os.path.isdir(mdir):
            continue
        ms = [s for s in sessions if s["meeting_key"] == mk and not s.get("is_cancelled")]
        race_s = next(s for s in ms if s["session_name"] == "Race")
        jdate = race_s["date_start"][:10]
        je = jr.get(jdate) or next((v for k, v in jr.items()
                                    if abs(ts(k + "T00:00:00+00:00") - ts(jdate + "T00:00:00+00:00")) <= 86400), None)
        if je is None or not je["res"]:
            print("WARN no jolpica results", year, rnd, race_s["location"]); continue
        sprint_wk = any(s["session_name"] in SQ for s in ms)
        quali_like = [ts(s["date_start"]) for s in ms if s["session_name"] == "Qualifying" or s["session_name"] in SQ]
        lock_t = min(quali_like)
        sol = load_solar(year, mk)
        drv = jl(f"{mdir}/drivers.json.gz")
        team = {}
        for d in drv:
            team.setdefault(d["driver_number"], d.get("team_name"))
        circuit = race_s["circuit_short_name"]
        ev = dict(year=year, held_round=rnd, meeting_key=mk, circuit=circuit, location=race_s["location"],
                  jolpica_circuit=je["circuit"], sprint_weekend=int(sprint_wk), street=int(circuit in STREET or race_s["location"] in STREET),
                  split=("fit" if year < 2026 else "check"))
        sig = defaultdict(dict)  # driver -> signal -> value
        sess_field = {}
        for s in sorted(ms, key=lambda s: s["date_start"]):
            sk, nm = s["session_key"], s["session_name"]
            tag = FP.get(nm) or {"Qualifying": "q", "Sprint": "spr", "Race": "race"}.get(nm) or ("sq" if nm in SQ else None)
            if tag is None:
                continue
            try:
                laps = jl(f"{mdir}/s{sk}_laps.json.gz"); stints = jl(f"{mdir}/s{sk}_stints.json.gz"); wx = jl(f"{mdir}/s{sk}_weather.json.gz")
            except FileNotFoundError:
                continue
            for w in wx:
                w["_t"] = ts(w["date"])
            def wm(k):
                return med([w.get(k) for w in wx])
            T, P, H, TT = wm("air_temperature"), wm("pressure"), wm("humidity"), wm("track_temperature")
            rain = any((w.get("rainfall") or 0) > 0 for w in wx)
            wrow = dict(ev, session=tag, session_key=sk, air_temp=T, track_temp=TT, track_minus_air=(TT - T) if None not in (TT, T) else None,
                        humidity=H, pressure=P, wind=wm("wind_speed"), rain=int(rain), air_density=density(T, P, H),
                        prelock=int(tag.startswith("fp") and ts(s["date_end"]) <= lock_t),
                        **solar_at(sol, (ts(s["date_start"]) + ts(s["date_end"])) / 2))
            valid = [l for l in laps if l.get("lap_duration") and not l.get("is_pit_out_lap")]
            sbest = min((l["lap_duration"] for l in valid), default=None)
            wrow["field_st_speed_med"] = med([max((l["st_speed"] or 0) for l in valid if l["driver_number"] == d) or None
                                             for d in {l["driver_number"] for l in valid}])
            wrow["session_best_lap"] = sbest
            wx_rows.append(wrow)
            if tag == "q" and sbest:
                for l in valid:
                    k = sig[l["driver_number"]]
                    k["q_best_lap"] = min(k.get("q_best_lap", 9e9), l["lap_duration"])
                for d0 in list(sig):
                    if "q_best_lap" in sig[d0]:
                        sig[d0]["q_best_pct"] = 100 * (sig[d0]["q_best_lap"] / sbest - 1)
            if tag in ("race", "spr", "q", "sq"):
                if tag == "race":
                    for d, comp, pts, so in stint_runs(laps, stints, 8):
                        mid = pts[len(pts) // 2][2]
                        w = weather_at(wx, mid)
                        rstint_rows.append(dict(ev, driver=d, team=team.get(d), compound=comp, n=len(pts), stint_number=so.get('stint_number'), lap_start=so.get('lap_start'), tyre_age_start=so.get('tyre_age_at_start'),
                                                deg_s_per_lap=slope([p[0] for p in pts], [p[1] for p in pts]),
                                                pace_med=med([p[1] for p in pts]), track_temp=w.get("track_temperature"),
                                                air_temp=w.get("air_temperature"), humidity=w.get("humidity"),
                                                air_density=density(w.get("air_temperature"), w.get("pressure"), w.get("humidity")), rain=int(rain), **solar_at(sol, mid)))
                continue
            if not wrow["prelock"]:
                continue
            # --- practice signals (pre-lock only)
            by = defaultdict(list)
            for l in valid:
                by[l["driver_number"]].append(l)
            all_laps = defaultdict(int)
            for l in laps:
                if l.get("lap_duration"):
                    all_laps[l["driver_number"]] += 1
            fld_n = med(list(all_laps.values())) or 0
            sb = [min((l.get(f"duration_sector_{i}") or 9e9) for l in valid) for i in (1, 2, 3)]
            for d, ls in by.items():
                b = min(l["lap_duration"] for l in ls)
                sig[d][f"{tag}_short_pct"] = 100 * (b / sbest - 1)
                sig[d][f"{tag}_laps"] = all_laps[d]
                sig[d][f"{tag}_laps_ratio"] = all_laps[d] / fld_n if fld_n else None
                sp = [l["st_speed"] for l in ls if l.get("st_speed") and l["st_speed"] < 380]
                sig[d][f"{tag}_st_max"] = max(sp) if sp else None
                for i in (1, 2, 3):
                    bs = min((l.get(f"duration_sector_{i}") or 9e9) for l in ls)
                    sig[d][f"{tag}_s{i}_pct"] = 100 * (bs / sb[i - 1] - 1) if bs < 9e8 and sb[i - 1] < 9e8 else None
            for d in team:
                if d not in by:
                    sig[d][f"{tag}_laps"] = all_laps.get(d, 0)
                    sig[d][f"{tag}_laps_ratio"] = (all_laps.get(d, 0) / fld_n) if fld_n else None
            runs = list(stint_runs(laps, stints, 5))
            comp_med = defaultdict(list)
            for d, comp, pts, so in runs:
                comp_med[comp].append(med([p[1] for p in pts]))
            for d, comp, pts, so in runs:
                pace = med([p[1] for p in pts])
                cm = med(comp_med[comp])
                rel = 100 * (pace / cm - 1) if cm else None
                dg = slope([p[0] for p in pts], [p[1] for p in pts])
                w = weather_at(wx, pts[len(pts) // 2][2])
                run_rows.append(dict(ev, session=tag, driver=d, team=team.get(d), compound=comp, n=len(pts), tyre_age_start=so.get('tyre_age_at_start'), run_mid_utc=pts[len(pts)//2][2], deg_s_per_lap=dg,
                                     pace_rel_compound_pct=rel, n_same_compound=len(comp_med[comp]),
                                     track_temp=w.get("track_temperature"), air_temp=w.get("air_temperature"),
                                     humidity=w.get("humidity"), air_density=density(w.get("air_temperature"), w.get("pressure"), w.get("humidity")),
                                     rain=int(rain), **solar_at(sol, pts[len(pts) // 2][2])))
                if len(comp_med[comp]) >= 4:
                    k = f"{tag}_long_pct"
                    sig[d][k] = min(sig[d].get(k, 99), rel)
                    if dg is not None:
                        sig[d].setdefault(f"{tag}_deg_list", []).append(dg)
        # --- assemble driver rows with targets
        for num, rx in je["res"].items():
            q = je["q"].get(num)
            s = sig.get(num, {})
            row = dict(ev, driver=num, code=rx["Driver"].get("code"), team=team.get(num) or rx["Constructor"]["name"],
                       constructor=rx["Constructor"]["constructorId"], grid=int(rx["grid"]) if rx["grid"] != "0" else None,
                       quali_pos=int(q["position"]) if q else None,
                       classified=int(rx["positionText"].isdigit()), finish_pos=int(rx["position"]), status=rx["status"])
            for k, v in s.items():
                if k.endswith("_deg_list"):
                    row[k.replace("_list", "")] = med(v)
                else:
                    row[k] = v
            # weekend aggregates over available pre-lock FP sessions
            fps = [t for t in ("fp1", "fp2", "fp3") if f"{t}_laps" in s]
            def agg(suffix, fn=min):
                v = [s[f"{t}_{suffix}"] for t in fps if s.get(f"{t}_{suffix}") is not None]
                return fn(v) if v else None
            row["fp_n_sessions"] = len(fps)
            row["fp_best_short_pct"] = agg("short_pct")
            row["fp_best_long_pct"] = agg("long_pct")
            row["fp_last_short_pct"] = s.get(f"{fps[-1]}_short_pct") if fps else None
            row["fp_total_laps"] = sum(s.get(f"{t}_laps", 0) for t in fps)
            row["fp_min_laps_ratio"] = agg("laps_ratio")
            row["fp_st_max"] = agg("st_max", max)
            for i in (1, 2, 3):
                row[f"fp_s{i}_pct"] = agg(f"s{i}_pct")
            dl = [x for t in fps for x in s.get(f"{t}_deg_list", [])]
            row["fp_deg_med"] = med(dl)
            if s.get("fp3_short_pct") is not None and s.get("fp2_short_pct") is not None:
                row["fp3_minus_fp2_short"] = s["fp3_short_pct"] - s["fp2_short_pct"]
            driver_rows.append(row)
        print("built", year, rnd, circuit, "fp sessions pre-lock:",
              sorted({k.split('_')[0] for d in sig.values() for k in d}), flush=True)


def dump(name, rows):
    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    with open(os.path.join(OUT, name), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    print(name, len(rows))


dump("driver_event.csv", driver_rows)
dump("practice_runs.csv", run_rows)
dump("race_stints.csv", rstint_rows)
dump("event_weather.csv", wx_rows)
