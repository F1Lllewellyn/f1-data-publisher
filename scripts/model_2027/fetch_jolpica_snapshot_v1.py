#!/usr/bin/env python3
"""Fetch a frozen Jolpica (Ergast-compatible) snapshot for the 2027 offline models.

Offline/experimental. Writes raw JSON plus a SHA-256 manifest. The models read
only these frozen files, never the live API, so every replay is reproducible.

Usage: python scripts/model_2027/fetch_jolpica_snapshot_v1.py OUT_DIR [--seasons 2022-2026]
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import time
import urllib.request

BASE = "https://api.jolpi.ca/ergast/f1"


def _get(url):
    err = None
    for attempt in range(6):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "f1-model-2027-snapshot/1"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001 - retried, then re-raised
            err = e
            time.sleep(4 * (attempt + 1))
    raise err


def _paged(path, key):
    merged, off = {}, 0
    while True:
        j = _get(f"{BASE}/{path}.json?limit=100&offset={off}")
        mr = j["MRData"]
        for race in mr["RaceTable"]["Races"]:
            k = int(race["round"])
            if k in merged:
                merged[k][key] += race.get(key, [])
            else:
                merged[k] = race
        off += 100
        time.sleep(0.6)
        if off >= int(mr["total"]):
            break
    return [merged[k] for k in sorted(merged)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--seasons", default="2022-2026")
    a = ap.parse_args()
    lo, hi = (int(x) for x in a.seasons.split("-"))
    os.makedirs(a.out_dir, exist_ok=True)
    files = {}
    for y in range(lo, hi + 1):
        files[f"schedule_{y}.json"] = _get(f"{BASE}/{y}.json?limit=100")["MRData"]["RaceTable"]["Races"]
        time.sleep(0.6)
        files[f"results_{y}.json"] = _paged(f"{y}/results", "Results")
        files[f"qualifying_{y}.json"] = _paged(f"{y}/qualifying", "QualifyingResults")
        files[f"final_driver_standings_{y - 1}.json"] = _get(
            f"{BASE}/{y - 1}/driverStandings.json?limit=100")["MRData"]["StandingsTable"]["StandingsLists"]
        time.sleep(0.6)
    manifest = {"source": BASE, "fetched_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "seasons": [lo, hi], "files": {}}
    for name, obj in sorted(files.items()):
        raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
        with open(os.path.join(a.out_dir, name), "wb") as f:
            f.write(raw)
        manifest["files"][name] = {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
        print(name, len(raw))
    with open(os.path.join(a.out_dir, "SNAPSHOT_MANIFEST.json"), "w") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)


if __name__ == "__main__":
    main()
