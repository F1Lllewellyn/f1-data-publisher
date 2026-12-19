"""B02: read-only provenance manifest for committed 2026 session data.

Scope: history/session_data_processor/ (722 bot snapshots, 17 events) at an
exact commit, plus the frozen Jolpica/OpenF1 snapshots the replay uses.

For every file: commit, path, git blob id, size, event/meeting/round, capture
time (from the snapshot directory name), session key/name, endpoint, and the
commit that first added it (git log, author and committer time). For
development rounds the raw JSON is opened to count rows and its git blob id is
re-computed from the bytes on disk; for SEALED rounds (2026 R12-23) nothing is
opened: rows carry tree metadata only (no outcomes, no row counts).

Classification of each session snapshot against the D2 cutoff of its round:
  PRE_CUTOFF_CAPTURE_CANDIDATE  practice session, captured and committed
                                before the cutoff. Candidate only: the capture
                                time is bot-written and git commit times are
                                client-supplied, so this is not proof of as-of
                                availability.
  POST_CUTOFF_HISTORICAL        captured/committed at or after the cutoff
  NOT_ADMISSIBLE_AT_LOCK        qualifying / sprint / race sessions (never a
                                lock_d2 input whatever their timestamp)
  SEALED_METADATA_ONLY          sealed round, not classified further
"newest snapshot per session" is NOT used as an as-of rule anywhere.
"""
import csv
import hashlib
import io
import json
import os
import re
import subprocess

from replay_common_v1 import DEV_SEASON, is_sealed, iso, parse_utc, sha256_file

SDP = "history/session_data_processor"
PATH_RE = re.compile(r"^history/session_data_processor/(?P<event>2026_(?P<meeting>\d+)_[^/]+)/(?P<cap>\d{8}T\d{6}\d*Z)/(?P<rest>.+)$")
SESSION_RE = re.compile(r"^(?P<name>[a-z][a-z0-9_]*?)_(?P<key>\d+)$")
LOCK_ADMISSIBLE = {"practice_1", "practice_2", "practice_3"}


def _git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args], text=True)


def capture_utc(cap):
    # 20260627T121728Z or 20261205T185821412185Z (microseconds)
    base = f"{cap[0:4]}-{cap[4:6]}-{cap[6:8]}T{cap[9:11]}:{cap[11:13]}:{cap[13:15]}"
    frac = cap[15:-1]
    return parse_utc(base + (f".{frac}" if frac else "") + "Z")


def git_blob_id(path):
    with open(path, "rb") as f:
        b = f.read()
    return hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest(), b


def first_added(repo, ref):
    out = _git(repo, "log", "--diff-filter=A", "--format=C %H %aI %cI %an", "--name-only", ref, "--", SDP)
    added, cur = {}, None
    for line in out.splitlines():
        if line.startswith("C "):
            _, h, ai, ci, *an = line.split(" ")
            cur = {"commit": h, "author_utc": iso(parse_utc(ai)), "committer_utc": iso(parse_utc(ci)), "author": " ".join(an)}
        elif line.strip() and cur:
            added.setdefault(line.strip(), cur)  # log is newest-first; keep overwriting -> oldest wins
            added[line.strip()] = cur
    return added


def build(repo, ref, meeting_to_round, round_cutoffs, round_timetables, read_dev_content=True):
    """Return dict with files (list), sessions (list), coverage, summary.

    round_cutoffs     {round: datetime} D2 input cutoff (development rounds)
    round_timetables  {round: [ {session_key, session_name, ...}, ...]}
    """
    commit = _git(repo, "rev-parse", ref).strip()
    tree = _git(repo, "ls-tree", "-r", "-l", commit, SDP)
    added = first_added(repo, commit)
    files, sess = [], {}
    blob_first = {}
    rows = []
    for line in tree.splitlines():
        meta, path = line.split("\t", 1)
        _mode, _typ, blob, size = meta.split()
        m = PATH_RE.match(path)
        if not m:
            rows.append({"path": path, "blob": blob, "size": int(size), "unparsed": True})
            continue
        rows.append({"path": path, "blob": blob, "size": int(size), **m.groupdict()})
    rows.sort(key=lambda r: (r.get("cap") or "", r["path"]))
    for r in rows:
        if r.get("unparsed"):
            files.append({"commit": commit, "path": r["path"], "git_blob": r["blob"], "size": r["size"],
                          "parse_status": "UNPARSED_PATH"})
            continue
        meeting = int(r["meeting"])
        rnd = meeting_to_round.get(meeting)
        sealed = rnd is None or is_sealed(DEV_SEASON, rnd)  # unknown identity is treated as sealed (fail closed)
        parts = r["rest"].split("/")
        sm = SESSION_RE.match(parts[0]) if len(parts) > 1 else None
        session_dir = parts[0] if sm else ""
        endpoint = ""
        if len(parts) >= 3 and parts[1] in ("raw", "validation"):
            endpoint = re.sub(r"\.(json|csv|bin)$", "", parts[2]).replace("openf1_", "")
        cap = capture_utc(r["cap"])
        add = added.get(r["path"], {})
        dup_of = blob_first.get(r["blob"])
        if dup_of is None:
            blob_first[r["blob"]] = r["path"]
        row = {"commit": commit, "path": r["path"], "git_blob": r["blob"], "size": r["size"],
               "event_id": r["event"], "meeting_key": meeting, "round": rnd, "sealed": sealed,
               "capture_utc": iso(cap), "session_dir": session_dir,
               "session_name": sm.group("name") if sm else "", "session_key": int(sm.group("key")) if sm else None,
               "area": parts[1] if len(parts) > 2 else parts[-1], "endpoint": endpoint,
               "first_commit": add.get("commit"), "first_commit_author_utc": add.get("author_utc"),
               "first_commit_committer_utc": add.get("committer_utc"), "first_commit_author": add.get("author"),
               "duplicate_of_earlier_blob": dup_of or "", "sha256": "", "row_count": "", "content_read": False}
        if read_dev_content and not sealed:
            p = os.path.join(repo, r["path"])
            bid, b = git_blob_id(p)
            if bid != r["blob"]:
                row["parse_status"] = "WORKTREE_BLOB_MISMATCH"
            row["sha256"] = hashlib.sha256(b).hexdigest()
            row["content_read"] = True
            if row["area"] == "raw" and r["path"].endswith(".json"):
                try:
                    obj = json.loads(b)
                    row["row_count"] = len(obj) if isinstance(obj, list) else (len(obj.get("data", [])) if isinstance(obj, dict) and "data" in obj else 1)
                except ValueError:
                    row["row_count"] = "UNPARSEABLE"
        files.append(row)
        if session_dir:
            k = (meeting, r["cap"], session_dir)
            s = sess.setdefault(k, {"meeting_key": meeting, "round": rnd, "sealed": sealed, "event_id": r["event"],
                                    "capture_utc": iso(cap), "session_dir": session_dir,
                                    "session_name": row["session_name"], "session_key": row["session_key"],
                                    "first_commit": add.get("commit"), "first_commit_committer_utc": add.get("committer_utc"),
                                    "n_files": 0, "bytes": 0, "n_duplicate_blobs": 0, "endpoints": set()})
            s["n_files"] += 1
            s["bytes"] += r["size"]
            s["n_duplicate_blobs"] += bool(dup_of)
            if endpoint and row["area"] == "raw":
                s["endpoints"].add(endpoint)
            if not s["first_commit_committer_utc"] and add.get("committer_utc"):
                s["first_commit"], s["first_commit_committer_utc"] = add.get("commit"), add.get("committer_utc")
    sessions = []
    for s in sorted(sess.values(), key=lambda x: (x["meeting_key"], x["capture_utc"], x["session_dir"])):
        s["endpoints"] = sorted(s["endpoints"])
        if s["sealed"]:
            s["classification"] = "SEALED_METADATA_ONLY"
        elif s["session_name"] not in LOCK_ADMISSIBLE:
            s["classification"] = "NOT_ADMISSIBLE_AT_LOCK"
        else:
            cut = round_cutoffs.get(s["round"])
            cap = parse_utc(s["capture_utc"])
            com = parse_utc(s["first_commit_committer_utc"])
            if cut is None:
                s["classification"] = "NO_CUTOFF_FOR_ROUND"
            elif cap < cut and com is not None and com < cut:
                s["classification"] = "PRE_CUTOFF_CAPTURE_CANDIDATE"
            else:
                s["classification"] = "POST_CUTOFF_HISTORICAL"
            s["d2_input_cutoff_utc"] = iso(cut) if cut else None
        sessions.append(s)
    # coverage vs timetable (development rounds only; sealed rounds report counts only)
    coverage = {}
    for rnd, tt in sorted(round_timetables.items()):
        if is_sealed(DEV_SEASON, rnd):
            n = sum(1 for s in sessions if s["round"] == rnd)
            coverage[rnd] = {"sealed": True, "n_session_snapshots": n}
            continue
        seen = {}
        for s in sessions:
            if s["round"] == rnd:
                seen.setdefault(s["session_key"], []).append(s["classification"])
        coverage[rnd] = {"sealed": False, "sessions": [
            {"session_key": t["session_key"], "session_name": t["session_name"],
             "n_snapshots": len(seen.get(t["session_key"], [])),
             "pre_cutoff_candidates": seen.get(t["session_key"], []).count("PRE_CUTOFF_CAPTURE_CANDIDATE"),
             "status": "PRESENT" if seen.get(t["session_key"]) else "MISSING_IN_SDP"} for t in tt]}
    dev_rounds_with_sdp = sorted({s["round"] for s in sessions if not s["sealed"]})
    summary = {"commit": commit, "n_files": len(files), "n_session_snapshots": len(sessions),
               "n_capture_dirs": len({(s["meeting_key"], s["capture_utc"]) for s in sessions}),
               "n_duplicate_blob_files": sum(1 for f in files if f.get("duplicate_of_earlier_blob")),
               "dev_rounds_with_sdp": dev_rounds_with_sdp,
               "dev_rounds_without_sdp": sorted(set(range(1, 12)) - set(dev_rounds_with_sdp)),
               "classification_counts": {c: sum(s["classification"] == c for s in sessions)
                                         for c in sorted({s["classification"] for s in sessions})},
               "sealed_files_opened": sum(1 for f in files if f.get("sealed") and f.get("content_read")),
               "worktree_blob_mismatches": sum(1 for f in files if f.get("parse_status") == "WORKTREE_BLOB_MISMATCH"),
               "as_of_rule": "none: newest-snapshot-per-session is NOT an as-of rule; candidates need independent timestamp proof"}
    return {"files": files, "sessions": sessions, "coverage": coverage, "summary": summary}


def write_outputs(result, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    cols = ["commit", "path", "git_blob", "size", "sha256", "event_id", "meeting_key", "round", "sealed", "capture_utc",
            "session_dir", "session_name", "session_key", "area", "endpoint", "row_count", "content_read",
            "first_commit", "first_commit_author_utc", "first_commit_committer_utc", "first_commit_author",
            "duplicate_of_earlier_blob", "parse_status"]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for f in result["files"]:
        w.writerow(f)
    import gzip
    with gzip.GzipFile(os.path.join(out_dir, "sdp_files_manifest.csv.gz"), "wb", mtime=0) as g:
        g.write(buf.getvalue().encode())
    scols = ["meeting_key", "round", "sealed", "event_id", "capture_utc", "session_dir", "session_name", "session_key",
             "first_commit", "first_commit_committer_utc", "n_files", "bytes", "n_duplicate_blobs", "endpoints",
             "classification", "d2_input_cutoff_utc"]
    with open(os.path.join(out_dir, "sdp_session_snapshots.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=scols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for s in result["sessions"]:
            w.writerow(dict(s, endpoints=";".join(s["endpoints"])))
    dev = {"rounds": {r: c for r, c in result["coverage"].items() if not c["sealed"]},
           "sessions": [s for s in result["sessions"] if not s["sealed"]]}
    sealed = {"note": "metadata only: no sealed file was opened; counts come from the git tree",
              "rounds": {r: c for r, c in result["coverage"].items() if c["sealed"]},
              "per_meeting": {}}
    for s in result["sessions"]:
        if s["sealed"]:
            m = sealed["per_meeting"].setdefault(str(s["meeting_key"]), {"n_session_snapshots": 0, "bytes": 0,
                                                                          "capture_dirs": set()})
            m["n_session_snapshots"] += 1
            m["bytes"] += s["bytes"]
            m["capture_dirs"].add(s["capture_utc"])
    for m in sealed["per_meeting"].values():
        m["n_capture_dirs"] = len(m.pop("capture_dirs"))
    for name, obj in (("dev_view_r1-11.json", dev), ("sealed_metadata_inventory_r12-23.json", sealed),
                      ("summary.json", result["summary"])):
        with open(os.path.join(out_dir, name), "w") as f:
            json.dump(obj, f, indent=2, sort_keys=True, default=str)
    return sha256_file(os.path.join(out_dir, "summary.json"))
