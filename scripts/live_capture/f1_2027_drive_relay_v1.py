#!/usr/bin/env python3
"""Second copy of a capture to the owner's Google Drive through the Apps Script relay.

`copy` streams the capture output directory into one deterministic ZIP on
disk, splits it into parts of at most 10 MiB read one at a time, POSTs each
part to the relay and accepts a part only when the relay's receipt is exactly
well-formed and its read-back SHA-256, size, name and folder equal the local
ones. A JSON manifest (ordered parts with Drive ids, whole-bundle hash, and a
per-file hash list of the originals) is uploaded last and verified the same
way. A time budget stops cleanly before the job deadline.

`reassemble` rebuilds the bundle from downloaded parts strictly in manifest
order, checks every hash, and can compare the originals with the first copy
(the GitHub capture artifact).

The relay URL and secret come from GDRIVE_RELAY_URL / GDRIVE_RELAY_SECRET.
They are never printed or written anywhere, and no text from a relay reply is
stored except validated ids, hashes and known error codes.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

PART_BYTES = 10 * 1024 * 1024
ATTEMPTS = 4
HTTP_TIMEOUT_S = 120
DEFAULT_BUDGET_S = 45 * 60
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,200}$")
DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,200}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
FIXED_TIME = (2027, 1, 1, 0, 0, 0)
SCHEMA = "f1-2027-drive-copy-v1"
KNOWN_RELAY_ERRORS = {"RELAY_NOT_CONFIGURED", "UNAUTHORIZED", "BAD_ACTION", "BAD_REQUEST",
                      "SIZE_MISMATCH", "RECEIVED_SHA_MISMATCH",
                      "NAME_EXISTS_WITH_OTHER_BYTES", "RELAY_ERROR"}


def sha256_file(path: Path) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
            n += len(block)
    return h.hexdigest(), n


def original_files(input_dir: Path):
    """Sorted list of {path, bytes, sha256} for every file under input_dir."""
    out = []
    for path in sorted(p for p in input_dir.rglob("*") if p.is_file()):
        digest, size = sha256_file(path)
        out.append({"path": path.relative_to(input_dir).as_posix(), "bytes": size, "sha256": digest})
    return out


def write_bundle(input_dir: Path, files, dest: Path) -> None:
    """Deterministic ZIP (sorted names, fixed times), streamed file by file."""
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in files:
            info = zipfile.ZipInfo(item["path"], FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(input_dir / item["path"], "rb") as src, zf.open(info, "w", force_zip64=True) as dst:
                shutil.copyfileobj(src, dst, 1 << 20)


def post_json(url: str, payload: dict, timeout: int = HTTP_TIMEOUT_S) -> dict:
    """POST JSON; Apps Script answers with a 302 that urllib follows as a GET."""
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(1 << 20).decode("utf-8"))


def receipt_problem(got, *, name, folder, want_sha, want_bytes):
    """None if the relay receipt is exactly what a verified save must return."""
    if not isinstance(got, dict) or got.get("ok") is not True:
        return "RECEIPT_NOT_OK"
    if got.get("name") != name or got.get("folder") != folder:
        return "RECEIPT_NAME_OR_FOLDER_MISMATCH"
    for key in ("file_id", "folder_id"):
        if not isinstance(got.get(key), str) or not DRIVE_ID_RE.match(got[key]):
            return "RECEIPT_BAD_DRIVE_ID"
    if not isinstance(got.get("sha256"), str) or not HEX64_RE.match(got["sha256"]):
        return "RECEIPT_BAD_SHA"
    if type(got.get("bytes")) is not int:
        return "RECEIPT_BAD_SIZE"
    if got["sha256"] != want_sha or got["bytes"] != want_bytes:
        return "READBACK_MISMATCH"
    if not isinstance(got.get("reused"), bool):
        return "RECEIPT_MALFORMED"
    return None


def put(url, secret, folder, name, data, *, post=None, sleep=None, deadline=None, clock=None):
    """Upload one object; returns (ok, evidence). Retries transport errors only."""
    post = post or post_json
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    want = hashlib.sha256(data).hexdigest()
    payload = {"action": "put", "secret": secret, "folder": folder, "name": name,
               "bytes": len(data), "sha256": want,
               "data_b64": base64.b64encode(data).decode("ascii")}
    last = "NO_ATTEMPT"
    for attempt in range(1, ATTEMPTS + 1):
        if deadline is not None and clock() >= deadline:
            return False, {"name": name, "error": "DEADLINE_REACHED", "attempts": attempt - 1}
        try:
            got = post(url, payload)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = "TRANSPORT_" + type(exc).__name__   # never exception text: it can echo the URL
            if attempt < ATTEMPTS:
                sleep(min(30, 5 * 2 ** (attempt - 1)))
            continue
        if isinstance(got, dict) and got.get("ok") is False:
            err = got.get("error")
            code = err if isinstance(err, str) and err in KNOWN_RELAY_ERRORS else "RELAY_ERROR_UNRECOGNISED"
            return False, {"name": name, "error": code, "attempts": attempt}
        problem = receipt_problem(got, name=name, folder=folder, want_sha=want, want_bytes=len(data))
        if problem:
            ev = {"name": name, "error": problem, "attempts": attempt, "local_sha256": want,
                  "local_bytes": len(data)}
            if isinstance(got, dict) and isinstance(got.get("sha256"), str) and HEX64_RE.match(got["sha256"]):
                ev["drive_sha256"] = got["sha256"]
            return False, ev
        return True, {"name": name, "drive_file_id": got["file_id"], "drive_folder_id": got["folder_id"],
                      "bytes": len(data), "sha256": want, "readback_sha256": got["sha256"],
                      "reused_existing": got["reused"], "attempts": attempt}
    return False, {"name": name, "error": last, "attempts": ATTEMPTS}


def copy(input_dir: Path, *, session_id, replica, run_id, attempt, drill, url, secret,
         post=None, sleep=None, budget_s=DEFAULT_BUDGET_S, clock=None, workdir=None,
         first_copy=None) -> dict:
    clock = clock or time.monotonic
    deadline = clock() + budget_s
    base = {"schema": SCHEMA, "session_id": session_id, "replica": replica,
            "run_id": str(run_id), "run_attempt": str(attempt), "drill": drill,
            "copy_role": "SECOND_COPY_GITHUB_ARTIFACT_IS_FIRST"}
    if first_copy is not None:
        base["first_copy"] = first_copy
    has_files = input_dir.is_dir() and any(p.is_file() for p in input_dir.rglob("*"))
    if not has_files:
        # Live: no originals means no second copy; never a quiet success.
        return {**base, "status": "HOLD_DRILL_NO_ORIGINALS" if drill else "FAIL_NO_ORIGINALS_TO_COPY"}
    if not url or not secret:
        return {**base, "status": "HOLD_DRILL_RELAY_NOT_CONFIGURED" if drill
                else "FAIL_DRIVE_COPY_NOT_CONFIGURED"}
    stem = f"f1-2027-capture-{session_id}-{replica}-{run_id}-{attempt}"
    if not NAME_RE.match(stem + ".zip.part000") or not NAME_RE.match(session_id):
        return {**base, "status": "FAIL_DRIVE_COPY_BAD_NAME"}
    files = original_files(input_dir)
    with tempfile.TemporaryDirectory(dir=workdir) as tmp:
        bundle = Path(tmp) / (stem + ".zip")
        write_bundle(input_dir, files, bundle)
        bundle_sha, bundle_bytes = sha256_file(bundle)
        base.update(bundle_name=bundle.name, bundle_bytes=bundle_bytes, bundle_sha256=bundle_sha,
                    files_in_bundle=files)
        uploaded, ids, folder_ids = [], set(), set()

        def accept(ok, ev):
            if not ok:
                return False
            if ev["drive_file_id"] in ids:
                ev.update(error="DUPLICATE_DRIVE_FILE_ID")
                return False
            ids.add(ev["drive_file_id"])
            folder_ids.add(ev["drive_folder_id"])
            if len(folder_ids) != 1:
                ev.update(error="DRIVE_FOLDER_CHANGED")
                return False
            return True

        with open(bundle, "rb") as fh:
            index = 0
            while True:
                chunk = fh.read(PART_BYTES)
                if not chunk and index:
                    break
                name = f"{stem}.zip.part{index:03d}"
                ok, ev = put(url, secret, session_id, name, chunk, post=post, sleep=sleep,
                             deadline=deadline, clock=clock)
                ev["index"] = index
                uploaded.append(ev)
                if not accept(ok, ev):
                    status = "FAIL_DRIVE_COPY_DEADLINE" if ev.get("error") == "DEADLINE_REACHED" else "FAIL_DRIVE_COPY"
                    return {**base, "status": status, "parts": uploaded}
                index += 1
                if len(chunk) < PART_BYTES:
                    break
    manifest = {**base,
                "parts": [{k: e[k] for k in ("index", "name", "drive_file_id", "bytes", "sha256")}
                          for e in uploaded],
                "drive_folder_id": next(iter(folder_ids)),
                "reassemble": "python scripts/live_capture/f1_2027_drive_relay_v1.py reassemble "
                              "--manifest <this file> --parts-dir <downloaded parts> --out <bundle.zip>"}
    mbytes = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()
    ok, mev = put(url, secret, session_id, stem + ".drive-manifest.json", mbytes, post=post,
                  sleep=sleep, deadline=deadline, clock=clock)
    ok = accept(ok, mev)
    if ok:
        status = "DRIVE_COPY_VERIFIED"
    else:
        status = "FAIL_DRIVE_COPY_DEADLINE" if mev.get("error") == "DEADLINE_REACHED" else "FAIL_DRIVE_COPY"
    return {**base, "status": status, "parts": uploaded, "manifest": mev,
            "drive_folder_id": next(iter(folder_ids)) if folder_ids else None}


def _valid_receipt(ev, *, name, folder_id):
    return (isinstance(ev, dict) and ev.get("name") == name
            and isinstance(ev.get("drive_file_id"), str) and DRIVE_ID_RE.match(ev["drive_file_id"])
            and ev.get("drive_folder_id") == folder_id
            and type(ev.get("bytes")) is int and ev["bytes"] > 0
            and isinstance(ev.get("sha256"), str) and HEX64_RE.match(ev["sha256"])
            and ev.get("readback_sha256") == ev["sha256"]
            and type(ev.get("reused_existing")) is bool
            and type(ev.get("attempts")) is int and 1 <= ev["attempts"] <= ATTEMPTS
            and "error" not in ev)


def validate_success_report(report, *, session_id, replica, run_id, attempt, drill):
    """(ok, reason) for a drive-copy report claiming DRIVE_COPY_VERIFIED.

    Pure and fail-closed: every receipt field the uploader records for a
    verified copy must be present, well-formed and mutually consistent. This
    proves what the relay *reported*; an independent Drive download and
    `reassemble` is a separate, stronger check.
    """
    if not isinstance(report, dict) or report.get("schema") != SCHEMA:
        return False, "SCHEMA"
    if report.get("status") != "DRIVE_COPY_VERIFIED":
        return False, "STATUS"
    if (report.get("session_id"), report.get("replica"), report.get("run_id"),
            report.get("run_attempt")) != (session_id, replica, str(run_id), str(attempt)):
        return False, "IDENTITY"
    if report.get("drill") is not drill:
        return False, "DRILL_FLAG"
    if "error" in report or "error_category" in report:
        return False, "CONTRADICTORY_ERROR"
    stem = f"f1-2027-capture-{session_id}-{replica}-{run_id}-{attempt}"
    if report.get("bundle_name") != stem + ".zip":
        return False, "BUNDLE_NAME"
    if not (isinstance(report.get("bundle_sha256"), str) and HEX64_RE.match(report["bundle_sha256"])
            and type(report.get("bundle_bytes")) is int and report["bundle_bytes"] > 0):
        return False, "BUNDLE_HASH_OR_SIZE"
    folder_id = report.get("drive_folder_id")
    if not (isinstance(folder_id, str) and DRIVE_ID_RE.match(folder_id)):
        return False, "FOLDER_ID"
    parts = report.get("parts")
    if not isinstance(parts, list) or not parts:
        return False, "PARTS_MISSING"
    for i, part in enumerate(parts):
        if not (isinstance(part, dict) and part.get("index") == i
                and _valid_receipt(part, name=f"{stem}.zip.part{i:03d}", folder_id=folder_id)):
            return False, "PART_RECEIPT"
    if sum(p["bytes"] for p in parts) != report["bundle_bytes"]:
        return False, "PART_SIZES_DO_NOT_SUM_TO_BUNDLE"
    manifest = report.get("manifest")
    if not _valid_receipt(manifest, name=stem + ".drive-manifest.json", folder_id=folder_id):
        return False, "MANIFEST_RECEIPT"
    ids = [p["drive_file_id"] for p in parts] + [manifest["drive_file_id"]]
    if len(set(ids)) != len(ids):
        return False, "DUPLICATE_DRIVE_IDS"
    files = report.get("files_in_bundle")
    if not isinstance(files, list) or not files:
        return False, "FILE_LIST"
    paths = set()
    for f in files:
        if not (isinstance(f, dict) and isinstance(f.get("path"), str) and f["path"]
                and f["path"] not in paths and type(f.get("bytes")) is int and f["bytes"] >= 0
                and isinstance(f.get("sha256"), str) and HEX64_RE.match(f["sha256"])):
            return False, "FILE_LIST"
        paths.add(f["path"])
    return True, "OK"


def reassemble(manifest: dict, parts_dir: Path, out: Path, first_copy_zip: Path | None = None) -> dict:
    """Rebuild the bundle strictly in manifest order and verify every hash."""
    parts = manifest.get("parts") if isinstance(manifest, dict) else None
    if not isinstance(parts, list) or not parts:
        return {"status": "FAIL_MANIFEST_INVALID"}
    if [p.get("index") for p in parts] != list(range(len(parts))):
        return {"status": "FAIL_MANIFEST_ORDER"}
    if len({p.get("name") for p in parts}) != len(parts) or len({p.get("drive_file_id") for p in parts}) != len(parts):
        return {"status": "FAIL_MANIFEST_DUPLICATES"}
    whole = hashlib.sha256()
    with open(out, "wb") as dst:
        for p in parts:
            if not isinstance(p.get("name"), str) or not NAME_RE.match(p["name"]):
                return {"status": "FAIL_MANIFEST_INVALID"}
            path = parts_dir / p["name"]
            if not path.is_file():
                return {"status": "FAIL_PART_MISSING", "part": p["name"]}
            data = path.read_bytes()
            if len(data) != p.get("bytes") or hashlib.sha256(data).hexdigest() != p.get("sha256"):
                return {"status": "FAIL_PART_HASH", "part": p["name"]}
            whole.update(data)
            dst.write(data)
    if whole.hexdigest() != manifest.get("bundle_sha256"):
        return {"status": "FAIL_BUNDLE_HASH"}
    inside = zip_file_hashes(out)
    expected = {f["path"]: f["sha256"] for f in manifest.get("files_in_bundle") or []}
    if inside != expected:
        return {"status": "FAIL_BUNDLE_CONTENTS"}
    result = {"status": "REASSEMBLED_VERIFIED", "bundle_sha256": whole.hexdigest(), "files": len(inside)}
    if first_copy_zip is not None:
        first = zip_file_hashes(first_copy_zip)
        same = sorted((Path(k).name, v) for k, v in first.items()) == sorted((Path(k).name, v) for k, v in inside.items())
        result["matches_first_copy"] = same
        if not same:
            result["status"] = "FAIL_DIFFERS_FROM_FIRST_COPY"
    return result


def zip_file_hashes(path: Path) -> dict:
    out = {}
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            h = hashlib.sha256()
            with zf.open(info) as src:
                for block in iter(lambda: src.read(1 << 20), b""):
                    h.update(block)
            out[info.filename] = h.hexdigest()
    return out


def extract_first_copy(zip_path: Path, meta: dict, dest: Path):
    """Unpack the GitHub capture artifact after checking it is the one named in meta.

    Returns (ok, reason). Only plain relative member paths are accepted.
    """
    if not isinstance(meta, dict) or meta.get("status") != "FOUND":
        return False, "FIRST_COPY_UNAVAILABLE"
    digest = meta.get("artifact_digest")
    if not (isinstance(digest, str) and digest == "sha256:" + sha256_file(zip_path)[0]):
        return False, "FIRST_COPY_DIGEST_MISMATCH"
    dest.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                parts = Path(info.filename).parts
                if info.filename.startswith("/") or ".." in parts or not parts:
                    return False, "FIRST_COPY_UNSAFE_PATH"
                if info.is_dir():
                    continue
                target = dest.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
    except (zipfile.BadZipFile, OSError):
        return False, "FIRST_COPY_UNREADABLE"
    return True, "OK"


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["reassemble"]:
        ap = argparse.ArgumentParser(description="Rebuild and verify a Drive second copy")
        ap.add_argument("--manifest", type=Path, required=True)
        ap.add_argument("--parts-dir", type=Path, required=True)
        ap.add_argument("--out", type=Path, required=True)
        ap.add_argument("--first-copy", type=Path)
        args = ap.parse_args(argv[1:])
        result = reassemble(json.loads(args.manifest.read_text()), args.parts_dir, args.out, args.first_copy)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["status"] == "REASSEMBLED_VERIFIED" else 2
    if argv[:1] == ["copy"]:
        argv = argv[1:]
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--input-dir", type=Path)
    ap.add_argument("--first-copy-zip", type=Path, help="GitHub capture artifact ZIP")
    ap.add_argument("--first-copy-meta", type=Path, help="JSON from watchdog fetch-first-copy")
    ap.add_argument("--session-id", required=True)
    ap.add_argument("--replica", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--attempt", required=True)
    ap.add_argument("--drill-anchor", default="")
    ap.add_argument("--budget-seconds", type=int, default=DEFAULT_BUDGET_S)
    ap.add_argument("--report", type=Path, required=True)
    args = ap.parse_args(argv)
    drill = bool(args.drill_anchor)
    try:
        first_copy, input_dir, problem = None, args.input_dir, None
        tmp = None
        if args.first_copy_meta is not None:
            try:
                meta = json.loads(args.first_copy_meta.read_text())
            except (OSError, ValueError):
                meta = {"status": "META_UNREADABLE"}
            first_copy = {k: meta.get(k) for k in ("status", "artifact_id", "artifact_name", "artifact_digest")}
            tmp = tempfile.TemporaryDirectory()
            input_dir = Path(tmp.name) / "originals"
            ok, why = (extract_first_copy(args.first_copy_zip, meta, input_dir)
                       if args.first_copy_zip is not None and args.first_copy_zip.is_file()
                       else (False, "FIRST_COPY_UNAVAILABLE"))
            if not ok:
                problem = why
        if problem:
            result = {"schema": SCHEMA, "session_id": args.session_id, "replica": args.replica,
                      "run_id": str(args.run_id), "run_attempt": str(args.attempt), "drill": drill,
                      "first_copy": first_copy,
                      "status": ("HOLD_DRILL_NO_ORIGINALS" if drill and problem == "FIRST_COPY_UNAVAILABLE"
                                 else "FAIL_" + problem)}
        else:
            result = copy(input_dir or Path("/nonexistent"), session_id=args.session_id,
                          replica=args.replica, run_id=args.run_id, attempt=args.attempt,
                          drill=drill, url=os.environ.get("GDRIVE_RELAY_URL", ""),
                          secret=os.environ.get("GDRIVE_RELAY_SECRET", ""),
                          budget_s=args.budget_seconds, first_copy=first_copy)
        if tmp is not None:
            tmp.cleanup()
    except Exception as exc:  # noqa: BLE001 - report the class only, never text
        result = {"schema": SCHEMA, "session_id": args.session_id, "replica": args.replica,
                  "run_id": args.run_id, "run_attempt": args.attempt,
                  "drill": bool(args.drill_anchor), "status": "FAIL_DRIVE_COPY_CRASH",
                  "error_category": type(exc).__name__}
    # Which code produced this report: the watchdog binds it to the copy run.
    result["producer"] = {"run_id": os.environ.get("GITHUB_RUN_ID", ""),
                          "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
                          "sha": os.environ.get("GITHUB_SHA", ""),
                          "workflow_ref": os.environ.get("GITHUB_WORKFLOW_REF", "")}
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
