#!/usr/bin/env python3
"""Restore resumable OpenF1 high-frequency raw checkpoints without regressing.

The high-frequency ingest cannot download a full season inside one run's
provider budget (30 requests/minute, 720 requests, 24 minutes). Each run
therefore uploads its raw/ tree under a stable artifact name, and the next
run restores it so `extract_raw` skips cells that already exist.

Monotonic restore (Codex audit 2026-12-16, challenge 1): the newest artifact is
not trusted to be a superset of older ones. If a run's own restore failed (API
outage, corrupt ZIP, crash) and it then saved a few cells, its artifact holds
less than an older one. So each uploaded checkpoint carries a lineage record
(raw/_resume_lineage.json, a copy of this script's report) that says whether
the run restored everything available to it (`cumulative`). Restore walks
candidates newest-first, merges every valid one (newest copy of a cell wins),
and stops at the first candidate whose lineage is cumulative: everything older
is already inside that one. Corrupt, unsafe or undownloadable candidates are
skipped, never partially extracted, and make this run's own lineage
non-cumulative so the next run keeps walking back to the older checkpoints.

Only GitHub artifacts from this repository's default branch are used, only
the raw/<endpoint>/session_key=*/driver_number=*/*.parquet layout is
extracted, and any unsafe member path rejects that artifact. Restoring nothing
is a normal outcome (first run, expired artifacts): the ingest then starts
fresh. This script never contacts the OpenF1 provider and never deletes or
modifies any artifact.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

import requests

API = "https://api.github.com"
MEMBER_RE = re.compile(r"^(?:raw/)?(car_data|location)/session_key=\d+/driver_number=\d+/[A-Za-z0-9_.-]+\.parquet$")
LINEAGE_RE = re.compile(r"^(?:raw/)?_resume_lineage\.json$")
LINEAGE_FILE = "_resume_lineage.json"
DEFAULT_MAX_CANDIDATES = 10
DEFAULT_MAX_LISTING_PAGES = 10  # 1,000 artifacts; bounded GitHub API use
MAX_CONFLICTS_LOGGED = 20


def inventory_sha256(rel_paths):
    """Stable fingerprint of a set of raw cell paths (sorted, newline-joined)."""
    return hashlib.sha256("\n".join(sorted(rel_paths)).encode("utf-8")).hexdigest()


def lineage_certifies(lineage, members):
    """A lineage is a stop certificate only if it says cumulative AND its recorded
    final inventory matches the cells actually inside this artifact."""
    if not isinstance(lineage, dict) or lineage.get("cumulative") is not True:
        return False
    rels = [rel for rel, _data in members]
    return (lineage.get("final_cells") == len(rels)
            and lineage.get("final_cells_sha256") == inventory_sha256(rels))


def list_artifacts(get, repo, name, headers, max_pages=DEFAULT_MAX_LISTING_PAGES):
    """Return (artifacts, truncated). Pages until a short page or max_pages."""
    out = []
    for page in range(1, max_pages + 1):
        r = get(f"{API}/repos/{repo}/actions/artifacts",
                params={"name": name, "per_page": 100, "page": page}, headers=headers, timeout=60)
        r.raise_for_status()
        batch = r.json().get("artifacts", []) or []
        out.extend(batch)
        if len(batch) < 100:
            return out, False
    return out, True


def usable_artifacts(artifacts, branch):
    """Unexpired artifacts from `branch`, newest first."""
    usable = [
        a for a in artifacts
        if not a.get("expired")
        and (a.get("workflow_run") or {}).get("head_branch") == branch
    ]
    usable.sort(key=lambda a: a.get("created_at") or "", reverse=True)
    return usable


def select_artifact(artifacts, branch):
    usable = usable_artifacts(artifacts, branch)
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


def read_candidate(zip_bytes):
    """Validate a whole artifact ZIP before anything is written.

    Returns (members, lineage) where members is a list of (rel_path, bytes).
    Raises ValueError for unsafe paths and zipfile.BadZipFile for a corrupt
    archive or any member that fails its CRC check.
    """
    members = []
    lineage = None
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise zipfile.BadZipFile(f"crc_failed:{bad}")
        names = zf.namelist()
        for name, rel in safe_members(names):
            members.append((rel, zf.read(name)))
        for name in names:
            if LINEAGE_RE.match(name):
                try:
                    lineage = json.loads(zf.read(name).decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    lineage = None
    return members, lineage


def merge_members(members, raw_dir, conflicts=None):
    """Write members not already present (newer candidates win). Atomic per file.

    When a path already exists with different bytes, the existing (newer) copy is
    kept and the path is appended to `conflicts`, so differences are visible.
    """
    added = 0
    for rel, data in members:
        target = Path(raw_dir) / rel
        if target.exists():
            if conflicts is not None and target.read_bytes() != data:
                conflicts.append(rel)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".restore-")
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, target)
        added += 1
    return added


def extract_raw_members(zip_bytes, output_dir):
    """Validate then merge one artifact into output_dir/raw. Returns files added."""
    members, _lineage = read_candidate(zip_bytes)
    return merge_members(members, Path(output_dir) / "raw")


def count_raw_cells(raw_dir):
    raw_dir = Path(raw_dir)
    if not raw_dir.exists():
        return 0
    return sum(1 for p in raw_dir.rglob("*.parquet") if MEMBER_RE.match(p.relative_to(raw_dir).as_posix()))


def restore(candidates, download, raw_dir, max_candidates=DEFAULT_MAX_CANDIDATES, listing_truncated=False):
    """Merge candidates newest-first until a cumulative one is merged.

    `download(artifact) -> bytes` may raise requests.RequestException.
    Returns a report dict. `cumulative` is a bounded lineage claim: the chain
    was restored back to a certified cumulative checkpoint (or across a complete,
    untruncated catalog), so no newer checkpoint was skipped. A truncated catalog
    can still be cumulative when the certified ancestor was reached, because the
    listing is newest-first. It is not a claim of season completeness: run truth
    judges coverage separately against the selected sessions and rosters.
    """
    report = {
        "status": "NO_RESUME_CHECKPOINT",
        "restored_files": 0,
        "candidates_available": len(candidates),
        "candidates": [],
        "cumulative": True,
        "stopped_reason": "no_candidates" if not candidates else None,
    }
    reached_cumulative = False
    failures = 0
    conflicts = []
    for index, artifact in enumerate(candidates):
        if index >= max_candidates:
            report["stopped_reason"] = "max_candidates_reached"
            break
        entry = {
            "artifact_id": artifact.get("id"),
            "source_run_id": (artifact.get("workflow_run") or {}).get("id"),
            "created_at": artifact.get("created_at"),
            "size_in_bytes": artifact.get("size_in_bytes"),
            "digest": artifact.get("digest"),
        }
        try:
            data = download(artifact)
            members, lineage = read_candidate(data)
        except requests.RequestException as exc:
            entry.update(result="DOWNLOAD_FAILED", error=type(exc).__name__)
            failures += 1
            report["candidates"].append(entry)
            continue
        except ValueError as exc:
            entry.update(result="UNSAFE_REJECTED", error=str(exc)[:200])
            failures += 1
            report["candidates"].append(entry)
            continue
        except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError) as exc:
            entry.update(result="CORRUPT_SKIPPED", error=f"{type(exc).__name__}:{str(exc)[:160]}")
            failures += 1
            report["candidates"].append(entry)
            continue
        before = len(conflicts)
        added = merge_members(members, raw_dir, conflicts)
        lineage_cumulative = lineage_certifies(lineage, members)
        entry.update(result="MERGED", valid_members=len(members), files_added=added,
                     content_conflicts=len(conflicts) - before,
                     lineage_present=lineage is not None,
                     lineage_claims_cumulative=bool(isinstance(lineage, dict) and lineage.get("cumulative") is True),
                     lineage_cumulative=lineage_cumulative)
        report["candidates"].append(entry)
        report["restored_files"] += added
        if lineage_cumulative:
            reached_cumulative = True
            report["stopped_reason"] = "reached_cumulative_checkpoint"
            break
    else:
        if candidates:
            report["stopped_reason"] = "candidates_exhausted"

    # Walking every reachable candidate (all unexpired ones) is also complete,
    # but only if the listing itself was not truncated.
    exhausted = report["stopped_reason"] == "candidates_exhausted"
    report["listing_truncated"] = bool(listing_truncated)
    report["cumulative_semantics"] = "bounded_lineage_not_season_completeness"
    report["cumulative"] = (failures == 0 and (reached_cumulative or ((exhausted or not candidates) and not listing_truncated)))
    report["candidate_failures"] = failures
    report["content_conflicts"] = len(conflicts)
    report["content_conflict_paths"] = conflicts[:MAX_CONFLICTS_LOGGED]
    if report["stopped_reason"] == "max_candidates_reached" and not reached_cumulative:
        report["cumulative"] = False
    if not candidates:
        report["status"] = "NO_RESUME_CHECKPOINT" if not listing_truncated else "RESTORE_NONCUMULATIVE"
    elif report["restored_files"] and failures == 0 and report["cumulative"]:
        report["status"] = "RESTORED"
    elif report["restored_files"] and failures == 0:
        # Valid cells restored, but older checkpoints were not all reachable.
        report["status"] = "RESTORED_NONCUMULATIVE"
    elif report["restored_files"]:
        report["status"] = "RESTORED_DEGRADED"
    elif failures:
        report["status"] = "RESTORE_FAIL"
    elif not report["cumulative"]:
        report["status"] = "RESTORE_NONCUMULATIVE"
    else:
        report["status"] = "EMPTY_RESUME_CHECKPOINT"
    report["raw_cells_after_restore"] = count_raw_cells(raw_dir)
    max_single = max((c.get("valid_members", 0) for c in report["candidates"]), default=0)
    report["max_single_candidate_cells"] = max_single
    # Coverage check: the merged tree can never hold fewer cells than any one candidate.
    report["monotonic"] = report["raw_cells_after_restore"] >= max_single
    return report


def write_step_summary(report):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    line = (f"RESUME_RESTORE: status={report['status']} cumulative={report['cumulative']} "
            f"raw_cells_after_restore={report.get('raw_cells_after_restore', 0)} "
            f"candidates={len(report.get('candidates', []))}/{report.get('candidates_available', 0)} "
            f"failures={report.get('candidate_failures', 0)}")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True)
    p.add_argument("--artifact-name", required=True)
    p.add_argument("--output-dir", required=True)
    p.add_argument("--branch", default="main")
    p.add_argument("--max-candidates", type=int, default=DEFAULT_MAX_CANDIDATES)
    p.add_argument("--max-listing-pages", type=int, default=DEFAULT_MAX_LISTING_PAGES)
    args = p.parse_args(argv)

    token = os.environ.get("GH_TOKEN", "").strip()
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    raw_dir = Path(args.output_dir) / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    def download(artifact):
        z = requests.get(artifact["archive_download_url"], headers=headers, timeout=600)
        z.raise_for_status()
        return z.content

    try:
        listed, truncated = list_artifacts(requests.get, args.repo, args.artifact_name, headers,
                                           max_pages=args.max_listing_pages)
        candidates = usable_artifacts(listed, args.branch)
    except (requests.RequestException, ValueError) as exc:
        # GitHub API trouble only costs resumption; the ingest starts fresh and
        # its own budget semantics still apply. Never retried in a loop. The
        # resulting checkpoint is marked non-cumulative so the next run walks
        # back to older checkpoints instead of trusting this one.
        report = {"status": "RESTORE_UNAVAILABLE", "error": type(exc).__name__, "restored_files": 0,
                  "candidates": [], "candidates_available": None, "cumulative": False,
                  "raw_cells_after_restore": count_raw_cells(raw_dir), "monotonic": True}
    else:
        report = restore(candidates, download, raw_dir, max_candidates=args.max_candidates,
                         listing_truncated=truncated)
    report["artifact_name"] = args.artifact_name

    manifests = Path(args.output_dir) / "manifests"
    manifests.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, indent=2)
    (manifests / "resume_checkpoint_restore.json").write_text(text, encoding="utf-8")
    # A provisional lineage travels inside the next resume artifact. It carries
    # no final inventory, so it can never act as a stop certificate; the
    # run-truth step replaces it with the certified final lineage.
    (raw_dir / LINEAGE_FILE).write_text(text, encoding="utf-8")
    write_step_summary(report)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
