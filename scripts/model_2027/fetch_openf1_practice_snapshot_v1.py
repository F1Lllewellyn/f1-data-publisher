#!/usr/bin/env python3
"""Freeze OpenF1 practice laps, stints and driver-team maps for the 2027 challenger.

Offline/experimental. Practice sessions only (Practice 1-3): these carry no race
outcome. Rows are trimmed to the fields the team-pace layer needs, written as
compact JSON, and hashed into OPENF1_MANIFEST.json beside the Jolpica manifest.

Usage: python scripts/model_2027/fetch_openf1_practice_snapshot_v1.py OUT_DIR --year 2026
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import time
import urllib.request

BASE = "https://api.openf1.org/v1"
LAP_FIELDS = ("driver_number", "lap_number", "lap_duration", "is_pit_out_lap", "date_start")
STINT_FIELDS = ("driver_number", "stint_number", "compound", "lap_start", "lap_end", "tyre_age_at_start")
DRIVER_FIELDS = ("driver_number", "name_acronym", "team_name", "full_name")


def _get(url):
    err = None
    for attempt in range(8):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "f1-model-2027-snapshot/1"})
            with urllib.request.urlopen(req, timeout=90) as r:
                out = json.load(r)
            time.sleep(2.2)  # stay well under the public rate limit
            return out
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(6 * (attempt + 1))
    raise err


def _trim(rows, fields):
    return [{k: r.get(k) for k in fields} for r in rows]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--year", type=int, default=2026)
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)
    sessions = [s for s in _get(f"{BASE}/sessions?year={a.year}")
                if s.get("session_name", "").startswith("Practice") and not s.get("is_cancelled")]
    data = {"year": a.year, "sessions": []}
    for s in sorted(sessions, key=lambda s: s["date_start"]):
        k = s["session_key"]
        entry = {k2: s.get(k2) for k2 in ("session_key", "meeting_key", "session_name", "date_start", "date_end",
                                           "circuit_short_name", "country_name")}
        entry["laps"] = _trim(_get(f"{BASE}/laps?session_key={k}"), LAP_FIELDS)
        entry["stints"] = _trim(_get(f"{BASE}/stints?session_key={k}"), STINT_FIELDS)
        entry["drivers"] = _trim(_get(f"{BASE}/drivers?session_key={k}"), DRIVER_FIELDS)
        data["sessions"].append(entry)
        print(k, s["session_name"], s.get("circuit_short_name"), len(entry["laps"]), flush=True)
    name = f"openf1_practice_{a.year}.json"
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    with open(os.path.join(a.out_dir, name), "wb") as f:
        f.write(raw)
    man = {"source": BASE, "fetched_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "files": {name: {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}}}
    with open(os.path.join(a.out_dir, "OPENF1_MANIFEST.json"), "w") as f:
        json.dump(man, f, indent=2, sort_keys=True)
    print(name, len(raw))


if __name__ == "__main__":
    main()
