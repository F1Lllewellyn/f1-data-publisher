"""B04: append-only, digest-bound replay scorecard store (offline).

Layout of a store (one per replay run, never reused):
  STORE/locks/<opportunity_id>.json   canonical lock record bytes (written once, 0444)
  STORE/scores/<opportunity_id>.json  score record (only for LOCKED opportunities)
  STORE/LEDGER.jsonl                  append-only, hash-chained index of every write
  STORE/RUN_MANIFEST.json             pinned inputs, code, config, seeds, environment

Rules enforced:
  * no overwrite: a second write of identical bytes is an idempotent no-op
    (DUPLICATE_IDENTICAL is logged); different bytes for the same opportunity
    is a COLLISION and raises;
  * scoring is refused for any opportunity that is not LOCKED_RECONSTRUCTED
    (MISSED/HOLD/SEALED stay in the denominator unscored);
  * lane must be historical_reconstruction: this offline store refuses to
    label anything as a contemporaneous or prospective lock;
  * verify() recomputes every digest and the hash chain.
"""
import json
import os

from replay_common_v1 import IntegrityError, canonical_bytes, sha256_bytes

LANES = ("historical_reconstruction",)
REFUSED_LANES = ("unlocked_contemporaneous", "prospective_locked")
GENESIS = "0" * 64


class StoreError(RuntimeError):
    pass


class CollisionError(StoreError):
    pass


class ScorecardStore:
    def __init__(self, root, lane="historical_reconstruction"):
        if lane in REFUSED_LANES:
            raise StoreError(f"lane {lane} refused: the 2026 replay is a reconstruction, never a contemporaneous lock")
        if lane not in LANES:
            raise StoreError(f"unknown lane {lane}")
        self.root, self.lane = root, lane
        for d in ("locks", "scores"):
            os.makedirs(os.path.join(root, d), exist_ok=True)
        self.ledger = os.path.join(root, "LEDGER.jsonl")

    # ------------------------------------------------------------ ledger
    def _entries(self):
        if not os.path.exists(self.ledger):
            return []
        with open(self.ledger, "rb") as f:
            return [json.loads(line) for line in f if line.strip()]

    def _append(self, entry):
        prev = self._entries()
        entry = dict(entry, seq=len(prev), prev_hash=prev[-1]["entry_hash"] if prev else GENESIS)
        entry["entry_hash"] = sha256_bytes(canonical_bytes({k: v for k, v in entry.items() if k != "entry_hash"}))
        with open(self.ledger, "ab") as f:
            f.write(canonical_bytes(entry))
            f.flush()
            os.fsync(f.fileno())
        return entry

    def _write_once(self, kind, oid, obj):
        body = canonical_bytes(obj)
        digest = sha256_bytes(body)
        path = os.path.join(self.root, kind, f"{oid}.json")
        tmp = path + ".partial"
        if os.path.exists(path):
            with open(path, "rb") as f:
                old = f.read()
            if old == body:
                self._append({"kind": kind, "opportunity_id": oid, "sha256": digest, "event": "DUPLICATE_IDENTICAL"})
                return digest
            raise CollisionError(f"{kind}/{oid}: different bytes already stored (no overwrite)")
        if os.path.exists(tmp):
            os.remove(tmp)  # leftover from an interrupted write: never trusted, never renamed
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o444)
        os.link(tmp, path)  # fails if path appeared meanwhile: atomic no-overwrite publish
        os.remove(tmp)
        self._append({"kind": kind, "opportunity_id": oid, "sha256": digest, "event": "WRITTEN", "lane": self.lane})
        return digest

    # ------------------------------------------------------------ API
    def put_lock(self, record):
        if record.get("readiness_demonstrated") is not False:
            raise StoreError("2026 reconstructed locks must carry readiness_demonstrated=false")
        if (record.get("timestamps") or {}).get("publish_utc"):
            raise StoreError("reconstructed lock may not claim a publication timestamp")
        return self._write_once("locks", record["opportunity_id"], dict(record, lane=self.lane))

    def get_lock(self, oid):
        with open(os.path.join(self.root, "locks", f"{oid}.json"), "rb") as f:
            return json.loads(f.read())

    def put_score(self, oid, score_record):
        lock = self.get_lock(oid)
        if lock["status"] != "LOCKED_RECONSTRUCTED":
            raise StoreError(f"{oid}: scoring refused for status {lock['status']} (stays in denominator unscored)")
        lock_sha = sha256_bytes(canonical_bytes(lock))
        return self._write_once("scores", oid, dict(score_record, opportunity_id=oid, lock_sha256=lock_sha, lane=self.lane))

    def write_run_manifest(self, manifest):
        return self._write_once("", "RUN_MANIFEST", manifest)

    def verify(self):
        """Recompute every digest and the hash chain; raise IntegrityError on any mismatch."""
        prev = GENESIS
        latest = {}
        for i, e in enumerate(self._entries()):
            body = {k: v for k, v in e.items() if k != "entry_hash"}
            if e["seq"] != i or e["prev_hash"] != prev or sha256_bytes(canonical_bytes(body)) != e["entry_hash"]:
                raise IntegrityError(f"ledger chain broken at seq {i}")
            prev = e["entry_hash"]
            latest[(e["kind"], e["opportunity_id"])] = e["sha256"]
        for (kind, oid), digest in latest.items():
            p = os.path.join(self.root, kind, f"{oid}.json")
            with open(p, "rb") as f:
                if sha256_bytes(f.read()) != digest:
                    raise IntegrityError(f"{kind}/{oid}: bytes do not match ledger digest")
        for kind in ("locks", "scores"):
            for fn in os.listdir(os.path.join(self.root, kind)):
                if fn.endswith(".partial"):
                    raise IntegrityError(f"{kind}/{fn}: interrupted write left behind")
                if (kind, fn[:-5]) not in latest:
                    raise IntegrityError(f"{kind}/{fn}: file not in ledger")
        return {"entries": len(self._entries()), "files": len(latest), "head": prev}
