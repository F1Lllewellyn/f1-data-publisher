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


def write_parquet(path, nrows=5, session_key=None, driver_number=None, columns=None):
    """Write an OpenF1-shaped cell. Keys default to those in the cell's own path."""
    import re

    import pyarrow as pa
    import pyarrow.parquet as pq
    m = re.search(r"(car_data|location)/session_key=(\d+)/driver_number=(\d+)/", path.as_posix())
    ep, sk, dn = m.group(1), int(m.group(2)), int(m.group(3))
    sk = sk if session_key is None else session_key
    dn = dn if driver_number is None else driver_number
    data = {"date": [f"2027-03-08T05:00:{i:02d}+00:00" for i in range(nrows)],
            "session_key": [sk] * nrows, "meeting_key": [1] * nrows, "driver_number": [dn] * nrows}
    if ep == "car_data":
        data.update(speed=[300] * nrows, rpm=[11000] * nrows, throttle=[100] * nrows, brake=[0] * nrows,
                    n_gear=[8] * nrows, drs=[0] * nrows)
    else:
        data.update(x=[1] * nrows, y=[2] * nrows, z=[3] * nrows)
    if columns is not None:
        data = {k: v for k, v in data.items() if k in columns} or {"x": list(range(nrows))}
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table(data), path)


def write_run(out, restore_report, extraction, manifest_rows, cells, roster=None, selected=(9000,)):
    """roster: {session_key: [driver_numbers]}; default every driver seen in manifest_rows/cells."""
    out = Path(out)
    (out / "manifests").mkdir(parents=True, exist_ok=True)
    if restore_report is not None:
        (out / "manifests" / "resume_checkpoint_restore.json").write_text(json.dumps(restore_report))
    (out / "manifests" / "extraction_checkpoint_summary.json").write_text(json.dumps(extraction))
    if selected is not None:
        with open(out / "manifests" / "completed_sessions_selected.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["meeting_key", "session_key"])
            for sk in selected:
                w.writerow([1, sk])
    if roster is None:
        roster = {}
        for r in manifest_rows or []:
            roster.setdefault(int(r["session_key"]), set()).add(int(r["driver_number"]))
    if roster is not False:
        with open(out / "manifests" / "session_driver_manifest.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["session_key", "driver_number"])
            for sk, dns in roster.items():
                for dn in sorted(dns):
                    w.writerow([sk, dn])
    if manifest_rows is not None:
        with open(out / "manifests" / "high_frequency_extraction_manifest.csv", "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["endpoint", "session_key", "driver_number", "rows", "status", "file_path"])
            w.writeheader()
            w.writerows(manifest_rows)
    for c in cells:
        write_parquet(out / "raw" / c)


def rows_for(dns, status="ok", rows=5, sk=9000):
    out = []
    for ep in ("car_data", "location"):
        for dn in dns:
            out.append({"endpoint": ep, "session_key": sk, "driver_number": dn, "rows": rows,
                        "status": status, "file_path": f"raw/{cell(ep, sk, dn)}" if rows else ""})
    return out


ALL_CELLS = [cell(ep, 9000, d) for ep in ("car_data", "location") for d in (1, 2)]
COMPLETE = {"status": "EXTRACTION_CHECKPOINT_COMPLETE", "cells_fetched_this_run": 4}
NONCUM = {"status": "RESTORED_NONCUMULATIVE", "cumulative": False, "raw_cells_after_restore": 2, "candidates": []}
CUM = {"status": "RESTORED", "cumulative": True, "candidates": []}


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
            # Coverage is proven by the independent inventory, not by restore lineage.
            self.assertEqual(data["coverage_status"], "INVENTORY_COMPLETE")
            self.assertEqual(data["coverage_verdict"], "VERIFIED")
            self.assertEqual(data["source_acceptance"], "NOT_DETERMINED_BY_EXTRACTION")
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
            self.assertEqual(data["coverage_verdict"], "HOLD")
            self.assertFalse(data["validation_eligible"])

    def test_missing_inventory_is_unverified_not_complete(self):
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, COMPLETE, None, ALL_CELLS)
            code, data, _ = self.run_truth(td)
            self.assertEqual(code, 0)
            self.assertEqual(data["run_outcome"], "COMPLETE_COVERAGE_UNVERIFIED")
            self.assertEqual(data["coverage_status"], "INVENTORY_UNKNOWN")
            self.assertEqual(data["coverage_verdict"], "HOLD")

    def test_provider_empty_cells_count_as_covered(self):
        with tempfile.TemporaryDirectory() as td:
            rows = rows_for([1]) + [{"endpoint": "car_data", "session_key": 9000, "driver_number": 3, "rows": 0,
                                     "status": "ok", "file_path": ""},
                                    {"endpoint": "location", "session_key": 9000, "driver_number": 3, "rows": 0,
                                     "status": "not_found", "file_path": ""}]
            write_run(td, CUM, COMPLETE, rows, [cell("car_data", 9000, 1), cell("location", 9000, 1)])
            _, data, _ = self.run_truth(td)
            self.assertEqual(data["confirmed_empty_cells"], 2)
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


class IndependentInventoryTests(unittest.TestCase):
    """Codex review 2026-12-16 21:24 Toronto, finding B1: the expected universe must not
    come from the rows it checks."""

    run_truth = RunTruthHonestyTests.run_truth

    def test_codex_b1_reproduction_hidden_session_and_drivers_are_missing(self):
        # Selected 111 and 222, rosters 111/44 and 222/4, manifest only has car_data/111/44 rows=0 ok.
        rows = [{"endpoint": "car_data", "session_key": 111, "driver_number": 44, "rows": 0,
                 "status": "ok", "file_path": ""}]
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, COMPLETE, rows, [], roster={111: {44}, 222: {4}}, selected=(111, 222))
            code, data, _ = self.run_truth(td)
            self.assertEqual(data["expected_cells"], 4)
            self.assertEqual(data["confirmed_empty_cells"], 1)
            self.assertEqual(data["missing_cells"], 3)
            self.assertEqual(data["missing_reasons"], {"missing:no_manifest_row": 3})
            self.assertEqual(data["coverage_status"], "INVENTORY_INCOMPLETE")
            self.assertEqual(data["run_outcome"], "COMPLETE_COVERAGE_UNVERIFIED")
            self.assertTrue(data["contradiction"])
            self.assertEqual(code, 1)

    def test_codex_b1_skipped_existing_without_file_is_not_provider_empty(self):
        rows = rows_for([1]) + [{"endpoint": "car_data", "session_key": 9000, "driver_number": 2, "rows": 0,
                                 "status": "skipped_existing", "file_path": ""},
                                {"endpoint": "location", "session_key": 9000, "driver_number": 2, "rows": 5,
                                 "status": "ok", "file_path": f"raw/{cell('location', 9000, 2)}"}]
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, COMPLETE, rows, ALL_CELLS[:1] + [cell("location", 9000, 1), cell("location", 9000, 2)])
            code, data, _ = self.run_truth(td)
            self.assertEqual(data["confirmed_empty_cells"], 0)
            self.assertEqual(data["missing_reasons"], {"missing:skipped_existing": 1})
            self.assertEqual(code, 1)

    def test_selected_session_with_empty_roster_is_held_not_complete(self):
        # Driver discovery for 222 returned nobody and logged nothing: indistinguishable from a hidden failure.
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, COMPLETE, rows_for([1, 2]), ALL_CELLS, roster={9000: {1, 2}}, selected=(9000, 222))
            code, data, _ = self.run_truth(td)
            self.assertEqual(data["coverage_status"], "INVENTORY_HOLD_DISCOVERY")
            self.assertEqual(data["sessions_without_roster"], [{"session_key": 222, "discovery": "empty_unexplained"}])
            self.assertEqual(data["run_outcome"], "COMPLETE_COVERAGE_UNVERIFIED")
            self.assertEqual(data["coverage_verdict"], "HOLD")
            self.assertFalse(data["contradiction"])  # unknown, not proof of loss
            self.assertEqual(code, 0)

    def test_failed_driver_discovery_is_named(self):
        rows = rows_for([1, 2]) + [{"endpoint": "drivers", "session_key": 222, "driver_number": "", "rows": 0,
                                    "status": "failed: {'status_code': 429}", "file_path": ""}]
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, {"status": "FAIL_PROVIDER_HOLD", "budget_block_reason": "provider_rate_limited_http_429"},
                      rows, ALL_CELLS, roster={9000: {1, 2}}, selected=(9000, 222))
            _, data, _ = self.run_truth(td)
            self.assertEqual(data["sessions_without_roster"], [{"session_key": 222, "discovery": "failed"}])
            self.assertEqual(data["run_outcome"], "PROVIDER_429_FAIL")

    def test_duplicate_rows_do_not_inflate_coverage(self):
        rows = rows_for([1, 2]) + rows_for([2])
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, COMPLETE, rows, ALL_CELLS)
            code, data, _ = self.run_truth(td)
            self.assertEqual(data["present_cells"], 2)  # a duplicated cell is not proven, never counted twice
            self.assertEqual(data["duplicate_rows"], 2)
            self.assertEqual(data["missing_reasons"], {"missing:duplicate_manifest_rows": 2})
            self.assertEqual(data["coverage_status"], "INVENTORY_INCOMPLETE")
            self.assertEqual(code, 1)

    def test_out_of_universe_rows_are_inconsistent(self):
        rows = rows_for([1, 2]) + [{"endpoint": "car_data", "session_key": 555, "driver_number": 9, "rows": 5,
                                    "status": "ok", "file_path": ""}]
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, COMPLETE, rows, ALL_CELLS, roster={9000: {1, 2}})
            code, data, _ = self.run_truth(td)
            self.assertEqual(data["out_of_universe_rows"], 1)
            self.assertEqual(data["coverage_status"], "INVENTORY_INCONSISTENT")
            self.assertEqual(code, 1)

    def test_unreadable_parquet_is_missing_not_present(self):
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, COMPLETE, rows_for([1, 2]), ALL_CELLS[1:])
            bad = Path(td) / "raw" / ALL_CELLS[0]
            bad.parent.mkdir(parents=True, exist_ok=True)
            bad.write_bytes(b"PAR1 not really parquet")
            code, data, _ = self.run_truth(td)
            self.assertEqual(data["missing_reasons"], {"missing:unreadable": 1})
            self.assertEqual(code, 1)

    def test_content_conflicts_hold_the_verdict(self):
        with tempfile.TemporaryDirectory() as td:
            write_run(td, dict(CUM, content_conflicts=2), COMPLETE, rows_for([1, 2]), ALL_CELLS)
            code, data, _ = self.run_truth(td)
            self.assertEqual(data["coverage_status"], "INVENTORY_COMPLETE")
            self.assertEqual(data["coverage_verdict"], "HOLD")
            self.assertEqual(code, 0)

    def test_inventory_digest_changes_with_cell_state(self):
        digests = []
        for cells in (ALL_CELLS, ALL_CELLS[:3]):
            with tempfile.TemporaryDirectory() as td:
                write_run(td, CUM, COMPLETE, rows_for([1, 2]), cells)
                _, data, _ = self.run_truth(td)
                digests.append(data["inventory_sha256"])
        self.assertEqual(len(digests[0]), 64)
        self.assertNotEqual(digests[0], digests[1])

    def test_malformed_selected_session_holds_not_silently_dropped(self):
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, COMPLETE, rows_for([1, 2]), ALL_CELLS)
            with open(Path(td) / "manifests" / "completed_sessions_selected.csv", "a", newline="") as fh:
                csv.writer(fh).writerow([1, "9001.5"])
            code, data, _ = self.run_truth(td)
            self.assertEqual(data["malformed_selection_rows"], 1)
            self.assertEqual(data["coverage_status"], "INVENTORY_INCONSISTENT")
            self.assertEqual(data["coverage_verdict"], "HOLD")
            self.assertEqual(code, 1)

    def test_all_malformed_selection_is_not_reported_empty(self):
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, COMPLETE, rows_for([1, 2]), ALL_CELLS, selected=("abc",))
            code, data, _ = self.run_truth(td)
            self.assertEqual(data["coverage_status"], "INVENTORY_INCONSISTENT")
            self.assertEqual(data["coverage_reason"], "malformed_session_selection")
            self.assertEqual(code, 1)

    def test_no_sessions_selected_is_empty_not_complete(self):
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, {"status": "NO_COMPLETED_SESSIONS_SELECTED"}, None, [], roster=False, selected=())
            code, data, _ = self.run_truth(td)
            self.assertEqual(data["coverage_status"], "INVENTORY_EMPTY")
            self.assertEqual(data["coverage_verdict"], "HOLD")
            self.assertEqual(code, 0)


class CellContentIdentityTests(unittest.TestCase):
    """Codex delta review 2026-12-17 02:27 Toronto, finding B1-R: a nonempty file is not coverage."""

    run_truth = RunTruthHonestyTests.run_truth

    def one_bad(self, mutate_rows=None, write_bad=None):
        rows = rows_for([1, 2])
        if mutate_rows:
            mutate_rows(rows)
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, COMPLETE, rows, ALL_CELLS)
            if write_bad:
                write_bad(Path(td) / "raw" / ALL_CELLS[0])
            code, data, _ = self.run_truth(td)
        return code, data

    def assert_rejected(self, code, data, reason):
        self.assertEqual(data["missing_reasons"], {reason: 1})
        self.assertEqual(data["present_cells"], 3)
        self.assertEqual(data["coverage_verdict"], "HOLD")
        self.assertEqual(code, 1)

    def test_correct_data_is_verified(self):
        code, data = self.one_bad()
        self.assertEqual((code, data["coverage_status"], data["coverage_verdict"]), (0, "INVENTORY_COMPLETE", "VERIFIED"))

    def test_unrelated_nonempty_parquet_is_rejected(self):
        # The exact fixture Codex flagged: {"x": range(3)} under a valid cell path.
        self.assert_rejected(*self.one_bad(write_bad=lambda p: write_parquet(p, nrows=3, columns={"x"})),
                             "missing:schema_missing_columns")

    def test_wrong_row_count_is_rejected(self):
        self.assert_rejected(*self.one_bad(write_bad=lambda p: write_parquet(p, nrows=4)), "missing:row_count_mismatch")

    def test_wrong_session_in_content_is_rejected(self):
        self.assert_rejected(*self.one_bad(write_bad=lambda p: write_parquet(p, session_key=1234)),
                             "missing:identity_mismatch")

    def test_wrong_driver_in_content_is_rejected(self):
        self.assert_rejected(*self.one_bad(write_bad=lambda p: write_parquet(p, driver_number=99)),
                             "missing:identity_mismatch")

    def test_file_without_manifest_row_is_rejected(self):
        self.assert_rejected(*self.one_bad(mutate_rows=lambda r: r.pop(0)), "missing:file_without_manifest_row")

    def test_manifest_path_mismatch_is_rejected(self):
        def mutate(r):
            r[0]["file_path"] = "raw/car_data/session_key=9000/driver_number=2/chunk_0000.parquet"
        self.assert_rejected(*self.one_bad(mutate_rows=mutate), "missing:manifest_path_mismatch")

    def test_failed_status_with_file_is_rejected(self):
        def mutate(r):
            r[0]["status"] = "failed: {'status_code': 500}"
        code, data = self.one_bad(mutate_rows=mutate)
        self.assertEqual(data["missing_reasons"], {"missing:status_failed": 1})

    # Codex delta review 2026-12-17 05:27 Toronto, finding B1-R2: exact integer identity.
    def test_fractional_keys_in_content_are_rejected_not_truncated(self):
        self.assert_rejected(*self.one_bad(write_bad=lambda p: write_parquet(p, session_key=9000.75)),
                             "missing:identity_mismatch")
        self.assert_rejected(*self.one_bad(write_bad=lambda p: write_parquet(p, driver_number=1.75)),
                             "missing:identity_mismatch")

    def test_lossless_float_keys_in_content_are_accepted(self):
        code, data = self.one_bad(write_bad=lambda p: write_parquet(p, session_key=9000.0, driver_number=1.0))
        self.assertEqual((code, data["coverage_verdict"]), (0, "VERIFIED"))

    def test_fractional_manifest_count_is_rejected(self):
        self.assert_rejected(*self.one_bad(mutate_rows=lambda r: r[0].update(rows="5.9")), "missing:row_count_mismatch")

    def test_lossless_manifest_count_is_accepted(self):
        code, data = self.one_bad(mutate_rows=lambda r: r[0].update(rows="5.0"))
        self.assertEqual((code, data["coverage_verdict"]), (0, "VERIFIED"))

    def test_key_parser_never_rounds(self):
        for good, want in ((9000, 9000), (9000.0, 9000), ("9000", 9000), ("9000.0", 9000), (" 7 ", 7)):
            self.assertEqual(truth._key_int(good), want)
        for bad in (9000.75, 1.75, "5.9", True, False, float("nan"), float("inf"), "", None, "abc", "1e3"):
            with self.subTest(value=bad):
                self.assertIsNone(truth._key_int(bad))

    def test_skipped_existing_with_verified_file_counts(self):
        code, data = self.one_bad(mutate_rows=lambda r: r[0].update(status="skipped_existing"))
        self.assertEqual((code, data["coverage_verdict"]), (0, "VERIFIED"))


class ValidationTruthTests(unittest.TestCase):
    """Codex finding B2: eligibility is not execution."""

    def test_eligibility_is_separate_from_execution(self):
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, COMPLETE, rows_for([1, 2]), ALL_CELLS)
            _, data, _ = RunTruthHonestyTests.run_truth(self, td)
            self.assertTrue(data["validation_eligible"])
            self.assertIsNone(data["validation_executed"])
            self.assertNotIn("validation_runs", data)

    def test_validation_job_records_actual_outcome(self):
        vt = importlib.import_module("openf1_validation_truth")
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, COMPLETE, rows_for([1, 2]), ALL_CELLS)
            RunTruthHonestyTests.run_truth(self, td)
            for rep, val, executed, passed in (("success", "success", True, True),
                                               ("success", "failure", True, False),
                                               ("failure", "skipped", False, False)):
                with self.subTest(validate=val):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(vt.main(["--output-dir", td, "--report-outcome", rep,
                                                  "--validate-outcome", val]), 0)
                    rec = json.loads((Path(td) / "manifests" / "validation_truth.json").read_text())
                    self.assertEqual(rec["validation_executed"], executed)
                    self.assertEqual(rec["validation_passed"], passed)
                    self.assertEqual(rec["validated_run_outcome"], "COMPLETE")
                    self.assertTrue(rec["run_truth_found"])
                    self.assertEqual(len(rec["run_truth_sha256"]), 64)

    def test_validation_record_is_bound_to_run_attempt_and_commit(self):
        vt = importlib.import_module("openf1_validation_truth")
        with tempfile.TemporaryDirectory() as td:
            write_run(td, CUM, COMPLETE, rows_for([1, 2]), ALL_CELLS)
            with patch.dict(os.environ, {"GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_SHA": "abc"}), \
                    contextlib.redirect_stdout(io.StringIO()):
                truth.main(["--output-dir", td])
            env = {"GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "2", "GITHUB_SHA": "abc"}
            rec = vt.build(td, "success", "success", env)
            self.assertEqual(rec["binding"], "SAME_RUN_SAME_COMMIT")
            self.assertEqual((rec["validated_extraction_attempt"], rec["github_run_attempt"]), ("1", "2"))
            rec = vt.build(td, "success", "success", dict(env, GITHUB_SHA="def"))
            self.assertEqual(rec["binding"], "MISMATCH")
            rec = vt.build(td + "/nowhere", "skipped", "skipped", env)
            self.assertEqual((rec["binding"], rec["validation_executed"]), ("NO_RUN_TRUTH", False))


class BoundedLineageSemanticsTests(unittest.TestCase):
    def test_truncated_listing_can_be_cumulative_when_certified_ancestor_reached(self):
        # Page 1 (newest 100) contains a certified cumulative ancestor; page 2 is never listed.
        arts = [art(i, f"2027-01-01T00:00:00Z-{1000 - i:04d}") for i in range(150)]
        blobs = {i: make_zip(FEW, cumulative=False) for i in range(150)}
        blobs[5] = make_zip(FULL, cumulative=True)
        calls = []
        with tempfile.TemporaryDirectory() as td:
            report = run_main(td, paged_get(arts, blobs, calls), "--max-listing-pages", "1")
            self.assertTrue(report["listing_truncated"])
            self.assertTrue(report["cumulative"])
            self.assertEqual(report["stopped_reason"], "reached_cumulative_checkpoint")
            self.assertEqual(report["cumulative_semantics"], "bounded_lineage_not_season_completeness")
            self.assertEqual(sum(1 for c in calls if c[0] == "download"), 6)


class WorkflowTruthWiringTests(unittest.TestCase):
    def test_truth_writer_failure_is_visible_and_record_is_retained(self):
        for name in ("openf1-prerace-auto-ingest.yml", "openf1-full-historical-auto-ingest.yml"):
            with self.subTest(workflow=name):
                doc = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())
                steps = doc["jobs"]["extract_and_checkpoint"]["steps"]
                names = [s.get("name", "") for s in steps]
                t = next(i for i, n in enumerate(names) if n.startswith("Record run-level truth"))
                self.assertNotIn("|| true", steps[t]["run"])
                # run_truth.json lives in OUTPUT_DIR/manifests; the checkpoint artifact (60 days
                # pre-race, 90 days full-historical) uploads OUTPUT_DIR after the truth step, and
                # the resume upload carries raw/ lineage.
                c = names.index("Upload extraction checkpoint artifact")
                r = names.index("Upload resumable raw checkpoint for the next run")
                self.assertLess(t, c)
                self.assertLess(t, r)
                self.assertEqual(steps[c]["with"]["path"], "${{ env.OUTPUT_DIR }}")
                self.assertIn("always()", steps[c]["if"])

    def test_validation_job_records_what_it_actually_did(self):
        for name in ("openf1-prerace-auto-ingest.yml", "openf1-full-historical-auto-ingest.yml"):
            with self.subTest(workflow=name):
                doc = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())
                steps = doc["jobs"]["validate_report_and_upload"]["steps"]
                names = [s.get("name", "") for s in steps]
                v = next(i for i, n in enumerate(names) if n.startswith("Record validation truth"))
                u = names.index("Upload final validated artifact")
                self.assertLess(v, u)
                self.assertIn("always()", steps[v]["if"])
                self.assertIn("steps.validate.outcome", steps[v]["run"])
                self.assertIn("steps.report.outcome", steps[v]["run"])
                self.assertNotIn("|| true", steps[v]["run"])
                ids = {s.get("id") for s in steps}
                self.assertTrue({"report", "validate"} <= ids)
                self.assertEqual(steps[u]["with"]["path"], "${{ env.OUTPUT_DIR }}")


if __name__ == "__main__":
    unittest.main()
