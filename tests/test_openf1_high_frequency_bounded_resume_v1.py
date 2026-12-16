"""Bounded, resumable OpenF1 high-frequency ingest (no live HTTP).

Covers the December 16 2026 failures of OpenF1 Pre-Race (#49884394049,
run_time_budget_exhausted) and Full Historical (#49890197926, provider HTTP 429):
ground truth is fetched before the expensive extraction, held driver discovery
is recorded instead of silently becoming "zero drivers", a run-budget stop with
saved progress is a resumable PARTIAL (exit 75) while a provider HOLD stays a
FAIL, restored checkpoints are reused, and the workflows wire those states.
"""
import contextlib
import importlib
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
OPENF1 = ROOT / "scripts" / "openf1"
sys.path.insert(0, str(OPENF1))

ingest = importlib.import_module("openf1_high_frequency_auto_ingest")
checkpoint = importlib.import_module("openf1_high_frequency_extract_checkpoint")
restore = importlib.import_module("openf1_restore_checkpoint")
budget_mod = importlib.import_module("publish_openf1_lightweight_source_closure")

YEAR = 2026
MEETING = 1302
PRACTICE = (11430, 11431)
RACE = 11436
DRIVERS = (1, 4, 16)


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def monotonic(self):
        return self.value

    def sleep(self, seconds):
        self.value += seconds


def car_rows(sk, dn):
    base = pd.Timestamp("2026-12-05T13:30:00Z")
    rows = []
    for i in range(120):
        gear = 1 + (i // 15) % 8
        rows.append({
            "date": (base + pd.Timedelta(milliseconds=250 * i)).isoformat(),
            "session_key": sk, "driver_number": dn, "meeting_key": MEETING,
            "rpm": 9000 + 40 * (i % 15), "speed": 120 + 20 * gear + (i % 15),
            "n_gear": gear, "throttle": 100, "brake": 0, "drs": 0,
        })
    return rows


def loc_rows(sk, dn):
    base = pd.Timestamp("2026-12-05T13:30:00Z")
    return [{"date": (base + pd.Timedelta(milliseconds=250 * i)).isoformat(),
             "session_key": sk, "driver_number": dn, "meeting_key": MEETING,
             "x": i, "y": 2 * i, "z": 0} for i in range(120)]


class FakeProvider:
    """Minimal OpenF1 stand-in; `fail` maps (endpoint, call_index) -> HTTP status."""

    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail or {}

    def sessions(self):
        rows = []
        for sk, name in ((PRACTICE[0], "Practice 1"), (PRACTICE[1], "Practice 2")):
            rows.append({"session_key": sk, "meeting_key": MEETING, "year": YEAR, "session_type": "Practice",
                         "session_name": name, "country_name": "United Arab Emirates", "meeting_name": "Abu Dhabi",
                         "location": "Yas Marina", "date_start": "2026-12-04T09:30:00+00:00",
                         "date_end": "2026-12-04T10:30:00+00:00"})
        rows.append({"session_key": RACE, "meeting_key": MEETING, "year": YEAR, "session_type": "Race",
                     "session_name": "Race", "country_name": "United Arab Emirates", "meeting_name": "Abu Dhabi",
                     "location": "Yas Marina", "date_start": "2026-12-06T13:00:00+00:00",
                     "date_end": "2026-12-06T15:00:00+00:00"})
        return rows

    def get(self, url, params=None, headers=None, timeout=None):
        endpoint = url.rsplit("/", 1)[-1]
        index = sum(1 for e, _ in self.calls if e == endpoint)
        self.calls.append((endpoint, dict(params or {})))
        status = self.fail.get((endpoint, index))
        if status:
            return types.SimpleNamespace(status_code=status, text="throttled", json=lambda: [])
        sk = (params or {}).get("session_key")
        dn = (params or {}).get("driver_number")
        if endpoint == "sessions":
            data = self.sessions()
        elif endpoint == "drivers":
            data = [{"driver_number": d, "session_key": sk} for d in DRIVERS]
        elif endpoint == "car_data":
            data = car_rows(sk, dn)
        elif endpoint == "location":
            data = loc_rows(sk, dn)
        elif endpoint == "session_result":
            data = [{"driver_number": d, "position": i + 1, "dnf": d == 16, "session_key": sk}
                    for i, d in enumerate(DRIVERS)]
        else:
            data = []
        return types.SimpleNamespace(status_code=200, text="[]", json=lambda d=data: d)


def make_client_factory(clock, max_elapsed=None, max_requests=None):
    def factory(token="", sleep_seconds=0.35, max_retries=5, max_elapsed_seconds=None):
        client = ingest.OpenF1Client.__new__(ingest.OpenF1Client)
        client.headers = {}
        client.sleep_seconds = sleep_seconds
        client.max_retries = max_retries
        kwargs = {}
        if max_elapsed is not None:
            kwargs["max_elapsed_seconds"] = max_elapsed
        if max_requests is not None:
            kwargs["max_requests"] = max_requests
        client.budget = budget_mod.NormalRequestBudget(clock=clock.monotonic, sleeper=clock.sleep, **kwargs)
        return client
    return factory


def run_checkpoint(out, provider, mode="prerace", extra=(), **budget):
    clock = FakeClock()
    argv = ["x", "--year", str(YEAR), "--mode", mode, "--output-dir", str(out), *extra]
    env = {k: v for k, v in os.environ.items() if k != "F1_OPENF1_HANDOVER_REQUIRED"}
    code = 0
    with patch.object(sys, "argv", argv), patch.dict(os.environ, env, clear=True), \
            patch.object(ingest.requests, "get", provider.get), \
            patch.object(checkpoint, "OpenF1Client", make_client_factory(clock, **budget)), \
            contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            checkpoint.main()
        except SystemExit as exc:
            code = exc.code or 0
        except RuntimeError:
            code = "raised"
    summary_path = Path(out) / "manifests" / "extraction_checkpoint_summary.json"
    summary = json.loads(summary_path.read_text()) if summary_path.exists() else {}
    return code, summary


class BoundedResumeTests(unittest.TestCase):
    def test_complete_run_fetches_ground_truth_first_and_validates(self):
        with tempfile.TemporaryDirectory() as td:
            provider = FakeProvider()
            code, summary = run_checkpoint(td, provider)
            self.assertEqual(code, 0)
            self.assertEqual(summary["status"], "EXTRACTION_CHECKPOINT_COMPLETE")
            endpoints = [e for e, _ in provider.calls]
            self.assertLess(endpoints.index("session_result"), endpoints.index("drivers"))
            self.assertNotIn("session_result", endpoints[endpoints.index("drivers"):])
            gt = pd.read_csv(Path(td) / "manifests" / "race_session_result_ground_truth.csv")
            self.assertEqual(set(gt["session_key"]), {RACE})
            subprocess.run([sys.executable, str(OPENF1 / "openf1_high_frequency_report_only.py"),
                            "--output-dir", td, "--mode", "prerace"], check=True, capture_output=True)
            result = subprocess.run([sys.executable, str(ROOT / "tests" / "validate_openf1_high_frequency_output.py"),
                                     "--output-dir", td, "--mode", "prerace"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Validation PASS", result.stdout)

    def test_provider_429_during_driver_discovery_is_recorded_and_fails(self):
        with tempfile.TemporaryDirectory() as td:
            provider = FakeProvider(fail={("drivers", 0): 429})
            code, summary = run_checkpoint(td, provider)
            self.assertEqual(code, 1)
            self.assertEqual(summary["status"], "FAIL_PROVIDER_HOLD")
            self.assertEqual(summary["budget_block_reason"], "provider_http_429")
            manifest = pd.read_csv(Path(td) / "manifests" / "high_frequency_extraction_manifest.csv")
            held = manifest[manifest["endpoint"] == "drivers"]
            self.assertEqual(len(held), len(PRACTICE))
            self.assertTrue(held["status"].str.contains("HOLD_PROVIDER").all())
            # Latched: nothing after the 429 reached the provider.
            self.assertEqual([e for e, _ in provider.calls][-1], "drivers")
            self.assertEqual(sum(1 for e, _ in provider.calls if e == "drivers"), 1)

    def test_ground_truth_hold_fails_before_any_telemetry_request(self):
        with tempfile.TemporaryDirectory() as td:
            provider = FakeProvider(fail={("session_result", 0): 429})
            code, summary = run_checkpoint(td, provider)
            self.assertEqual(code, "raised")
            self.assertEqual(summary["status"], "FAIL_GROUND_TRUTH_PROVIDER_HOLD")
            endpoints = {e for e, _ in provider.calls}
            self.assertFalse(endpoints & {"drivers", "car_data", "location"})

    def test_run_time_budget_with_progress_is_resumable_partial(self):
        # sessions + session_result + 2 driver lists = 4 requests, then 12 telemetry
        # cells (2 sessions x 3 drivers x 2 endpoints). A 12-request run bound admits 8.
        with tempfile.TemporaryDirectory() as td:
            provider = FakeProvider()
            code, summary = run_checkpoint(td, provider, max_requests=12)
            self.assertEqual(code, checkpoint.EXIT_PARTIAL_BUDGET_DEFERRED)
            self.assertEqual(summary["status"], "PARTIAL_CHECKPOINT_BUDGET_DEFERRED")
            self.assertEqual(summary["budget_block_reason"], "run_request_budget_exhausted")
            first_fetched = summary["cells_fetched_this_run"]
            self.assertGreater(first_fetched, 0)
            self.assertGreater(summary["cells_held_or_failed"], 0)

            # Next run resumes from the same raw tree and completes without refetching.
            provider2 = FakeProvider()
            code2, summary2 = run_checkpoint(td, provider2)
            self.assertEqual(code2, 0)
            self.assertEqual(summary2["status"], "EXTRACTION_CHECKPOINT_COMPLETE")
            self.assertEqual(summary2["cells_reused_from_checkpoint"], first_fetched)
            telemetry = [e for e, _ in provider2.calls if e in ("car_data", "location")]
            self.assertEqual(len(telemetry), 12 - first_fetched)

    def test_budget_stop_without_progress_is_a_failure(self):
        with tempfile.TemporaryDirectory() as td:
            provider = FakeProvider()
            # Enough for sessions + ground truth + discovery only (4 requests).
            code, summary = run_checkpoint(td, provider, max_requests=4)
            self.assertEqual(code, 1)
            self.assertEqual(summary["status"], "FAIL_BUDGET_NO_PROGRESS")

    def test_unreadable_restored_file_is_refetched(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "raw" / "car_data" / f"session_key={PRACTICE[0]}" / "driver_number=1" / "chunk_0000.parquet"
            bad.parent.mkdir(parents=True)
            bad.write_bytes(b"not parquet")
            provider = FakeProvider()
            code, _ = run_checkpoint(td, provider)
            self.assertEqual(code, 0)
            self.assertIn(("car_data", {"session_key": PRACTICE[0], "driver_number": 1}), provider.calls)
            self.assertEqual(len(pd.read_parquet(bad)), 120)

    def test_collection_bound_may_only_tighten(self):
        with patch.dict(sys.modules, {"publish_openf1_lightweight_source_closure": budget_mod}):
            client = ingest.OpenF1Client(max_elapsed_seconds=18 * 60)
            self.assertEqual(client.budget.max_elapsed_seconds, 18 * 60)
            with self.assertRaises(ValueError):
                ingest.OpenF1Client(max_elapsed_seconds=60 * 60)


class RestoreCheckpointTests(unittest.TestCase):
    def test_selects_newest_unexpired_default_branch_artifact(self):
        arts = [
            {"id": 1, "created_at": "2026-12-01T00:00:00Z", "expired": False, "workflow_run": {"head_branch": "main"}},
            {"id": 2, "created_at": "2026-12-09T00:00:00Z", "expired": True, "workflow_run": {"head_branch": "main"}},
            {"id": 3, "created_at": "2026-12-10T00:00:00Z", "expired": False, "workflow_run": {"head_branch": "feature"}},
            {"id": 4, "created_at": "2026-12-08T00:00:00Z", "expired": False, "workflow_run": {"head_branch": "main"}},
        ]
        self.assertEqual(restore.select_artifact(arts, "main")["id"], 4)
        self.assertIsNone(restore.select_artifact([], "main"))

    def test_extracts_only_raw_parquet_layout(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("car_data/session_key=1/driver_number=4/chunk_0000.parquet", b"a")
            zf.writestr("raw/location/session_key=1/driver_number=4/chunk_0000.parquet", b"b")
            zf.writestr("manifests/high_frequency_extraction_manifest.csv", b"ignored")
            zf.writestr("car_data/session_key=1/notes.txt", b"ignored")
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(restore.extract_raw_members(buf.getvalue(), td), 2)
            self.assertTrue((Path(td) / "raw/car_data/session_key=1/driver_number=4/chunk_0000.parquet").exists())
            self.assertTrue((Path(td) / "raw/location/session_key=1/driver_number=4/chunk_0000.parquet").exists())
            self.assertFalse((Path(td) / "manifests").exists())

    def test_rejects_unsafe_member_paths(self):
        for name in ("../car_data/session_key=1/driver_number=4/x.parquet", "/etc/x.parquet"):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr(name, b"x")
            with tempfile.TemporaryDirectory() as td, self.assertRaises(ValueError):
                restore.extract_raw_members(buf.getvalue(), td)

    def test_github_api_failure_degrades_to_fresh_start(self):
        import requests as real_requests

        def boom(*a, **k):
            raise real_requests.ConnectionError("down")
        with tempfile.TemporaryDirectory() as td, patch.object(restore.requests, "get", boom), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(restore.main(["--repo", "o/r", "--artifact-name", "a", "--output-dir", td]), 0)
            report = json.loads((Path(td) / "manifests" / "resume_checkpoint_restore.json").read_text())
            self.assertEqual(report["status"], "RESTORE_UNAVAILABLE")


class WorkflowWiringTests(unittest.TestCase):
    def load(self, name):
        text = (ROOT / ".github" / "workflows" / name).read_text()
        return text, yaml.safe_load(text)

    def test_both_workflows_restore_resume_and_skip_validation_on_partial(self):
        for name in ("openf1-prerace-auto-ingest.yml", "openf1-full-historical-auto-ingest.yml"):
            with self.subTest(workflow=name):
                text, doc = self.load(name)
                job = doc["jobs"]["extract_and_checkpoint"]
                names = [s.get("name", "") for s in job["steps"]]
                restore_i = names.index("Restore previous resumable raw checkpoint")
                extract_i = next(i for i, n in enumerate(names) if n.startswith("Extract and build checkpoint"))
                self.assertLess(restore_i, extract_i)
                self.assertIn("Upload resumable raw checkpoint for the next run", names)
                self.assertEqual(job["outputs"]["partial"], "${{ steps.extract.outputs.partial }}")
                self.assertIn("partial != 'true'", doc["jobs"]["validate_report_and_upload"]["if"])
                self.assertIn('"$status" -eq 75', text)
                self.assertIn("--max-collection-minutes 18", text)
                # Unchanged admission contract.
                self.assertEqual(doc["concurrency"], {"group": "f1-main-write-serialization", "cancel-in-progress": False})
                self.assertEqual(job["timeout-minutes"], 30)
                self.assertEqual(doc["permissions"], {"contents": "read", "actions": "read"})

    def test_daily_prerace_is_scoped_to_latest_meeting(self):
        text, _ = self.load("openf1-prerace-auto-ingest.yml")
        self.assertIn("--latest-meeting-only", text)
        text, _ = self.load("openf1-full-historical-auto-ingest.yml")
        self.assertNotIn("--latest-meeting-only", text)


if __name__ == "__main__":
    unittest.main()
