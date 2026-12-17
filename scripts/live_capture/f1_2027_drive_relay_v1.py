#!/usr/bin/env python3
"""Second copy of a capture to the owner's Google Drive through the Apps Script relay.

Bundles the capture output directory into one deterministic ZIP, splits it
into parts of at most 10 MiB, POSTs each part to the relay and accepts a part
only when the relay's read-back SHA-256 and size equal the local ones. A
small JSON manifest (whole-bundle hash, part hashes, Drive file ids,
reassembly) is uploaded last and verified the same way.

The relay URL and secret come from GDRIVE_RELAY_URL / GDRIVE_RELAY_SECRET and
are never printed or written to the report. The GitHub artifact stays the
first copy; this is the second.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile

PART_BYTES = 10 * 1024 * 1024
ATTEMPTS = 4
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,200}$")
FIXED_TIME = (2027, 1, 1, 0, 0, 0)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bundle(input_dir: Path) -> bytes:
    """Deterministic ZIP of every file under input_dir (sorted, fixed times)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(p for p in input_dir.rglob("*") if p.is_file()):
            info = zipfile.ZipInfo(path.relative_to(input_dir).as_posix(), FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())
    return buf.getvalue()


def split(data: bytes, size: int | None = None):
    size = size or PART_BYTES
    return [data[i:i + size] for i in range(0, len(data), size)] or [b""]


def post_json(url: str, payload: dict, timeout: int = 300) -> dict:
    """POST JSON; Apps Script answers with a 302 that urllib follows as a GET."""
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def put(url, secret, folder, name, data, *, post=None, sleep=None):
    """Upload one file; returns (ok, evidence). Retries transport errors only."""
    post = post or post_json
    sleep = sleep or time.sleep
    want = sha256(data)
    payload = {"action": "put", "secret": secret, "folder": folder, "name": name,
               "bytes": len(data), "sha256": want,
               "data_b64": base64.b64encode(data).decode("ascii")}
    last = "NO_ATTEMPT"
    for attempt in range(1, ATTEMPTS + 1):
        try:
            got = post(url, payload)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = "TRANSPORT_" + type(exc).__name__   # no text: it can echo the URL
            sleep(min(60, 5 * 2 ** attempt))
            continue
        if not isinstance(got, dict) or not got.get("ok"):
            err = got.get("error") if isinstance(got, dict) else None
            return False, {"name": name, "error": str(err or "BAD_RELAY_REPLY")[:80], "attempts": attempt}
        if got.get("sha256") != want or got.get("bytes") != len(data) or not got.get("file_id"):
            return False, {"name": name, "error": "READBACK_MISMATCH", "attempts": attempt,
                           "local_sha256": want, "drive_sha256": got.get("sha256"),
                           "local_bytes": len(data), "drive_bytes": got.get("bytes")}
        return True, {"name": name, "drive_file_id": str(got["file_id"]), "bytes": len(data),
                      "sha256": want, "readback_sha256": got["sha256"],
                      "reused_existing": bool(got.get("reused")), "attempts": attempt}
    return False, {"name": name, "error": last, "attempts": ATTEMPTS}


def copy(input_dir: Path, *, session_id, replica, run_id, attempt, drill, url, secret,
         post=None, sleep=None) -> dict:
    base = {"schema": "f1-2027-drive-copy-v1", "session_id": session_id, "replica": replica,
            "run_id": run_id, "run_attempt": attempt, "drill": drill,
            "copy_role": "SECOND_COPY_GITHUB_ARTIFACT_IS_FIRST"}
    files = [p for p in input_dir.rglob("*") if p.is_file()] if input_dir.is_dir() else []
    if not files:
        return {**base, "status": "NOTHING_TO_COPY"}
    if not url or not secret:
        return {**base, "status": "HOLD_DRILL_RELAY_NOT_CONFIGURED" if drill
                else "FAIL_DRIVE_COPY_NOT_CONFIGURED"}
    stem = f"f1-2027-capture-{session_id}-{replica}-{run_id}-{attempt}"
    if not NAME_RE.match(stem + ".zip.part000") or not NAME_RE.match(session_id):
        return {**base, "status": "FAIL_DRIVE_COPY_BAD_NAME"}
    data = bundle(input_dir)
    parts = split(data)
    uploaded = []
    for index, chunk in enumerate(parts):
        ok, ev = put(url, secret, session_id, f"{stem}.zip.part{index:03d}", chunk, post=post, sleep=sleep)
        uploaded.append(ev)
        if not ok:
            return {**base, "status": "FAIL_DRIVE_COPY", "bundle_sha256": sha256(data), "parts": uploaded}
    manifest = {**base, "bundle_name": stem + ".zip", "bundle_bytes": len(data),
                "bundle_sha256": sha256(data),
                "files_in_bundle": sorted(p.relative_to(input_dir).as_posix() for p in files),
                "parts": [{k: e[k] for k in ("name", "drive_file_id", "bytes", "sha256")} for e in uploaded],
                "reassemble": f"cat {stem}.zip.part* > {stem}.zip && sha256sum {stem}.zip"}
    mbytes = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()
    ok, mev = put(url, secret, session_id, stem + ".drive-manifest.json", mbytes, post=post, sleep=sleep)
    status = "DRIVE_COPY_VERIFIED" if ok else "FAIL_DRIVE_COPY"
    return {**base, "status": status, "bundle_name": stem + ".zip", "bundle_bytes": len(data),
            "bundle_sha256": sha256(data), "parts": uploaded, "manifest": mev}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--input-dir", type=Path, required=True)
    ap.add_argument("--session-id", required=True)
    ap.add_argument("--replica", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--attempt", required=True)
    ap.add_argument("--drill-anchor", default="")
    ap.add_argument("--report", type=Path, required=True)
    args = ap.parse_args(argv)
    result = copy(args.input_dir, session_id=args.session_id, replica=args.replica,
                  run_id=args.run_id, attempt=args.attempt, drill=bool(args.drill_anchor),
                  url=os.environ.get("GDRIVE_RELAY_URL", ""),
                  secret=os.environ.get("GDRIVE_RELAY_SECRET", ""))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: result.get(k) for k in ("status", "bundle_bytes", "bundle_sha256")}))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(f"## Drive second copy\n\n`{result['status']}`\n")
    return 2 if result["status"].startswith("FAIL_") else 0


if __name__ == "__main__":
    sys.exit(main())
