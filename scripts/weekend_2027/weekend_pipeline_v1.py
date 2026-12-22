#!/usr/bin/env python3
"""One race weekend, end to end: entry list -> practice capture -> D2 gate -> freeze -> forecast -> lock.

EXPERIMENTAL_OFFLINE_NOT_PROMOTED. Built on the PR 416 replay bench (D2 gate,
crosswalk, firewall, scorecard store, scoring contract) and the PR 393 models.
Nothing here is scheduled, dispatched, or wired to a workflow. Mode
``live_2027`` is refused until Matt decides to switch the lock path on.

Rules applied (all already decided):
  * D2 lock (DR-2026-12-18-LOCK-D2 option 1): publish deadline = earliest of
    Q / SQ start and every fantasy-deadline candidate, minus 30 min; practice
    data only (FP1-3; FP1 on sprint weekends); not ready = MISSED, never late.
  * Q1: inputs must END by the input cutoff = deadline - 30 min.
  * Q2: a session whose real end is not proven is not admitted -> MISSED.
  * Q5: 2026 uses the result-entrant proxy; from 2027 the FIA entry list must
    be captured before FP1 starts, else MISSED.
  * Grids are never derived from qualifying, and no grid enters this gate.

Capture rules added by this pipeline (conservative, offline):
  * C1 a capture counts only if it became durable strictly before the input cutoff;
  * C2 a capture must start at or after the session's scheduled end, and after
    the last lap it contains, so a mid-session pull can never pass as complete;
  * the forecast event carries identity fields only (car number, driver,
    constructor from the entry list): grid, position and status of the current
    race are not present in the object the models see.

Usage:
  python scripts/weekend_2027/weekend_pipeline_v1.py run --season 2026 --round 10 --out DIR [--sims 10000]
  python scripts/weekend_2027/weekend_pipeline_v1.py score --out DIR     # after the race (dev rounds only)
"""
import argparse
import copy
import math
import datetime as dt
import json
import os
import platform
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "scripts", "replay_2026"))

import replay_common_v1 as rc  # noqa: E402
import crosswalk_v1 as cx  # noqa: E402
import d2_gate_v1 as d2  # noqa: E402
import firewall_v1 as fw  # noqa: E402
import scoring_contract_v1 as sc  # noqa: E402
import run_replay_2026_v1 as rr  # noqa: E402
from scorecard_store_v1 import ScorecardStore  # noqa: E402

import baseline_2027_grid_v1 as base  # noqa: E402
import challenger_2027_v1 as ch  # noqa: E402
import replay_2027_v1 as rp  # noqa: E402
import weekend_sources_v1 as src  # noqa: E402

PIPELINE_ID = "weekend_pipeline_v1"
STATUS = rc.STATUS
MODES = ("replay_2026", "live_2027")
SCHEMA_RUN = "weekend_run_v1"
SCHEMA_FROZEN = "weekend_frozen_inputs_v1"
CAPTURE_SETTLE = dt.timedelta(0)  # C2 margin after the scheduled end; 0 = at or after the end
CODE_DIRS = ("scripts/weekend_2027", "scripts/replay_2026", "scripts/model_2027")


class LivePathNotEnabled(RuntimeError):
    """The live 2027 lock path is a CEO decision; this build refuses it."""


class OutcomeFieldError(AttributeError):
    """The forecast tried to read an outcome field of the race it is forecasting."""


class EntryListEntrant:
    """Identity-only entrant built from the entry list. Outcome fields raise."""
    __slots__ = ("driver", "constructor", "number")

    def __init__(self, e):
        self.driver, self.constructor, self.number = e["driver_id"], e["constructor_id"], int(e["car_number"])

    def __getattr__(self, name):  # only called for missing attributes
        raise OutcomeFieldError(f"forecast read outcome field {name!r} of the race being forecast")


class ForecastEvent:
    """The race being forecast, as known before qualifying: schedule plus entry list, no outcome."""

    def __init__(self, ev, entry_list):
        for k in ("season", "round", "name", "circuit", "sprint", "race_time", "quali_time", "quali_available_at"):
            setattr(self, k, getattr(ev, k))
        self.gate_times = dict(ev.gate_times)
        self.quali = {}
        self.entrants = [EntryListEntrant(e) for e in entry_list["entries"]]
        self.result_available_at = ev.result_available_at  # needed by availability filters; no result inside
        self.finisher_rank = {}

    @property
    def key(self):
        return (self.season, self.round)

    def gate_applicable(self, gate):
        return self.gate_times.get(gate) is not None


# --------------------------------------------------------------------------- helpers
def code_files():
    out = []
    for d in CODE_DIRS:
        p = os.path.join(REPO, d)
        out += [os.path.join(p, f) for f in sorted(os.listdir(p)) if f.endswith(".py")]
    return sorted(out)


def code_binding(config):
    files = {os.path.relpath(p, REPO): rc.sha256_file(p) for p in code_files()}
    return rc.sha256_bytes(rc.canonical_bytes({"files": files, "config": config})), files


def write_bytes(path, b):
    """Write once: O_EXCL create (no check-then-write race), fsync, 0444."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError as e:
        raise FileExistsError(f"{path}: weekend outputs are written once") from e
    with os.fdopen(fd, "wb") as f:
        f.write(b)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(path, 0o444)
    return rc.sha256_bytes(b)


def write_canonical(path, obj):
    return write_bytes(path, rc.canonical_bytes(obj))


def plan_weekend(cw_round):
    """Stage 1: timetable, publish deadline and input cutoff from the verified crosswalk (no data read)."""
    probe = d2.compute_gate(cw_round, [], {"status": "PENDING", "flags": []}, "probe")
    if probe["status"] in (d2.SEALED, d2.HOLD_ID):
        return {"status": probe["status"], "reasons": probe["reasons"], "timestamps": None}
    sessions = (cw_round.get("openf1") or {}).get("sessions", [])
    sprint = bool(cw_round["jolpica"]["sprint"])
    required = [s for s in sessions if s["session_name"] in d2.ALLOWED_PRACTICE[sprint]]
    fp1 = next((s for s in sessions if s["session_name"] == "Practice 1"), None)
    return {"status": "PLANNED", "reasons": [], "timestamps": probe["timestamps"], "sprint_weekend": sprint,
            "fp1_start_utc": fp1 and fp1["date_start"], "required_practice": required,
            "meeting_key": probe["meeting_key"], "opportunity_id": probe["opportunity_id"], "event": probe["event"]}


FIA_LISTS = os.path.join(REPO, "data", "weekend_2027", "fia_entry_lists")
REGISTRY = os.path.join(REPO, "data", "weekend_2027", "registry")


def fia_entry_list_2026(rnd, plan, events, pdf_name, cw_round):
    """Entry list from a frozen 2026 FIA document, mapped through the frozen Jolpica driver register.

    Raises fia.EntryListHold when the list cannot be confirmed (the caller turns that into MISSED).
    """
    import fia_entry_list_v1 as fia
    files, msha = rc.load_manifested_dir(os.path.join(FIA_LISTS, "2026"), "FIA_ENTRY_LISTS_MANIFEST.json")
    reg_files, reg_sha = rc.load_manifested_dir(REGISTRY, "REGISTRY_MANIFEST.json")
    with open(os.path.join(FIA_LISTS, "2026", "FIA_ENTRY_LISTS_MANIFEST.json")) as f:
        man = json.load(f)
    raw = files[pdf_name]
    parsed = fia.parse_entry_list(raw)
    with open(os.path.join(rr.INPUTS, "of2026.json")) as f:
        offsets = {s["meeting_key"]: s["gmt_offset"] for s in json.load(f)}
    pub = fia.published_utc(parsed["meta"], offsets[plan["meeting_key"]])
    register = fia.DriverRegister().add_jolpica_drivers(json.loads(reg_files["jolpica_drivers_2026.json"]),
                                                        "jolpica_drivers_2026.json (fetched 2026-12-22, identity only)")
    fp1 = src.parse_utc(plan["fp1_start_utc"])
    prior = frozenset(x.driver for e in events if e.season == 2026 and e.result_available_at < fp1 for x in e.entrants)
    source = {"kind": "FIA_ENTRY_LIST_DOCUMENT", "url": man["files"][pdf_name]["url"],
              "document_sha256": rc.sha256_bytes(raw), "published_utc": pub,
              "expected_document_sha256": man["files"][pdf_name]["sha256"],
              "captured_utc": man["fetched_utc"], "capture_class": man["capture_class"],
              "lists_manifest_sha256": msha, "register_manifest_sha256": reg_sha}
    return fia.map_entry_list(parsed, register, 2026, rnd, plan["meeting_key"], source, prior,
                              expected_heading=expected_event_heading(cw_round))


# Expected field per season (R418-2). 2026: the 11 constructors and 22 race entrants of every 2026
# entry list (FIA lists R2-R11 = race entrants). 2027 is not frozen yet: until it is set from an
# official source before the season, every 2027 list HOLDs. Exceptions must be added here by name.
SEASON_FIELD = {
    2026: {"constructors": ("alpine", "aston_martin", "audi", "cadillac", "ferrari", "haas", "mclaren", "mercedes",
                            "rb", "red_bull", "williams"), "cars_per_team": 2,
           "basis": "2026 FIA entry lists R2-R11 and Jolpica 2026 constructors", "exceptions": ()},
    2027: None,
}


def expected_event_heading(cw_round):
    """Normalised FIA heading for the round, e.g. '2026BELGIANGRANDPRIX' (letters and digits only)."""
    import fia_entry_list_v1 as fia
    name = cw_round["jolpica"]["race_name"]
    return fia.norm_heading(f"{cw_round['season']} {fia.EVENT_ALIASES.get(name, name)}")


def entry_list_identity(entry_list, plan, cw_round):
    """Event identity, fingerprint and expected field of any entry list, whatever its source (R418-2)."""
    probs = []
    try:
        src.validate_entry_list(entry_list)
    except src.SourceError as e:
        return [f"malformed: {e}"]
    for k, want in (("season", cw_round["season"]), ("round", cw_round["round"]), ("meeting_key", plan["meeting_key"])):
        if entry_list.get(k) != want:
            probs.append(f"entry list {k} {entry_list.get(k)!r} != planned {want!r}")
    field = SEASON_FIELD.get(cw_round["season"])
    if field is None:
        probs.append(f"no frozen field expectation for season {cw_round['season']} (set it from an official source first)")
    else:
        teams = {}
        for e in entry_list["entries"]:
            teams.setdefault(e["constructor_id"], []).append(e["driver_id"])
        want = set(field["constructors"])
        if set(teams) != want:
            probs.append(f"constructors {sorted(set(teams) ^ want)} differ from the {cw_round['season']} field")
        odd = {t: v for t, v in teams.items() if len(v) != field["cars_per_team"]}
        if odd:
            probs.append(f"teams without exactly {field['cars_per_team']} entrants: {odd}")
        n = len(want) * field["cars_per_team"]
        if len(entry_list["entries"]) != n:
            probs.append(f"{len(entry_list['entries'])} entrants, expected {n}")
    s = entry_list["source"]
    if s["kind"] == "FIA_ENTRY_LIST_DOCUMENT":
        import fia_entry_list_v1 as fia
        meta = entry_list.get("fia_meta") or {}
        if meta.get("heading_norm") != expected_event_heading(cw_round):
            probs.append(f"FIA document heading {meta.get('heading_norm')!r} is not {expected_event_heading(cw_round)!r}")
        if meta.get("title_norm") != "ENTRYLIST":
            probs.append(f"FIA document title {meta.get('title_norm')!r} is not Entry List")
        if not fia.LINK_PATH.match(urlpath(s.get("url"))):
            probs.append(f"FIA document url {s.get('url')!r} is not an FIA decision document")
        if s.get("expected_document_sha256") and s.get("expected_document_sha256") != s.get("document_sha256"):
            probs.append("FIA document digest differs from the frozen list manifest")
    return probs


def urlpath(u):
    import urllib.parse
    p = urllib.parse.urlparse(u or "")
    return p.path if p.scheme == "https" and p.netloc == "www.fia.com" else ""


def entry_list_check(mode, entry_list, plan, cw_round=None):
    """Stage 2 rule: identity of the list, then timing (2027: FIA list captured before FP1; 2026 proxy is tagged)."""
    probs = entry_list_identity(entry_list, plan, cw_round) if cw_round is not None else []
    kind = entry_list["source"]["kind"]
    if mode == "replay_2026":
        if kind == "PROXY_RESULT_ENTRANTS_2026":
            return probs
        if kind != "FIA_ENTRY_LIST_DOCUMENT":
            return probs + [f"unknown entry list source {kind}"]
        # Retrospective fetch: the document's own publication time stands in for the capture time.
        pub, fp1 = src.parse_utc(entry_list["source"].get("published_utc")), src.parse_utc(plan.get("fp1_start_utc"))
        if pub is None or fp1 is None or pub >= fp1:
            probs.append(f"FIA entry list published {entry_list['source'].get('published_utc')} not before FP1 start {plan.get('fp1_start_utc')}")
        return probs
    if kind != "FIA_ENTRY_LIST_DOCUMENT":
        probs.append(f"entry list source {kind} is not the FIA document")
    cap = src.parse_utc(entry_list.get("captured_utc"))
    fp1 = src.parse_utc(plan.get("fp1_start_utc"))
    if cap is None or fp1 is None or cap >= fp1:
        probs.append(f"entry list captured {entry_list.get('captured_utc')} not before FP1 start {plan.get('fp1_start_utc')}")
    return probs


def capture_checks(cap, sched_row, cutoff, meeting_key):
    """C1/C2 and identity for one capture (R418-1). Returns a list of problems (empty = complete and in time).

    * identity: the captured session row is the planned session (key, meeting, name, scheduled start);
    * C1: capture start <= durable receipt < input cutoff (a receipt before the capture is impossible);
    * C2: capture start at or after the scheduled end, the provider's own date_end, and the last valid lap;
    * laps: every timed lap well formed and inside the session (lap_end_evidence), at least one.
    The end evidence is an observed last-lap proxy, never a certified session end.
    """
    probs = []
    sess = cap.get("session") or {}
    for k in ("session_key", "session_name"):
        if sess.get(k) != sched_row.get(k):
            probs.append(f"captured {k} {sess.get(k)!r} != planned {sched_row.get(k)!r} (identity)")
    try:
        same_start = src.parse_utc(sess.get("date_start")) == src.parse_utc(sched_row.get("date_start"))
    except src.SourceError:
        same_start = False
    if not same_start:
        probs.append(f"captured date_start {sess.get('date_start')!r} != planned {sched_row.get('date_start')!r} (identity)")
    if sess.get("meeting_key") != meeting_key:
        probs.append(f"captured meeting {sess.get('meeting_key')!r} != planned {meeting_key} (identity)")
    try:
        durable, start = src.parse_utc(cap.get("durable_utc")), src.parse_utc(cap.get("capture_utc"))
    except src.SourceError as e:
        return probs + [f"capture times malformed: {e}"]
    if start is None:
        probs.append("capture start time missing (C1)")
    if durable is None or durable >= cutoff:
        probs.append(f"capture durable {cap.get('durable_utc')} not before input cutoff {rc.iso(cutoff)} (C1)")
    if start is not None and durable is not None and durable < start:
        probs.append(f"durable receipt {cap['durable_utc']} before capture start {cap['capture_utc']}: impossible (C1)")
    sched_end, sched_start = src.parse_utc(sched_row["date_end"]), src.parse_utc(sched_row["date_start"])
    try:
        provider_end = src.parse_utc(sess.get("date_end")) or sched_end
    except src.SourceError:
        provider_end = sched_end
        probs.append(f"captured date_end {sess.get('date_end')!r} malformed")
    if start is None or start < max(sched_end, provider_end) + CAPTURE_SETTLE:
        probs.append(f"capture {cap.get('capture_utc')} started before scheduled end {sched_row['date_end']}: completeness not proven (C2)")
    end, lap_probs, _ = src.lap_end_evidence(sess, sched_start, start)
    probs += [f"{p} (C2)" for p in lap_probs]
    return probs


def practice_for_model(sessions, sha):
    p = ch.Practice.__new__(ch.Practice)
    p.manifest_sha256, p.files_sha256, p.sessions, p._cache = sha, {}, list(sessions), {}
    return p


def history():
    """Pinned history: Jolpica snapshot through the R1-11 working view (never the mixed originals)."""
    cw, cw_meta, m2r, inputs_sha = rr.load_crosswalk()
    firewall = fw.Firewall(m2r)
    snap = fw.DevViewSnapshot(rr.JOLPICA, os.path.join(rr.VIEW, "jolpica"))
    events = snap.events()
    firewall.guard_events([e for e in events if e.season == rc.DEV_SEASON], "event construction")
    return cw, m2r, inputs_sha, firewall, snap, events


def prior_weekends(cw, events, rnd, binding):
    """History the challenger learns from: earlier weekends of the season at their own D2 gate.

    Mirrors run_replay_2026_v1 exactly: each earlier development round is
    gated on the hash-bound R1-11 practice view; if it locks, its input cutoff
    becomes that event's lock_d2 gate time and its admitted sessions join the
    practice history. In 2027 the same history comes from the earlier
    weekends' own frozen captures. Nothing from round ``rnd`` or later is read.
    """
    sessions, view_sha = fw.load_practice_view(rr.VIEW)
    ev_by_round = {e.round: e for e in events if e.season == rc.DEV_SEASON}
    by_meeting, gate_times, hist_sessions, prior_numbers = {}, {}, [], set()
    for s in sessions:
        by_meeting.setdefault(s["meeting_key"], []).append(s)
    for r in sorted(x for x in cw if x < rnd):
        c, ev = cw[r], ev_by_round.get(r)
        if rc.is_sealed(rc.DEV_SEASON, r) or ev is None:
            continue
        ps = by_meeting.get((c.get("openf1") or {}).get("meeting_key"), [])
        pending = d2.compute_gate(c, ps, {"status": "PENDING", "flags": []}, binding)
        roster = cx.reconcile_roster(ev, d2.admitted_sessions(pending, ps), frozenset(prior_numbers))
        rec = d2.compute_gate(c, ps, roster, binding)
        if rec["status"] == d2.LOCKED:
            gate_times[r] = rec["timestamps"]["input_cutoff_utc"]
            hist_sessions += d2.admitted_sessions(rec, ps)
        prior_numbers |= {x.number for x in ev.entrants}
    return {"gate_times": gate_times, "sessions": hist_sessions, "practice_view_manifest_sha256": view_sha,
            "session_keys": sorted(s["session_key"] for s in hist_sessions)}


FROZEN_FILES = ("inputs/entry_list.json", "inputs/practice_sessions.json")


def verify_frozen(out_dir, frozen, history_expect):
    """Every frozen input re-read and checked before any model runs (R418-2).

    Returns {relpath: bytes}. Raises IntegrityError on a missing, extra or changed
    file, or when the history/selection/schedule digests or code binding loaded now
    differ from the ones bound at the freeze.
    """
    if set(frozen.get("files", {})) != set(FROZEN_FILES):
        raise rc.IntegrityError(f"frozen file set {sorted(frozen.get('files', {}))} != {list(FROZEN_FILES)}")
    blobs = {}
    for rel in FROZEN_FILES:
        with open(os.path.join(out_dir, rel), "rb") as f:
            b = f.read()
        if rc.sha256_bytes(b) != frozen["files"][rel]:
            raise rc.IntegrityError(f"{rel} does not match FROZEN_INPUTS")
        blobs[rel] = b
    for k, v in history_expect.items():
        have = frozen["history"].get(k) if k in frozen.get("history", {}) else frozen.get(k)
        if have != v:
            raise rc.IntegrityError(f"frozen {k} {str(have)[:16]} != loaded {str(v)[:16]}")
    return blobs


def forecast_from_frozen(out_dir, frozen, events, snap, layers, n_sims, prior, history_expect):
    """Stage 6: both models on the frozen inputs only. Deterministic (seeded), so a re-run gives the same bytes."""
    blobs = verify_frozen(out_dir, frozen, history_expect)
    el = json.loads(blobs["inputs/entry_list.json"])
    sessions = json.loads(blobs["inputs/practice_sessions.json"])["sessions"]
    season, rnd = frozen["season"], frozen["round"]
    if (el.get("season"), el.get("round")) != (season, rnd):
        raise rc.IntegrityError("frozen entry list names another event")
    ev = next(e for e in events if e.season == season and e.round == rnd)
    fev = ForecastEvent(ev, el)
    fev.gate_times[d2.GATE_ID] = rc.parse_utc(frozen["timestamps"]["input_cutoff_utc"])
    ph = frozen["practice_history"]
    if ph["session_keys"] != prior["session_keys"] or ph["gate_times"] != {str(k): v for k, v in prior["gate_times"].items()} \
            or ph["practice_view_manifest_sha256"] != prior["practice_view_manifest_sha256"]:
        raise rc.IntegrityError("practice history differs from FROZEN_INPUTS")
    hist = []
    for e in events:
        if (e.season, e.round) == (season, rnd):
            hist.append(fev)
        elif e.season == season and e.round in prior["gate_times"]:
            e2 = copy.copy(e)
            e2.gate_times = dict(e.gate_times, **{d2.GATE_ID: rc.parse_utc(prior["gate_times"][e.round])})
            hist.append(e2)
        else:
            hist.append(e)
    practice = practice_for_model(prior["sessions"] + sessions, frozen["files"]["inputs/practice_sessions.json"])
    fb = base.forecast(fev, d2.GATE_ID, hist, snap.final_standings, n_sims=n_sims)
    fcx = ch.forecast(fev, d2.GATE_ID, hist, snap.final_standings, layers, practice, n_sims=n_sims)
    return fev, fb, fcx


# --------------------------------------------------------------------------- the weekend
def run_weekend(season, rnd, out_dir, mode="replay_2026", n_sims=base.N_SIMS, practice_source=None, entry_list=None,
                fia_pdf=None):
    if mode == "live_2027":
        raise LivePathNotEnabled("live 2027 lock path is off: switching it on is Matt's decision (decision brief first)")
    if mode not in MODES:
        raise ValueError(mode)
    if os.path.exists(out_dir) and os.listdir(out_dir):
        raise SystemExit(f"{out_dir} exists and is not empty: weekend runs are never overwritten")
    os.makedirs(out_dir, exist_ok=True)
    t0, cpu0 = time.perf_counter(), time.process_time()
    stages = []

    def stage(name, status, **kw):
        stages.append(dict(stage=name, status=status, **kw))

    cw, m2r, inputs_sha, firewall, snap, events = history()
    if rnd not in cw:
        raise SystemExit(f"round {rnd} not in the {season} crosswalk")
    c = cw[rnd]
    layers, selection_sha = rr.challenger_layers()
    config = {"pipeline": PIPELINE_ID, "mode": mode, "gate": d2.GATE_ID, "rule": d2.RULE_ID, "decision": d2.DECISION_ID,
              "n_sims": n_sims, "baseline": base.MODEL_ID, "challenger": ch.MODEL_ID, "challenger_layers": layers,
              "capture_rules": ["C1 durable before input cutoff", "C2 capture starts at/after scheduled end and last lap"]}
    binding, code_hashes = code_binding(config)
    store = ScorecardStore(os.path.join(out_dir, "store"))

    # ---- stage 1: plan
    plan = plan_weekend(c)
    stage("plan", plan["status"], reasons=plan["reasons"], timestamps=plan["timestamps"])
    if plan["status"] != "PLANNED":
        rec = d2.compute_gate(c) if plan["status"] == d2.SEALED else d2.compute_gate(c, [], None, binding)
        sha = store.put_lock(rec)
        return finish(out_dir, store, stages, rec, config, binding, code_hashes, inputs_sha, selection_sha, t0, cpu0, sha)
    ts = plan["timestamps"]
    cutoff, deadline = rc.parse_utc(ts["input_cutoff_utc"]), rc.parse_utc(ts["publish_deadline_utc"])
    firewall.guard_meeting(plan["meeting_key"], "weekend capture")
    ev = next(e for e in events if e.season == season and e.round == rnd)

    # ---- stage 2: entry list
    el_hold = []
    proxy = src.entry_list_proxy_2026(ev, plan["meeting_key"]) if season == 2026 else None
    if entry_list is None and fia_pdf:
        import fia_entry_list_v1 as fia
        try:
            entry_list = fia_entry_list_2026(rnd, plan, events, fia_pdf, c)
        except fia.EntryListHold as e:
            el_hold = [f"FIA entry list HOLD: {e}"]
    if entry_list is None and not el_hold:
        entry_list = proxy
    if el_hold:
        stage("entry_list", "HOLD", problems=el_hold)
        rec = dict(d2.compute_gate(c, [], None, binding), pipeline=PIPELINE_ID)
        rec = dict(rec, status=d2.MISSED, reasons=list(rec["reasons"]) + el_hold)
        sha = store.put_lock(rec)
        stage("lock", rec["status"], sha256=sha)
        return finish(out_dir, store, stages, rec, config, binding, code_hashes, inputs_sha, selection_sha, t0, cpu0, sha)
    el_probs = entry_list_check(mode, entry_list, plan, c)
    if proxy is not None and entry_list is not proxy:
        a = {(e["car_number"], e["driver_id"], e["constructor_id"]) for e in entry_list["entries"]}
        b = {(e["car_number"], e["driver_id"], e["constructor_id"]) for e in proxy["entries"]}
        stage("entry_list_vs_proxy", "SAME" if a == b else "DIFFERENT",
              only_entry_list=sorted(a - b), only_proxy=sorted(b - a))
    el_sha = write_canonical(os.path.join(out_dir, "inputs", "entry_list.json"), entry_list)
    stage("entry_list", "OK" if not el_probs else "FAIL", source=entry_list["source"]["kind"], sha256=el_sha,
          n_entries=len(entry_list["entries"]), captured_utc=entry_list.get("captured_utc"),
          published_utc=entry_list["source"].get("published_utc"), new_to_model=entry_list.get("new_to_model"),
          problems=el_probs)

    # ---- stage 3: practice capture, one per required session
    if practice_source is None:
        practice_source = src.SdpHistoryPracticeSource(REPO, event_dir_for(plan["meeting_key"]))
    captures, cap_probs, cap_records = [], [], []
    for s in plan["required_practice"]:
        if s.get("is_cancelled"):
            continue
        cap = practice_source.capture(s["session_key"], cutoff)
        if cap is None:
            cap_probs.append(f"{s['session_name']}: no capture durable before input cutoff")
            stage(f"capture:{s['session_name']}", "MISSING", session_key=s["session_key"])
            continue
        probs = capture_checks(cap, s, cutoff, plan["meeting_key"])
        files = {}
        for ep, b in cap["raw_bytes"].items():
            rel = os.path.join("captures", str(s["session_key"]), f"openf1_{ep}.json")
            files[ep] = dict(cap["raw_files"][ep], archived_as=rel, archived_sha256=write_bytes(os.path.join(out_dir, rel), b))
        crec = {k: v for k, v in cap.items() if k not in ("raw_bytes", "session", "raw_files")}
        crec.update(raw_files=files, session_name=s["session_name"], scheduled_end_utc=s["date_end"],
                    observed_end_utc=rc.iso(src.lap_end_evidence(cap["session"], src.parse_utc(s["date_start"]),
                                                                 src.parse_utc(cap["capture_utc"]))[0]),
                    end_evidence="OBSERVED_LAST_VALID_LAP_PROXY (not a certified session end)",
                    n_laps=len(cap["session"]["laps"]), problems=probs,
                    normalised_sha256=rc.sha256_bytes(rc.canonical_bytes(cap["session"])))
        write_canonical(os.path.join(out_dir, "captures", str(s["session_key"]), "CAPTURE_RECORD.json"), crec)
        cap_records.append(crec)
        stage(f"capture:{s['session_name']}", "OK" if not probs else "FAIL", session_key=s["session_key"],
              capture_utc=cap["capture_utc"], durable_utc=cap["durable_utc"], problems=probs)
        if probs:
            cap_probs += [f"{s['session_name']}: {p}" for p in probs]
        else:
            captures.append(cap["session"])

    # ---- stage 4: D2 gate on the captured sessions (reuses B01 unchanged)
    fev = ForecastEvent(ev, entry_list)
    pending = d2.compute_gate(c, captures, {"status": "PENDING", "flags": []}, binding)
    adm = d2.admitted_sessions(pending, captures)
    roster = cx.reconcile_roster(fev, adm, frozenset()) if not el_probs else None
    rec = d2.compute_gate(c, captures, roster, binding)
    extra = [f"entry list: {p}" for p in el_probs] + [f"capture: {p}" for p in cap_probs]
    if extra:
        rec = dict(rec, status=d2.MISSED, reasons=list(rec["reasons"]) + extra)
    rec["pipeline"] = PIPELINE_ID
    rec["captures"] = cap_records
    rec["entry_list_sha256"] = el_sha
    stage("gate", rec["status"], reasons=rec["reasons"], admitted=rec.get("admitted_session_keys"))
    if rec["status"] != d2.LOCKED:
        sha = store.put_lock(rec)
        stage("lock", rec["status"], sha256=sha, note="not ready by the cutoff: MISSED, counted in the denominator, never late")
        return finish(out_dir, store, stages, rec, config, binding, code_hashes, inputs_sha, selection_sha, t0, cpu0, sha)
    d2.assert_inputs_before_cutoff(rec, [(f"capture {x['session_key']}", src.parse_utc(x["durable_utc"])) for x in cap_records]
                                   + [(f"session {r['session_key']}", rc.parse_utc(r["observed_end_utc"]))
                                      for r in rec["sessions"] if r.get("admitted")])

    # ---- stage 5: freeze (inputs written once, hashed, nothing read after this)
    admitted = d2.admitted_sessions(rec, captures)
    prior = prior_weekends(cw, events, rnd, binding)
    ps_sha = write_canonical(os.path.join(out_dir, "inputs", "practice_sessions.json"),
                             {"season": season, "round": rnd, "sessions": sorted(admitted, key=lambda s: s["date_start"])})
    frozen = {"schema": SCHEMA_FROZEN, "season": season, "round": rnd, "opportunity_id": rec["opportunity_id"],
              "timestamps": ts, "files": {"inputs/entry_list.json": el_sha, "inputs/practice_sessions.json": ps_sha},
              "captures": [{"session_key": x["session_key"], "normalised_sha256": x["normalised_sha256"],
                            "durable_utc": x["durable_utc"]} for x in cap_records],
              "history": {"schedule_inputs_manifest_sha256": inputs_sha, "jolpica_plus_view_sha256": snap.manifest_sha256,
                          "challenger_selection_v3_sha256": selection_sha},
              "practice_history": {"session_keys": prior["session_keys"],
                                   "gate_times": {str(k): v for k, v in prior["gate_times"].items()},
                                   "practice_view_manifest_sha256": prior["practice_view_manifest_sha256"],
                                   "note": "earlier weekends at their own D2 gate (hash-bound R1-11 view)"},
              "code_config_binding_sha256": binding, "freeze_clock_utc": ts["input_freeze_utc"],
              "clock": "SIMULATED (replay): the freeze is placed at the input cutoff"}
    frozen_sha = write_canonical(os.path.join(out_dir, "inputs", "FROZEN_INPUTS.json"), frozen)
    stage("freeze", "OK", sha256=frozen_sha, files=frozen["files"])

    # ---- stage 6: forecast from the frozen inputs only
    t_fc = time.perf_counter()
    fev, fb, fcx = forecast_from_frozen(out_dir, frozen, events, snap, layers, n_sims, prior,
                                        {"schedule_inputs_manifest_sha256": inputs_sha,
                                         "jolpica_plus_view_sha256": snap.manifest_sha256,
                                         "challenger_selection_v3_sha256": selection_sha,
                                         "code_config_binding_sha256": binding})
    compute_s = time.perf_counter() - t_fc
    for name, fc in (("baseline", fb), ("challenger", fcx)):
        lr = fc["params"]["latest_result_used_utc"]
        if lr is not None and lr >= cutoff:
            raise RuntimeError(f"leakage: {name} used a result available {lr}")
        firewall.guard_feature_window([tuple(k) for k in fc["params"]["train_events_dynamic"]], f"{name} fit history")
        firewall.guard_feature_window([tuple(k) for k in fc["params"].get("train_events_layers", [])], f"{name} layer fit")
    roster_ids = [x.driver for x in fev.entrants]
    problems = sorted(set(d2.check_entry_list(fb["order"], roster_ids) + d2.check_entry_list(fcx["order"], roster_ids)))
    rec = d2.apply_entry_list_check(rec, problems)
    if not problems:
        for fc in (fb, fcx):
            sc.assert_valid(fc["probs"], roster_ids)
        if fb["order"] != fcx["order"]:
            raise RuntimeError("baseline and challenger gate orders differ")
    stage("forecast", "OK" if not problems else "FAIL", compute_s=round(compute_s, 2), problems=problems)

    # ---- stage 7: lock (written once; computation must fit inside the 30-min freeze window)
    window_s = d2.INPUT_FREEZE_MARGIN.total_seconds()
    if compute_s >= window_s:
        rec = dict(rec, status=d2.MISSED, reasons=list(rec["reasons"]) + [f"computation {compute_s:.0f}s exceeds the freeze window"])
    if rec["status"] == d2.LOCKED:
        rec = dict(rec, forecasts={"baseline": rr.jsonable(fb), "challenger": rr.jsonable(fcx)},
                   common_inputs={"roster": roster_ids, "gate_order": fb["order"], "input_binding_sha256": binding},
                   frozen_inputs_sha256=frozen_sha,
                   weekend_clock={"clock": "SIMULATED", "freeze_utc": ts["input_freeze_utc"],
                                  "publish_deadline_utc": ts["publish_deadline_utc"],
                                  "processing_window_s": window_s,
                                  "rule": "lock must be written within the freeze window, i.e. by the publish deadline"})
    lock_sha = store.put_lock(rec)
    with open(os.path.join(store.root, "locks", f"{rec['opportunity_id']}.json"), "rb") as f:
        readback = rc.sha256_bytes(f.read())
    if readback != lock_sha:
        raise rc.IntegrityError("lock read-back digest differs from the written digest")
    stage("lock", rec["status"], sha256=lock_sha, readback_sha256=readback,
          simulated_lock_utc=src.iso(cutoff + dt.timedelta(seconds=math.ceil(compute_s))), publish_deadline_utc=rc.iso(deadline))
    return finish(out_dir, store, stages, rec, config, binding, code_hashes, inputs_sha, selection_sha, t0, cpu0, lock_sha)


def event_dir_for(meeting_key):
    root = os.path.join(REPO, "history", "session_data_processor")
    hits = [d for d in os.listdir(root) if d.startswith(f"2026_{meeting_key}_")]
    if len(hits) != 1:
        raise src.SourceError(f"meeting {meeting_key}: {len(hits)} bot capture folders")
    return hits[0]


def finish(out_dir, store, stages, rec, config, binding, code_hashes, inputs_sha, selection_sha, t0, cpu0, lock_sha):
    store.verify()
    manifest = {"schema": SCHEMA_RUN, "pipeline": PIPELINE_ID, "status": STATUS, "code_commit": rr.git_sha(),
                "code_files_sha256": code_hashes, "code_config_binding_sha256": binding, "config": config,
                "opportunity_id": rec["opportunity_id"], "final_status": rec["status"], "lock_sha256": lock_sha,
                "stages": stages, "evidence_class": rc.EVIDENCE_CLASS, "readiness_demonstrated": False,
                "inputs": {"schedule_inputs_manifest_sha256": inputs_sha, "challenger_selection_v3_sha256": selection_sha},
                "environment": {"python": sys.version.split()[0], "platform": platform.platform()},
                "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "profile": {"elapsed_s": round(time.perf_counter() - t0, 2), "cpu_s": round(time.process_time() - cpu0, 2)}}
    store.write_run_manifest(manifest)
    with open(os.path.join(out_dir, "WEEKEND_RUN.json"), "w") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
    return manifest


def score_weekend(out_dir):
    """After the race: join the locked forecast to the official classification (dev rounds only).

    Scores only after the independent verifier passes on the store and the lock (R418-3).
    """
    with open(os.path.join(out_dir, "WEEKEND_RUN.json")) as f:
        man = json.load(f)
    store = ScorecardStore(os.path.join(out_dir, "store"))
    lock = store.get_lock(man["opportunity_id"])
    if lock["status"] != d2.LOCKED:
        raise SystemExit(f"{lock['opportunity_id']} is {lock['status']}: stays in the denominator unscored")
    if lock["round"] not in rc.DEV_ROUNDS:
        raise rc.SealedDataError("scoring is allowed for development rounds only")
    import verify_weekend_v1 as vw
    rep = vw.verify(out_dir)
    if not rep["all_pass"] or not rep["locked"]:
        bad = [c["check"] for c in rep["checks"] if c["result"] != "PASS"]
        raise SystemExit(f"not scored: verification {'failed ' + str(bad) if bad else 'shows no lock'}")
    _, _, _, _, _, events = history()
    ev = next(e for e in events if e.season == lock["season"] and e.round == lock["round"])
    order = lock["common_inputs"]["gate_order"]
    fb, fcx = lock["forecasts"]["baseline"], lock["forecasts"]["challenger"]
    row = {"season": ev.season, "round": ev.round, "gate": d2.GATE_ID, "lock_sha256": man["lock_sha256"],
           "baseline": sc.score(fb["probs"], ev, order), "challenger": sc.score(fcx["probs"], ev, order),
           "floor_uniform": sc.score(rp.floor_uniform(order), ev, order),
           "floor_order": sc.score(rp.floor_order(order), ev, order),
           "label": "in-sample development round; not evidence of improvement"}
    store.put_score(lock["opportunity_id"], row)
    store.verify()
    return row


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--season", type=int, required=True)
    r.add_argument("--round", type=int, required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--sims", type=int, default=base.N_SIMS)
    r.add_argument("--mode", default="replay_2026", choices=MODES)
    r.add_argument("--fia-pdf", help="file name of a frozen FIA entry list under data/weekend_2027/fia_entry_lists/2026")
    s = sub.add_parser("score")
    s.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "run":
        if a.mode == "replay_2026" and a.season != rc.DEV_SEASON:
            raise SystemExit("replay_2026 mode is for the 2026 season")
        m = run_weekend(a.season, a.round, a.out, a.mode, a.sims, fia_pdf=a.fia_pdf)
        print(json.dumps({k: m[k] for k in ("opportunity_id", "final_status", "lock_sha256")}, indent=1))
        for st in m["stages"]:
            print(f"  {st['stage']:<22} {st['status']}")
    else:
        print(json.dumps(score_weekend(a.out), indent=1, default=str))


if __name__ == "__main__":
    main()
