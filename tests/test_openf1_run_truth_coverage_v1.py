"""Run-truth honesty and restore coverage for the OpenF1 high-frequency ingest.

Answers Codex audit F1_CODEX_INDEPENDENT_AUDIT_CLAUDE_WORK_2026-12-16 finding 1:
>100-artifact listing, >10 incomplete candidates, cumulative=false with
extraction COMPLETE, truth-writer failure visibility, certified lineage, and
content conflicts. Offline: no provider or GitHub calls.
"""

from __future__ import annotations

import contextlib
import csv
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

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "openf1"))
restore = importlib.import_module("openf1_restore_checkpoint")
truth = importlib.import_module("openf1_run_truth_summary")


def cell(endpoint, sk, dn):
    return f"{endpoint}/session_key={sk}/driver_number={dn}/chunk_0000.parquet"


FULL = [cell("car_data", 9000, d) for d in range(1, 11)]
FEW = [cell("car_data", 9000, 1)]


def make_zip(cells, cumulative=None, payload=b"PAR1"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for c in cells:
            zf.writestr(c, payload + c.encode())
        if cumulative is not None:
            zf.writestr("_resume_lineage.json", json.dumps({
                "cumulative": cumulative, "final_cells": len(cells),
                "final_cells_sha256": restore.inventory_sha256(cells)}))
    return buf.getvalue()


def art(aid, created):
    return {"id": aid, "created_at": created, "expired": False, "digest": f"sha256:{aid}",
            "archive_download_url": f"https://x/{aid}", "workflow_run": {"id": 5000 + aid, "head_branch": "main"}}


class Resp:
    def __init__(self, js=None, content=None):
        self._js, self.content = js, content

    def raise_for_status(self):
        return None

    def json(self):
        return self._js


def paged_get(artifacts, blobs, calls):
    """Fake requests.get: artifacts listed newest first, 100 per page."""
    def get(url, params=None, **_kw):
        if url.endswith("/actions/artifacts"):
            page = int((params or {}).get("page", 1))
            calls.append(("list", page))
            return Resp(js={"artifacts": artifacts[(page - 1) * 100: page * 100]})
        aid = int(url.rsplit("/", 1)[1])
        calls.append(("download", aid))
        return Resp(content=blobs[aid])
    return get


def run_main(out, get, *extra):
    with patch.object(restore.requests, "get", side_effect=get), contextlib.redirect_stdout(io.StringIO()):
        restore.main(["--repo", "o/r", "--artifact-name", "a", "--output-dir", str(out), *extra])
    return json.loads((Path(out) / "manifests" / "resume_checkpoint_restore.json").read_text())


def cells_in(raw):
    return sorted(p.relative_to(raw).as_posix() for p in Path(raw).rglob("*.parquet"))


class ListingAndCandidateBoundsTests(unittest.TestCase):
    def setUp(self):
        # 150 artifacts, newest first; only #120 (on page 2) is a certified cumulative ancestor.
        self.arts = [art(i, f"2027-01-01T00:00:00Z-{1000 - i:04d}") for i in range(150)]
        self.blobs = {i: make_zip(FEW, cumulative=False) for i in range(150)}
        self.blobs[120] = make_zip(FULL, cumulative=True)

    def test_listing_over_100_artifacts_is_paginated(self):
        calls = []
        with tempfile.TemporaryDirectory() as td:
            report = run_main(td, paged_get(self.arts, self.blobs, calls), "--max-candidates", "200")
            self.assertIn(("list", 2), calls)
            self.assertEqual(report["candidates_available"], 150)
            self.assertFalse(report["listing_truncated"])
            self.assertTrue(report["cumulative"])
            self.assertEqual(report["stopped_reason"], "reached_cumulative_checkpoint")
            self.assertEqual(report["status"], "RESTORED")
            self.assertEqual(set(cells_in(Path(td) / "raw")), set(FULL))

    def test_more_than_ten_incomplete_candidates_is_labelled_noncumulative(self):
        calls = []
        with tempfile.TemporaryDirectory() as td:
            report = run_main(td, paged_get(self.arts, self.blobs, calls))
            self.assertEqual(sum(1 for c in calls if c[0] == "download"), 10)  # bounded
            self.assertEqual(report["stopped_reason"], "max_candidates_reached")
            self.assertFalse(report["cumulative"])
            self.assertEqual(report["status"], "RESTORED_NONCUMULATIVE")

    def test_truncated_listing_is_never_cumulative(self):
        calls = []
        arts = self.arts[:100]  # exactly one full page; nothing certified on it
        with tempfile.TemporaryDirectory() as td:
            report = run_main(td, paged_get(arts, self.blobs, calls), "--max-listing-pages", "1",
                              "--max-candidates", "200")
            self.assertTrue(report["listing_truncated"])
            self.assertEqual(report["stopped_reason"], "candidates_exhausted")
            self.assertFalse(report["cumulative"])
            self.assertEqual(report["status"], "RESTORED_NONCUMULATIVE")

    def test_uncertified_cumulative_claim_does_not_stop_the_walk(self):
        # Newest artifact claims cumulative but its recorded inventory does not match its members.
        bad = io.BytesIO()
        with zipfile.ZipFile(bad, "w") as zf:
            for c in FEW:
                zf.writestr(c, b"x")
            zf.writestr("_resume_lineage.json", json.dumps(
                {"cumulative": True, "final_cells": 10, "final_cells_sha256": restore.inventory_sha256(FULL)}))
        cands = [art(1, "2027-01-02"), art(2, "2027-01-01")]
        blobs = {1: bad.getvalue(), 2: make_zip(FULL, cumulative=True)}
        with tempfile.TemporaryDirectory() as td:
            raw = Path(td) / "raw"
            raw.mkdir()
            report = restore.restore(cands, lambda a: blobs[a["id"]], raw)
            self.assertFalse(report["candidates"][0]["lineage_cumulative"])
            self.assertTrue(report["candidates"][0]["lineage_claims_cumulative"])
            self.assertEqual(report["stopped_reason"], "reached_cumulative_checkpoint")
            self.assertEqual(set(cells_in(raw)), set(FULL))

    def test_content_conflicts_are_logged_and_newest_kept(self):
        cands = [art(1, "2027-01-02"), art(2, "2027-01-01")]
        blobs = {1: make_zip(FEW, cumulative=False, payload=b"NEW"), 2: make_zip(FULL, cumulative=True, payload=b"OLD")}
        with tempfile.TemporaryDirectory() as td:
            raw = Path(td) / "raw"
            raw.mkdir()
            report = restore.restore(cands, lambda a: blobs[a["id"]], raw)
            self.assertEqual(report["content_conflicts"], 1)
            self.assertEqual(report["content_conflict_paths"], FEW)
            self.assertTrue((raw / FEW[0]).read_bytes().startswith(b"NEW"))


def write_run(out, restore_report, extraction, manifest_rows, cells):
    out = Path(out)
    (out / "manifests").mkdir(parents=True, exist_ok=True)
    if restore_report is not None:
        (out / "manifests" / "resume_checkpoint_restore.json").write_text(json.dumps(restore_report))
    (out / "manifests" / "extraction_checkpoint_summary.json").write_text(json.dumps(extraction))
    if manifest_rows is not None:
        with open(out / "manifests" / "high_frequency_extraction_manifest.csv", "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["endpoint", "session_key", "driver_number", "rows", "status", "file_path"])
            w.writeheader()
            w.writerows(manifest_rows)
    for c in cells:
        (out / "raw" / c).parent.mkdir(parents=True, exist_ok=True)
        (out / "raw" / c).write_bytes(b"PAR1")


def rows_for(dns, status="ok", rows=5):
    out = []
    for ep in ("car_data", "location"):
        for dn in dns:
            out.append({"endpoint": ep, "session_key": 9000, "driver_number": dn, "rows": rows,
                        "status": status, "file_path": ""})
    return out


ALL_CELLS = [cell(ep, 9000, d) for ep in ("car_data", "location") for d in (1, 2)]
COMPLETE = {"status": "EXTRACTION_CHECKPOINT_COMPLETE", "cells_fetched_this_run": 4}
NONCUM = {"status": "RESTORED_NONCUMULATIVE", "cumulative": False, "raw_cells_after_restore": 2, "candidates": []}


class RunTruthHonestyTests(unittest.TestCase):
    def run_truth(self, td):
        summary = Path(td) / "summary.md"
        with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary), "GITHUB_RUN_ID": "77"}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = truth.main(["--output-dir", str(td)])
        data = json.loads((Path(td) / "manifests" / "run_truth.json").read_text())
        return code, data, summary.read_text()

    def test_noncumulative_restore_with_complete_extraction_is_labelled_not_hidden(self):
        with tempfile.TemporaryDirectory() as td:
            write_run(td, NONCUM, COMPLETE, rows_for([1, 2]), ALL_CELLS)
            code, data, summary = self.run_truth(td)
            self.assertEqual(code, 0)
            self.assertEqual(data["run_outcome"], "COMPLETE+RESTORE_NONCUMULATIVE")
            self.assertFalse(data["restore_cumulative"])
            # Coverage is proven by the extraction inventory, not by restore lineage.
            self.assertEqual(data["coverage_status"], "INVENTORY_COMPLETE")
            self.assertEqual(data["acceptance"], "ACCEPTABLE")
            self.assertIn("COMPLETE+RESTORE_NONCUMULATIVE", summary)
            self.assertIn("cumulative=False", summary)

    def test_complete_claim_with_missing_cells_is_a_contradiction_and_fails(self):
        with tempfile.TemporaryDirectory() as td:
            write_run(td, NONCUM, COMPLETE, rows_for([1, 2]), ALL_CELLS[:3])
            code, data, _ = self.run_truth(td)
            self.assertEqual(code, 1)
            self.assertEqual(data["run_outcome"], "COMPLETE_COVERAGE_UNVERIFIED+RESTORE_NONCUMULATIVE")
            self.assertTrue(data["contradiction"])
            self.assertEqual(data["missing_cells"], 1)
            self.assertEqual(data["acceptance"], "NOT_ACCEPTED")

    def test_missing_inventory_is_unverified_not_complete(self):
        with tempfile.TemporaryDirectory() as td:
            write_run(td, {"status": "RESTORED", "cumulative": True, "candidates": []}, COMPLETE, None, ALL_CELLS)
            code, data, _ = self.run_truth(td)
            self.assertEqual(code, 0)
            self.assertEqual(data["run_outcome"], "COMPLETE_COVERAGE_UNVERIFIED")
            self.assertEqual(data["acceptance"], "NOT_ACCEPTED")

    def test_provider_empty_cells_count_as_covered(self):
        with tempfile.TemporaryDirectory() as td:
            rows = rows_for([1]) + [{"endpoint": "car_data", "session_key": 9000, "driver_number": 3, "rows": 0,
                                     "status": "ok", "file_path": ""}]
            write_run(td, {"status": "RESTORED", "cumulative": True, "candidates": []}, COMPLETE, rows,
                      [cell("car_data", 9000, 1), cell("location", 9000, 1)])
            _, data, _ = self.run_truth(td)
            self.assertEqual(data["confirmed_empty_cells"], 1)
            self.assertEqual(data["run_outcome"], "COMPLETE")

    def test_certified_lineage_round_trips_into_next_restore(self):
        with tempfile.TemporaryDirectory() as td:
            write_run(td, {"status": "NO_RESUME_CHECKPOINT", "cumulative": True, "candidates": []}, COMPLETE,
                      rows_for([1, 2]), ALL_CELLS)
            self.run_truth(td)
            lineage = json.loads((Path(td) / "raw" / "_resume_lineage.json").read_text())
            self.assertEqual(lineage["final_cells"], 4)
            buf = io.BytesIO()  # what upload-artifact stores from OUTPUT_DIR/raw/
            with zipfile.ZipFile(buf, "w") as zf:
                for p in (Path(td) / "raw").rglob("*"):
                    if p.is_file():
                        zf.write(p, p.relative_to(Path(td) / "raw").as_posix())
            members, got = restore.read_candidate(buf.getvalue())
            self.assertTrue(restore.lineage_certifies(got, members))
            self.assertFalse(restore.lineage_certifies(got, members[:-1]))  # a lost cell breaks the certificate

    def test_unreadable_inputs_still_write_a_record(self):
        with tempfile.TemporaryDirectory() as td:
            code, data, summary = self.run_truth(td)
            self.assertEqual(code, 0)
            self.assertEqual(data["run_outcome"], "EXTRACTION_DID_NOT_REPORT")
            self.assertIn("RUN_TRUTH:", summary)


class WorkflowTruthWiringTests(unittest.TestCase):
    def test_truth_writer_failure_is_visible_and_record_is_retained(self):
        for name in ("openf1-prerace-auto-ingest.yml", "openf1-full-historical-auto-ingest.yml"):
            with self.subTest(workflow=name):
                doc = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())
                steps = doc["jobs"]["extract_and_checkpoint"]["steps"]
                names = [s.get("name", "") for s in steps]
                t = next(i for i, n in enumerate(names) if n.startswith("Record run-level truth"))
                self.assertNotIn("|| true", steps[t]["run"])
                # run_truth.json lives in OUTPUT_DIR/manifests; the 90-day checkpoint artifact
                # uploads OUTPUT_DIR after the truth step, and the resume upload carries raw/ lineage.
                c = names.index("Upload extraction checkpoint artifact")
                r = names.index("Upload resumable raw checkpoint for the next run")
                self.assertLess(t, c)
                self.assertLess(t, r)
                self.assertEqual(steps[c]["with"]["path"], "${{ env.OUTPUT_DIR }}")
                self.assertIn("always()", steps[c]["if"])


if __name__ == "__main__":
    unittest.main()
