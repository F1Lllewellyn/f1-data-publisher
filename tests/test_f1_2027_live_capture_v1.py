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
        p3 = cal.plan(recs, T("2027-03-14T19:01:00Z"), p2["cursor"])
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
            if p["action"] in {"capture", "watchdog"}:
                seen.append((p["action"], p["session_id"], p["at_utc"]))
            cursor = p["cursor"]
        verified = [r for r in recs if r["status"] == "VERIFIED"]
        caps = [s for s in seen if s[0] == "capture"]
        self.assertEqual(len(caps), len(verified))
        self.assertEqual(len(set(caps)), len(caps))
        for _, sid, at in caps:
            self.assertLess(T(at), T(cal.find(recs, sid)["window_start_utc"]))
        self.assertEqual(sum(s[0] == "watchdog" for s in seen), len(verified))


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


def make_zip(manifest, raw):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(cap.MANIFEST, json.dumps(manifest))
        z.writestr(cap.PACKETS, raw)
    return buf.getvalue()


RUN_ENV = {"F1_USERNAME": "u", "F1_PASSWORD": "p", "GITHUB_RUN_ID": "11",
           "GITHUB_RUN_ATTEMPT": "1", "GITHUB_SHA": "abc123"}


def run_entry(run_id=11, **over):
    run = {"id": run_id, "status": "completed", "head_sha": "abc123",
           "path": ".github/workflows/f1-2027-live-capture.yml",
           "event": "workflow_dispatch",
           "repository": {"full_name": wd.REPO}}
    run.update(over)
    return run


class WatchdogTests(unittest.TestCase):
    def capture_manifest(self, at="2027-03-14T14:35:00Z", **kw):
        clock = FakeClock(T(at))
        d = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, RUN_ENV, clear=True):
            manifest, _ = cap.capture(d, "2027_bahrain_race", replica="a",
                                      clock=clock, sleep=clock.sleep,
                                      child_factory=fake_child_factory(clock, **kw),
                                      poll_seconds=600)
        return manifest, (Path(d) / cap.PACKETS).read_bytes()

    def setUp(self):
        self.manifest, self.raw = self.capture_manifest()
        self.record = cal.find(records(), "2027_bahrain_race")
        self.name_a = "f1-2027-capture-2027_bahrain_race-a-11-1"

    def fetcher(self, artifacts, runs=None):
        runs = runs if runs is not None else [run_entry(), run_entry(12, status="in_progress")]

        def fetch(path, **_):
            page = int(path.rsplit("page=", 1)[1]) if "page=" in path else 1
            if path.startswith("actions/workflows/"):
                return json.dumps({"workflow_runs": runs[(page - 1) * 100:page * 100]}).encode()
            if path.startswith("actions/runs/"):
                run_id = int(path.split("/")[2])
                mine = [{"id": i, "name": name, "expired": False, "digest": "sha256:x"}
                        for i, (name, _) in enumerate(artifacts)
                        if name.split("-")[-2] == str(run_id)]
                return json.dumps({"artifacts": mine if page == 1 else []}).encode()
            if path.startswith("actions/artifacts/"):
                return artifacts[int(path.split("/")[2])][1]
            raise AssertionError("unexpected path " + path)
        return fetch

    def assess(self, artifacts, runs=None, at="2027-03-14T19:00:00Z"):
        return wd.assess(self.record, T(at), fetch=self.fetcher(artifacts, runs))

    def test_complete_single_and_double_replica(self):
        art = [(self.name_a, make_zip(self.manifest, self.raw))]
        r = self.assess(art)
        self.assertEqual(r["status"], "OK_COMPLETE_SINGLE_REPLICA")
        self.assertEqual(r["verified"][0]["run_attempt"], 1)
        b = dict(self.manifest, replica="b", github_run_id="13")
        art.append(("f1-2027-capture-2027_bahrain_race-b-13-1", make_zip(b, self.raw)))
        r = self.assess(art, runs=[run_entry(), run_entry(13)])
        self.assertEqual(r["status"], "OK_COMPLETE_WINDOW_RETAINED")
        self.assertEqual(r["replicas_complete"], ["a", "b"])

    def test_partial_only_is_not_green(self):
        manifest, raw = self.capture_manifest(exit_early=True, lines=1)
        r = self.assess([(self.name_a, make_zip(manifest, raw))])
        self.assertEqual(r["status"], "PARTIAL_ORIGINAL_BYTES_RETAINED")
        self.assertEqual(r["replicas_partial"], ["a"])
        late, raw = self.capture_manifest(at="2027-03-14T15:15:00Z")
        r = self.assess([(self.name_a, make_zip(late, raw))])
        self.assertEqual(r["status"], "PARTIAL_ORIGINAL_BYTES_RETAINED")

    def test_partial_watchdog_exit_is_nonzero(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(wd, "assess", return_value={"status": "PARTIAL_ORIGINAL_BYTES_RETAINED"}), \
                mock.patch.dict(os.environ, {}, clear=True):
            code = wd.main(["watchdog", "--session-id", "2027_bahrain_race",
                            "--report", str(Path(d) / "r.json")])
        self.assertEqual(code, 2)

    def test_no_artifact_is_missed_window(self):
        self.assertEqual(self.assess([])["status"], "FAIL_MISSED_CAPTURE_WINDOW")

    def test_watchdog_waits_for_window_close(self):
        r = self.assess([], at="2027-03-14T18:00:00Z")
        self.assertEqual(r["status"], "HOLD_WINDOW_NOT_CLOSED")

    def test_forged_or_damaged_artifacts_rejected(self):
        m = self.manifest
        cases = {
            "SHA256_MISMATCH": (dict(m), self.raw[:-1] + b"X"),
            "BYTE_COUNT_MISMATCH": (dict(m), self.raw + b"\n"),
            "SESSION_MISMATCH": (dict(m, session_id="2027_miami_race"), self.raw),
            "WINDOW_MISMATCH": (dict(m, window_end_utc="2027-03-14T23:00:00Z"), self.raw),
            "RESULT_NOT_CAPTURED": (dict(m, result="FAIL_NO_ORIGINAL_BYTES"), self.raw),
            "AUTHORITY_FLAG_SET": (dict(m, forecast_eligible=True), self.raw),
            "FIRST_OBSERVED_OUTSIDE_WINDOW": (dict(m, first_observed_utc="2027-03-14T19:00:00Z"), self.raw),
            "EVENT_TIME_CLAIMED_AT_CAPTURE": (dict(m, event_time_utc="2027-03-14T15:00:00Z"), self.raw),
            "DRILL_FLAG_MISMATCH": (dict(m, drill=True), self.raw),
            "SCHEMA": (dict(m, schema="qatar-2026-original-live-packet-custody-v1"), self.raw),
            "RUN_IDENTITY_MISMATCH": (dict(m, github_run_id="99"), self.raw),
            "COMMIT_MISMATCH": (dict(m, github_sha="fff"), self.raw),
            "COVERAGE_LABEL_INCONSISTENT": (dict(m, window_coverage="PARTIAL_WINDOW"), self.raw),
        }
        for reason, (manifest, raw) in cases.items():
            with self.subTest(reason=reason):
                r = self.assess([(self.name_a, make_zip(manifest, raw))])
                self.assertEqual(r["status"], "FAIL_MISSED_CAPTURE_WINDOW")
                self.assertEqual(r["rejected"][0]["reason"], reason)
        r = self.assess([(self.name_a, b"not a zip")])
        self.assertEqual(r["rejected"][0]["reason"], "ARTIFACT_UNREADABLE")

    def test_replica_or_attempt_relabelled_in_name_rejected(self):
        for name in ("f1-2027-capture-2027_bahrain_race-b-11-1",
                     "f1-2027-capture-2027_bahrain_race-a-11-2"):
            with self.subTest(name=name):
                r = self.assess([(name, make_zip(self.manifest, self.raw))])
                self.assertEqual(r["rejected"][0]["reason"], "RUN_IDENTITY_MISMATCH")

    def test_artifact_from_another_workflow_rejected(self):
        art = [(self.name_a, make_zip(self.manifest, self.raw))]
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
            r = self.assess([(name, make_zip(self.manifest, self.raw))])
            self.assertEqual((r["status"], r["rejected"]), ("FAIL_MISSED_CAPTURE_WINDOW", []), name)

    def test_valid_replica_beyond_first_100_runs_found(self):
        runs = [run_entry(1000 + i) for i in range(150)] + [run_entry()]
        r = self.assess([(self.name_a, make_zip(self.manifest, self.raw))], runs=runs)
        self.assertEqual(r["status"], "OK_COMPLETE_SINGLE_REPLICA")
        self.assertFalse(r["catalog_truncated"])

    def test_catalog_beyond_page_cap_is_reported_not_missed(self):
        runs = [run_entry(1000 + i) for i in range(wd.MAX_PAGES * 100)]
        r = self.assess([], runs=runs)
        self.assertEqual(r["status"], "FAIL_CATALOG_TRUNCATED")
        self.assertTrue(r["catalog_truncated"])

    def test_token_never_forwarded_cross_host(self):
        import urllib.request
        handler = wd.StripCrossHostToken()
        req = urllib.request.Request("https://api.github.com/x", headers={"Authorization": "Bearer t"})
        new = handler.redirect_request(req, None, 302, "", {}, "https://blob.example.net/y")
        self.assertIsNone(new.get_header("Authorization"))
        with self.assertRaises(ValueError):
            handler.redirect_request(req, None, 302, "", {}, "http://blob.example.net/y")


class BackstopTests(unittest.TestCase):
    def fetch(self, titles):
        def f(path, **_):
            status = "in_progress" if "in_progress" in path else "queued"
            return json.dumps({"workflow_runs": [
                {"status": status, "display_title": t} for t in titles.get(status, [])]}).encode()
        return f

    def test_dormant_season_needs_no_chain(self):
        r = wd.backstop(records(), T("2027-02-01T00:00:00Z"), fetch=self.fetch({}))
        self.assertEqual((r["status"], r["missing_chains"]), ("OK", []))

    def test_missing_chain_near_session_fails_and_rearms(self):
        r = wd.backstop(records(), T("2027-03-13T00:00:00Z"), fetch=self.fetch(
            {"in_progress": ["F1 2027 armer chain a season"]}))
        self.assertEqual((r["status"], r["missing_chains"]), ("FAIL_CHAIN_BROKEN_REARMING", ["b"]))

    def test_drill_chains_do_not_count_as_season_chains(self):
        r = wd.backstop(records(), T("2027-03-13T00:00:00Z"), fetch=self.fetch(
            {"in_progress": ["F1 2027 armer chain a DRILL"],
             "queued": ["F1 2027 armer chain b DRILL"]}))
        self.assertEqual(r["missing_chains"], ["a", "b"])

    def test_both_chains_alive(self):
        r = wd.backstop(records(), T("2027-03-13T00:00:00Z"), fetch=self.fetch(
            {"in_progress": ["F1 2027 armer chain a season"],
             "queued": ["F1 2027 armer chain b season"]}))
        self.assertEqual((r["status"], r["missing_chains"]), ("OK", []))

    def test_unverified_soon_fails_health(self):
        titles = {"in_progress": ["F1 2027 armer chain a season", "F1 2027 armer chain b season"]}
        r = wd.backstop(records(), T("2027-03-25T00:00:00Z"), fetch=self.fetch(titles))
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


if __name__ == "__main__":
    unittest.main()
