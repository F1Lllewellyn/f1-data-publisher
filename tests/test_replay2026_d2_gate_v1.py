"""B01 D2 gate contract tests (offline, synthetic + frozen inputs)."""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts", "replay_2026"))

import d2_gate_v1 as d2  # noqa: E402
import fault_harness_v1 as fh  # noqa: E402
from replay_common_v1 import canonical_bytes, parse_utc  # noqa: E402


class Explodes(list):
    def __iter__(self):
        raise AssertionError("sealed round practice data must never be read")


class D2GateTests(unittest.TestCase):
    def test_normal_weekend_locks_with_three_sessions(self):
        r = fh._status(fh._cw(), fh._practice())
        self.assertEqual(r["status"], d2.LOCKED)
        self.assertEqual(r["admitted_session_keys"], [1, 2, 3])
        self.assertEqual(r["timestamps"]["publish_deadline_utc"], "2026-06-27T13:30:00Z")
        self.assertEqual(r["timestamps"]["input_cutoff_utc"], "2026-06-27T13:00:00Z")  # Q1 30-min buffer
        self.assertFalse(r["readiness_demonstrated"])
        self.assertIsNone(r["timestamps"]["publish_utc"])
        self.assertIsNone(r["timestamps"]["computation_utc"])

    def test_sprint_weekend_uses_fp1_only(self):
        cw = fh._cw(sprint=True, q="2026-07-03T15:30:00Z")
        extra = fh._session(2, "Practice 2", "2026-07-03T13:00:00Z")  # not allowed on sprint weekends
        r = fh._status(cw, [fh._session(1, "Practice 1", "2026-06-26T12:00:00Z"), extra])
        self.assertEqual(r["status"], d2.LOCKED)
        self.assertEqual(r["admitted_session_keys"], [1])
        self.assertEqual([s["session_name"] for s in r["sessions"]], ["Practice 1"])

    def test_equal_cutoff_is_not_admitted(self):
        late = fh._session(3, "Practice 3", "2026-06-27T12:58:30Z", n=1)  # ends exactly at the 13:00 cutoff
        r = fh._status(fh._cw(), fh._practice()[:2] + [late])
        self.assertEqual(r["status"], d2.MISSED)

    def test_one_second_before_cutoff_is_admitted(self):
        s = fh._session(3, "Practice 3", "2026-06-27T12:58:29Z", n=1)
        r = fh._status(fh._cw(), fh._practice()[:2] + [s])
        self.assertEqual(r["status"], d2.LOCKED)

    def test_delayed_session_missed_not_late(self):
        s = fh._session(3, "Practice 3", "2026-06-27T13:45:00Z")
        r = fh._status(fh._cw(), fh._practice()[:2] + [s])
        self.assertEqual(r["status"], d2.MISSED)
        self.assertTrue(any("cutoff" in x for x in r["reasons"]))

    def test_missing_empty_unknown_end_all_missed(self):
        self.assertEqual(fh._status(fh._cw(), fh._practice()[:2])["status"], d2.MISSED)
        empty = dict(fh._practice()[2], laps=[])
        self.assertEqual(fh._status(fh._cw(), fh._practice()[:2] + [empty])["status"], d2.MISSED)
        unk = dict(fh._practice()[2], laps=[{"date_start": None, "lap_duration": 80.0, "driver_number": 1}])
        r = fh._status(fh._cw(), fh._practice()[:2] + [unk])
        self.assertEqual(r["status"], d2.MISSED)
        self.assertTrue(any("unproven" in x for x in r["reasons"]))

    def test_cancelled_session_not_required(self):
        cw = fh._cw()
        cw["openf1"]["sessions"][1]["is_cancelled"] = True
        r = fh._status(cw, [fh._practice()[0], fh._practice()[2]])
        self.assertEqual(r["status"], d2.LOCKED)

    def test_roster_code_and_meeting_faults(self):
        self.assertEqual(fh._status(fh._cw(), fh._practice(), roster=None)["status"], d2.MISSED)
        self.assertEqual(fh._status(fh._cw(), fh._practice(), binding="")["status"], d2.MISSED)
        bad = fh._practice()[:2] + [dict(fh._practice()[2], meeting_key=5)]
        self.assertEqual(fh._status(fh._cw(), bad)["status"], d2.MISSED)
        wrongkey = fh._practice()[:2] + [dict(fh._practice()[2], session_key=999)]
        self.assertEqual(fh._status(fh._cw(), wrongkey)["status"], d2.MISSED)

    def test_identity_conflict_is_hold(self):
        cw = dict(fh._cw(), identity_status="HOLD_IDENTITY_CONFLICT", blocking_conflicts=["x"])
        self.assertEqual(fh._status(cw, fh._practice())["status"], d2.HOLD_ID)

    def test_sealed_round_never_reads_practice(self):
        cw = dict(fh._cw(), round=12)
        r = d2.compute_gate(cw, Explodes([1]), None, None)
        self.assertEqual(r["status"], d2.SEALED)
        self.assertIsNone(r["timestamps"])

    def test_earliest_fantasy_candidate_wins(self):
        cw = fh._cw()
        cw["official"]["fantasy_lock_utc"] = "2026-06-27T12:30:00Z"
        r = fh._status(cw, fh._practice())
        self.assertEqual(r["timestamps"]["publish_deadline_utc"], "2026-06-27T12:00:00Z")
        self.assertEqual(r["timestamps"]["input_cutoff_utc"], "2026-06-27T11:30:00Z")
        self.assertEqual(r["timestamps"]["deadline_driver"], "fantasy deadline")
        self.assertEqual(r["status"], d2.LOCKED)  # synthetic FP3 laps end 11:01:30, before 11:30
        late = fh._practice()[:2] + [fh._session(3, "Practice 3", "2026-06-27T11:29:00Z")]  # ends 11:30:30
        r2 = fh._status(cw, late)
        self.assertEqual(r2["status"], d2.MISSED)
        self.assertTrue(any("Practice 3" in x for x in r2["reasons"]))

    def test_conflicting_fantasy_source_can_only_make_deadline_earlier(self):
        cw = fh._cw(sprint=True, q="2026-07-03T15:30:00Z")
        cw["official"].update(fantasy_lock_utc="2026-07-04T15:00:00Z", fantasy_lock_status="CONFLICT (article)",
                              sprint_start_utc="2026-07-04T11:00:00Z", gp_qualifying_start_utc="2026-07-04T15:00:00Z")
        c = d2.fantasy_candidates(cw["official"])
        self.assertEqual(len(c), 3)
        r = fh._status(cw, [fh._session(1, "Practice 1", "2026-06-26T12:00:00Z")])
        self.assertEqual(r["timestamps"]["publish_deadline_utc"], "2026-07-03T15:00:00Z")

    def test_timezone_offsets_normalised(self):
        cw = fh._cw(q="2026-06-28T00:00:00+10:00")  # == 2026-06-27T14:00Z
        r = fh._status(cw, fh._practice())
        self.assertEqual(r["timestamps"]["publish_deadline_utc"], "2026-06-27T13:30:00Z")
        self.assertEqual(parse_utc("2026-06-27T14:00"), parse_utc("2026-06-27T14:00:00Z"))

    def test_deterministic_bytes(self):
        a = canonical_bytes(fh._status(fh._cw(), fh._practice()))
        b = canonical_bytes(fh._status(copy.deepcopy(fh._cw()), copy.deepcopy(fh._practice())))
        self.assertEqual(a, b)

    def test_inputs_at_or_after_cutoff_fail(self):
        r = fh._status(fh._cw(), fh._practice())
        cut = parse_utc(r["timestamps"]["input_cutoff_utc"])
        d2.assert_inputs_before_cutoff(r, [("ok", parse_utc("2026-06-27T12:59:59Z"))])
        with self.assertRaises(AssertionError):
            d2.assert_inputs_before_cutoff(r, [("eq", cut)])
        with self.assertRaises(AssertionError):
            d2.assert_inputs_before_cutoff(r, [("none", None)])

    def test_low_lap_count_is_flag_not_missed(self):
        ps = [fh._session(1, "Practice 1", "2026-06-26T12:00:00Z", n=20)] + fh._practice()[1:]
        r = fh._status(fh._cw(), ps)
        self.assertEqual(r["status"], d2.LOCKED)
        self.assertTrue(any("low lap count" in f for f in r["flags"]))

    def test_entry_list_check_rejects_reserve_inflated_roster(self):
        entry = [f"d{i}" for i in range(22)]
        self.assertEqual(d2.check_entry_list(list(reversed(entry)), entry), [])
        inflated = entry + ["reserve1", "reserve2"]
        p = d2.check_entry_list(inflated, entry)
        self.assertTrue(p and "24" in p[0] and "reserve1" in p[0])
        self.assertTrue(d2.check_entry_list(entry[:21], entry))
        self.assertTrue(d2.check_entry_list(entry + ["d0"], entry))
        rec = fh._status(fh._cw(), fh._practice())
        self.assertEqual(d2.apply_entry_list_check(rec, p)["status"], d2.MISSED)
        self.assertEqual(d2.apply_entry_list_check(rec, [])["entry_list_check"], "PASS")

    def test_ledger_counts_missed_in_denominator(self):
        recs = [fh._status(fh._cw(), fh._practice()), fh._status(fh._cw(), fh._practice()[:2])]
        recs[1] = dict(recs[1], round=9)
        s = d2.ledger_summary(recs, range(1, 12))
        self.assertEqual(s["dev_opportunities"], 2)
        self.assertEqual(s["dev_not_locked_in_denominator"], 1)


class ObservedEndProxyTests(unittest.TestCase):
    """R416-1: malformed or out-of-session laps make the end UNPROVEN (MISSED), never a lock."""

    def _p3(self, laps):
        good = fh._practice()[2]
        return fh._status(fh._cw(), fh._practice()[:2] + [dict(good, laps=good["laps"] + laps)])

    def test_bad_durations_fail_closed(self):
        for du in (-5000.0, -1.0, 0, 0.0, float("nan"), float("inf"), float("-inf"), "90", True, 3 * 3600.0):
            r = self._p3([{"date_start": "2026-06-27T11:00:00Z", "driver_number": 1, "lap_duration": du, "lap_number": 99}])
            self.assertEqual(r["status"], d2.MISSED, du)
            row = [x for x in r["sessions"] if x["session_name"] == "Practice 3"][0]
            self.assertFalse(row["admitted"])
            self.assertEqual(row["end_evidence"], "UNPROVEN")
            self.assertTrue(row["end_problems"])

    def test_negative_duration_cannot_pull_end_before_cutoff(self):
        # A session that really ran late, plus one hostile lap: must not lock.
        late = fh._session(3, "Practice 3", "2026-06-27T12:59:00Z")
        late["laps"].append({"date_start": "2026-06-27T11:00:00Z", "driver_number": 1, "lap_duration": -9999.0, "lap_number": 99})
        self.assertEqual(fh._status(fh._cw(), fh._practice()[:2] + [late])["status"], d2.MISSED)

    def test_out_of_session_timestamps_fail_closed(self):
        for st in ("2026-06-27T10:14:00Z",          # 16 min before scheduled start
                   "2026-06-27T14:31:00Z",          # > 3 h after scheduled end
                   "2026-06-20T11:00:00Z",          # a different day
                   "2026-06-27T11:00:00",           # no offset
                   "not-a-time", 12345):
            r = self._p3([{"date_start": st, "driver_number": 1, "lap_duration": 90.0, "lap_number": 99}])
            self.assertEqual(r["status"], d2.MISSED, st)
        # lap that starts in window but ends past it
        r = self._p3([{"date_start": "2026-06-27T14:29:00Z", "driver_number": 1, "lap_duration": 7000.0, "lap_number": 99}])
        self.assertEqual(r["status"], d2.MISSED)

    def test_wrong_identity_fails_closed(self):
        r = self._p3([{"date_start": "2026-06-27T11:00:00Z", "driver_number": 999, "lap_duration": 90.0, "lap_number": 1}])
        self.assertEqual(r["status"], d2.MISSED)
        wrong_sched = dict(fh._practice()[2], date_start="2026-06-27T09:30:00Z")
        r = fh._status(fh._cw(), fh._practice()[:2] + [wrong_sched])
        self.assertEqual(r["status"], d2.MISSED)
        self.assertTrue(any("scheduled times" in x for x in r["reasons"]))

    def test_empty_or_invalid_laps(self):
        for laps in ([], [{"date_start": None, "driver_number": 1, "lap_duration": None, "lap_number": 1}],
                     [{"date_start": "2026-06-27T11:00:00Z", "driver_number": 1, "lap_duration": None, "lap_number": 1}]):
            self.assertEqual(fh._status(fh._cw(), fh._practice()[:2] + [dict(fh._practice()[2], laps=laps)])["status"], d2.MISSED)

    def test_timed_lap_without_start_bounded_by_next_lap(self):
        # Real OpenF1 pattern (Monaco FP1/FP3 2026): out-lap 1 has a duration but no start.
        ok = self._p3([{"date_start": None, "driver_number": 2, "lap_duration": 101.3, "lap_number": 1000},
                       {"date_start": "2026-06-27T11:05:00Z", "driver_number": 2, "lap_duration": 90.0, "lap_number": 1001}])
        self.assertEqual(ok["status"], d2.LOCKED)
        row = [x for x in ok["sessions"] if x["session_name"] == "Practice 3"][0]
        self.assertEqual(row["n_bounded_by_next_lap"], 1)
        self.assertIn("PROXY", row["end_evidence"])
        unbounded = self._p3([{"date_start": None, "driver_number": 2, "lap_duration": 101.3, "lap_number": 5000}])
        self.assertEqual(unbounded["status"], d2.MISSED)

    def test_delayed_session_within_window_is_measured_not_trusted_to_schedule(self):
        # Ends 75 min after scheduled end (genuine delay): end is observed, then compared to cutoff 13:00.
        r = self._p3([{"date_start": "2026-06-27T12:40:00Z", "driver_number": 1, "lap_duration": 300.0, "lap_number": 99}])
        row = [x for x in r["sessions"] if x["session_name"] == "Practice 3"][0]
        self.assertEqual(row["observed_end_utc"], "2026-06-27T12:45:00Z")
        self.assertEqual(r["status"], d2.LOCKED)
        r = self._p3([{"date_start": "2026-06-27T12:58:00Z", "driver_number": 1, "lap_duration": 300.0, "lap_number": 99}])
        self.assertEqual(r["status"], d2.MISSED)

    def test_untimed_late_lap_start_counts_as_running(self):
        r = self._p3([{"date_start": "2026-06-27T13:10:00Z", "driver_number": 1, "lap_duration": None, "lap_number": 99}])
        self.assertEqual(r["status"], d2.MISSED)


if __name__ == "__main__":
    unittest.main()
