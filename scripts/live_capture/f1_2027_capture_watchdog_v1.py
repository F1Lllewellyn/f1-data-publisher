#!/usr/bin/env python3
"""2027 missed-window watchdog and arming-chain backstop.

watchdog  After a session window closes, look for a capture artifact whose
          bytes match its manifest hash and were first observed inside the
          window. No verified replica means FAIL: the job fails (GitHub failure
          email, filtered to F1/Actions-failure in Gmail) and the workflow opens
          an issue. Job success alone is never evidence of capture.
backstop  Run from a low-frequency cron that only needs to be right within
          days, not minutes. If a verified session is within the arming
          horizon and fewer than two arming chains are alive, it names the
          missing chains so the workflow re-arms them, and fails loudly.

Reads the GitHub API with the workflow's GITHUB_TOKEN only; never sends it to
another host and never prints it or raw provider bytes.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import f1_2027_calendar_v1 as cal  # noqa: E402
from f1_2027_live_capture_v1 import CHECKPOINTS, MANIFEST, PACKETS, SCHEMA  # noqa: E402
import f1_2027_drive_relay_v1 as relay  # noqa: E402

REPO = os.environ.get("GITHUB_REPOSITORY", "F1Lllewellyn/f1-data-publisher")
CAPTURE_WORKFLOW = "f1-2027-live-capture.yml"
ARMER_WORKFLOW = "f1-2027-live-capture-armer.yml"
CHAINS = ("a", "b")
MAX_ZIP = 256 * 1024 * 1024
FALSE_FLAGS = ("source_complete", "production_published", "forecast_eligible",
               "prediction_locked", "stable_engine_executed", "promotion_allowed")


class StripCrossHostToken(urllib.request.HTTPRedirectHandler):
    """Artifact zips redirect to signed storage: never forward the token."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        result = super().redirect_request(req, fp, code, msg, headers, newurl)
        target = urlsplit(newurl)
        if target.scheme != "https" or not target.hostname:
            raise ValueError("UNSAFE_REDIRECT")
        if result is not None and urlsplit(req.full_url).hostname != target.hostname:
            result.remove_header("Authorization")
        return result


def github_get(path, *, token=None):
    token = token or os.environ.get("GH_TOKEN", "")
    if not token:
        raise ValueError("GITHUB_AUTH_UNAVAILABLE")
    url = f"https://api.github.com/repos/{REPO}/{path}"
    request = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28"})
    opener = urllib.request.build_opener(StripCrossHostToken())
    with opener.open(request, timeout=60) as response:
        payload = response.read(MAX_ZIP + 1)
    if len(payload) > MAX_ZIP:
        raise ValueError("ARTIFACT_OVERSIZED")
    return payload


CAPTURE_WORKFLOW_PATH = ".github/workflows/" + CAPTURE_WORKFLOW
MAX_PAGES = 10          # 1,000 runs or artifacts per listing, then say so
WINDOW_FIELDS = ("scheduled_start_utc", "window_start_utc", "window_end_utc")


def paged(fetch, path, key):
    """Read every page of a GitHub listing, bounded. Returns (items, truncated)."""
    items = []
    sep = "&" if "?" in path else "?"
    for page in range(1, MAX_PAGES + 1):
        payload = json.loads(fetch(f"{path}{sep}per_page=100&page={page}"))
        if not isinstance(payload, dict) or not isinstance(payload.get(key), list):
            raise ValueError("CATALOG_MALFORMED")
        items.extend(payload[key])
        if len(payload[key]) < 100:
            return items, False
    return items, True


def parse_artifact_name(name, session_id):
    """f1-2027-capture-<session>-<replica>-<run_id>-<attempt>, exactly."""
    prefix = f"f1-2027-capture-{session_id}-"
    if not isinstance(name, str) or not name.startswith(prefix):
        return None
    parts = name[len(prefix):].split("-")
    if len(parts) != 3 or parts[0] not in {"a", "b", "manual"}:
        return None
    if not (parts[1].isdigit() and parts[2].isdigit()):
        return None
    return {"replica": parts[0], "run_id": int(parts[1]), "attempt": int(parts[2])}


CALENDAR_PATH = "configs/live_capture/f1_2027_session_calendar.json"
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
EVIDENCE_UNAVAILABLE = {"RUN_EVIDENCE_UNAVAILABLE", "RUN_EVIDENCE_MISSING",
                        "ARTIFACT_DIGEST_MISSING_OR_MALFORMED", "ATTEMPT_EVIDENCE_MISSING",
                        "CALENDAR_DIGEST_UNAVAILABLE"}
START_TOLERANCE_S = 120       # same slack the capture applies
GROWTH_GAP_WARN_S = 300       # feed silence longer than this is reported


def read_checkpoints(text):
    """Parse observation_checkpoints.csv into [(datetime, offset)] or raise."""
    lines = text.strip().splitlines()
    if not lines or lines[0].strip() != "observed_utc,byte_offset":
        raise ValueError("CHECKPOINT_HEADER")
    out = []
    for line in lines[1:]:
        stamp, offset = line.strip().split(",")
        out.append((cal.parse_utc(stamp), int(offset)))
    if not out:
        raise ValueError("CHECKPOINT_EMPTY")
    return out


def verify_artifact(zip_bytes, record, run=None, ident=None, *, calendar_digest=None,
                    attempt_evidence=None, catalog_digest=None):
    """Return (ok, reason, complete, facts).

    Nothing about completeness is taken from the manifest's own labels: the
    verifier recomputes it from the recorder clocks, the timebox flag and the
    ordered observation checkpoints, then requires the labels to agree.
    "Complete" means the recording process covered the whole window. It never
    means the provider feed was complete; that is reported separately.
    """
    facts = {}
    if run is not None or ident is not None:
        # Fail closed: on the run-bound path, external evidence is required.
        if run is None or ident is None:
            return False, "RUN_EVIDENCE_MISSING", False, facts
        if not (isinstance(catalog_digest, str) and DIGEST_RE.fullmatch(catalog_digest)):
            return False, "ARTIFACT_DIGEST_MISSING_OR_MALFORMED", False, facts
        if not isinstance(attempt_evidence, dict):
            return False, "ATTEMPT_EVIDENCE_MISSING", False, facts
        if not isinstance(calendar_digest, str) or not calendar_digest:
            return False, "CALENDAR_DIGEST_UNAVAILABLE", False, facts
    if catalog_digest is not None:
        local = "sha256:" + hashlib.sha256(zip_bytes).hexdigest()
        facts["zip_sha256"] = local
        if catalog_digest != local:
            return False, "ARTIFACT_DIGEST_MISMATCH", False, facts
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            names = archive.namelist()
            def one(fname):
                found = [n for n in names if n.split("/")[-1] == fname]
                return found[0] if len(found) == 1 else None
            m_name, p_name, c_name = one(MANIFEST), one(PACKETS), one(CHECKPOINTS)
            if m_name is None or p_name is None:
                return False, "ARTIFACT_LAYOUT", False, facts
            if c_name is None:
                return False, "CHECKPOINTS_MISSING", False, facts
            manifest = json.loads(archive.read(m_name))
            raw = archive.read(p_name)
            checkpoints_text = archive.read(c_name).decode("utf-8")
    except (zipfile.BadZipFile, KeyError, ValueError, OSError, UnicodeError):
        return False, "ARTIFACT_UNREADABLE", False, facts
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
        return False, "SCHEMA", False, facts
    if manifest.get("session_id") != record["session_id"]:
        return False, "SESSION_MISMATCH", False, facts
    if manifest.get("event_id") != record["event_id"]:
        return False, "EVENT_MISMATCH", False, facts
    if manifest.get("session_type") != record["session_type"]:
        return False, "SESSION_TYPE_MISMATCH", False, facts
    if any(manifest.get(f) != record[f] for f in WINDOW_FIELDS):
        return False, "WINDOW_MISMATCH", False, facts
    if manifest.get("drill") is not (record["session_type"] == "drill"):
        return False, "DRILL_FLAG_MISMATCH", False, facts
    if calendar_digest is not None and manifest.get("calendar_sha256") != calendar_digest:
        # calendar_digest is the calendar at the capture's own commit (or
        # "DRILL"); a manifest naming any other calendar is not trusted.
        return False, "CALENDAR_DIGEST_MISMATCH", False, facts
    if run is not None and ident is not None:
        # Bind the manifest to the Actions run and artifact it came from.
        if (run.get("path") != CAPTURE_WORKFLOW_PATH
                or run.get("event") != "workflow_dispatch"
                or (run.get("repository") or {}).get("full_name") != REPO):
            return False, "RUN_NOT_CAPTURE_WORKFLOW", False, facts
        latest = run.get("run_attempt")
        if (ident["run_id"] != run.get("id")
                or str(manifest.get("github_run_id")) != str(run.get("id"))
                or str(manifest.get("github_run_attempt")) != str(ident["attempt"])
                or manifest.get("replica") != ident["replica"]):
            return False, "RUN_IDENTITY_MISMATCH", False, facts
        if type(latest) is not int or not 1 <= ident["attempt"] <= latest:
            return False, "ATTEMPT_OUT_OF_RANGE", False, facts
        if manifest.get("github_sha") != run.get("head_sha"):
            return False, "COMMIT_MISMATCH", False, facts
        if (attempt_evidence.get("id") != run.get("id")
                or attempt_evidence.get("run_attempt") != ident["attempt"]
                or attempt_evidence.get("head_sha") != run.get("head_sha")
                or attempt_evidence.get("path") != CAPTURE_WORKFLOW_PATH
                or attempt_evidence.get("status") != "completed"):
            return False, "ATTEMPT_EVIDENCE_MISMATCH", False, facts
    result = manifest.get("result")
    if result not in {"CAPTURED_ORIGINAL_BYTES", "CAPTURED_ORIGINAL_BYTES_PARTIAL"}:
        return False, "RESULT_NOT_CAPTURED", False, facts
    if any(manifest.get(flag) is not False for flag in FALSE_FLAGS):
        return False, "AUTHORITY_FLAG_SET", False, facts
    if not raw or manifest.get("original_packet_bytes") != len(raw):
        return False, "BYTE_COUNT_MISMATCH", False, facts
    if manifest.get("original_packet_sha256") != hashlib.sha256(raw).hexdigest():
        return False, "SHA256_MISMATCH", False, facts
    if type(manifest.get("packet_lines")) is not int or manifest["packet_lines"] < 1:
        return False, "NO_PACKET_LINES", False, facts
    if manifest.get("event_time_utc") is not None:
        return False, "EVENT_TIME_CLAIMED_AT_CAPTURE", False, facts
    try:
        started = cal.parse_utc(manifest.get("recording_started_utc"))
        finished = cal.parse_utc(manifest.get("recording_finished_utc"))
        first = cal.parse_utc(manifest.get("first_observed_utc"))
        last = cal.parse_utc(manifest.get("last_observed_utc"))
        ingested = cal.parse_utc(manifest.get("ingested_utc"))
    except (cal.CalendarError, ValueError):
        return False, "CLOCKS_MISSING", False, facts
    ws, we = cal.parse_utc(record["window_start_utc"]), cal.parse_utc(record["window_end_utc"])
    if not started <= first <= last <= finished <= ingested:
        return False, "CLOCKS_INCOHERENT", False, facts
    if not ws <= first <= we:
        return False, "FIRST_OBSERVED_OUTSIDE_WINDOW", False, facts
    try:
        points = read_checkpoints(checkpoints_text)
    except (ValueError, cal.CalendarError):
        return False, "CHECKPOINTS_MALFORMED", False, facts
    times = [t for t, _ in points]
    offsets = [o for _, o in points]
    if times != sorted(times) or offsets != sorted(offsets) or offsets[0] < 0:
        return False, "CHECKPOINTS_NOT_ORDERED", False, facts
    if offsets[-1] != len(raw):
        return False, "CHECKPOINT_FINAL_OFFSET_MISMATCH", False, facts
    nonzero = [t for t, o in points if o > 0]
    if not nonzero or nonzero[0] != first or nonzero[-1] != last:
        return False, "CHECKPOINT_CLOCK_MISMATCH", False, facts
    if times[0] < started or times[-1] > ingested:
        return False, "CHECKPOINTS_OUTSIDE_RECORDING", False, facts
    growth = [t for (t, o), (_, prev) in zip(points[1:], points[:-1]) if o > prev]
    growth = [nonzero[0]] + [t for t in growth if t > nonzero[0]]
    gaps = [(b - a).total_seconds() for a, b in zip(growth, growth[1:])]
    gaps.append((finished - growth[-1]).total_seconds())
    facts["max_growth_gap_s"] = max(gaps) if gaps else None
    facts["provider_completeness"] = "NOT_ESTABLISHED"
    facts["feed_gap_over_5_min"] = bool(gaps) and max(gaps) > GROWTH_GAP_WARN_S
    # Recompute completeness from evidence, then require the labels agree.
    process_complete = (manifest.get("recorder_timeboxed") is True
                        and started <= ws + dt.timedelta(seconds=START_TOLERANCE_S)
                        and finished >= we)
    labelled_complete = (result == "CAPTURED_ORIGINAL_BYTES"
                         and manifest.get("window_coverage") == "COMPLETE_WINDOW")
    labelled_partial = (result == "CAPTURED_ORIGINAL_BYTES_PARTIAL"
                        and manifest.get("window_coverage") == "PARTIAL_WINDOW")
    if not (labelled_complete or labelled_partial):
        return False, "COVERAGE_LABEL_INCONSISTENT", False, facts
    if labelled_complete and not process_complete:
        return False, "COMPLETE_LABEL_CONTRADICTED_BY_EVIDENCE", False, facts
    return True, result, process_complete and labelled_complete, facts


DRIVE_COPY_SCHEMA = "f1-2027-drive-copy-v1"
DRIVE_COPY_WORKFLOW = "f1-2027-live-capture-drive-copy.yml"


def drive_copy_run_title(session_id, replica, run_id, attempt):
    """run-name of the separate Drive-copy run started by each capture run."""
    return f"F1 2027 drive copy {session_id} {replica} {run_id}-{attempt}"


def drive_copy_artifact_name(session_id, ident, run_id):
    return f"f1-2027-drive-copy-{session_id}-{ident['replica']}-{run_id}-{ident['attempt']}"


def zip_member_hashes(zip_bytes):
    """{basename: (sha256, bytes)} of every file in a ZIP; None if unreadable or ambiguous."""
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            out = {}
            for info in archive.infolist():
                if info.is_dir():
                    continue
                base = info.filename.split("/")[-1]
                if base in out:
                    return None
                data = archive.read(info)
                out[base] = (hashlib.sha256(data).hexdigest(), len(data))
            return out
    except (zipfile.BadZipFile, OSError, ValueError):
        return None


COPY_RUN_ACTOR = "github-actions[bot]"


# Code identity of a Drive-copy run (Matt 2026-12-18, decision P410-PROV,
# option 1): a copy run on a later commit of the capture run's branch counts
# only if that commit descends from the capture commit and every repository
# file the copy run executes has the same git blob at both commits. The file
# set is derived at each commit, never taken from a list: the copy workflow,
# every `python scripts/...py` it invokes, and the transitive closure of the
# local modules those scripts import (resolved in their own directory, as
# Python does for a script). Anything ambiguous fails closed.
#
# Codex R1 residual (2026-12-18): a workflow could also execute repository
# files that are not Python (a sourced shell helper, a local action, a script
# run by bash). Rather than guess at every such form, the workflow must have
# the reviewed shape: every `uses:` is a remote owner/repo@ref action, there is
# no `shell:`/`working-directory:`/`defaults:` override, and every shell
# command in every `run:` block is either `python scripts/<file>.py ...` or one
# of a short list of commands that do not run repository files. Anything else
# (source, `.`, bash, sh, ./x, make, heredocs, command substitution, ...)
# makes the code set UNVERIFIABLE, so the copy is not trusted across commits.
# Codex R1 (2026-12-18 18:57 ET): textual parsing alone cannot prove what an
# Actions workflow executes (a quoted "run" key, BASH_ENV, ...). So the copy
# workflow itself must ALSO be a reviewed version, named here by git blob. A
# workflow that is byte-identical at both commits but not listed is still
# untrusted: equal is not reviewed. Any edit to the copy workflow needs review
# and a new entry here; nothing approves itself.
REVIEWED_COPY_WORKFLOW_BLOBS = frozenset({
    "67ae06aea00b1b263c322b3ea813e77752728fcf",   # PR 398 (c2a665c14f), drills 2026-12-18
})
SHA40_RE = re.compile(r"[0-9a-f]{40}")
WORKFLOW_SCRIPT_RE = re.compile(r"\bpython3?\s+(scripts/[A-Za-z0-9_./-]+\.py)\b")
ENTRY_SCRIPT_RE = re.compile(r"scripts/[A-Za-z0-9_][A-Za-z0-9_./-]*\.py")
REMOTE_ACTION_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+")
ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
SAFE_COMMANDS = {"set", "echo", "printf", "exit", "true", "false", "grep", "[", "test"}
SHELL_KEYWORDS = {"if", "then", "else", "elif", "fi", "!"}
SHELL_SEPARATORS = {";", "&&", "||", "|", "&", ";;"}
FORBIDDEN_WORKFLOW_KEYS = re.compile(r"^\s*(-\s+)?(shell|working-directory|defaults)\s*:", re.M)
DYNAMIC_IMPORT_MODULES = {"importlib", "runpy", "imp", "pkgutil", "zipimport"}
DYNAMIC_IMPORT_CALLS = {"__import__", "exec", "eval", "compile"}


class CodeIdentityError(ValueError):
    """The executed code set at a commit could not be established exactly."""


def _contents(fetch, path, sha):
    payload = json.loads(fetch(f"contents/{path}?ref={sha}"))
    if isinstance(payload, list):
        return payload
    if not (isinstance(payload, dict) and payload.get("type") == "file"
            and isinstance(payload.get("sha"), str) and SHA40_RE.fullmatch(payload["sha"])):
        raise CodeIdentityError("NOT_A_REGULAR_FILE")
    return payload


def _file_text(fetch, path, sha):
    import base64
    payload = _contents(fetch, path, sha)
    if isinstance(payload, list) or payload.get("encoding") != "base64":
        raise CodeIdentityError("CONTENT_UNREADABLE")
    return payload["sha"], base64.b64decode(payload["content"]).decode("utf-8")


def _local_imports(source, available):
    """Top-level module names imported by `source` that resolve to `available` files."""
    import ast
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id in DYNAMIC_IMPORT_CALLS:
            raise CodeIdentityError("DYNAMIC_IMPORT")
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                raise CodeIdentityError("RELATIVE_IMPORT")
            if node.module:
                names.add(node.module.split(".")[0])
    if names & DYNAMIC_IMPORT_MODULES:
        raise CodeIdentityError("DYNAMIC_IMPORT")
    return {n for n in names if n in available}


def _run_blocks(wf_text):
    """Shell text of every `run:` step; fails closed on any form it does not recognise."""
    lines = wf_text.splitlines()
    blocks, i = [], 0
    key_re = re.compile(r"^(\s*)(-\s+)?run\s*:\s*(.*)$")
    while i < len(lines):
        m = key_re.match(lines[i])
        if not m:
            if re.search(r"(^|[\s{,])run\s*:", lines[i]):
                raise CodeIdentityError("UNRECOGNISED_WORKFLOW_SHAPE")   # flow-style or odd run key
            i += 1
            continue
        indent = len(m.group(1)) + len(m.group(2) or "")
        rest = m.group(3).strip()
        if rest in ("|", "|-", "|+"):
            body, i = [], i + 1
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent):
                body.append(lines[i])
                i += 1
            blocks.append("\n".join(body))
        elif rest and rest[0] not in "|>'\"{[&*!":
            blocks.append(rest)
            i += 1
        else:
            raise CodeIdentityError("UNRECOGNISED_WORKFLOW_SHAPE")      # folded, quoted, anchored
    return blocks


def _unquoted_hazard(text):
    """True if text has command substitution, backticks, heredocs or process substitution outside single quotes."""
    single = double = False
    for k, ch in enumerate(text):
        nxt = text[k + 1] if k + 1 < len(text) else ""
        if ch == "\\" and not single:
            continue
        if ch == "'" and not double:
            single = not single
        elif ch == '"' and not single:
            double = not double
        elif not single and (ch == "`" or (ch == "$" and nxt == "(")):
            return True
        elif not single and not double and ch in "<>" and nxt == "(":
            return True
        elif not single and not double and ch == "<" and nxt == "<":
            return True
    return single or double


def workflow_entry_scripts(wf_text):
    """Python entry scripts of the reviewed copy-workflow shape; anything else fails closed."""
    import shlex
    if FORBIDDEN_WORKFLOW_KEYS.search(wf_text):
        raise CodeIdentityError("UNRECOGNISED_WORKFLOW_SHAPE")
    for m in re.finditer(r"^\s*(-\s+)?uses\s*:\s*(\S+)", wf_text, re.M):
        if not REMOTE_ACTION_RE.fullmatch(m.group(2).strip("'\"")):
            raise CodeIdentityError("UNRECOGNISED_EXECUTABLE")        # ./local action, docker://
    entries = set()
    for block in _run_blocks(wf_text):
        script = block.replace("\\\n", " ")
        if _unquoted_hazard(script):
            raise CodeIdentityError("UNRECOGNISED_EXECUTABLE")
        for line in script.splitlines():
            if not line.strip() or line.strip().startswith("#"):
                continue
            try:
                lex = shlex.shlex(line, posix=True, punctuation_chars=True)
                lex.whitespace_split = True
                lex.commenters = "#"
                tokens = list(lex)
            except ValueError:
                raise CodeIdentityError("UNRECOGNISED_EXECUTABLE")
            segments, cur = [], []
            for tok in tokens:
                if tok in SHELL_SEPARATORS:
                    segments.append(cur)
                    cur = []
                elif tok in ("(", ")", "{", "}") or set(tok) <= set("<>&|;()"):
                    if tok in (">", ">>", "2>", "&>") or tok.endswith(">"):
                        cur.append(tok)
                    else:
                        raise CodeIdentityError("UNRECOGNISED_EXECUTABLE")   # subshell, pipe forms
                else:
                    cur.append(tok)
            segments.append(cur)
            for seg in segments:
                words = list(seg)
                while words and (words[0] in SHELL_KEYWORDS or ASSIGNMENT_RE.match(words[0])):
                    words.pop(0)
                if not words:
                    continue
                cmd = words[0]
                if cmd in ("python", "python3"):
                    if len(words) < 2 or not ENTRY_SCRIPT_RE.fullmatch(words[1]) or ".." in words[1]:
                        raise CodeIdentityError("UNRECOGNISED_EXECUTABLE")   # -c, -m, stdin, odd path
                    entries.add(words[1])
                elif cmd == "gh":
                    if len(words) < 2 or words[1] != "api":
                        raise CodeIdentityError("UNRECOGNISED_EXECUTABLE")
                elif cmd not in SAFE_COMMANDS:
                    raise CodeIdentityError("UNRECOGNISED_EXECUTABLE")       # source, ., bash, sh, ./x ...
    if set(WORKFLOW_SCRIPT_RE.findall(wf_text)) - entries:
        raise CodeIdentityError("UNRECOGNISED_WORKFLOW_SHAPE")             # a python call outside run:
    return sorted(entries)


def executed_code(fetch, sha, cache=None):
    """{path: git blob} of every repository file the Drive-copy run executes at a commit."""
    cache = cache if cache is not None else {}
    if sha in cache:
        return cache[sha]
    if not (isinstance(sha, str) and SHA40_RE.fullmatch(sha)):
        raise CodeIdentityError("BAD_SHA")
    wf_path = ".github/workflows/" + DRIVE_COPY_WORKFLOW
    wf_blob, wf_text = _file_text(fetch, wf_path, sha)
    if wf_blob not in REVIEWED_COPY_WORKFLOW_BLOBS:
        raise CodeIdentityError("COPY_WORKFLOW_NOT_REVIEWED")
    out = {wf_path: wf_blob}
    entries = workflow_entry_scripts(wf_text)
    if not entries:
        raise CodeIdentityError("NO_ENTRY_SCRIPTS")
    listings = {}
    queue = list(entries)
    while queue:
        path = queue.pop()
        if path in out:
            continue
        folder = path.rsplit("/", 1)[0]
        if folder not in listings:
            items = _contents(fetch, folder, sha)
            if not isinstance(items, list):
                raise CodeIdentityError("LISTING_UNREADABLE")
            listings[folder] = {i.get("name"): i for i in items if isinstance(i, dict)}
        listing = listings[folder]
        entry = listing.get(path.rsplit("/", 1)[1])
        if not entry or entry.get("type") != "file":
            raise CodeIdentityError("NOT_A_REGULAR_FILE")
        blob, text = _file_text(fetch, path, sha)
        out[path] = blob
        available = {}
        for name, item in listing.items():
            if isinstance(name, str) and name.endswith(".py"):
                available[name[:-3]] = item
            elif isinstance(name, str) and item.get("type") in ("dir", "symlink", "submodule"):
                available[name] = item
        for mod in _local_imports(text, set(available)):
            if available[mod].get("type") != "file":
                raise CodeIdentityError("NON_FILE_MODULE")   # package dir, symlink: not reviewed here
            queue.append(f"{folder}/{mod}.py")
    cache[sha] = out
    return out


def descends_from(fetch, ancestor, descendant):
    """True only if `descendant` is `ancestor` or strictly ahead of it with nothing behind."""
    payload = json.loads(fetch(f"compare/{ancestor}...{descendant}"))
    if not isinstance(payload, dict):
        raise CodeIdentityError("COMPARE_UNREADABLE")
    base = (payload.get("merge_base_commit") or {}).get("sha")
    return (payload.get("status") in ("ahead", "identical") and payload.get("behind_by") == 0
            and base == ancestor)


def copy_run_provenance_problem(copy_run, capture_run, fetch=None, blob_cache=None):
    """Why a copy run is not the reviewed producer for this capture run, or None.

    The copy run must have been started by the capture run (bot dispatch) on the
    same branch, in the same repository, from the exact workflow file, and must
    run the same code: either the same commit, or a commit that descends from
    it on which every executed repository file (see executed_code) has the same
    git blob as at the capture's commit.
    A copy produced by any other code is not accepted, whatever its report says.
    """
    if not isinstance(capture_run, dict):
        return "CAPTURE_RUN_UNKNOWN"
    if copy_run.get("event") != "workflow_dispatch":
        return "EVENT"
    if (copy_run.get("triggering_actor") or {}).get("login") != COPY_RUN_ACTOR:
        return "TRIGGERING_ACTOR"
    repo = (capture_run.get("repository") or {}).get("full_name")
    if not repo or (copy_run.get("repository") or {}).get("full_name") != repo:
        return "REPOSITORY"
    if not capture_run.get("head_branch") or copy_run.get("head_branch") != capture_run.get("head_branch"):
        return "HEAD_BRANCH"
    if type(copy_run.get("run_attempt")) is not int or copy_run["run_attempt"] < 1:
        return "RUN_ATTEMPT"
    cap_sha, copy_sha = capture_run.get("head_sha"), copy_run.get("head_sha")
    if not (isinstance(cap_sha, str) and cap_sha and isinstance(copy_sha, str) and copy_sha):
        return "HEAD_SHA"
    if copy_sha != cap_sha:
        if fetch is None:
            return "HEAD_SHA"
        cache = blob_cache if blob_cache is not None else {}
        try:
            if not descends_from(fetch, cap_sha, copy_sha):
                return "COPY_COMMIT_NOT_DESCENDANT"
        except (urllib.error.HTTPError, OSError, ValueError, TypeError, KeyError):
            return "COPY_LINEAGE_UNVERIFIABLE"
        try:
            if executed_code(fetch, cap_sha, cache) != executed_code(fetch, copy_sha, cache):
                return "COPY_CODE_DIFFERS"
        except (urllib.error.HTTPError, OSError, ValueError, TypeError, KeyError, SyntaxError,
                UnicodeDecodeError):
            return "COPY_CODE_UNVERIFIABLE"
    return None


def second_copy_state(fetch, copy_runs, record, run_id, ident, capture_art, capture_zip,
                      capture_run=None, now=None):
    """Custody of the Drive second copy for one verified first copy.

    The copy runs in its own workflow run (started by the capture run once the
    first copy is kept), so the first-copy check is never held up by it.
    VERIFIED only when that run completed and kept a report that passes the
    strict receipt contract, is bound to this exact first-copy artifact (id
    and digest) and lists exactly its original files (name, size, SHA-256).
    PENDING while the copy run is still going (the +30 check does not fail on
    it; the +120 terminal check does). Copy runs not produced by the reviewed
    code for this capture run are never accepted.
    """
    if copy_runs is None:
        return {"second_copy": "UNVERIFIED_COPY_RUNS_UNAVAILABLE"}
    title = drive_copy_run_title(record["session_id"], ident["replica"], run_id, ident["attempt"])
    mine = [r for r in copy_runs if isinstance(r, dict) and r.get("display_title") == title
            and r.get("path") == ".github/workflows/" + DRIVE_COPY_WORKFLOW
            and type(r.get("id")) is int]
    if not mine:
        return {"second_copy": "MISSING"}
    best = None
    reviewed, blob_cache = [], {}
    for copy_run in sorted(mine, key=lambda r: r["id"]):
        problem = copy_run_provenance_problem(copy_run, capture_run, fetch, blob_cache)
        if problem:
            best = best or {"second_copy": "UNVERIFIED_COPY_RUN_PROVENANCE",
                            "second_copy_run_id": copy_run["id"],
                            "second_copy_provenance_problem": problem}
            continue
        reviewed.append(copy_run)
    done = [r for r in reviewed if r.get("status") == "completed"]
    for copy_run in done:
        state = _copy_run_state(fetch, copy_run, record, run_id, ident, capture_art, capture_zip)
        if state["second_copy"] == "VERIFIED":
            return state
        best = best or state
    pending = [r for r in reviewed if r.get("status") != "completed"]
    if pending:
        out = {"second_copy": "PENDING", "second_copy_run_ids": [r["id"] for r in pending],
               "second_copy_run_statuses": sorted({str(r.get("status")) for r in pending})}
        created = [r.get("created_at") for r in pending if isinstance(r.get("created_at"), str)]
        if created and now is not None:
            try:
                oldest = min(cal.parse_utc(c) for c in created)
                out["second_copy_pending_since_utc"] = cal.iso(oldest)
                out["second_copy_pending_minutes"] = int((cal.as_utc(now) - oldest).total_seconds() // 60)
            except ValueError:
                pass
        return out
    return best


def _copy_run_state(fetch, copy_run, record, run_id, ident, capture_art, capture_zip):
    want = drive_copy_artifact_name(record["session_id"], ident, run_id)
    ev = {"second_copy_run_id": copy_run["id"]}
    try:
        arts, more = paged(fetch, f"actions/runs/{copy_run['id']}/artifacts", "artifacts")
    except (urllib.error.HTTPError, OSError, ValueError):
        return {**ev, "second_copy": "UNVERIFIED_REPORT_UNAVAILABLE"}
    if more:
        return {**ev, "second_copy": "UNVERIFIED_REPORT_CATALOG_TRUNCATED"}
    found = [a for a in arts if isinstance(a, dict) and a.get("name") == want]
    if len(found) != 1 or found[0].get("expired") or type(found[0].get("id")) is not int:
        return {**ev, "second_copy": "MISSING_REPORT" if not found else "UNVERIFIED_REPORT_ARTIFACT"}
    art = found[0]
    ev["second_copy_report_artifact_id"] = art["id"]
    digest = art.get("digest")
    try:
        blob = fetch(f"actions/artifacts/{art['id']}/zip")
    except (urllib.error.HTTPError, OSError, ValueError):
        return {**ev, "second_copy": "UNVERIFIED_REPORT_UNAVAILABLE"}
    if not (isinstance(digest, str) and DIGEST_RE.fullmatch(digest)) or \
            digest != "sha256:" + hashlib.sha256(blob).hexdigest():
        return {**ev, "second_copy": "UNVERIFIED_REPORT_DIGEST"}
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            names = [n for n in archive.namelist() if n.split("/")[-1] == "report.json"]
            if len(names) != 1:
                return {**ev, "second_copy": "UNVERIFIED_REPORT_LAYOUT"}
            report = json.loads(archive.read(names[0]))
    except (zipfile.BadZipFile, ValueError, OSError):
        return {**ev, "second_copy": "UNVERIFIED_REPORT_LAYOUT"}
    if not isinstance(report, dict) or report.get("schema") != DRIVE_COPY_SCHEMA:
        return {**ev, "second_copy": "UNVERIFIED_REPORT_SCHEMA"}
    if (report.get("session_id"), report.get("replica"), report.get("run_id"), report.get("run_attempt")) != \
            (record["session_id"], ident["replica"], str(run_id), str(ident["attempt"])):
        return {**ev, "second_copy": "UNVERIFIED_REPORT_IDENTITY"}
    producer = report.get("producer")
    want_workflow = (f"{(copy_run.get('repository') or {}).get('full_name')}/.github/workflows/"
                     f"{DRIVE_COPY_WORKFLOW}@refs/heads/{copy_run.get('head_branch')}")
    if not (isinstance(producer, dict)
            and producer.get("run_id") == str(copy_run["id"])
            and producer.get("run_attempt") == str(copy_run.get("run_attempt"))
            and producer.get("sha") == copy_run.get("head_sha")
            and producer.get("workflow_ref") == want_workflow):
        return {**ev, "second_copy": "UNVERIFIED_REPORT_PRODUCER"}
    ev["second_copy_producer_sha"] = producer["sha"]
    status = report.get("status")
    ev["second_copy_report_status"] = status if isinstance(status, str) and re.fullmatch(r"[A-Z_]{1,60}", status) else "MALFORMED"
    drill = record["session_type"] == "drill"
    if status == "HOLD_DRILL_RELAY_NOT_CONFIGURED" and drill and report.get("drill") is True:
        return {**ev, "second_copy": "HOLD_DRILL_NOT_CONFIGURED"}
    if status != "DRIVE_COPY_VERIFIED":
        return {**ev, "second_copy": "FAILED"}
    ok, why = relay.validate_success_report(report, session_id=record["session_id"],
                                            replica=ident["replica"], run_id=run_id,
                                            attempt=ident["attempt"], drill=drill)
    if not ok:
        return {**ev, "second_copy": "UNVERIFIED_RECEIPT", "second_copy_receipt_problem": why}
    fc = report.get("first_copy")
    if not (isinstance(fc, dict) and fc.get("status") == "FOUND"
            and fc.get("artifact_id") == capture_art.get("id")
            and fc.get("artifact_digest") == capture_art.get("digest")
            and fc.get("artifact_name") == capture_art.get("name")):
        return {**ev, "second_copy": "UNVERIFIED_NOT_BOUND_TO_FIRST_COPY"}
    first = zip_member_hashes(capture_zip)
    second = {}
    for f in report["files_in_bundle"]:
        base = f["path"].split("/")[-1]
        if base in second:
            second = None
            break
        second[base] = (f["sha256"], f["bytes"])
    if first is None or second is None or first != second:
        return {**ev, "second_copy": "UNVERIFIED_FILES_DIFFER_FROM_FIRST_COPY"}
    manifest = report["manifest"]
    ev.update(second_copy_bundle_sha256=report.get("bundle_sha256"),
              second_copy_drive_folder_id=report.get("drive_folder_id"),
              second_copy_manifest_file_id=manifest["drive_file_id"])
    return {**ev, "second_copy": "VERIFIED"}


def fetch_first_copy(fetch, session_id, replica, run_id, attempt, out):
    """Download the exact GitHub capture artifact of one capture run attempt."""
    name = f"f1-2027-capture-{session_id}-{replica}-{run_id}-{attempt}"
    meta = {"artifact_name": name, "status": "NOT_FOUND"}
    if parse_artifact_name(name, session_id) is None or not str(run_id).isdigit():
        return {**meta, "status": "BAD_IDENTITY"}
    try:
        arts, _ = paged(fetch, f"actions/runs/{int(run_id)}/artifacts", "artifacts")
        found = [a for a in arts if isinstance(a, dict) and a.get("name") == name
                 and not a.get("expired") and type(a.get("id")) is int]
        if len(found) != 1:
            return meta if not found else {**meta, "status": "AMBIGUOUS"}
        art = found[0]
        blob = fetch(f"actions/artifacts/{art['id']}/zip")
    except (urllib.error.HTTPError, OSError, ValueError):
        return {**meta, "status": "UNAVAILABLE"}
    digest = "sha256:" + hashlib.sha256(blob).hexdigest()
    if art.get("digest") != digest:
        return {**meta, "status": "DIGEST_MISMATCH", "artifact_id": art["id"]}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(blob)
    return {**meta, "status": "FOUND", "artifact_id": art["id"], "artifact_digest": digest,
            "bytes": len(blob)}


def custody_status(verified, drill, phase="first"):
    """Second-copy custody across the verified first copies.

    phase "first" (+30 min): a copy still running is PENDING, not a failure.
    phase "terminal" (+120 min): a copy still running is a failure.
    """
    if not verified:
        return "NOT_APPLICABLE_NO_VERIFIED_ORIGINALS"
    states = [v.get("second_copy") for v in verified]
    if all(s == "VERIFIED" for s in states):
        return "SECOND_COPY_VERIFIED"
    ok_states = {"VERIFIED", "PENDING"} | ({"HOLD_DRILL_NOT_CONFIGURED"} if drill else set())
    if not all(s in ok_states for s in states):
        return "FAIL_SECOND_COPY_NOT_VERIFIED"
    if "PENDING" in states:
        if phase == "terminal":
            return "FAIL_SECOND_COPY_NOT_FINISHED_BY_DEADLINE"
        # Not a pass: the copy is still going; the +120 terminal check decides.
        return "PENDING_SECOND_COPY_IN_PROGRESS"
    return "HOLD_DRILL_SECOND_COPY_NOT_CONFIGURED"


def calendar_digest_at(fetch, sha, cache):
    """SHA-256 of the calendar file at the capture's commit."""
    if sha not in cache:
        payload = json.loads(fetch(f"contents/{CALENDAR_PATH}?ref={sha}"))
        if not isinstance(payload, dict) or payload.get("encoding") != "base64":
            raise ValueError("CALENDAR_AT_COMMIT_UNREADABLE")
        import base64
        cache[sha] = hashlib.sha256(base64.b64decode(payload["content"])).hexdigest()
    return cache[sha]


PHASES = ("first", "terminal")


def assess(record, now, *, fetch=github_get, phase="first"):
    if phase not in PHASES:
        raise ValueError("PHASE")
    now = cal.as_utc(now)
    if now < cal.parse_utc(record["window_end_utc"]):
        return {"status": "HOLD_WINDOW_NOT_CLOSED", "session_id": record["session_id"]}
    drill = record["session_type"] == "drill"
    since = cal.iso(cal.parse_utc(record["window_start_utc"]) - dt.timedelta(hours=2))
    runs, truncated = paged(fetch, f"actions/workflows/{CAPTURE_WORKFLOW}/runs"
                                   f"?event=workflow_dispatch&created=%3E%3D{since}",
                            "workflow_runs")
    verified, rejected, cal_cache = [], [], {}
    copy_runs = False          # listed lazily, once, only if a first copy verifies
    for run in runs:
        run_id = run.get("id") if isinstance(run, dict) else None
        if type(run_id) is not int or run.get("status") != "completed":
            continue
        arts, more = paged(fetch, f"actions/runs/{run_id}/artifacts", "artifacts")
        truncated = truncated or more
        for art in arts:
            ident = parse_artifact_name(art.get("name"), record["session_id"])
            if ident is None or art.get("expired") or type(art.get("id")) is not int:
                continue
            entry = {"artifact": art["name"], "artifact_id": art["id"], "run_id": run_id,
                     "run_attempt": ident["attempt"], "replica": ident["replica"],
                     "head_sha": run.get("head_sha"), "artifact_digest": art.get("digest")}
            try:
                digest = "DRILL" if drill else calendar_digest_at(fetch, run.get("head_sha"), cal_cache)
                attempt = json.loads(fetch(f"actions/runs/{run_id}/attempts/{ident['attempt']}"))
            except (ValueError, KeyError, TypeError, urllib.error.HTTPError):
                entry.update(reason="RUN_EVIDENCE_UNAVAILABLE", complete_window=False)
                rejected.append(entry)
                continue
            zip_bytes = fetch(f"actions/artifacts/{art['id']}/zip")
            ok, reason, complete, facts = verify_artifact(
                zip_bytes, record, run, ident,
                calendar_digest=digest, attempt_evidence=attempt,
                catalog_digest=art.get("digest"))
            entry.update(reason=reason, complete_window=complete, **facts)
            if ok:
                # Second copy is custody, judged separately: it never changes
                # first-copy coverage, and first-copy success never implies it.
                if copy_runs is False:
                    try:
                        listed, more_copy = paged(
                            fetch, f"actions/workflows/{DRIVE_COPY_WORKFLOW}/runs"
                                   f"?event=workflow_dispatch&created=%3E%3D{since}", "workflow_runs")
                        copy_runs = None if more_copy else listed
                    except (urllib.error.HTTPError, OSError, ValueError):
                        copy_runs = None
                entry.update(second_copy_state(fetch, copy_runs, record, run_id, ident, art, zip_bytes,
                                               capture_run=run, now=now))
            (verified if ok else rejected).append(entry)
    complete_chains = sorted({v["replica"] for v in verified
                              if v["complete_window"] and v["replica"] in CHAINS})
    complete_any = sorted({v["replica"] for v in verified if v["complete_window"]})
    partial = sorted({v["replica"] for v in verified if not v["complete_window"]})
    if len(complete_chains) == len(CHAINS):
        status = "OK_COMPLETE_WINDOW_RETAINED"
    elif complete_any:
        # One chain (or a manual replica) only: redundancy not demonstrated.
        status = "OK_COMPLETE_SINGLE_REPLICA"
    elif verified:
        status = "PARTIAL_ORIGINAL_BYTES_RETAINED"
    elif truncated:
        status = "FAIL_CATALOG_TRUNCATED"
    elif any(r["reason"] in EVIDENCE_UNAVAILABLE for r in rejected):
        # Not proof of a miss either: the external evidence was absent.
        status = "FAIL_CUSTODY_EVIDENCE_UNAVAILABLE"
    else:
        status = "FAIL_MISSED_CAPTURE_WINDOW"
    custody = custody_status(verified, drill, phase)
    deadline = cal.parse_utc(record["window_end_utc"]) + dt.timedelta(minutes=cal.CUSTODY_CHECK_DELAY_MIN)
    return {"status": status, "custody_status": custody, "session_id": record["session_id"],
            "phase": phase, "custody_deadline_utc": cal.iso(deadline),
            "window_start_utc": record["window_start_utc"],
            "window_end_utc": record["window_end_utc"],
            "verified": verified, "rejected": rejected,
            "replicas_complete": complete_any, "independent_chains_complete": complete_chains,
            "replicas_partial": partial, "catalog_truncated": truncated,
            "coverage_meaning": "RECORDING_PROCESS_COVERED_WINDOW_NOT_PROVIDER_COMPLETENESS",
            "provider_identity": "NOT_VERIFIED_CALENDAR_CONTEXT_ONLY",
            "source_complete": False, "forecast_eligible": False}


LIVE_STATUSES = {"queued", "in_progress", "waiting", "requested", "pending"}
ARMER_MAX_AGE = dt.timedelta(hours=6)    # 345-minute job plus queueing slack


def live_chains(runs, now, default_branch="main"):
    """Chains with a fresh queued or running season armer on the default branch."""
    alive = set()
    for run in runs:
        if not isinstance(run, dict) or run.get("status") not in LIVE_STATUSES:
            continue
        if run.get("head_branch") != default_branch:
            continue
        try:
            created = cal.parse_utc(run.get("created_at"))
        except (cal.CalendarError, ValueError):
            continue
        if now - created > ARMER_MAX_AGE:
            continue
        title = run.get("display_title") or ""
        for chain in CHAINS:
            if title == f"F1 2027 armer chain {chain} season":
                alive.add(chain)
    return alive


def backstop(records, now, *, fetch=github_get):
    now = cal.as_utc(now)
    cursor = cal.restart_cursor(now)
    step = cal.plan(records, now, cursor)
    health = cal.health(records, now)
    out = {"next": step, "restart_cursor": cursor, "calendar_health": health["status"],
           "unverified_soon": health["unverified_soon"], "missing_chains": [],
           "liveness_catalog_truncated": False}
    if step["action"] != "dormant":
        alive, truncated = set(), False
        for status in ("queued", "in_progress"):
            runs, more = paged(fetch, f"actions/workflows/{ARMER_WORKFLOW}/runs?status={status}",
                               "workflow_runs")
            truncated = truncated or more
            alive |= live_chains(runs, now)
        out["liveness_catalog_truncated"] = truncated
        absent = [c for c in CHAINS if c not in alive]
        if truncated:
            # An incomplete listing is not proof a chain is gone: never
            # restart on it. Report the uncertainty loudly instead.
            out["unconfirmed_chains"] = absent
        else:
            out["missing_chains"] = absent
    if out["missing_chains"]:
        out["status"] = "FAIL_CHAIN_BROKEN_REARMING"
    elif out.get("unconfirmed_chains"):
        out["status"] = "FAIL_CHAIN_LIVENESS_UNKNOWN"
    elif health["status"] != "OK":
        out["status"] = "FAIL_CALENDAR_UNVERIFIED_SOON"
    else:
        out["status"] = "OK"
    return out


STATUS_MEANING = {
    "PARTIAL_ORIGINAL_BYTES_RETAINED":
        "Verified original bytes WERE retained for this session, but no replica covered "
        "the complete window. This is not green: the window is incomplete.",
    "FAIL_MISSED_CAPTURE_WINDOW":
        "No artifact passed verification, so no verified original bytes are retained "
        "for this window.",
    "FAIL_CATALOG_TRUNCATED":
        "The artifact listing was truncated, so whether bytes were retained is UNKNOWN. "
        "This is not proof of a miss.",
    "FAIL_CUSTODY_EVIDENCE_UNAVAILABLE":
        "External custody evidence (run, attempt, digest or calendar) was unavailable, "
        "so whether bytes were retained is UNKNOWN. This is not proof of a miss.",
    "FAIL_WATCHDOG_ERROR":
        "The watchdog itself failed, so whether bytes were retained is UNKNOWN.",
    "OK_COMPLETE_WINDOW_RETAINED":
        "The first copy (GitHub artifact) covers the complete window on both chains.",
    "OK_COMPLETE_SINGLE_REPLICA":
        "The first copy (GitHub artifact) covers the complete window on one replica only.",
}

CUSTODY_MEANING = {
    "SECOND_COPY_VERIFIED": "Every verified original also has a verified Drive second copy.",
    "FAIL_SECOND_COPY_NOT_VERIFIED":
        "At least one verified original has no TRUSTED, verified Drive second copy (reason per "
        "replica below). A copy may still exist in Drive but could not be verified, so treat "
        "these originals as having one trusted copy until it is. The first copy itself is not affected.",
    "HOLD_DRILL_SECOND_COPY_NOT_CONFIGURED": "Drill: the Drive relay is not configured yet.",
    "PENDING_SECOND_COPY_IN_PROGRESS":
        "The separate Drive-copy run is still going. It is NOT verified yet. The terminal check "
        "120 minutes after the window reports it as a failure if it has not finished by then.",
    "FAIL_SECOND_COPY_NOT_FINISHED_BY_DEADLINE":
        "Terminal check: a Drive-copy run had still not finished 120 minutes after the window "
        "(queued, stuck or never completed), so no trusted Drive second copy is established for "
        "these originals. The first copy itself is not affected.",
    "NOT_APPLICABLE_NO_VERIFIED_ORIGINALS": "No verified originals, so no second copy to check.",
}


def alert_title(report, session_id):
    """Custody-only failures get their own title so they are never read as a missed capture."""
    report = report if isinstance(report, dict) else {}
    status, custody = str(report.get("status") or ""), str(report.get("custody_status") or "")
    if status.startswith("OK_") and custody.startswith("FAIL_"):
        return f"[F1-2027-CAPTURE-CUSTODY] {session_id}"
    return f"[F1-2027-CAPTURE-MISSED] {session_id}"


def _artifact_line(entry, run_url, verified):
    fields = [f"artifact `{entry.get('artifact')}` (id {entry.get('artifact_id')})",
              f"replica {entry.get('replica')}",
              f"run {run_url}/{entry.get('run_id')} attempt {entry.get('run_attempt')}",
              f"zip digest `{entry.get('artifact_digest')}`"]
    if verified and "complete_window" in entry:
        fields.append("complete window" if entry["complete_window"] else "partial window")
    if entry.get("reason"):
        fields.append(f"reason `{entry['reason']}`")
    return "- " + ", ".join(fields)


MENTION_RE = re.compile(r"^@[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")


def alert_body(report, *, session_id, drill, watchdog_run_url, runs_base_url, report_artifact,
               mention=""):
    """Issue text that says exactly what the report shows was, or was not, retained.

    A valid @-mention goes first: GitHub emails a mentioned user even when the
    issue is opened by github-actions[bot], which a bot-started run's own
    failure email does not (A5-R, Matt 2026-12-17 "Tag me in alerts").
    """
    status = report.get("status") if isinstance(report, dict) else None
    status = status if isinstance(status, str) and status else "UNKNOWN"
    kind = ("DRILL (synthetic recorder, no provider data; an expected-negative drill "
            "outcome is not an outage)" if drill else "LIVE session")
    lines = [f"{mention} capture alert, please look.", ""] if MENTION_RE.match(mention or "") else []
    lines += [f"Session `{session_id}`: {kind}.", "",
              f"Watchdog status: `{status}`.", ""]
    if status == "UNKNOWN":
        lines.append("The watchdog report is missing or unreadable, so whether bytes were "
                     "retained is UNKNOWN (infrastructure failure, not proof of a miss).")
    else:
        lines.append(STATUS_MEANING.get(status, "Unrecognised status; treat retention as UNKNOWN."))
    report = report if isinstance(report, dict) else {}
    verified = [v for v in report.get("verified") or [] if isinstance(v, dict)]
    rejected = [r for r in report.get("rejected") or [] if isinstance(r, dict)]
    if verified:
        lines += ["", "Verified (manifest-bound) original bytes retained:"]
        lines += [_artifact_line(v, runs_base_url, True) for v in verified]
    if rejected:
        lines += ["", "Artifacts found but NOT verified (raw unverified fragments may exist "
                  "in them; they do not count as captured bytes):"]
        lines += [_artifact_line(r, runs_base_url, False) for r in rejected]
    if status == "FAIL_MISSED_CAPTURE_WINDOW" and not verified and not rejected:
        lines += ["", "No capture artifact for this session was found at all."]
    custody = report.get("custody_status")
    if isinstance(custody, str) and custody:
        lines += ["", f"Second copy (Drive) custody: `{custody}`. "
                  + CUSTODY_MEANING.get(custody, "Unrecognised custody state; treat as NOT verified.")]
        for v in verified:
            lines.append(f"- replica {v.get('replica')} run {v.get('run_id')}: second copy "
                         f"`{v.get('second_copy', 'NOT_CHECKED')}`"
                         + (f", Drive manifest id `{v['second_copy_manifest_file_id']}`"
                            if v.get("second_copy") == "VERIFIED" else ""))
    lines += ["", f"Watchdog run: {watchdog_run_url}",
              f"Full report: artifact `{report_artifact}` of that run (report.json)."]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["watchdog", "backstop", "alert-body", "alert-title",
                                        "fetch-first-copy"])
    ap.add_argument("--replica", default="")
    ap.add_argument("--run-id", default="")
    ap.add_argument("--attempt", default="")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--session-id", default="")
    ap.add_argument("--drill-anchor", default="")
    ap.add_argument("--phase", choices=PHASES, default="first")
    ap.add_argument("--calendar", type=Path, default=cal.DEFAULT_CALENDAR)
    ap.add_argument("--report", type=Path, required=True)
    args = ap.parse_args(argv)
    if args.command == "fetch-first-copy":
        meta = fetch_first_copy(github_get, args.session_id, args.replica, args.run_id,
                                args.attempt, args.out)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(meta, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(meta, sort_keys=True))
        return 0   # the copy step decides what a missing first copy means
    if args.command == "alert-title":
        try:
            report = json.loads(args.report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report = None
        sys.stdout.write(alert_title(report, args.session_id) + "\n")
        return 0
    if args.command == "alert-body":
        try:
            report = json.loads(args.report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report = None
        server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        run_id = os.environ.get("GITHUB_RUN_ID", "")
        sys.stdout.write(alert_body(
            report, session_id=args.session_id, drill=bool(args.drill_anchor),
            watchdog_run_url=f"{server}/{repo}/actions/runs/{run_id}",
            runs_base_url=f"{server}/{repo}/actions/runs",
            report_artifact=os.environ.get("REPORT_ARTIFACT", ""),
            mention=os.environ.get("ALERT_MENTION", "")))
        return 0
    now = dt.datetime.now(dt.timezone.utc)
    try:
        records, _ = cal.load_records(args.calendar, args.drill_anchor or None)
        if args.command == "watchdog":
            result = assess(cal.find(records, args.session_id), now, phase=args.phase)
        else:
            result = backstop(records, now)
    except (OSError, ValueError, TypeError, KeyError, urllib.error.HTTPError) as exc:
        # No exception text: API errors can echo request headers.
        result = {"status": "FAIL_WATCHDOG_ERROR", "error_category": type(exc).__name__}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, sort_keys=True))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(f"## F1 2027 capture {args.command}\n\n`{result['status']}`\n")
            if args.command == "watchdog":
                # Custody is reported separately; green first copy never means custody accepted.
                handle.write(f"\nPhase `{result.get('phase', args.phase)}`; second copy (Drive) "
                             f"`{result.get('custody_status', 'UNKNOWN')}`; terminal deadline "
                             f"`{result.get('custody_deadline_utc', 'UNKNOWN')}`\n")
                for v in result.get("verified", []):
                    line = f"- replica {v.get('replica')} run {v.get('run_id')}: `{v.get('second_copy')}`"
                    if "second_copy_pending_minutes" in v:
                        line += (f" (pending {v['second_copy_pending_minutes']} min, since "
                                 f"{v.get('second_copy_pending_since_utc')})")
                    handle.write(line + "\n")
    # PARTIAL is never green: bytes are kept but the window was not covered.
    custody = result.get("custody_status", "")
    return 2 if result["status"].startswith(("FAIL_", "PARTIAL_")) or custody.startswith("FAIL_") else 0


if __name__ == "__main__":
    sys.exit(main())
