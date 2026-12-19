#!/usr/bin/env python3
"""Capture OpenF1 high-rate data needed for the track profile index.
Per race weekend (same scope as capture_openf1_jolpica.py, 2026 R12-23 never fetched):
  qualifying: car_data + location for the 3 fastest laps (distinct drivers)
  race: location for 3 drivers (finishers, spread through the field), race_control, position
Reuses the raw store, manifest and rate limiting of capture_openf1_jolpica.
"""
import gzip, json, os, sys
from datetime import datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capture_openf1_jolpica as c

RAW = sys.argv[1]
c.OUT, c.MAN = RAW, os.path.join(RAW, "capture_manifest.csv")
OF = c.OF


def jl(p):
    with gzip.open(p) as f:
        return json.load(f)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.%f")


for y in (2023, 2024, 2025, 2026):
    hp = f"{RAW}/held_rounds_{y}.json"
    if not os.path.exists(hp):
        continue
    held = json.load(open(hp))
    ses = jl(f"{RAW}/openf1/{y}/sessions.json.gz")
    for mk_s, rnd in sorted(held.items(), key=lambda kv: kv[1]):
        mk = int(mk_s)
        if y == 2026 and rnd > c.DEV_2026_MAX_HELD_ROUND:
            continue
        mdir = f"openf1/{y}/m{mk}"
        ms = [s for s in ses if s["meeting_key"] == mk and not s.get("is_cancelled")]
        q = next((s for s in ms if s["session_name"] == "Qualifying"), None)
        r = next((s for s in ms if s["session_name"] == "Race"), None)
        if q and os.path.exists(f"{RAW}/{mdir}/s{q['session_key']}_laps.json.gz"):
            laps = [l for l in jl(f"{RAW}/{mdir}/s{q['session_key']}_laps.json.gz") if l.get("lap_duration") and l.get("date_start")]
            laps.sort(key=lambda l: l["lap_duration"])
            seen = []
            for l in laps:
                if l["driver_number"] in [s["driver_number"] for s in seen]:
                    continue
                seen.append(l)
                if len(seen) == 3:
                    break
            for k, l in enumerate(seen):
                t0 = datetime.fromisoformat(l["date_start"]) - timedelta(seconds=1)
                t1 = t0 + timedelta(seconds=l["lap_duration"] + 2)
                for ep in ("car_data", "location"):
                    c.get("openf1", f"{OF}/{ep}?session_key={q['session_key']}&driver_number={l['driver_number']}&date>={iso(t0)}&date<={iso(t1)}",
                          f"{mdir}/trk_q{k}_{ep}.json.gz")
                with open(f"{RAW}/{mdir}/trk_q{k}_lap.json", "w") as f:
                    json.dump(l, f)
        if r and os.path.exists(f"{RAW}/{mdir}/s{r['session_key']}_laps.json.gz"):
            rl = jl(f"{RAW}/{mdir}/s{r['session_key']}_laps.json.gz")
            nl = {}
            for l in rl:
                nl[l["driver_number"]] = max(nl.get(l["driver_number"], 0), l["lap_number"])
            full = sorted([d for d, n in nl.items() if n >= max(nl.values()) - 1])
            pick = [full[i] for i in sorted({0, len(full) // 2, len(full) - 1})] if full else []
            for d in pick:
                c.get("openf1", f"{OF}/location?session_key={r['session_key']}&driver_number={d}",
                      f"{mdir}/trk_race_loc_d{d}.json.gz")
            c.get("openf1", f"{OF}/race_control?session_key={r['session_key']}", f"{mdir}/s{r['session_key']}_race_control.json.gz")
            c.get("openf1", f"{OF}/position?session_key={r['session_key']}", f"{mdir}/s{r['session_key']}_position.json.gz")
        print(c.now(), y, rnd, "track capture done", flush=True)
print(c.now(), "TRACK CAPTURE COMPLETE", flush=True)
