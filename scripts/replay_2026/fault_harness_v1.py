"""B07: offline fault-injection and profiling harness for the 2026 replay.

Each scenario injects one fault into synthetic or copied inputs and checks
that the replay fails CLOSED in the expected way (HOLD, MISSED_DEADLINE,
IntegrityError, CollisionError ...). It changes no production behaviour.

Provider faults (API budget exhaustion, intermittent endpoint) cannot occur in
the replay because it makes no network calls; that is asserted by running the
whole replay with sockets disabled (scenario no_network_full_replay), and the
two provider scenarios are reported NOT_APPLICABLE_OFFLINE with that proof.
No race-day latency claim is made from the profile.
"""
import copy
import cProfile
import io
import json
import os
import pstats
import shutil
import socket
import time

import d2_gate_v1 as d2
from replay_common_v1 import IntegrityError, load_manifested_dir, sha256_file
from scorecard_store_v1 import CollisionError, ScorecardStore


def _cw(sprint=False, q="2026-06-27T14:00:00Z"):
    sessions = [{"session_key": 1, "session_name": "Practice 1", "date_start": "2026-06-26T11:30:00Z", "date_end": "2026-06-26T12:30:00Z", "is_cancelled": False}]
    if not sprint:
        sessions += [{"session_key": 2, "session_name": "Practice 2", "date_start": "2026-06-26T15:00:00Z", "date_end": "2026-06-26T16:00:00Z", "is_cancelled": False},
                     {"session_key": 3, "session_name": "Practice 3", "date_start": "2026-06-27T10:30:00Z", "date_end": "2026-06-27T11:30:00Z", "is_cancelled": False}]
    return {"season": 2026, "round": 8, "identity_status": "OK", "blocking_conflicts": [],
            "jolpica": {"race_name": "Synthetic GP", "sprint": sprint},
            "openf1": {"meeting_key": 77, "sessions": sessions},
            "official": {"event": "Synthetic", "source": "synthetic", "quali_type_session": "Sprint Qualifying" if sprint else "Qualifying",
                         "quali_type_start_utc": q, "fantasy_lock_utc": q, "fantasy_lock_basis": "rule",
                         "fantasy_lock_status": "UNCONFIRMED", "gp_qualifying_start_utc": q, "sprint_start_utc": None}}


_SCHED = {1: ("2026-06-26T11:30:00Z", "2026-06-26T12:30:00Z"), 2: ("2026-06-26T15:00:00Z", "2026-06-26T16:00:00Z"),
          3: ("2026-06-27T10:30:00Z", "2026-06-27T11:30:00Z")}


def _session(key, name, start, n=30, meeting=77, drivers=(1, 2)):
    laps = [{"date_start": start, "driver_number": drivers[i % len(drivers)], "lap_duration": 90.0, "lap_number": i + 1}
            for i in range(n)]
    ds, de = _SCHED.get(key, (None, None))
    return {"session_key": key, "session_name": name, "meeting_key": meeting, "laps": laps, "date_start": ds, "date_end": de,
            "drivers": [{"driver_number": d, "name_acronym": f"D{d}", "team_name": "T"} for d in drivers]}


def _practice():
    return [_session(1, "Practice 1", "2026-06-26T12:00:00Z"), _session(2, "Practice 2", "2026-06-26T15:30:00Z"),
            _session(3, "Practice 3", "2026-06-27T11:00:00Z")]


ROSTER_OK = {"status": "ROSTER_PROXY_CONSISTENT", "flags": [], "proxy_entrants": ["#1 a (T)", "#2 b (T)"]}


def _status(cw, ps, roster=ROSTER_OK, binding="x" * 64):
    return d2.compute_gate(cw, ps, roster, binding)


def scenarios(tmp):
    out = []

    def add(name, expected, fn):
        try:
            observed = fn()
        except Exception as e:  # noqa: BLE001
            observed = f"{type(e).__name__}: {e}"
        out.append({"scenario": name, "expected": expected, "observed": str(observed)[:300],
                    "pass": str(observed).startswith(expected)})

    add("baseline_synthetic_lock", d2.LOCKED, lambda: _status(_cw(), _practice())["status"])
    add("empty_payload", d2.MISSED, lambda: _status(_cw(), [_practice()[0], dict(_practice()[1], laps=[]), _practice()[2]])["status"])
    add("partial_payload_flagged_not_missed", d2.LOCKED,
        lambda: (lambda r: r["status"] if any("partial payload" in f for f in r["flags"]) else "NO_FLAG")(
            _status(_cw(), [_session(k, n, t, drivers=(1,)) for k, n, t in
                            ((1, "Practice 1", "2026-06-26T12:00:00Z"), (2, "Practice 2", "2026-06-26T15:30:00Z"), (3, "Practice 3", "2026-06-27T11:00:00Z"))])))
    add("missing_session", d2.MISSED, lambda: _status(_cw(), _practice()[:2])["status"])
    add("late_data_session_ends_after_cutoff", d2.MISSED,
        lambda: _status(_cw(), _practice()[:2] + [_session(3, "Practice 3", "2026-06-27T12:59:00Z")])["status"])
    add("equal_cutoff_not_admitted", d2.MISSED,
        lambda: _status(_cw(), _practice()[:2] + [_session(3, "Practice 3", "2026-06-27T12:58:30Z", n=1)])["status"])
    add("unknown_session_end", d2.MISSED,
        lambda: _status(_cw(), _practice()[:2] + [dict(_practice()[2], laps=[{"date_start": None, "driver_number": 1, "lap_duration": 90.0}])])["status"])
    add("negative_lap_duration_unproven_end", d2.MISSED,
        lambda: _status(_cw(), _practice()[:2] + [dict(_practice()[2], laps=_practice()[2]["laps"] + [
            {"date_start": "2026-06-27T11:00:00Z", "driver_number": 1, "lap_duration": -5000.0, "lap_number": 99}])])["status"])
    add("out_of_session_lap_timestamp", d2.MISSED,
        lambda: _status(_cw(), _practice()[:2] + [dict(_practice()[2], laps=_practice()[2]["laps"] + [
            {"date_start": "2026-06-20T11:00:00Z", "driver_number": 1, "lap_duration": 90.0, "lap_number": 99}])])["status"])
    add("mismatched_meeting", d2.MISSED, lambda: _status(_cw(), _practice()[:2] + [dict(_practice()[2], meeting_key=99)])["status"])
    add("stale_timetable_revision_identity_hold", d2.HOLD_ID,
        lambda: _status(dict(_cw(), identity_status="HOLD_IDENTITY_CONFLICT",
                             blocking_conflicts=["qualifying-type start: official X vs openf1 Y"]), _practice())["status"])
    add("roster_not_ready", d2.MISSED, lambda: _status(_cw(), _practice(), roster={"status": "HOLD_ROSTER", "holds": ["dup"], "flags": []})["status"])
    add("code_config_binding_missing", d2.MISSED, lambda: _status(_cw(), _practice(), binding=None)["status"])

    # ---- frozen-input integrity
    def corrupt_input():
        d = os.path.join(tmp, "inputs_copy")
        shutil.copytree(os.path.join(os.path.dirname(__file__), "..", "..", "data", "replay_2026", "inputs_2026-12-18"), d)
        p = os.path.join(d, "of2026.json")
        b = bytearray(open(p, "rb").read())
        b[100] ^= 1
        open(p, "wb").write(bytes(b))
        load_manifested_dir(d)
        return "LOADED"
    add("corrupted_frozen_input", "IntegrityError", corrupt_input)

    def extra_file():
        d = os.path.join(tmp, "inputs_copy2")
        shutil.copytree(os.path.join(os.path.dirname(__file__), "..", "..", "data", "replay_2026", "inputs_2026-12-18"), d)
        open(os.path.join(d, "sneaky.json"), "w").write("{}")
        load_manifested_dir(d)
        return "LOADED"
    add("unlisted_extra_input_file", "IntegrityError", extra_file)

    # ---- store faults
    rec = _status(_cw(), _practice())

    def repeated():
        st = ScorecardStore(os.path.join(tmp, "store_rep"))
        a = st.put_lock(rec)
        b = st.put_lock(copy.deepcopy(rec))
        st.verify()
        return "IDEMPOTENT" if a == b else "DIFFERENT"
    add("repeated_execution_identical_bytes", "IDEMPOTENT", repeated)

    def collision():
        st = ScorecardStore(os.path.join(tmp, "store_col"))
        st.put_lock(rec)
        st.put_lock(dict(rec, flags=["changed"]))
        return "OVERWROTE"
    add("collision_different_bytes", "CollisionError", collision)

    def interrupted():
        st = ScorecardStore(os.path.join(tmp, "store_int"))
        st.put_lock(rec)
        open(os.path.join(tmp, "store_int", "scores", "2026-R08-lock_d2.json.partial"), "wb").write(b"{half")
        try:
            st.verify()
            return "UNDETECTED"
        except IntegrityError:
            pass
        st.put_score(rec["opportunity_id"], {"x": 1})  # resume: leftover is discarded, never renamed
        st.verify()
        return "DETECTED_AND_RESUMED"
    add("interrupted_checkpoint_restart", "DETECTED_AND_RESUMED", interrupted)

    def corrupted_receipt():
        root = os.path.join(tmp, "store_cor")
        st = ScorecardStore(root)
        st.put_lock(rec)
        p = os.path.join(root, "locks", "2026-R08-lock_d2.json")
        os.chmod(p, 0o644)
        b = open(p, "rb").read().replace(b"LOCKED_RECONSTRUCTED", b"LOCKED_RECONSTRUCTEX")
        open(p, "wb").write(b)
        st.verify()
        return "UNDETECTED"
    add("corrupted_receipt", "IntegrityError", corrupted_receipt)

    def failed_archive_copy():
        root = os.path.join(tmp, "store_arc")
        ScorecardStore(root).put_lock(rec)
        dst = os.path.join(tmp, "store_arc_copy")
        shutil.copytree(root, dst)
        p = os.path.join(dst, "locks", "2026-R08-lock_d2.json")
        os.chmod(p, 0o644)
        open(p, "ab").write(b" ")
        ScorecardStore(dst).verify()
        return "UNDETECTED"
    add("failed_archive_copy_readback", "IntegrityError", failed_archive_copy)

    for name in ("api_budget_exhaustion", "intermittent_endpoint"):
        out.append({"scenario": name, "expected": "NOT_APPLICABLE_OFFLINE", "observed": "NOT_APPLICABLE_OFFLINE: replay makes no "
                    "network calls (see no_network_full_replay)", "pass": True})
    return out


class NoNetwork:
    """Context manager: any socket creation raises."""

    def __enter__(self):
        self._orig = socket.socket

        def deny(*a, **k):
            raise RuntimeError("network disabled by fault harness")
        socket.socket = deny
        return self

    def __exit__(self, *exc):
        socket.socket = self._orig


def no_network_replay(tmp, n_sims=200):
    import run_replay_2026_v1 as rr
    with NoNetwork():
        summ, man = rr.run(os.path.join(tmp, "nonet"), n_sims=n_sims, with_provenance=False)
    return {"scenario": "no_network_full_replay", "expected": "COMPLETED", "observed": f"COMPLETED scored={summ['n_scored']}",
            "pass": summ["n_scored"] == summ["ledger"]["dev_locked"]}


def determinism(tmp, n_sims=200):
    import run_replay_2026_v1 as rr
    rr.run(os.path.join(tmp, "detA"), n_sims=n_sims, with_provenance=False)
    rr.run(os.path.join(tmp, "detB"), n_sims=n_sims, with_provenance=False)
    diffs = []
    for kind in ("locks", "scores"):
        a, b = os.path.join(tmp, "detA", "store", kind), os.path.join(tmp, "detB", "store", kind)
        for fn in sorted(set(os.listdir(a)) | set(os.listdir(b))):
            pa, pb = os.path.join(a, fn), os.path.join(b, fn)
            if not (os.path.exists(pa) and os.path.exists(pb)) or sha256_file(pa) != sha256_file(pb):
                diffs.append(f"{kind}/{fn}")
    return {"scenario": "rerun_byte_identical_locks_and_scores", "expected": "IDENTICAL",
            "observed": "IDENTICAL" if not diffs else f"DIFF {diffs}", "pass": not diffs}


def profile(tmp, n_sims):
    import run_replay_2026_v1 as rr
    pr = cProfile.Profile()
    t0 = time.perf_counter()
    pr.enable()
    rr.run(os.path.join(tmp, "prof"), n_sims=n_sims, with_provenance=False)
    pr.disable()
    el = time.perf_counter() - t0
    s = io.StringIO()
    pstats.Stats(pr, stream=s).sort_stats("cumulative").print_stats(12)
    st = pstats.Stats(pr)
    top = sorted(((v[3], f"{k[0].split('/')[-1]}:{k[2]}") for k, v in st.stats.items()), reverse=True)[:8]
    return {"n_sims": n_sims, "elapsed_s": round(el, 2), "top_cumulative": [(round(t, 2), f) for t, f in top]}


def run_all(tmp, n_sims=200, profile_sims=None):
    res = scenarios(tmp) + [no_network_replay(tmp, n_sims), determinism(tmp, n_sims)]
    report = {"scenarios": res, "all_pass": all(r["pass"] for r in res)}
    if profile_sims:
        report["profile"] = profile(tmp, profile_sims)
    return report


if __name__ == "__main__":
    import argparse
    import tempfile
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--profile-sims", type=int, default=10_000)
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as t:
        rep = run_all(t, profile_sims=a.profile_sims)
    with open(a.out, "w") as f:
        json.dump(rep, f, indent=2)
    print(json.dumps({r["scenario"]: r["pass"] for r in rep["scenarios"]}, indent=1), rep.get("profile"))
