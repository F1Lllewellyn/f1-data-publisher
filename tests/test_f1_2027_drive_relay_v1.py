"""Offline tests for the Drive second-copy uploader (no network, fake relay)."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/live_capture"))
import f1_2027_drive_relay_v1 as relay  # noqa: E402

WORKFLOWS = ROOT / ".github/workflows"
SECRET = "s" * 64
FOLDER_ID = "FOLDER_abcdef123"


class FakeRelay:
    """Behaves like Code.gs: checks secret and hash, stores, returns a read-back receipt."""

    def __init__(self, corrupt=False, fail_first=0, error=None, tamper=None):
        self.store, self.calls, self.ids = {}, [], {}
        self.corrupt, self.fail_first, self.error, self.tamper = corrupt, fail_first, error, tamper

    def __call__(self, url, payload):
        self.calls.append(payload["name"])
        if self.fail_first:
            self.fail_first -= 1
            raise urllib.error.URLError("https://script.google.com/macros/s/SECRETDEPLOY/exec down")
        if self.error is not None:
            return {"ok": False, "error": self.error(payload) if callable(self.error) else self.error}
        if payload["secret"] != SECRET:
            return {"ok": False, "error": "UNAUTHORIZED"}
        data = base64.b64decode(payload["data_b64"])
        if hashlib.sha256(data).hexdigest() != payload["sha256"] or len(data) != payload["bytes"]:
            return {"ok": False, "error": "RECEIVED_SHA_MISMATCH"}
        key = (payload["folder"], payload["name"])
        reused = key in self.store
        self.store[key] = data
        self.ids.setdefault(key, f"FILEID_{len(self.ids):06d}")
        saved = data + b"x" if self.corrupt else data
        got = {"ok": True, "file_id": self.ids[key], "folder_id": FOLDER_ID,
               "name": payload["name"], "folder": payload["folder"],
               "bytes": len(saved), "sha256": hashlib.sha256(saved).hexdigest(), "reused": reused}
        return self.tamper(got) if self.tamper else got


class DriveRelayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "cap"
        (self.dir / "sub").mkdir(parents=True)
        (self.dir / "raw.txt").write_bytes(os.urandom(5000))
        (self.dir / "sub" / "manifest.json").write_text('{"a": 1}')

    def tearDown(self):
        self.tmp.cleanup()

    def run_copy(self, fake, *, drill=False, url="https://relay", secret=SECRET, input_dir=None, **kw):
        return relay.copy(input_dir or self.dir, session_id="2027_bahrain_race", replica="a",
                          run_id="123", attempt="1", drill=drill, url=url, secret=secret,
                          post=fake, sleep=lambda s: None, **kw)

    def download(self, fake, out_dir):
        out_dir.mkdir()
        for (_, name), data in fake.store.items():
            (out_dir / name).write_bytes(data)
        return json.loads(fake.store[("2027_bahrain_race",
                                      "f1-2027-capture-2027_bahrain_race-a-123-1.drive-manifest.json")])

    def test_multi_part_copy_reassembles_and_matches_first_copy(self):
        fake = FakeRelay()
        with mock.patch.object(relay, "PART_BYTES", 1000):
            out = self.run_copy(fake)
        self.assertEqual(out["status"], "DRIVE_COPY_VERIFIED")
        self.assertGreater(len(out["parts"]), 3)
        self.assertEqual([p["index"] for p in out["parts"]], list(range(len(out["parts"]))))
        manifest = self.download(fake, Path(self.tmp.name) / "dl")
        self.assertEqual(manifest["bundle_sha256"], out["bundle_sha256"])
        self.assertEqual(manifest["drive_folder_id"], FOLDER_ID)
        first = Path(self.tmp.name) / "first.zip"           # the GitHub artifact, other wrapper
        with zipfile.ZipFile(first, "w") as z:
            z.write(self.dir / "raw.txt", "raw.txt")
            z.write(self.dir / "sub" / "manifest.json", "sub/manifest.json")
        res = relay.reassemble(manifest, Path(self.tmp.name) / "dl", Path(self.tmp.name) / "b.zip", first)
        self.assertEqual(res["status"], "REASSEMBLED_VERIFIED")
        self.assertTrue(res["matches_first_copy"])
        self.assertEqual(sorted(zipfile.ZipFile(Path(self.tmp.name) / "b.zip").namelist()),
                         ["raw.txt", "sub/manifest.json"])

    def test_reassembly_rejects_missing_corrupt_reordered_or_different_parts(self):
        fake = FakeRelay()
        with mock.patch.object(relay, "PART_BYTES", 1000):
            self.run_copy(fake)
        dl = Path(self.tmp.name) / "dl"
        manifest = self.download(fake, dl)
        out = Path(self.tmp.name) / "b.zip"
        swapped = dict(manifest, parts=[manifest["parts"][1], manifest["parts"][0]] + manifest["parts"][2:])
        self.assertEqual(relay.reassemble(swapped, dl, out)["status"], "FAIL_MANIFEST_ORDER")
        dup = json.loads(json.dumps(manifest))
        dup["parts"][1]["drive_file_id"] = dup["parts"][0]["drive_file_id"]
        self.assertEqual(relay.reassemble(dup, dl, out)["status"], "FAIL_MANIFEST_DUPLICATES")
        part1 = dl / manifest["parts"][1]["name"]
        part1.write_bytes(b"x" + part1.read_bytes()[1:])
        self.assertEqual(relay.reassemble(manifest, dl, out)["status"], "FAIL_PART_HASH")
        part1.unlink()
        self.assertEqual(relay.reassemble(manifest, dl, out)["status"], "FAIL_PART_MISSING")

    def test_reassembly_detects_difference_from_first_copy(self):
        fake = FakeRelay()
        self.run_copy(fake)
        dl = Path(self.tmp.name) / "dl"
        manifest = self.download(fake, dl)
        other = Path(self.tmp.name) / "other.zip"
        with zipfile.ZipFile(other, "w") as z:
            z.writestr("raw.txt", b"different")
        res = relay.reassemble(manifest, dl, Path(self.tmp.name) / "b.zip", other)
        self.assertEqual(res["status"], "FAIL_DIFFERS_FROM_FIRST_COPY")

    def test_bundle_is_deterministic(self):
        files = relay.original_files(self.dir)
        a, b = Path(self.tmp.name) / "a.zip", Path(self.tmp.name) / "b.zip"
        relay.write_bundle(self.dir, files, a)
        relay.write_bundle(self.dir, files, b)
        self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_parts_are_read_one_at_a_time(self):
        """Memory is bounded by one part, not by the bundle (Codex D4)."""
        sizes = []
        real_put = relay.put

        def spy(*a, **kw):
            sizes.append(len(a[4]))
            return real_put(*a, **kw)
        with mock.patch.object(relay, "PART_BYTES", 700), mock.patch.object(relay, "put", spy):
            out = self.run_copy(FakeRelay())
        self.assertEqual(out["status"], "DRIVE_COPY_VERIFIED")
        self.assertTrue(all(n <= 700 for n in sizes[:-1]))   # last call is the manifest

    def test_readback_mismatch_fails(self):
        out = self.run_copy(FakeRelay(corrupt=True))
        self.assertEqual(out["status"], "FAIL_DRIVE_COPY")
        self.assertEqual(out["parts"][0]["error"], "READBACK_MISMATCH")

    def test_codex_counterexamples_are_rejected(self):
        # 1. A reply echoing the secret is never stored.
        out = self.run_copy(FakeRelay(error=lambda p: p["secret"]))
        self.assertEqual(out["parts"][0]["error"], "RELAY_ERROR_UNRECOGNISED")
        self.assertNotIn(SECRET, json.dumps(out))
        # 2. ok as the string "false" (truthy) is not a receipt.
        out = self.run_copy(FakeRelay(tamper=lambda g: dict(g, ok="false")))
        self.assertEqual(out["status"], "FAIL_DRIVE_COPY")
        # 3. Wrong name or folder.
        for key, value in (("name", "other.zip.part000"), ("folder", "elsewhere")):
            out = self.run_copy(FakeRelay(tamper=lambda g, k=key, v=value: dict(g, **{k: v})))
            self.assertEqual(out["parts"][0]["error"], "RECEIPT_NAME_OR_FOLDER_MISMATCH", key)
        # 4. The same Drive id for two different objects.
        out = self.run_copy(FakeRelay(tamper=lambda g: dict(g, file_id="FILEID_SAME00")))
        self.assertEqual(out["status"], "FAIL_DRIVE_COPY")
        self.assertEqual(out["manifest"]["error"], "DUPLICATE_DRIVE_FILE_ID")
        # 5. Missing or malformed ids, sizes, hashes.
        for bad in ({"file_id": ""}, {"file_id": None}, {"folder_id": "x"}, {"bytes": "5"},
                    {"sha256": "XYZ"}, {"reused": "no"}):
            out = self.run_copy(FakeRelay(tamper=lambda g, b=bad: dict(g, **b)))
            self.assertEqual(out["status"], "FAIL_DRIVE_COPY", bad)
        # 6. Folder changing between parts.
        flip = iter(["FOLDER_abcdef123", "FOLDER_zzzzzz999"] * 50)
        out = self.run_copy(FakeRelay(tamper=lambda g: dict(g, folder_id=next(flip))))
        self.assertEqual(out["status"], "FAIL_DRIVE_COPY")

    def test_relay_errors_fail_without_retry(self):
        for err in ("UNAUTHORIZED", "NAME_EXISTS_WITH_OTHER_BYTES", "RELAY_ERROR"):
            fake = FakeRelay(error=err)
            out = self.run_copy(fake)
            self.assertEqual(out["status"], "FAIL_DRIVE_COPY", err)
            self.assertEqual(out["parts"][0]["error"], err)
            self.assertEqual(len(fake.calls), 1, err)
        self.assertEqual(self.run_copy(FakeRelay(), secret="t" * 64)["status"], "FAIL_DRIVE_COPY")

    def test_transport_errors_retry_then_succeed_or_fail(self):
        self.assertEqual(self.run_copy(FakeRelay(fail_first=2))["status"], "DRIVE_COPY_VERIFIED")
        fake = FakeRelay(fail_first=99)
        out = self.run_copy(fake)
        self.assertEqual(out["status"], "FAIL_DRIVE_COPY")
        self.assertEqual(out["parts"][0]["error"], "TRANSPORT_URLError")
        self.assertEqual(len(fake.calls), relay.ATTEMPTS)
        self.assertNotIn("SECRETDEPLOY", json.dumps(out))

    def test_deadline_stops_cleanly(self):
        ticks = iter(range(0, 10_000, 100))
        with mock.patch.object(relay, "PART_BYTES", 1000):
            out = self.run_copy(FakeRelay(), budget_s=250, clock=lambda: next(ticks))
        self.assertEqual(out["status"], "FAIL_DRIVE_COPY_DEADLINE")
        self.assertEqual(out["parts"][-1]["error"], "DEADLINE_REACHED")

    def test_retry_after_lost_reply_is_idempotent(self):
        fake = FakeRelay()
        self.run_copy(fake)
        out = self.run_copy(fake)
        self.assertEqual(out["status"], "DRIVE_COPY_VERIFIED")
        self.assertTrue(all(p["reused_existing"] for p in out["parts"]))

    def test_not_configured_or_empty_fails_live_holds_drill(self):
        self.assertEqual(self.run_copy(FakeRelay(), url="")["status"], "FAIL_DRIVE_COPY_NOT_CONFIGURED")
        self.assertEqual(self.run_copy(FakeRelay(), secret="", drill=True)["status"],
                         "HOLD_DRILL_RELAY_NOT_CONFIGURED")
        empty = Path(self.tmp.name) / "empty"
        self.assertEqual(self.run_copy(FakeRelay(), input_dir=empty)["status"], "FAIL_NO_ORIGINALS_TO_COPY")
        self.assertEqual(self.run_copy(FakeRelay(), input_dir=empty, drill=True)["status"],
                         "HOLD_DRILL_NO_ORIGINALS")

    def test_cli_empty_live_input_exits_nonzero(self):
        """Codex D2: an empty live directory is a failure, by exit code and report."""
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        report = Path(self.tmp.name) / "r.json"
        with mock.patch.dict("os.environ", {}, clear=True), mock.patch("sys.stdout", io.StringIO()):
            code = relay.main(["--input-dir", str(empty), "--session-id", "2027_bahrain_race",
                               "--replica", "a", "--run-id", "1", "--attempt", "1",
                               "--report", str(report)])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(report.read_text())["status"], "FAIL_NO_ORIGINALS_TO_COPY")

    def test_cli_crash_is_a_failure_without_text(self):
        report = Path(self.tmp.name) / "r.json"
        with mock.patch.object(relay, "copy", side_effect=RuntimeError(SECRET)), \
                mock.patch("sys.stdout", io.StringIO()):
            code = relay.main(["--input-dir", str(self.dir), "--session-id", "s", "--replica", "a",
                               "--run-id", "1", "--attempt", "1", "--report", str(report)])
        self.assertEqual(code, 2)
        text = report.read_text()
        self.assertIn("FAIL_DRIVE_COPY_CRASH", text)
        self.assertNotIn(SECRET, text)

    def test_bad_session_name_refused(self):
        out = relay.copy(self.dir, session_id="../x", replica="a", run_id="1", attempt="1",
                         drill=False, url="u", secret=SECRET, post=FakeRelay(), sleep=lambda s: None)
        self.assertEqual(out["status"], "FAIL_DRIVE_COPY_BAD_NAME")

    def test_report_and_stdout_never_hold_url_or_secret(self):
        report = Path(self.tmp.name) / "r.json"
        env = {"GDRIVE_RELAY_URL": "https://script.google.com/macros/s/SECRETDEPLOY/exec",
               "GDRIVE_RELAY_SECRET": SECRET}
        out = io.StringIO()
        with mock.patch.dict("os.environ", env), \
                mock.patch.object(relay, "post_json", FakeRelay(fail_first=99)), \
                mock.patch.object(relay.time, "sleep", lambda s: None), \
                mock.patch("sys.stdout", out):
            code = relay.main(["--input-dir", str(self.dir), "--session-id", "2027_bahrain_race",
                               "--replica", "a", "--run-id", "1", "--attempt", "1",
                               "--report", str(report)])
        self.assertEqual(code, 2)
        text = report.read_text() + out.getvalue()
        self.assertNotIn("SECRETDEPLOY", text)
        self.assertNotIn(SECRET, text)

    def test_copy_runs_in_its_own_workflow_with_budget_and_scoped_secrets(self):
        cap = (WORKFLOWS / "f1-2027-live-capture.yml").read_text()
        self.assertLess(cap.index("Retain original bytes and custody manifest"),
                        cap.index("Start the Drive second copy"))
        self.assertNotIn("secrets.GDRIVE", cap)
        self.assertIn("timeout-minutes: 290", cap)
        body = (WORKFLOWS / "f1-2027-live-capture-drive-copy.yml").read_text()
        self.assertEqual(body.count("secrets.GDRIVE_RELAY_URL"), 1)
        self.assertEqual(body.count("secrets.GDRIVE_RELAY_SECRET"), 1)
        self.assertIn("--budget-seconds 2700", body)
        self.assertIn("fetch-first-copy", body)
        self.assertNotIn("GDRIVE_CLIENT", body)
        self.assertNotIn("REFRESH_TOKEN", body)

    def test_apps_script_never_overwrites_deletes_or_logs_the_secret(self):
        gs = (ROOT / "scripts/live_capture/gdrive_relay/Code.gs").read_text()
        for banned in ("setTrashed", ".setContent(", "removeFile", "Drive.Files.remove", "detail:"):
            self.assertNotIn(banned, gs)
        for line in gs.splitlines():
            if "Logger.log" in line:
                self.assertNotIn("RELAY_SECRET')", line)
                self.assertNotIn("getProperty('RELAY_SECRET", line)
        self.assertIn("NAME_EXISTS_WITH_OTHER_BYTES", gs)
        self.assertIn("getBlob().getBytes()", gs)        # read-back hash
        self.assertIn("folder_id:", gs)
        self.assertIn("MAX_PART_BYTES = 10 * 1024 * 1024", gs)
        self.assertEqual(relay.PART_BYTES, 10 * 1024 * 1024)
        doc = (ROOT / "docs/live_capture_2027/DRIVE_RELAY_SETUP.md").read_text()
        self.assertNotIn("Execution log shows the secret", doc)


if __name__ == "__main__":
    unittest.main()
