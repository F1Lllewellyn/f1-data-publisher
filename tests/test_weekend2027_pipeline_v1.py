"""Offline tests for the 2027 race-weekend pipeline (scripts/weekend_2027).

No network, no secrets. Synthetic captures are built from the hash-bound R1-11
practice view with chosen capture times, so every timing rule can be exercised.
The 2026 bot-capture source needs full git history; that test skips on a shallow clone.
"""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts", "weekend_2027"))

import weekend_pipeline_v1 as wp  # noqa: E402
import weekend_sources_v1 as src  # noqa: E402
import verify_weekend_v1 as vw  # noqa: E402
from weekend_pipeline_v1 import d2, fw, rc, rr  # noqa: E402

SIMS = 500
UTC = dt.timezone.utc
_VIEW = None


def view_sessions():
    global _VIEW
    if _VIEW is None:
        _VIEW, _ = fw.load_practice_view(rr.VIEW)
    return _VIEW


class FakeSource:
    """Serves practice-view sessions as if captured at chosen times (offset from the scheduled end)."""
    name = "fake"

    def __init__(self, meeting_key, capture_after=dt.timedelta(minutes=40), durable_after=dt.timedelta(minutes=41),
                 overrides=None, drop=()):
        self.meeting_key, self.capture_after, self.durable_after = meeting_key, capture_after, durable_after
        self.overrides, self.drop = overrides or {}, set(drop)

    def capture(self, session_key, not_after):
        if session_key in self.drop:
            return None
        s = next(x for x in view_sessions() if x["session_key"] == session_key and x["meeting_key"] == self.meeting_key)
        end = src.parse_utc(s["date_end"])
        cap_off, dur_off = self.overrides.get(session_key, (self.capture_after, self.durable_after))
        cap, dur = end + cap_off, end + dur_off
        if dur >= not_after:
            return None
        row = {k: s[k] for k in src.SESSION_FIELDS}
        raw = {"sessions": json.dumps([row]).encode(), "laps": json.dumps(s["laps"]).encode(),
               "stints": json.dumps(s["stints"]).encode(), "drivers": json.dumps(s["drivers"]).encode()}
        sess = src.normalise_session(row, s["laps"], s["stints"], s["drivers"])
        return {"source": self.name, "session_key": session_key, "capture_utc": src.iso(cap), "durable_utc": src.iso(dur),
                "capture_time_evidence": "synthetic", "first_commit": None,
                "raw_files": {k: {"sha256": src.sha256_bytes(v), "bytes": len(v)} for k, v in raw.items()},
                "raw_bytes": raw, "session": sess}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="wk_test_")

    def tearDown(self):
        for root, dirs, files in os.walk(self.tmp):
            for n in dirs + files:
                os.chmod(os.path.join(root, n), 0o755)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_wk(self, rnd, source, name="out", **kw):
        out = os.path.join(self.tmp, name)
        return out, wp.run_weekend(2026, rnd, out, n_sims=SIMS, practice_source=source, **kw)


class TestLockPaths(Base):
    def test_conventional_weekend_locks_and_verifies(self):
        out, m = self.run_wk(10, FakeSource(1290))
        self.assertEqual(m["final_status"], d2.LOCKED)
        rep = vw.verify(out)
        self.assertTrue(rep["all_pass"], rep)
        self.assertTrue(rep["locked"])
        lock = json.load(open(os.path.join(out, "store", "locks", "2026-R10-lock_d2.json")))
        self.assertEqual(lock["admitted_session_keys"], [11327, 11328, 11329])
        self.assertIsNone(lock["timestamps"]["publish_utc"])
        self.assertFalse(lock["readiness_demonstrated"])

    def test_sprint_weekend_uses_fp1_only(self):
        out, m = self.run_wk(9, FakeSource(1289))
        self.assertEqual(m["final_status"], d2.LOCKED)
        lock = json.load(open(os.path.join(out, "store", "locks", "2026-R09-lock_d2.json")))
        self.assertEqual([s["session_name"] for s in lock["sessions"]], ["Practice 1"])
        self.assertEqual(lock["timestamps"]["quali_type_session"], "Sprint Qualifying")
        self.assertTrue(vw.verify(out)["all_pass"])

    def test_matches_pr416_bench_at_10000_sims(self):
        # Guards the challenger's history: without earlier weekends at their own D2 gate,
        # team_pace silently gets weight 0. The bench's R10 lock is the reference.
        out = os.path.join(self.tmp, "bench")
        wp.run_weekend(2026, 10, out, n_sims=10000, practice_source=FakeSource(1290))
        mine = json.load(open(os.path.join(out, "store", "locks", "2026-R10-lock_d2.json")))["forecasts"]
        ref = json.load(open(os.path.join(REPO, "data/replay_2026/runs/2026-12-19_lock_d2_dev_r1-11_v2/store/locks/"
                                          "2026-R10-lock_d2.json")))["forecasts"]
        self.assertGreater(mine["challenger"]["params"]["gammas"]["team_pace"], 0)
        for m in ("baseline", "challenger"):
            self.assertEqual(mine[m]["probs"], ref[m]["probs"])

    def test_rerun_is_byte_identical(self):
        _, m1 = self.run_wk(10, FakeSource(1290), "a")
        _, m2 = self.run_wk(10, FakeSource(1290), "b")
        self.assertEqual(m1["lock_sha256"], m2["lock_sha256"])

    def test_output_dir_never_overwritten(self):
        out, _ = self.run_wk(10, FakeSource(1290))
        with self.assertRaises(SystemExit):
            wp.run_weekend(2026, 10, out, n_sims=SIMS, practice_source=FakeSource(1290))


class TestMissedPaths(Base):
    def assertMissed(self, m, out, text):
        self.assertEqual(m["final_status"], d2.MISSED)
        lock = json.load(open(os.path.join(out, "store", "locks", f"{m['opportunity_id']}.json")))
        self.assertNotIn("forecasts", lock)
        self.assertTrue(any(text in r for r in lock["reasons"]), lock["reasons"])
        rep = vw.verify(out)
        self.assertTrue(rep["all_pass"], rep)
        self.assertFalse(rep["locked"])

    def test_missing_session_is_missed(self):
        out, m = self.run_wk(10, FakeSource(1290, drop={11329}))
        self.assertMissed(m, out, "no capture durable before input cutoff")

    def test_capture_durable_after_cutoff_is_missed(self):
        # FP3 ends 11:30Z, cutoff 13:00Z: durable at 13:00Z exactly is not "before".
        late = {11329: (dt.timedelta(minutes=80), dt.timedelta(minutes=90))}
        out, m = self.run_wk(10, FakeSource(1290, overrides=late))
        self.assertMissed(m, out, "no capture durable before input cutoff")

    def test_mid_session_capture_is_not_proof_of_end(self):
        early = {11329: (dt.timedelta(minutes=-10), dt.timedelta(minutes=-9))}
        out, m = self.run_wk(10, FakeSource(1290, overrides=early))
        self.assertMissed(m, out, "completeness not proven (C2)")

    def test_capture_before_last_lap_is_missed(self):
        # Belgium FP3's last lap ends 11:38Z, 8 min after the scheduled end.
        early = {11329: (dt.timedelta(minutes=2), dt.timedelta(minutes=3))}
        out, m = self.run_wk(10, FakeSource(1290, overrides=early))
        self.assertMissed(m, out, "after capture start")

    def test_sealed_round_reads_nothing(self):
        class Boom:
            def capture(self, *a):
                raise AssertionError("sealed round must not capture")
        out, m = self.run_wk(12, Boom())
        self.assertEqual(m["final_status"], d2.SEALED)
        self.assertFalse(os.path.exists(os.path.join(out, "inputs")))


class TestEntryListAndLiveRules(Base):
    def test_live_mode_refused(self):
        with self.assertRaises(wp.LivePathNotEnabled):
            wp.run_weekend(2027, 1, os.path.join(self.tmp, "x"), mode="live_2027")

    def _plan(self):
        cw, *_ = wp.history()
        return wp.plan_weekend(cw[10])

    def _fia(self, captured):
        return {"schema": src.ENTRY_LIST_SCHEMA, "captured_utc": captured,
                "source": {"kind": "FIA_ENTRY_LIST_DOCUMENT", "url": "https://www.fia.com/x.pdf",
                           "document_sha256": "0" * 64, "published_utc": "2026-07-16T12:00:00Z"},
                "entries": [{"car_number": 1, "driver_id": "norris", "constructor_id": "mclaren"}]}

    def test_2027_rule_fia_list_before_fp1(self):
        plan = self._plan()  # FP1 2026-07-17T11:30Z
        self.assertEqual(wp.entry_list_check("live_2027", self._fia("2026-07-17T09:00:00Z"), plan), [])
        self.assertTrue(wp.entry_list_check("live_2027", self._fia("2026-07-17T11:30:00Z"), plan))
        self.assertTrue(wp.entry_list_check("live_2027", self._fia(None), plan))

    def test_2027_rule_refuses_proxy(self):
        plan = self._plan()
        el = dict(self._fia("2026-07-17T09:00:00Z"), source={"kind": "PROXY_RESULT_ENTRANTS_2026"})
        self.assertTrue(any("not the FIA document" in p for p in wp.entry_list_check("live_2027", el, plan)))

    def test_entry_list_validation(self):
        good = self._fia("2026-07-17T09:00:00Z")
        src.validate_entry_list(good)
        for bad in (dict(good, entries=[]),
                    dict(good, entries=good["entries"] * 2),
                    dict(good, entries=[{"car_number": 1, "driver_id": "", "constructor_id": "x"}]),
                    dict(good, source={"kind": "FIA_ENTRY_LIST_DOCUMENT"}),
                    dict(good, schema="other")):
            with self.assertRaises(src.SourceError):
                src.validate_entry_list(bad)

    def test_proxy_refused_outside_2026(self):
        class E:
            season, round, entrants = 2027, 1, []
        with self.assertRaises(src.SourceError):
            src.entry_list_proxy_2026(E(), 1)

    def test_forecast_event_hides_outcome(self):
        cw, m2r, _, _, snap, events = wp.history()
        ev = next(e for e in events if e.season == 2026 and e.round == 10)
        fev = wp.ForecastEvent(ev, src.entry_list_proxy_2026(ev, 1290))
        x = fev.entrants[0]
        for field in ("grid", "position", "status", "classified", "finished", "position_text"):
            with self.assertRaises(wp.OutcomeFieldError):
                getattr(x, field)
        self.assertEqual(fev.quali, {})


class TestFiaEntryListInPipeline(Base):
    PDF = "2026_belgian_grand_prix_-_entry_list.pdf"

    def test_belgium_locks_on_fia_list_same_as_proxy(self):
        out, m = self.run_wk(10, FakeSource(1290), fia_pdf=self.PDF)
        self.assertEqual(m["final_status"], d2.LOCKED)
        st = {s["stage"]: s for s in m["stages"]}
        self.assertEqual(st["entry_list"]["source"], "FIA_ENTRY_LIST_DOCUMENT")
        self.assertEqual(st["entry_list"]["published_utc"], "2026-07-17T09:56:00Z")
        self.assertEqual(st["entry_list_vs_proxy"]["status"], "SAME")
        self.assertTrue(vw.verify(out)["all_pass"])

    def test_wrong_weekend_list_is_missed(self):
        # Hungary's list on the Belgium weekend: published after Belgium FP1, so never admitted.
        out, m = self.run_wk(10, FakeSource(1290), fia_pdf="2026_hungarian_grand_prix_-_entry_list.pdf")
        self.assertEqual(m["final_status"], d2.MISSED)


class TestTamper(Base):
    def setUp(self):
        super().setUp()
        self.out, _ = self.run_wk(10, FakeSource(1290))

    def _rewrite(self, rel, fn):
        p = os.path.join(self.out, rel)
        os.chmod(p, 0o644)
        with open(p, "rb") as f:
            b = f.read()
        with open(p, "wb") as f:
            f.write(fn(b))

    def test_tampered_raw_capture_fails(self):
        self._rewrite("captures/11329/openf1_laps.json", lambda b: b.replace(b"1", b"2", 1))
        rep = vw.verify(self.out, recompute=False)
        self.assertFalse(rep["all_pass"])
        self.assertIn("FAIL", [c["result"] for c in rep["checks"] if c["check"].startswith("V3")])

    def test_tampered_frozen_input_fails(self):
        self._rewrite("inputs/practice_sessions.json", lambda b: b.replace(b"11329", b"11330", 1))
        self.assertFalse(vw.verify(self.out, recompute=False)["all_pass"])

    def test_tampered_lock_fails(self):
        self._rewrite("store/locks/2026-R10-lock_d2.json", lambda b: b.replace(b"LOCKED", b"LOCKEX", 1))
        rep = vw.verify(self.out, recompute=False)
        self.assertFalse(rep["all_pass"])
        self.assertIn("FAIL", [c["result"] for c in rep["checks"] if c["check"].startswith(("V1", "V2"))])


class TestOpenF1RestSource(unittest.TestCase):
    def _fetch(self, payloads):
        def f(url):
            ep = url.split("/v1/")[1].split("?")[0]
            return json.dumps(payloads[ep]).encode()
        return f

    def _payloads(self, key=1):
        return {"sessions": [{"session_key": key, "meeting_key": 9, "session_name": "Practice 1",
                              "date_start": "2027-03-05T01:30:00+00:00", "date_end": "2027-03-05T02:30:00+00:00"}],
                "laps": [{"session_key": key, "driver_number": 1, "lap_number": 2, "lap_duration": 80.0,
                          "is_pit_out_lap": False, "date_start": "2027-03-05T02:00:00+00:00", "i1_speed": 300}],
                "stints": [], "drivers": [{"session_key": key, "driver_number": 1, "name_acronym": "NOR",
                                           "team_name": "McLaren", "full_name": "Lando NORRIS"}]}

    def test_capture_records_bytes_and_times(self):
        t = iter([dt.datetime(2027, 3, 5, 3, 0, tzinfo=UTC), dt.datetime(2027, 3, 5, 3, 1, tzinfo=UTC)])
        s = src.OpenF1RestPracticeSource(fetch=self._fetch(self._payloads()), clock=lambda: next(t), pause_s=0)
        cap = s.capture(1, dt.datetime(2027, 3, 5, 4, 0, tzinfo=UTC))
        self.assertEqual(cap["capture_utc"], "2027-03-05T03:00:00Z")
        self.assertEqual(cap["durable_utc"], "2027-03-05T03:01:00Z")
        self.assertEqual(set(cap["raw_files"]), set(src.ENDPOINTS))
        self.assertNotIn("i1_speed", cap["session"]["laps"][0])

    def test_capture_finishing_after_cutoff_is_not_returned(self):
        t = iter([dt.datetime(2027, 3, 5, 3, 0, tzinfo=UTC), dt.datetime(2027, 3, 5, 4, 0, tzinfo=UTC)])
        s = src.OpenF1RestPracticeSource(fetch=self._fetch(self._payloads()), clock=lambda: next(t), pause_s=0)
        self.assertIsNone(s.capture(1, dt.datetime(2027, 3, 5, 4, 0, tzinfo=UTC)))

    def test_wrong_session_payload_raises(self):
        p = self._payloads()
        p["laps"][0]["session_key"] = 2
        s = src.OpenF1RestPracticeSource(fetch=self._fetch(p), pause_s=0)
        with self.assertRaises(src.SourceError):
            s.capture(1)
        p = self._payloads()
        p["sessions"] = []
        with self.assertRaises(src.SourceError):
            src.OpenF1RestPracticeSource(fetch=self._fetch(p), pause_s=0).capture(1)

    def test_fetch_failure_raises_after_retries(self):
        def boom(url):
            raise OSError("down")
        with self.assertRaises(src.SourceError):
            src.OpenF1RestPracticeSource(fetch=boom, pause_s=0, retries=2).capture(1)


def full_history():
    try:
        return subprocess.check_output(["git", "-C", REPO, "rev-parse", "--is-shallow-repository"], text=True).strip() == "false"
    except Exception:  # noqa: BLE001
        return False


@unittest.skipUnless(full_history(), "needs full git history for the 2026 bot captures")
class TestBelgium2026BotCaptures(Base):
    def test_belgium_locks_on_real_bot_captures(self):
        out = os.path.join(self.tmp, "bel")
        m = wp.run_weekend(2026, 10, out, n_sims=SIMS)
        self.assertEqual(m["final_status"], d2.LOCKED)
        lock = json.load(open(os.path.join(out, "store", "locks", "2026-R10-lock_d2.json")))
        durable = {c["session_name"]: c["durable_utc"] for c in lock["captures"]}
        self.assertEqual(durable, {"Practice 1": "2026-07-17T14:17:18Z", "Practice 2": "2026-07-18T09:46:03Z",
                                   "Practice 3": "2026-07-18T12:39:25Z"})
        self.assertTrue(vw.verify(out)["all_pass"])

    def test_britain_sprint_missed_without_fp1_capture(self):
        out = os.path.join(self.tmp, "gbr")
        m = wp.run_weekend(2026, 9, out, n_sims=SIMS)
        self.assertEqual(m["final_status"], d2.MISSED)


if __name__ == "__main__":
    unittest.main()
