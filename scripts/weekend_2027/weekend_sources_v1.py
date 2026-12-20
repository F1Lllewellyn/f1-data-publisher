"""Capture sources for the 2027 race-weekend pipeline (offline build).

EXPERIMENTAL_OFFLINE_NOT_PROMOTED. Nothing here is scheduled or wired to a
workflow. Two kinds of capture feed the weekend pipeline:

1. Entry list (FIA "Entry List" document, captured before FP1 from 2027;
   DR-2026-12-19-REPLAY-Q5). Sources:
   * ``load_entry_list_file``: a transcribed FIA entry list (schema
     ``weekend_entry_list_v1``) that names its source document and its SHA-256.
   * ``entry_list_proxy_2026``: the 2026 stand-in Matt approved in Q5 (race
     entrants incl. DNS), tagged as a proxy. No FIA entry list was kept in 2026.
   Fetching the FIA document itself is not built: www.fia.com is not reachable
   from the build environment yet.

2. Practice data (OpenF1 laps, stints, drivers, session row), per session:
   * ``SdpHistoryPracticeSource``: the 2026 bot captures committed under
     ``history/session_data_processor`` (real contemporaneous captures; the
     capture time is the snapshot folder time and the durable time is the
     committer time of the commit that first added the laps file).
   * ``OpenF1RestPracticeSource``: a direct REST capture (the 2027 path).
     Raw bytes of every endpoint are kept with their SHA-256 and the clock
     time of the capture.

Both practice sources return the same normalised session (the field set of
scripts/model_2027/fetch_openf1_practice_snapshot_v1.py) so the model reads
2026 and 2027 captures identically.
"""
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import time
import urllib.request

UTC = dt.timezone.utc
OPENF1 = "https://api.openf1.org/v1"
LAP_FIELDS = ("driver_number", "lap_number", "lap_duration", "is_pit_out_lap", "date_start")
STINT_FIELDS = ("driver_number", "stint_number", "compound", "lap_start", "lap_end", "tyre_age_at_start")
DRIVER_FIELDS = ("driver_number", "name_acronym", "team_name", "full_name")
SESSION_FIELDS = ("session_key", "meeting_key", "session_name", "date_start", "date_end",
                  "circuit_short_name", "country_name")
ENDPOINTS = ("sessions", "laps", "stints", "drivers")
ENTRY_LIST_SCHEMA = "weekend_entry_list_v1"
ENTRY_SOURCES = ("FIA_ENTRY_LIST_DOCUMENT", "PROXY_RESULT_ENTRANTS_2026")
SNAP_DIR = re.compile(r"^(\d{8}T\d{6}Z)$")


class SourceError(RuntimeError):
    """A capture is missing, malformed or not attributable to the requested session."""


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def iso(t):
    return None if t is None else t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(s):
    if s is None:
        return None
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise SourceError(f"naive timestamp {s!r}")
    return t.astimezone(UTC)


def _trim(rows, fields):
    return [{k: r.get(k) for k in fields} for r in rows]


def normalise_session(session_row, laps, stints, drivers):
    """Model-ready practice session (same shape as the frozen OpenF1 practice snapshot)."""
    key = session_row.get("session_key")
    for name, rows in (("laps", laps), ("stints", stints), ("drivers", drivers)):
        if not isinstance(rows, list):
            raise SourceError(f"session {key}: {name} payload is not a list")
        bad = {r.get("session_key") for r in rows if r.get("session_key") not in (None, key)}
        if bad:
            raise SourceError(f"session {key}: {name} rows belong to other sessions {sorted(bad)}")
    s = {k: session_row.get(k) for k in SESSION_FIELDS}
    s["laps"] = _trim(laps, LAP_FIELDS)
    s["stints"] = _trim(stints, STINT_FIELDS)
    s["drivers"] = _trim(drivers, DRIVER_FIELDS)
    return s


# --------------------------------------------------------------------------- entry list
def validate_entry_list(el):
    """Raise SourceError unless ``el`` is a well-formed weekend_entry_list_v1 record."""
    if el.get("schema") != ENTRY_LIST_SCHEMA:
        raise SourceError(f"entry list schema {el.get('schema')!r} != {ENTRY_LIST_SCHEMA}")
    src = el.get("source") or {}
    if src.get("kind") not in ENTRY_SOURCES:
        raise SourceError(f"entry list source kind {src.get('kind')!r} not in {ENTRY_SOURCES}")
    if src["kind"] == "FIA_ENTRY_LIST_DOCUMENT":
        for k in ("url", "document_sha256", "published_utc"):
            if not src.get(k):
                raise SourceError(f"FIA entry list must name source.{k}")
        if not el.get("captured_utc"):
            raise SourceError("FIA entry list must carry captured_utc")
    entries = el.get("entries") or []
    if not entries:
        raise SourceError("empty entry list")
    nums = [e.get("car_number") for e in entries]
    if any(not isinstance(n, int) or n <= 0 for n in nums):
        raise SourceError("entry list car_number missing or not a positive int")
    if len(set(nums)) != len(nums):
        raise SourceError("duplicate car number in entry list")
    ids = [e.get("driver_id") for e in entries]
    if any(not i for i in ids):
        raise SourceError("entry list driver_id missing (map every entry before the freeze)")
    if len(set(ids)) != len(ids):
        raise SourceError("duplicate driver_id in entry list")
    if any(not e.get("constructor_id") for e in entries):
        raise SourceError("entry list constructor_id missing")
    return el


def load_entry_list_file(path):
    with open(path, "rb") as f:
        raw = f.read()
    return validate_entry_list(json.loads(raw)), sha256_bytes(raw)


def entry_list_proxy_2026(event, meeting_key):
    """Q5 stand-in for 2026: race entrants (incl. DNS) from the result file, tagged as a proxy.

    Only identity fields are copied. No grid, position or status leaves the
    result file, so the forecast cannot see the outcome through this path.
    """
    if event.season != 2026:
        raise SourceError("the result-entrant proxy is allowed for 2026 only (Q5); 2027 needs the FIA entry list")
    el = {"schema": ENTRY_LIST_SCHEMA, "season": event.season, "round": event.round, "meeting_key": meeting_key,
          "source": {"kind": "PROXY_RESULT_ENTRANTS_2026", "decision": "DR-2026-12-19-REPLAY-Q5",
                     "note": "no FIA entry list retained for 2026; identity fields only"},
          "captured_utc": None,
          "entries": sorted(({"car_number": x.number, "driver_id": x.driver, "constructor_id": x.constructor}
                             for x in event.entrants), key=lambda e: e["car_number"])}
    return validate_entry_list(el)


# --------------------------------------------------------------------------- practice: 2026 bot captures
def _git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args], text=True)


class SdpHistoryPracticeSource:
    """Practice captures the 2026 bot committed under history/session_data_processor.

    For each snapshot of a session: ``capture_utc`` is the snapshot folder time
    (when the bot fetched), ``durable_utc`` is the committer time of the commit
    that first added its laps file (when the bytes reached GitHub). Admission
    uses ``durable_utc``, the later and more conservative of the two. Both are
    claims made by the bot's own commit, not independent timestamps, so the
    run stays RETROSPECTIVE_RECONSTRUCTION.
    """
    name = "sdp_history_2026"

    def __init__(self, repo, event_dir):
        self.repo = repo
        self.rel = os.path.join("history", "session_data_processor", event_dir)
        self.root = os.path.join(repo, self.rel)
        if not os.path.isdir(self.root):
            raise SourceError(f"no bot captures for {event_dir}")

    def snapshots(self, session_key):
        out = []
        for ts in sorted(os.listdir(self.root)):
            if not SNAP_DIR.match(ts):
                continue
            for d in os.listdir(os.path.join(self.root, ts)):
                if d.endswith(f"_{session_key}"):
                    out.append((ts, d))
        return out

    def _durable(self, rel_path):
        log = _git(self.repo, "log", "--diff-filter=A", "--format=%H %cI", "--", rel_path).strip().splitlines()
        if not log:
            raise SourceError(f"{rel_path}: not in git history (no durable time)")
        sha, when = log[-1].split(" ", 1)
        return sha, parse_utc(when)

    def capture(self, session_key, not_after):
        """Latest snapshot of ``session_key`` that became durable strictly before ``not_after``.

        Returns None when there is no such snapshot (the session then counts as not captured).
        """
        best = None
        for ts, d in self.snapshots(session_key):
            raw_rel = os.path.join(self.rel, ts, d, "raw")
            commit, durable = self._durable(os.path.join(raw_rel, "openf1_laps.json"))
            if durable >= not_after:
                continue
            if best is None or durable > best[2]:
                best = (ts, d, durable, commit, raw_rel)
        if best is None:
            return None
        ts, d, durable, commit, raw_rel = best
        raw, files = {}, {}
        for ep in ENDPOINTS:
            rel = os.path.join(raw_rel, f"openf1_{ep}.json")
            with open(os.path.join(self.repo, rel), "rb") as f:
                b = f.read()
            raw[ep] = b
            blob = _git(self.repo, "rev-parse", f"{commit}:{rel}").strip()
            if blob != _git(self.repo, "hash-object", os.path.join(self.repo, rel)).strip():
                raise SourceError(f"{rel}: working-tree bytes differ from the first-added commit {commit[:10]}")
            files[ep] = {"path": rel, "sha256": sha256_bytes(b), "bytes": len(b), "git_blob": blob}
        rows = {ep: json.loads(raw[ep]) for ep in ENDPOINTS}
        if len(rows["sessions"]) != 1 or rows["sessions"][0].get("session_key") != session_key:
            raise SourceError(f"{raw_rel}: sessions payload does not name exactly session {session_key}")
        session = normalise_session(rows["sessions"][0], rows["laps"], rows["stints"], rows["drivers"])
        cap = dt.datetime.strptime(ts, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        return {"source": self.name, "session_key": session_key, "capture_utc": iso(cap), "durable_utc": iso(durable),
                "capture_time_evidence": "bot snapshot folder time + committer time of first-adding commit (bot's own claim)",
                "first_commit": commit, "raw_files": files, "raw_bytes": raw, "session": session}


# --------------------------------------------------------------------------- practice: OpenF1 REST (2027 path)
def http_get_bytes(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "f1-weekend-pipeline/1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


class OpenF1RestPracticeSource:
    """Direct OpenF1 REST capture of one practice session (sessions, laps, stints, drivers).

    ``fetch`` is injectable so tests never touch the network. ``clock`` gives
    the capture time. A capture is taken once per call and never edited.
    """
    name = "openf1_rest"

    def __init__(self, fetch=http_get_bytes, clock=lambda: dt.datetime.now(UTC), pause_s=2.2, retries=4):
        self.fetch, self.clock, self.pause_s, self.retries = fetch, clock, pause_s, retries

    def _get(self, url):
        err = None
        for attempt in range(self.retries):
            try:
                b = self.fetch(url)
                if self.pause_s:
                    time.sleep(self.pause_s)
                return b
            except Exception as e:  # noqa: BLE001
                err = e
                if self.pause_s:
                    time.sleep(self.pause_s * 3 * (attempt + 1))
        raise SourceError(f"{url}: {err}")

    def capture(self, session_key, not_after=None):
        started = self.clock()
        raw, files = {}, {}
        for ep in ENDPOINTS:
            url = f"{OPENF1}/{ep}?session_key={int(session_key)}"
            b = self._get(url)
            raw[ep] = b
            files[ep] = {"url": url, "sha256": sha256_bytes(b), "bytes": len(b)}
        done = self.clock()
        if not_after is not None and done >= not_after:
            return None  # finished at/after the input cutoff: never admitted
        rows = {}
        for ep in ENDPOINTS:
            try:
                rows[ep] = json.loads(raw[ep])
            except ValueError as e:
                raise SourceError(f"session {session_key}: {ep} is not JSON ({e})") from e
        if not isinstance(rows["sessions"], list) or len(rows["sessions"]) != 1 \
                or rows["sessions"][0].get("session_key") != session_key:
            raise SourceError(f"sessions payload does not name exactly session {session_key}")
        session = normalise_session(rows["sessions"][0], rows["laps"], rows["stints"], rows["drivers"])
        return {"source": self.name, "session_key": session_key, "capture_utc": iso(started), "durable_utc": iso(done),
                "capture_time_evidence": "clock of the capturing process (start and end of the fetch)",
                "first_commit": None, "raw_files": files, "raw_bytes": raw, "session": session}
