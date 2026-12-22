"""B05: leakage firewall, R1-11 working view, and sealed one-shot custody prototype.

Fail-closed rule: 2026 rounds 12-23 may not reach fitting, selection,
retrieval, hypothesis generation, feedback or scoring. The REPLAY RUN never
opens the mixed original files (results_2026.json, qualifying_2026.json,
openf1_practice_2026.json). It reads a derived R1-11 WORKING VIEW instead:
  * built once by build_dev_view(), which DOES open the mixed originals to
    filter them by round/meeting identity (correction, R416-4: the earlier
    wording "never opened" was true of the replay run only, not of the view
    build); the builder never prints, scores or summarises any value,
  * hash-bound to the original files (lineage in the view manifest),
  * the originals are left untouched in data/model_2027/snapshots/.

DevViewSnapshot is a drop-in for model2027_data_v1.Snapshot that serves the
view files and, deny-by-default, REFUSES every original file for season 2026
or later (results, qualifying, standings or any future aggregate) unless it is
allow-listed pre-season metadata (schedule_2026.json).

The one-shot claim here is a SYNTHETIC-ONLY prototype of the custody design in
docs/replay_2026/SEALED_ONE_SHOT_CUSTODY_DESIGN_v1.md. It refuses any real
sealed 2026 round. Executing the sealed diagnostic stays HOLD pending a
reviewed design and Matt's explicit approval.
"""
import ast
import json
import os
import re

from replay_common_v1 import (DEV_SEASON, IntegrityError, SealedDataError, canonical_bytes, is_sealed,
                              load_manifested_dir, sha256_bytes, write_manifest)
from model2027_data_v1 import Snapshot, SnapshotIntegrityError

VIEW_SCHEMA = "replay2026_dev_view_v1"
# Original files that mix sealed and development rounds (aggregate files).
MIXED_JOLPICA_FILES = (f"results_{DEV_SEASON}.json", f"qualifying_{DEV_SEASON}.json")
MIXED_PRACTICE_FILE = f"openf1_practice_{DEV_SEASON}.json"
# R416-4 deny-by-default: any original file for season >= DEV_SEASON is refused
# unless it is served from the dev view, or is pre-season metadata named here.
CURRENT_SEASON_METADATA_ALLOWED = frozenset({f"schedule_{DEV_SEASON}.json"})
_SEASON_FILE = re.compile(r"_(\d{4})\.json$")
# Pinned sha256 of the original practice snapshot the committed view was cut from
# (data/model_2027/snapshots/openf1_practice_2026-12-17/OPENF1_MANIFEST.json).
PINNED_PRACTICE_SOURCE_SHA256 = "b90154dc8d8c2f858e1ad0eb3158db05ea5331ca01df0493074e3d3a4d27370f"
PRACTICE_VIEW_FILE = f"openf1_practice_{DEV_SEASON}_dev_r1-11.json"


class Firewall:
    """Single checkpoint for every access by event identity."""

    def __init__(self, meeting_to_round):
        self.meeting_to_round = dict(meeting_to_round)
        self.log = []

    def guard(self, season, rnd, purpose):
        if is_sealed(season, rnd):
            self.log.append({"season": season, "round": rnd, "purpose": purpose, "allowed": False})
            raise SealedDataError(f"firewall: sealed {season} R{rnd} refused for {purpose}")
        self.log.append({"season": season, "round": rnd, "purpose": purpose, "allowed": True})

    def guard_meeting(self, meeting_key, purpose, season=DEV_SEASON):
        rnd = self.meeting_to_round.get(meeting_key)
        if rnd is None:
            raise SealedDataError(f"firewall: meeting {meeting_key} has no verified round identity ({purpose}); refused")
        self.guard(season, rnd, purpose)
        return rnd

    def guard_events(self, events, purpose):
        for e in events:
            self.guard(e.season, e.round, purpose)
        return events

    def guard_feature_window(self, keys, purpose):
        """keys: iterable of (season, round) that a feature window used."""
        for s, r in keys:
            self.guard(s, r, purpose)


def build_dev_view(jolpica_dir, practice_dir, out_dir, meeting_to_round, dev_rounds):
    """Write the R1-11 working view (out_dir/jolpica, out_dir/openf1_practice).

    Filters by identity only. Returns (jolpica_manifest, practice_manifest).
    """
    if os.path.exists(out_dir) and os.listdir(out_dir):
        raise IntegrityError(f"{out_dir} exists and is not empty: views are immutable, write a new dated view")
    jdir, pdir = os.path.join(out_dir, "jolpica"), os.path.join(out_dir, "openf1_practice")
    os.makedirs(jdir)
    os.makedirs(pdir)
    snap = Snapshot(jolpica_dir)
    lineage = {}
    for name in MIXED_JOLPICA_FILES:
        rows = snap.load(name)  # hash-checked against the original manifest
        keep = [r for r in rows if int(r["round"]) in dev_rounds and not is_sealed(DEV_SEASON, int(r["round"]))]
        out_name = name.replace(".json", "_dev_r1-11.json")
        with open(os.path.join(jdir, out_name), "wb") as f:
            f.write(canonical_bytes(keep))
        lineage[out_name] = {"source_file": name, "source_sha256": snap.manifest["files"][name]["sha256"],
                             "rounds_kept": sorted(int(r["round"]) for r in keep), "filter": "round in dev_rounds"}
    jm = write_manifest(jdir, extra={"schema": VIEW_SCHEMA, "dev_rounds": sorted(dev_rounds), "lineage": lineage,
                                     "note": "derived working view; originals preserved unchanged"})
    praw, _ = load_manifested_dir(practice_dir, "OPENF1_MANIFEST.json")
    pobj = json.loads(praw[MIXED_PRACTICE_FILE])
    keep = []
    for s in pobj["sessions"]:
        rnd = meeting_to_round.get(s["meeting_key"])
        if rnd is not None and rnd in dev_rounds and not is_sealed(DEV_SEASON, rnd):
            keep.append(s)
    with open(os.path.join(pdir, PRACTICE_VIEW_FILE), "wb") as f:
        f.write(canonical_bytes({"sessions": keep, "year": pobj.get("year")}))
    pm = write_manifest(pdir, name="OPENF1_MANIFEST.json", extra={
        "schema": VIEW_SCHEMA, "dev_rounds": sorted(dev_rounds),
        "lineage": {PRACTICE_VIEW_FILE: {"source_file": MIXED_PRACTICE_FILE,
                                         "source_sha256": sha256_bytes(praw[MIXED_PRACTICE_FILE]),
                                         "meetings_kept": sorted({s["meeting_key"] for s in keep}),
                                         "filter": "meeting_key -> round (verified crosswalk) in dev_rounds"}}})
    return jm, pm


def load_practice_view(view_dir, pinned_source_sha256=PINNED_PRACTICE_SOURCE_SHA256):
    """Hash-checked practice sessions of the view (never the mixed original).

    The view's lineage must name the pinned original hash, so a view cut from
    any other practice snapshot is refused (the original itself is not opened).
    """
    pdir = os.path.join(view_dir, "openf1_practice")
    files, msha = load_manifested_dir(pdir, "OPENF1_MANIFEST.json")
    with open(os.path.join(pdir, "OPENF1_MANIFEST.json")) as f:
        lin = (json.load(f).get("lineage") or {}).get(PRACTICE_VIEW_FILE) or {}
    if lin.get("source_file") != MIXED_PRACTICE_FILE or lin.get("source_sha256") != pinned_source_sha256:
        raise IntegrityError(f"practice view lineage {lin.get('source_file')}:{lin.get('source_sha256')} "
                             f"!= pinned {MIXED_PRACTICE_FILE}:{pinned_source_sha256}")
    return json.loads(files[PRACTICE_VIEW_FILE])["sessions"], msha


class DevViewSnapshot(Snapshot):
    """Snapshot that serves 2026 data only from the R1-11 view and refuses the mixed originals."""

    def __init__(self, jolpica_dir, view_dir):
        super().__init__(jolpica_dir)
        self.view_dir = view_dir
        self.view_files, self.view_manifest_sha256 = load_manifested_dir(view_dir)
        with open(os.path.join(view_dir, "MANIFEST.json")) as f:
            vm = json.load(f)
        for name, lin in vm["lineage"].items():
            src = lin["source_file"]
            if src not in self.manifest["files"] or self.manifest["files"][src]["sha256"] != lin["source_sha256"]:
                raise IntegrityError(f"view {name} was built from a different or unknown {src}")
        self.manifest_sha256 = sha256_bytes((self.manifest_sha256 + self.view_manifest_sha256).encode())

    def load(self, name):
        if name in MIXED_JOLPICA_FILES:
            view_name = name.replace(".json", "_dev_r1-11.json")
            if view_name not in self.view_files:
                raise SealedDataError(f"{name} mixes sealed rounds and no dev view is present")
            if view_name not in self._cache:
                self._cache[view_name] = json.loads(self.view_files[view_name])
            return self._cache[view_name]
        m = _SEASON_FILE.search(name)
        if (m is None or int(m.group(1)) >= DEV_SEASON) and name not in CURRENT_SEASON_METADATA_ALLOWED:
            raise SealedDataError(f"{name}: current-season (or undated) original refused by default; "
                                  "only the dev view or allow-listed pre-season metadata may be read")
        return super().load(name)


def scan_for_tokens(obj, tokens):
    """Return the tokens found anywhere in a JSON-able object (canary detector)."""
    text = json.dumps(obj, sort_keys=True, default=str)
    return sorted(t for t in tokens if t in text)


# ------------------------------------------------------------ static trace
IO_CALLS = {"open", "load", "loads", "listdir", "walk", "read", "urlopen", "get", "post", "request", "check_output", "run"}
NET_MODULES = {"urllib", "urllib.request", "requests", "http", "http.client", "socket", "httpx", "aiohttp"}


def trace_loaders(paths):
    """AST trace of every I/O-looking call and network import in the given python files."""
    out = []
    for p in sorted(paths):
        with open(p, encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=p)
        rel = os.path.relpath(p)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                for m in mods:
                    if m in NET_MODULES or m.split(".")[0] in {"requests", "httpx", "aiohttp"}:
                        out.append({"file": rel, "line": node.lineno, "kind": "network_import", "name": m})
            elif isinstance(node, ast.Call):
                fn = node.func
                name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else None)
                if name in IO_CALLS:
                    out.append({"file": rel, "line": node.lineno, "kind": "io_call", "name": name})
    return out


# ------------------------------------------------- one-shot claim prototype
class OneShotClaimError(RuntimeError):
    pass


APPROVAL_SCHEMA = "replay2026_one_shot_approval_v1"
APPROVAL_KEYS = frozenset({"schema", "approval_id", "claim_id", "synthetic", "targets", "approved_input_sha256",
                           "approved_code_sha256"})
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def _check_hash_map(m, what):
    if not isinstance(m, dict) or not m:
        raise OneShotClaimError(f"{what}: must be a nonempty {{artifact: sha256}} map")
    for k, v in m.items():
        if not isinstance(k, str) or not k.strip():
            raise OneShotClaimError(f"{what}: artifact name {k!r} invalid")
        if not isinstance(v, str) or not _HEX64.match(v):
            raise OneShotClaimError(f"{what}: {k} digest is not 64 lowercase hex")


def _canonical_targets(targets, what):
    if not isinstance(targets, list) or not targets:
        raise OneShotClaimError(f"{what}: targets must be a nonempty list of [season, round]")
    out = []
    for t in targets:
        if (not isinstance(t, (list, tuple)) or len(t) != 2
                or any(isinstance(x, bool) or not isinstance(x, int) for x in t) or t[1] < 1):
            raise OneShotClaimError(f"{what}: target {t!r} is not [season:int, round:int>=1]")
        out.append((int(t[0]), int(t[1])))
    if len(set(out)) != len(out):
        raise OneShotClaimError(f"{what}: duplicate targets")
    return sorted(out)


def validate_approval(approval):
    """R416-4: exact approval schema; returns the canonical approval or raises."""
    if not isinstance(approval, dict):
        raise OneShotClaimError("approval must be an object")
    keys = set(approval)
    if keys != APPROVAL_KEYS:
        raise OneShotClaimError(f"approval keys differ from schema: missing {sorted(APPROVAL_KEYS - keys)}, "
                                f"extra {sorted(keys - APPROVAL_KEYS)}")
    if approval["schema"] != APPROVAL_SCHEMA:
        raise OneShotClaimError(f"approval schema {approval['schema']!r} != {APPROVAL_SCHEMA}")
    for k in ("approval_id", "claim_id"):
        if not isinstance(approval[k], str) or not _ID.match(approval[k]):
            raise OneShotClaimError(f"approval {k} {approval[k]!r} invalid (nonempty [A-Za-z0-9_.-], <= 64)")
    if approval["synthetic"] is not True:
        raise OneShotClaimError("prototype runs on synthetic inputs only; sealed diagnostic is HOLD")
    targets = _canonical_targets(approval["targets"], "approval")
    for key in targets:
        if is_sealed(*key):
            raise OneShotClaimError(f"real sealed target {key} refused: diagnostic execution is HOLD")
    _check_hash_map(approval["approved_input_sha256"], "approval inputs")
    if not isinstance(approval["approved_code_sha256"], str) or not _HEX64.match(approval["approved_code_sha256"]):
        raise OneShotClaimError("approval code digest is not 64 lowercase hex")
    return dict(approval, targets=[list(t) for t in targets])


class OneShotClaim:
    """SYNTHETIC-ONLY prototype: atomic single-use claim bound to an exact approval.

    The approval must match APPROVAL_KEYS exactly (nonempty 64-hex digests, a
    nonempty canonical target list, unique approval and claim identities). A
    claim consumes the AUTHORIZATION (approval_id), not just the claim id, so a
    second claim id under the same approval is refused, and a claim id cannot be
    reused under another approval. Local O_EXCL create is atomic within one
    filesystem only; the design doc explains why real custody needs a
    cross-workspace atomic primitive.
    """

    def __init__(self, claim_dir, approval):
        self.claim_dir = claim_dir
        self.approval = validate_approval(approval)
        self.approval_sha256 = sha256_bytes(canonical_bytes(self.approval))

    def _auth_path(self):
        return os.path.join(self.claim_dir, f"AUTH_{sha256_bytes(self.approval['approval_id'].encode())}.json")

    def _path(self):
        return os.path.join(self.claim_dir, f"CLAIM_{self.approval['claim_id']}.json")

    def _excl_write(self, path, body, err):
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
        except FileExistsError:
            raise OneShotClaimError(err) from None
        with os.fdopen(fd, "wb") as f:
            f.write(body)

    def claim(self, input_sha256, code_sha256, targets):
        _check_hash_map(input_sha256, "attempted inputs")
        if not isinstance(code_sha256, str) or not _HEX64.match(code_sha256):
            raise OneShotClaimError("attempted code digest is not 64 lowercase hex")
        if [list(t) for t in _canonical_targets(list(targets) if isinstance(targets, (list, tuple)) else targets,
                                                "attempt")] != self.approval["targets"]:
            raise OneShotClaimError("attempted targets differ from the approved targets")
        if input_sha256 != self.approval["approved_input_sha256"]:
            raise OneShotClaimError("input hashes differ from the approved set")
        if code_sha256 != self.approval["approved_code_sha256"]:
            raise OneShotClaimError("code hash differs from the approved code")
        os.makedirs(self.claim_dir, exist_ok=True)
        body = canonical_bytes({"approval_id": self.approval["approval_id"], "claim_id": self.approval["claim_id"],
                                "targets": self.approval["targets"], "input_sha256": input_sha256,
                                "code_sha256": code_sha256, "approval_sha256": self.approval_sha256})
        # Authorization first: one approval -> at most one claim, whatever the claim id.
        self._excl_write(self._auth_path(), body, "authorization already consumed: no second claim, no re-runs")
        self._excl_write(self._path(), body, "claim id already used under another authorization")
        return sha256_bytes(body)

    def write_output(self, name, payload):
        if not os.path.exists(self._path()) or not os.path.exists(self._auth_path()):
            raise OneShotClaimError("no claim: refusing to write outputs")
        with open(self._path(), "rb") as f:
            if json.loads(f.read()).get("approval_sha256") != self.approval_sha256:
                raise OneShotClaimError("claim belongs to a different approval: refusing to write outputs")
        if not isinstance(name, str) or not _ID.match(name):
            raise OneShotClaimError(f"output name {name!r} invalid")
        p = os.path.join(self.claim_dir, f"OUT_{self.approval['claim_id']}_{name}.json")
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
        with os.fdopen(fd, "wb") as f:
            f.write(canonical_bytes(payload))
        return p


__all__ = ["Firewall", "build_dev_view", "DevViewSnapshot", "scan_for_tokens", "trace_loaders", "OneShotClaim",
           "OneShotClaimError", "validate_approval", "SnapshotIntegrityError", "PRACTICE_VIEW_FILE", "load_practice_view"]
