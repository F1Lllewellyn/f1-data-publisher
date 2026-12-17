"""Monotonic resume restore for the OpenF1 high-frequency ingest.

Answers Codex audit 2026-12-16 challenge 1: a newer, smaller checkpoint must
never cause an older, more complete one to be ignored. Offline: no provider or
GitHub calls.
"""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "openf1"))
restore = importlib.import_module("openf1_restore_checkpoint")
truth = importlib.import_module("openf1_run_truth_summary")


def cell(endpoint, sk, dn):
    return f"{endpoint}/session_key={sk}/driver_number={dn}/chunk_0000.parquet"


def make_zip(cells, lineage=None, payload=b"PAR1", certify=True):
    """Build a resume artifact. A given lineage is certified with the real final
    inventory of `cells` (as openf1_run_truth_summary writes it) unless certify=False."""
    if lineage is not None and certify:
        lineage = dict(lineage, final_cells=len(cells), final_cells_sha256=restore.inventory_sha256(cells))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for c in cells:
            zf.writestr(c, payload + c.encode())
        if lineage is not None:
            zf.writestr("_resume_lineage.json", json.dumps(lineage))
    return buf.getvalue()


def art(aid, created, expired=False, branch="main"):
    return {"id": aid, "created_at": created, "expired": expired, "size_in_bytes": 1,
            "digest": f"sha256:{aid}", "archive_download_url": f"https://x/{aid}",
            "workflow_run": {"id": 1000 + aid, "head_branch": branch}}


FULL = [cell("car_data", 9000, d) for d in range(1, 11)]
FEW = [cell("car_data", 9000, 1), cell("location", 9000, 1)]
CUM = {"cumulative": True}
NONCUM = {"cumulative": False}


class Store:
    def __init__(self, blobs):
        self.blobs = blobs
        self.calls = []

    def __call__(self, artifact):
        self.calls.append(artifact["id"])
        blob = self.blobs[artifact["id"]]
        if isinstance(blob, Exception):
            raise blob
        return blob


def cells_in(raw):
    return sorted(p.relative_to(raw).as_posix() for p in Path(raw).rglob("*.parquet"))


class MonotonicRestoreTests(unittest.TestCase):
    def run_restore(self, candidates, blobs, **kw):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        raw = Path(td.name) / "raw"
        raw.mkdir()
        store = Store(blobs)
        report = restore.restore(restore.usable_artifacts(candidates, "main"), store, raw, **kw)
        return report, raw, store

    def test_restore_outage_then_partial_output_does_not_hide_older_complete(self):
        # Run A (older) was complete and cumulative. Run B's restore failed, it saved
        # only two cells, and its lineage says non-cumulative. Run C must get A's cells.
        cands = [art(1, "2026-12-21T09:00:00Z"), art(2, "2026-12-22T09:00:00Z")]
        report, raw, store = self.run_restore(cands, {1: make_zip(FULL, CUM), 2: make_zip(FEW, NONCUM)})
        self.assertEqual(store.calls, [2, 1])
        self.assertEqual(set(cells_in(raw)), set(FULL) | set(FEW))
        self.assertTrue(report["cumulative"])
        self.assertTrue(report["monotonic"])
        self.assertEqual(report["status"], "RESTORED")
        self.assertEqual(report["stopped_reason"], "reached_cumulative_checkpoint")

    def test_incomplete_newest_without_lineage_falls_back_to_older_candidate(self):
        cands = [art(1, "2026-12-21T09:00:00Z"), art(2, "2026-12-22T09:00:00Z")]
        report, raw, _ = self.run_restore(cands, {1: make_zip(FULL), 2: make_zip(FEW)})
        self.assertEqual(set(cells_in(raw)), set(FULL) | set(FEW))
        self.assertEqual(report["stopped_reason"], "candidates_exhausted")
        self.assertTrue(report["cumulative"])

    def test_corrupt_zip_is_skipped_and_older_valid_candidate_used(self):
        cands = [art(1, "2026-12-21T09:00:00Z"), art(2, "2026-12-22T09:00:00Z")]
        report, raw, _ = self.run_restore(cands, {1: make_zip(FULL, CUM), 2: b"not a zip at all"})
        self.assertEqual(set(cells_in(raw)), set(FULL))
        self.assertEqual(report["candidates"][0]["result"], "CORRUPT_SKIPPED")
        self.assertEqual(report["status"], "RESTORED_DEGRADED")
        # This run could not see everything: its own checkpoint must not end a later walk.
        self.assertFalse(report["cumulative"])

    def test_crc_damaged_artifact_writes_nothing_from_that_artifact(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
            zf.writestr(FEW[0], b"GOODGOODGOOD")
            zf.writestr(FEW[1], b"DATADATADATA")
            zf.writestr("_resume_lineage.json", json.dumps(CUM))
        blob = buf.getvalue()
        pos = blob.index(b"DATADATADATA")
        damaged = blob[:pos] + b"X" + blob[pos + 1:]  # second member fails its CRC
        cands = [art(1, "2026-12-21T09:00:00Z"), art(2, "2026-12-22T09:00:00Z")]
        report, raw, _ = self.run_restore(cands, {1: make_zip(FULL, CUM), 2: damaged})
        self.assertEqual(report["candidates"][0]["result"], "CORRUPT_SKIPPED")
        # Not even the intact first member of the damaged artifact is written.
        self.assertEqual(set(cells_in(raw)), set(FULL))
        self.assertFalse(report["cumulative"])

    def test_expired_and_other_branch_candidates_are_never_used(self):
        cands = [art(1, "2026-12-23T09:00:00Z", expired=True), art(2, "2026-12-24T09:00:00Z", branch="feature"),
                 art(3, "2026-12-20T09:00:00Z")]
        report, raw, store = self.run_restore(cands, {3: make_zip(FEW, CUM)})
        self.assertEqual(store.calls, [3])
        self.assertEqual(report["candidates_available"], 1)
        self.assertEqual(set(cells_in(raw)), set(FEW))

    def test_all_expired_starts_fresh_and_is_an_honest_root(self):
        report, raw, store = self.run_restore([art(1, "2026-12-20T09:00:00Z", expired=True)], {})
        self.assertEqual(store.calls, [])
        self.assertEqual(report["status"], "NO_RESUME_CHECKPOINT")
        self.assertTrue(report["cumulative"])
        self.assertEqual(cells_in(raw), [])

    def test_walk_stops_at_first_cumulative_checkpoint(self):
        cands = [art(1, "2026-12-20T09:00:00Z"), art(2, "2026-12-21T09:00:00Z"), art(3, "2026-12-22T09:00:00Z")]
        report, _, store = self.run_restore(cands, {3: make_zip(FULL, CUM), 2: make_zip(FEW, CUM), 1: make_zip(FEW, CUM)})
        self.assertEqual(store.calls, [3])
        self.assertTrue(report["cumulative"])

    def test_download_failure_of_newest_uses_older_and_is_non_cumulative(self):
        cands = [art(1, "2026-12-21T09:00:00Z"), art(2, "2026-12-22T09:00:00Z")]
        report, raw, _ = self.run_restore(cands, {1: make_zip(FULL, CUM), 2: requests.ConnectionError("x")})
        self.assertEqual(report["candidates"][0]["result"], "DOWNLOAD_FAILED")
        self.assertEqual(set(cells_in(raw)), set(FULL))
        self.assertFalse(report["cumulative"])

    def test_unsafe_candidate_is_rejected_whole_and_others_still_merge(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(cell("car_data", 1, 1), b"ok")
            zf.writestr("../car_data/session_key=1/driver_number=2/x.parquet", b"evil")
        cands = [art(1, "2026-12-21T09:00:00Z"), art(2, "2026-12-22T09:00:00Z")]
        report, raw, _ = self.run_restore(cands, {1: make_zip(FULL, CUM), 2: buf.getvalue()})
        self.assertEqual(report["candidates"][0]["result"], "UNSAFE_REJECTED")
        self.assertEqual(set(cells_in(raw)), set(FULL))

    def test_newest_copy_of_a_cell_wins(self):
        cands = [art(1, "2026-12-21T09:00:00Z"), art(2, "2026-12-22T09:00:00Z")]
        report, raw, _ = self.run_restore(cands, {1: make_zip(FEW, CUM, payload=b"OLD"), 2: make_zip(FEW[:1], NONCUM, payload=b"NEW")})
        self.assertTrue((raw / FEW[0]).read_bytes().startswith(b"NEW"))
        self.assertTrue((raw / FEW[1]).read_bytes().startswith(b"OLD"))

    def test_max_candidates_without_cumulative_ancestor_is_non_cumulative(self):
        cands = [art(i, f"2026-12-{10 + i}T09:00:00Z") for i in range(1, 5)]
        report, _, store = self.run_restore(cands, {i: make_zip(FEW, NONCUM) for i in range(1, 5)}, max_candidates=2)
        self.assertEqual(len(store.calls), 2)
        self.assertEqual(report["stopped_reason"], "max_candidates_reached")
        self.assertFalse(report["cumulative"])

    def test_three_run_sequence_is_monotonic(self):
        """Run 1 cumulative, run 2 restore outage + partial, run 3 recovers everything."""
        with tempfile.TemporaryDirectory() as td:
            # Run 2: the artifact listing fails, so it starts fresh and its lineage is non-cumulative.
            out2 = Path(td) / "run2"
            with patch.object(restore.requests, "get", side_effect=requests.ConnectionError("down")), \
                    contextlib.redirect_stdout(io.StringIO()):
                restore.main(["--repo", "o/r", "--artifact-name", "a", "--output-dir", str(out2)])
            lineage2 = json.loads((out2 / "raw" / "_resume_lineage.json").read_text())
            self.assertEqual(lineage2["status"], "RESTORE_UNAVAILABLE")
            self.assertFalse(lineage2["cumulative"])
            for c in FEW:  # run 2 saved two cells before its own budget ran out
                (out2 / "raw" / c).parent.mkdir(parents=True, exist_ok=True)
                (out2 / "raw" / c).write_bytes(b"PAR1")
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:  # upload-artifact path: OUTPUT_DIR/raw/
                for p in (out2 / "raw").rglob("*"):
                    if p.is_file():
                        zf.write(p, p.relative_to(out2 / "raw").as_posix())
            run2_zip = buf.getvalue()
            run1_zip = make_zip(FULL, CUM)

            listing = {"artifacts": [art(1, "2026-12-21T09:00:00Z"), art(2, "2026-12-22T09:00:00Z")]}

            class Resp:
                def __init__(self, content=None, js=None):
                    self.content, self._js = content, js

                def raise_for_status(self):
                    return None

                def json(self):
                    return self._js

            def fake_get(url, **kw):
                if url.endswith("/actions/artifacts"):
                    return Resp(js=listing)
                return Resp(content={"https://x/1": run1_zip, "https://x/2": run2_zip}[url])

            out3 = Path(td) / "run3"
            with patch.object(restore.requests, "get", side_effect=fake_get), contextlib.redirect_stdout(io.StringIO()):
                restore.main(["--repo", "o/r", "--artifact-name", "a", "--output-dir", str(out3)])
            report3 = json.loads((out3 / "manifests" / "resume_checkpoint_restore.json").read_text())
            self.assertEqual(set(cells_in(out3 / "raw")), set(FULL) | set(FEW))
            self.assertTrue(report3["cumulative"])
            self.assertEqual(report3["raw_cells_after_restore"], len(set(FULL) | set(FEW)))


class RunTruthTests(unittest.TestCase):
    def test_outcomes_are_distinct(self):
        ok = {"status": "RESTORED"}
        cases = [
            (ok, {"status": "EXTRACTION_CHECKPOINT_COMPLETE"}, "COMPLETE_COVERAGE_UNVERIFIED"),
            (ok, {"status": "PARTIAL_CHECKPOINT_BUDGET_DEFERRED", "budget_block_reason": "run_time_budget_exhausted"},
             "DEFERRED_WITH_CHECKPOINT"),
            (ok, {"status": "FAIL_PROVIDER_HOLD", "budget_block_reason": "provider_rate_limited_http_429"}, "PROVIDER_429_FAIL"),
            (ok, {"status": "FAIL_PROVIDER_HOLD", "budget_block_reason": "provider_http_503"}, "PROVIDER_HOLD_FAIL"),
            ({"status": "RESTORE_UNAVAILABLE"}, {"status": "PARTIAL_CHECKPOINT_BUDGET_DEFERRED"},
             "DEFERRED_WITH_CHECKPOINT+RESTORE_FAIL"),
            (None, None, "EXTRACTION_DID_NOT_REPORT"),
        ]
        for r, e, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(truth.classify(r, e)[0], expected)

    def test_writes_run_truth_with_cells_before_and_after(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            (out / "manifests").mkdir()
            (out / "manifests" / "resume_checkpoint_restore.json").write_text(json.dumps(
                {"status": "RESTORED", "cumulative": True, "raw_cells_after_restore": 1,
                 "candidates": [{"artifact_id": 7, "source_run_id": 8, "digest": "sha256:ab", "result": "MERGED"}]}))
            (out / "manifests" / "extraction_checkpoint_summary.json").write_text(json.dumps(
                {"status": "PARTIAL_CHECKPOINT_BUDGET_DEFERRED", "cells_fetched_this_run": 1}))
            for c in FEW:
                (out / "raw" / c).parent.mkdir(parents=True, exist_ok=True)
                (out / "raw" / c).write_bytes(b"x")
            summary = out / "summary.md"
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}), contextlib.redirect_stdout(io.StringIO()):
                truth.main(["--output-dir", str(out)])
            data = json.loads((out / "manifests" / "run_truth.json").read_text())
            self.assertEqual(data["run_outcome"], "DEFERRED_WITH_CHECKPOINT")
            self.assertEqual(data["raw_cells_final"], 2)
            self.assertFalse(data["validation_eligible"])
            self.assertEqual(data["restored_source_artifacts"][0]["digest"], "sha256:ab")
            self.assertIn("RUN_TRUTH: DEFERRED_WITH_CHECKPOINT", summary.read_text())


class WorkflowWiringTests(unittest.TestCase):
    def test_run_truth_recorded_before_resume_upload_in_both_workflows(self):
        for name in ("openf1-prerace-auto-ingest.yml", "openf1-full-historical-auto-ingest.yml"):
            with self.subTest(workflow=name):
                doc = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())
                steps = doc["jobs"]["extract_and_checkpoint"]["steps"]
                names = [s.get("name", "") for s in steps]
                t = next(i for i, n in enumerate(names) if n.startswith("Record run-level truth"))
                u = names.index("Upload resumable raw checkpoint for the next run")
                self.assertLess(t, u)
                self.assertIn("always()", steps[t]["if"])
                self.assertTrue(steps[u]["with"]["path"].endswith("/raw/"))


if __name__ == "__main__":
    unittest.main()
