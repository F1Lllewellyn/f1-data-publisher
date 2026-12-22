#!/usr/bin/env python3
"""Exercise the 2027 OpenF1 REST capture path against the real provider (read-only, offline evidence).

For every session a weekend run captured, fetch the same session again now with
OpenF1RestPracticeSource and compare the normalised laps, stints and drivers
with the frozen capture. The result never feeds a lock: a capture made today is
after every 2026 cutoff, so the source returns it only because no cutoff is
passed here. It shows that the REST path works on real payloads and measures
how far the provider revised the data after the session.

Usage: python scripts/weekend_2027/crosscheck_openf1_v1.py --out DIR --report FILE
"""
import argparse
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import weekend_sources_v1 as src  # noqa: E402


def _diff(a, b, key):
    A = {key(r): r for r in a}
    B = {key(r): r for r in b}
    changed = sorted(k for k in set(A) & set(B) if A[k] != B[k])
    fields = sorted({f for k in changed for f in A[k] if A[k].get(f) != B[k].get(f)})
    return {"n_frozen": len(a), "n_now": len(b), "only_frozen": len(set(A) - set(B)), "only_now": len(set(B) - set(A)),
            "changed": len(changed), "changed_fields": fields, "identical": a == b}


def crosscheck(out_dir, source=None):
    source = source or src.OpenF1RestPracticeSource()
    with open(os.path.join(out_dir, "inputs", "practice_sessions.json")) as f:
        frozen = json.load(f)["sessions"]
    rows = []
    for s in frozen:
        cap = source.capture(s["session_key"])
        now = cap["session"]
        rows.append({"session_key": s["session_key"], "session_name": s["session_name"], "captured_now_utc": cap["capture_utc"],
                     "raw_files": cap["raw_files"],
                     "laps": _diff(s["laps"], now["laps"], lambda r: (r["driver_number"], r["lap_number"])),
                     "stints": _diff(s["stints"], now["stints"], lambda r: (r["driver_number"], r["stint_number"])),
                     "drivers": _diff(s["drivers"], now["drivers"], lambda r: r["driver_number"])})
    return {"schema": "weekend_openf1_crosscheck_v1", "provider": src.OPENF1, "sessions": rows,
            "note": "evidence only; never an input to a lock",
            "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    a = ap.parse_args(argv)
    rep = crosscheck(a.out)
    with open(a.report, "w") as f:
        json.dump(rep, f, indent=2, sort_keys=True)
    for r in rep["sessions"]:
        print(r["session_name"], {k: (r[k]["identical"], r[k]["changed"], r[k]["changed_fields"]) for k in ("laps", "stints", "drivers")})


if __name__ == "__main__":
    main()
