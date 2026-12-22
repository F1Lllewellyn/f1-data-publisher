#!/usr/bin/env python3
"""Open-Meteo historical archive (ERA5-based reanalysis, hourly) for each race weekend:
shortwave, direct and diffuse radiation, cloud cover, 2 m temperature, in UTC.
Coordinates from Jolpica circuit records. Saved into the same raw store + manifest.
This is modelled (reanalysis) weather at ~25 km grid, not a trackside measurement.
"""
import glob, gzip, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import capture_openf1_jolpica as c

RAW = sys.argv[1]
c.OUT, c.MAN = RAW, os.path.join(RAW, "capture_manifest.csv")
c.SPACING["openmeteo"] = 4.0
c._last["openmeteo"] = 0.0
VARS = "shortwave_radiation,direct_radiation,diffuse_radiation,cloud_cover,temperature_2m"


def jl(p):
    with gzip.open(p) as f:
        return json.load(f)


coords = {}
for p in glob.glob(f"{RAW}/jolpica/*/*results*.json.gz"):
    for r in jl(p)["MRData"]["RaceTable"]["Races"]:
        L = r["Circuit"]["Location"]
        coords[r["date"]] = (float(L["lat"]), float(L["long"]))
for y in (2023, 2024, 2025, 2026):
    hp = f"{RAW}/held_rounds_{y}.json"
    if not os.path.exists(hp):
        continue
    ses = jl(f"{RAW}/openf1/{y}/sessions.json.gz")
    for mk_s, rnd in sorted(json.load(open(hp)).items(), key=lambda kv: kv[1]):
        if y == 2026 and rnd > c.DEV_2026_MAX_HELD_ROUND:
            continue
        ms = [s for s in ses if s["meeting_key"] == int(mk_s)]
        race = next(s for s in ms if s["session_name"] == "Race")
        d = race["date_start"][:10]
        ll = coords.get(d) or next((v for k, v in coords.items() if abs(int(k.replace("-", "")) - int(d.replace("-", ""))) <= 1), None)
        if ll is None:
            print("no coords", y, rnd); continue
        start = min(s["date_start"][:10] for s in ms)
        url = (f"https://archive-api.open-meteo.com/v1/archive?latitude={ll[0]}&longitude={ll[1]}"
               f"&start_date={start}&end_date={d}&hourly={VARS}&timezone=UTC")
        c.get("openmeteo", url, f"openmeteo/{y}/m{mk_s}_hourly.json.gz")
        print(c.now(), "solar", y, rnd, flush=True)
