#!/usr/bin/env python3
"""Restore the newest resumable OpenF1 high-frequency raw checkpoint.

The high-frequency ingest cannot download a full season inside one run's
provider budget (30 requests/minute, 720 requests, 24 minutes). Each run
therefore uploads its raw/ tree under a stable artifact name, and the next
run restores it so `extract_raw` skips cells that already exist.

Only GitHub artifacts from this repository's default branch are used, only
the raw/<endpoint>/session_key=*/driver_number=*/*.parquet layout is
extracted, and any unsafe member path is rejected. Restoring nothing is a
normal outcome (first run, expired artifact): the ingest then starts fresh.
This script never contacts the OpenF1 provider.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import zipfile
from pathlib import Path, PurePosixPath

import requests

API = "https://api.github.com"
MEMBER_RE = re.compile(r"^(?:raw/)?(car_data|location)/session_key=\d+/driver_number=\d+/[A-Za-z0-9_.-]+\.parquet$")


def select_artifact(artifacts, branch):
    usable = [
        a for a in artifacts
        if not a.get("expired")
        and (a.get("workflow_run") or {}).get("head_branch") == branch
    ]
    usable.sort(key=lambda a: a.get("created_at") or "", reverse=True)
    return usable[0] if usable else None


def safe_members(names):
    """Yield (member_name, relative_raw_path) for allowed members; raise on unsafe paths."""
    for name in names:
        if name.endswith("/"):
            continue
        pure = PurePosixPath(name)
        if pure.is_absolute() or ".." in pure.parts or "\\" in name:
            raise ValueError(f"unsafe_artifact_member:{name}")
        match = MEMBER_RE.match(name)
        if not match:
            continue
        rel = name[len("raw/"):] if name.startswith("raw/") else name
        yield name, rel


def extract_raw_members(zip_bytes, output_dir):
    raw_dir = Path(output_dir) / "raw"
    restored = 0
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        members = list(safe_members(zf.namelist()))
        for name, rel in members:
            target = raw_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(name) as src, open(target, "wb") as dst:
                dst.write(src.read())
            restored += 1
    return restored


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True)
    p.add_argument("--artifact-name", required=True)
    p.add_argument("--output-dir", required=True)
    p.add_argument("--branch", default="main")
    args = p.parse_args(argv)

    token = os.environ.get("GH_TOKEN", "").strip()
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    report = {"artifact_name": args.artifact_name, "status": "NO_RESUME_CHECKPOINT", "restored_files": 0}
    try:
        r = requests.get(f"{API}/repos/{args.repo}/actions/artifacts",
                         params={"name": args.artifact_name, "per_page": 100}, headers=headers, timeout=60)
        r.raise_for_status()
        artifact = select_artifact(r.json().get("artifacts", []), args.branch)
        z = None
        if artifact is not None:
            z = requests.get(artifact["archive_download_url"], headers=headers, timeout=600)
            z.raise_for_status()
    except requests.RequestException as exc:
        # GitHub API trouble only costs resumption; the ingest starts fresh and
        # its own budget semantics still apply. Never retried in a loop.
        artifact = None
        report["status"] = "RESTORE_UNAVAILABLE"
        report["error"] = type(exc).__name__
    if artifact is not None:
        report["restored_files"] = extract_raw_members(z.content, args.output_dir)
        report["artifact_id"] = artifact.get("id")
        report["source_run_id"] = (artifact.get("workflow_run") or {}).get("id")
        report["status"] = "RESTORED" if report["restored_files"] else "EMPTY_RESUME_CHECKPOINT"

    manifests = Path(args.output_dir) / "manifests"
    manifests.mkdir(parents=True, exist_ok=True)
    (manifests / "resume_checkpoint_restore.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
