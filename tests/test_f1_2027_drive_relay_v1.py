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
import urllib.error
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/live_capture"))
import f1_2027_drive_relay_v1 as relay  # noqa: E402

WORKFLOWS = ROOT / ".github/workflows"
SECRET = "s" * 64


class FakeRelay:
    """Behaves like Code.gs: checks secret and hash, stores, returns read-back hash."""

    def __init__(self, corrupt=False, fail_first=0, error=None):
        self.store, self.calls = {}, []
        self.corrupt, self.fail_first, self.error = corrupt, fail_first, error

    def __call__(self, url, payload):
        self.calls.append(payload["name"])
        if self.fail_first:
            self.fail_first -= 1
            raise urllib.error.URLError("network down")
        if self.error:
            return {"ok": False, "error": self.error}
        if payload["secret"] != SECRET:
            return {"ok": False, "error": "UNAUTHORIZED"}
        data = base64.b64decode(payload["data_b64"])
        if hashlib.sha256(data).hexdigest() != payload["sha256"] or len(data) != payload["bytes"]:
            return {"ok": False, "error": "RECEIVED_SHA_MISMATCH"}
        key = (payload["folder"], payload["name"])
        reused = key in self.store
        self.store[key] = data
        saved = data + b"x" if self.corrupt else data
        return {"ok": True, "file_id": f"id{len(self.store)}", "bytes": len(saved),
                "sha256": hashlib.sha256(saved).hexdigest(), "reused": reused}


class DriveRelayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "cap"
        (self.dir / "sub").mkdir(parents=True)
        (self.dir / "raw.txt").write_bytes(os.urandom(5000))
        (self.dir / "sub" / "manifest.json").write_text('{"a": 1}')

    def tearDown(self):
        self.tmp.cleanup()

    def run_copy(self, fake, *, drill=False, url="https://relay", secret=SECRET, input_dir=None):
        return relay.copy(input_dir or self.dir, session_id="2027_bahrain_race", replica="a",
                          run_id="123", attempt="1", drill=drill, url=url, secret=secret,
                          post=fake, sleep=lambda s: None)

    def test_verified_copy_reassembles_to_bundle(self):
        fake = FakeRelay()
        with unittest.mock.patch.object(relay, "PART_BYTES", 1000):
            out = self.run_copy(fake)
        self.assertEqual(out["status"], "DRIVE_COPY_VERIFIED")
        parts = [v for (f, n), v in sorted(fake.store.items()) if ".part" in n]
        self.assertGreater(len(parts), 1)
        whole = b"".join(parts)
        self.assertEqual(hashlib.sha256(whole).hexdigest(), out["bundle_sha256"])
        names = zipfile.ZipFile(io.BytesIO(whole)).namelist()
        self.assertEqual(sorted(names), ["raw.txt", "sub/manifest.json"])
        manifest = json.loads(fake.store[("2027_bahrain_race",
                                          "f1-2027-capture-2027_bahrain_race-a-123-1.drive-manifest.json")])
        self.assertEqual(manifest["bundle_sha256"], out["bundle_sha256"])
        self.assertEqual(len(manifest["parts"]), len(parts))
        self.assertEqual(manifest["copy_role"], "SECOND_COPY_GITHUB_ARTIFACT_IS_FIRST")

    def test_bundle_is_deterministic(self):
        self.assertEqual(relay.bundle(self.dir), relay.bundle(self.dir))

    def test_readback_mismatch_fails(self):
        out = self.run_copy(FakeRelay(corrupt=True))
        self.assertEqual(out["status"], "FAIL_DRIVE_COPY")
        self.assertEqual(out["parts"][0]["error"], "READBACK_MISMATCH")

    def test_relay_errors_fail_without_retry(self):
        for err in ("UNAUTHORIZED", "NAME_EXISTS_WITH_OTHER_BYTES", "RELAY_ERROR"):
            fake = FakeRelay(error=err)
            out = self.run_copy(fake)
            self.assertEqual(out["status"], "FAIL_DRIVE_COPY", err)
            self.assertEqual(len(fake.calls), 1, err)
        self.assertEqual(self.run_copy(FakeRelay(), secret="t" * 64)["status"], "FAIL_DRIVE_COPY")

    def test_transport_errors_retry_then_succeed_or_fail(self):
        fake = FakeRelay(fail_first=2)
        self.assertEqual(self.run_copy(fake)["status"], "DRIVE_COPY_VERIFIED")
        fake = FakeRelay(fail_first=99)
        out = self.run_copy(fake)
        self.assertEqual(out["status"], "FAIL_DRIVE_COPY")
        self.assertEqual(out["parts"][0]["error"], "TRANSPORT_URLError")
        self.assertEqual(len(fake.calls), relay.ATTEMPTS)

    def test_retry_after_lost_reply_is_idempotent(self):
        fake = FakeRelay()
        self.run_copy(fake)
        out = self.run_copy(fake)
        self.assertEqual(out["status"], "DRIVE_COPY_VERIFIED")
        self.assertTrue(all(p["reused_existing"] for p in out["parts"]))

    def test_not_configured_fails_live_holds_drill(self):
        self.assertEqual(self.run_copy(FakeRelay(), url="")["status"], "FAIL_DRIVE_COPY_NOT_CONFIGURED")
        self.assertEqual(self.run_copy(FakeRelay(), secret="", drill=True)["status"],
                         "HOLD_DRILL_RELAY_NOT_CONFIGURED")

    def test_nothing_to_copy(self):
        empty = Path(self.tmp.name) / "empty"
        self.assertEqual(self.run_copy(FakeRelay(), input_dir=empty)["status"], "NOTHING_TO_COPY")

    def test_bad_session_name_refused(self):
        out = relay.copy(self.dir, session_id="../x", replica="a", run_id="1", attempt="1",
                         drill=False, url="u", secret=SECRET, post=FakeRelay(), sleep=lambda s: None)
        self.assertEqual(out["status"], "FAIL_DRIVE_COPY_BAD_NAME")

    def test_report_never_holds_url_or_secret(self):
        report = Path(self.tmp.name) / "r.json"
        env = {"GDRIVE_RELAY_URL": "https://script.google.com/macros/s/SECRETDEPLOY/exec",
               "GDRIVE_RELAY_SECRET": SECRET}
        fake = FakeRelay(fail_first=99)
        out = io.StringIO()
        with unittest.mock.patch.dict("os.environ", env), \
                unittest.mock.patch.object(relay, "post_json", fake), \
                unittest.mock.patch.object(relay.time, "sleep", lambda s: None), \
                unittest.mock.patch("sys.stdout", out):
            code = relay.main(["--input-dir", str(self.dir), "--session-id", "2027_bahrain_race",
                               "--replica", "a", "--run-id", "1", "--attempt", "1",
                               "--report", str(report)])
        self.assertEqual(code, 2)
        text = report.read_text() + out.getvalue()
        self.assertNotIn("SECRETDEPLOY", text)
        self.assertNotIn(SECRET, text)

    def test_workflow_runs_copy_after_artifact_and_scopes_secrets(self):
        body = (WORKFLOWS / "f1-2027-live-capture.yml").read_text()
        keep = body.index("Retain original bytes and custody manifest")
        second = body.index("Second copy to Drive")
        self.assertLess(keep, second)
        self.assertEqual(body.count("secrets.GDRIVE_RELAY_URL"), 1)
        self.assertEqual(body.count("secrets.GDRIVE_RELAY_SECRET"), 1)
        self.assertNotIn("GDRIVE_CLIENT", body)
        self.assertNotIn("REFRESH_TOKEN", body)

    def test_apps_script_never_overwrites_or_deletes(self):
        gs = (ROOT / "scripts/live_capture/gdrive_relay/Code.gs").read_text()
        for banned in ("setTrashed", ".setContent(", "removeFile", "Drive.Files.remove"):
            self.assertNotIn(banned, gs)
        self.assertIn("NAME_EXISTS_WITH_OTHER_BYTES", gs)
        self.assertIn("getBlob().getBytes()", gs)        # read-back hash
        self.assertIn("MAX_PART_BYTES = 10 * 1024 * 1024", gs)
        self.assertEqual(relay.PART_BYTES, 10 * 1024 * 1024)


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()
