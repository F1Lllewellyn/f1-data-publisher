"""Shared helpers for the offline 2026 replay (experimental, never live).

Everything in scripts/replay_2026/ is OFFLINE: it reads frozen, checksummed
inputs committed to the repo, makes no network calls, needs no secrets and
publishes nothing. Status: EXPERIMENTAL_OFFLINE_NOT_PROMOTED.

Sealed block: 2026 rounds 12-23 (DR-2026-12-17-011, amended diagnostic-only).
The sealed set is imported from scripts/model_2027/model2027_data_v1.py so the
two packages can never disagree about it.
"""
import datetime as dt
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "scripts", "model_2027"))

from model2027_data_v1 import (  # noqa: E402
    DEV_ROUNDS, DEV_SEASON, EVIDENCE_CLASS, SEALED_ROUNDS, SealedDataError, is_sealed)

STATUS = "EXPERIMENTAL_OFFLINE_NOT_PROMOTED"
UTC = dt.timezone.utc

__all__ = ["DEV_ROUNDS", "DEV_SEASON", "EVIDENCE_CLASS", "SEALED_ROUNDS", "SealedDataError", "is_sealed",
           "STATUS", "UTC", "IntegrityError", "canonical_bytes", "sha256_bytes", "sha256_file", "parse_utc",
           "iso", "load_manifested_dir", "write_manifest", "REPO", "HERE"]


class IntegrityError(RuntimeError):
    """A frozen input does not match its manifest (missing, extra, or wrong bytes)."""


def canonical_bytes(obj):
    """Deterministic JSON bytes: sorted keys, no whitespace, UTF-8, trailing newline."""
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
            + "\n").encode("utf-8")


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            c = f.read(chunk)
            if not c:
                break
            h.update(c)
    return h.hexdigest()


def parse_utc(s):
    """Parse a timestamp to an aware UTC datetime.

    Accepts '...Z', '...+HH:MM' (any offset, converted to UTC) and naive
    'YYYY-MM-DDTHH:MM[:SS]' which our frozen inputs document as UTC. Empty or
    None returns None (unknown stays unknown; it is never guessed).
    """
    if s is None:
        return None
    s = str(s).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    d = dt.datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    return d.astimezone(UTC)


def iso(d):
    return None if d is None else d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ").replace(".000000Z", "Z")


def write_manifest(dir_path, name="MANIFEST.json", extra=None):
    files = {}
    for fn in sorted(os.listdir(dir_path)):
        p = os.path.join(dir_path, fn)
        if fn == name or not os.path.isfile(p):
            continue
        files[fn] = {"bytes": os.path.getsize(p), "sha256": sha256_file(p)}
    man = dict(extra or {})
    man["files"] = files
    with open(os.path.join(dir_path, name), "wb") as f:
        f.write(json.dumps(man, indent=2, sort_keys=True).encode() + b"\n")
    return man


def load_manifested_dir(dir_path, name="MANIFEST.json"):
    """Return ({filename: bytes}, manifest_sha256). Fails closed on any mismatch.

    Missing file, wrong hash, wrong size, or an unlisted extra file all raise
    IntegrityError: hashes are checked before any content is parsed.
    """
    mpath = os.path.join(dir_path, name)
    if not os.path.isfile(mpath):
        raise IntegrityError(f"no {name} in {dir_path}")
    with open(mpath, "rb") as f:
        raw = f.read()
    man = json.loads(raw)
    out = {}
    listed = set(man.get("files", {}))
    present = {fn for fn in os.listdir(dir_path) if fn != name and os.path.isfile(os.path.join(dir_path, fn))}
    extra = sorted(present - listed)
    if extra:
        raise IntegrityError(f"{dir_path}: files not in manifest {extra}")
    for fn, meta in man["files"].items():
        p = os.path.join(dir_path, fn)
        if not os.path.isfile(p):
            raise IntegrityError(f"{fn}: listed in manifest but missing")
        with open(p, "rb") as f:
            b = f.read()
        if len(b) != meta["bytes"] or sha256_bytes(b) != meta["sha256"]:
            raise IntegrityError(f"{fn}: bytes/sha256 do not match manifest")
        out[fn] = b
    return out, sha256_bytes(raw)
