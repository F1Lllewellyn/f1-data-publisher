#!/usr/bin/env python3
"""Offline capture for the signal discovery study (2023-2025 fit, 2026 R1-11 check).

Pulls OpenF1 (laps, stints, weather per session; drivers per meeting) and Jolpica
(race results, qualifying, sprint) into a raw store. Every response is saved gzipped
with its URL, UTC retrieval time and SHA-256 in capture_manifest.csv.
2026 rounds 12-23 are SEALED and never fetched.
Resume-safe: an existing raw file is not refetched.
"""
import csv, gzip, hashlib, json, os, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone

OUT = sys.argv[1] if len(sys.argv) > 1 else "raw"
YEARS = [2023, 2024, 2025, 2026]
DEV_2026_MAX_HELD_ROUND = 11
OF = "https://api.openf1.org/v1"
JO = "https://api.jolpi.ca/ergast/f1"
SPACING = {"openf1": 2.1, "jolpica": 0.6}
_last = {"openf1": 0.0, "jolpica": 0.0}
MAN = os.path.join(OUT, "capture_manifest.csv")


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get(src, url, path):
    full = os.path.join(OUT, path)
    if os.path.exists(full):
        with gzip.open(full) as f:
            return json.load(f)
    for attempt in range(6):
        wait = SPACING[src] - (time.time() - _last[src])
        if wait > 0:
            time.sleep(wait)
        _last[src] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "f1-signal-study/1"})
            with urllib.request.urlopen(req, timeout=90) as r:
                body = r.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                body = b"[]"
                break
            time.sleep(10 * (attempt + 1))
        except Exception:
            time.sleep(10 * (attempt + 1))
    else:
        raise RuntimeError("failed " + url)
    data = json.loads(body)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with gzip.open(full, "wb") as f:
        f.write(body)
    new = not os.path.exists(MAN)
    with open(MAN, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["retrieved_utc", "source", "url", "path", "bytes", "sha256_raw"])
        w.writerow([now(), src, url, path, len(body), hashlib.sha256(body).hexdigest()])
    return data


def jolpica_all(year, kind):
    rows, off = [], 0
    while True:
        d = get("jolpica", f"{JO}/{year}/{kind}.json?limit=100&offset={off}",
                f"jolpica/{year}/{kind}_{off:05d}.json.gz")
        mr = d["MRData"]
        races = mr["RaceTable"]["Races"]
        rows.append(d)
        off += int(mr["limit"])
        if off >= int(mr["total"]):
            return rows


def main():
    os.makedirs(OUT, exist_ok=True)
    for y in YEARS:
        meetings = get("openf1", f"{OF}/meetings?year={y}", f"openf1/{y}/meetings.json.gz")
        sessions = get("openf1", f"{OF}/sessions?year={y}", f"openf1/{y}/sessions.json.gz")
        # race weekends only (drop testing), chronological held order
        race_meetings = sorted({s["meeting_key"]: s["date_start"] for s in sessions
                                if s["session_name"] == "Race" and not s.get("is_cancelled")}.items(),
                               key=lambda kv: kv[1])
        held = {mk: i + 1 for i, (mk, _) in enumerate(race_meetings)}
        allowed = {mk for mk, r in held.items() if y < 2026 or r <= DEV_2026_MAX_HELD_ROUND}
        with open(os.path.join(OUT, f"held_rounds_{y}.json"), "w") as f:
            json.dump({str(k): v for k, v in held.items()}, f)
        for mk in sorted(allowed, key=lambda m: held[m]):
            get("openf1", f"{OF}/drivers?meeting_key={mk}", f"openf1/{y}/m{mk}/drivers.json.gz")
            for s in sessions:
                if s["meeting_key"] != mk or s.get("is_cancelled"):
                    continue
                sk = s["session_key"]
                for ep in ("laps", "stints", "weather"):
                    get("openf1", f"{OF}/{ep}?session_key={sk}", f"openf1/{y}/m{mk}/s{sk}_{ep}.json.gz")
            print(now(), y, "held round", held[mk], "meeting", mk, "done", flush=True)
        if y < 2026:
            for kind in ("results", "qualifying", "sprint"):
                jolpica_all(y, kind)
        else:
            # 2026: fetch per round only for held rounds 1-11 (sealed rounds never requested)
            sched = get("jolpica", f"{JO}/2026.json?limit=100", "jolpica/2026/schedule.json.gz")
            races = sorted(sched["MRData"]["RaceTable"]["Races"], key=lambda r: r["date"])
            dev = [r for r in races if r["date"] <= max(s["date_start"][:10] for s in sessions
                   if s["meeting_key"] in allowed and s["session_name"] == "Race")]
            with open(os.path.join(OUT, "jolpica_2026_dev_rounds.json"), "w") as f:
                json.dump([[r["round"], r["raceName"], r["date"]] for r in dev], f)
            for r in dev:
                for kind in ("results", "qualifying", "sprint"):
                    get("jolpica", f"{JO}/2026/{r['round']}/{kind}.json?limit=100",
                        f"jolpica/2026/r{int(r['round']):02d}_{kind}.json.gz")
    print(now(), "CAPTURE COMPLETE", flush=True)


if __name__ == "__main__":
    main()
