"""Data layer for the 2027 offline models (experimental, never live).

Reads only a frozen Jolpica snapshot (see fetch_jolpica_snapshot_v1.py) and
verifies every file against the snapshot's SHA-256 manifest before use.

Protocol anchors (Drive handoff folder):
  * rev 4 factor split, HA-2026-12-17-008, approved DR-2026-12-17-010.
  * Matt's decision 2026-12-17 02:33Z: 2026 rounds 12-23 are SEALED from all
    fitting and model selection; they are run once, at the pre-registered
    point, as a DIAGNOSTIC only. Locked 2027 races are the only confirmatory
    evidence.
"""
import datetime as dt
import hashlib
import json
import os

GATES = ("pre_weekend", "post_fp3", "post_qualifying")

# Development rounds and the sealed diagnostic block of 2026.
DEV_SEASON = 2026
DEV_ROUNDS = tuple(range(1, 12))
SEALED_ROUNDS = tuple(range(12, 24))
UNSEAL_TOKEN = "I_AM_THE_PREREGISTERED_ONE_SHOT_2026_H2_DIAGNOSTIC"

# A race result counts as available to a later gate only after this delay,
# so provisional classifications and same-day stewarding are not used.
RESULT_AVAILABILITY_DELAY = dt.timedelta(hours=24)

# Energy/start regime break (rev 4 R9): Miami 2026, round 4.
ENERGY_REGIME_START = (2026, 4)


class SealedDataError(RuntimeError):
    """Raised when code tries to use a sealed 2026 second-half event."""


class SnapshotIntegrityError(RuntimeError):
    pass


def _dt(date, time):
    t = (time or "00:00:00Z").rstrip("Z")
    return dt.datetime.fromisoformat(f"{date}T{t}").replace(tzinfo=dt.timezone.utc)


def is_sealed(season, rnd):
    return season == DEV_SEASON and rnd in SEALED_ROUNDS


def check_unsealed(events, unseal_token=None):
    """Fail closed if any event is in the sealed block, unless the exact token is passed."""
    sealed = [(e.season, e.round) for e in events if is_sealed(e.season, e.round)]
    if sealed and unseal_token != UNSEAL_TOKEN:
        raise SealedDataError(f"sealed 2026 events requested: {sealed}")


class Entrant:
    __slots__ = ("driver", "constructor", "grid", "position", "position_text", "status", "number")

    def __init__(self, row):
        self.driver = row["Driver"]["driverId"]
        self.constructor = row["Constructor"]["constructorId"]
        g = int(row.get("grid") or 0)
        self.grid = g  # 0 = pit lane start (or no grid slot)
        self.position = int(row["position"])  # official order, 1..N, always present
        self.position_text = row["positionText"]
        self.status = row.get("status", "")
        self.number = int(row.get("number") or 0)

    @property
    def classified(self):
        return self.position_text.isdigit()


class Event:
    def __init__(self, season, sched, result):
        self.season = season
        self.round = int(sched["round"])
        self.name = sched["raceName"]
        self.circuit = sched["Circuit"]["circuitId"]
        self.sprint = "Sprint" in sched
        self.race_time = _dt(sched["date"], sched.get("time"))
        fp1 = sched.get("FirstPractice")
        fp3 = sched.get("ThirdPractice")
        q = sched.get("Qualifying")
        self.gate_times = {
            "pre_weekend": _dt(fp1["date"], fp1.get("time")) if fp1 else self.race_time - dt.timedelta(days=2),
            # post_fp3 does not exist on sprint weekends (no FP3).
            "post_fp3": (_dt(fp3["date"], fp3.get("time")) + dt.timedelta(hours=1)) if fp3 else None,
            # post_qualifying: final grid is known shortly before the race.
            "post_qualifying": self.race_time - dt.timedelta(minutes=30),
        }
        self.quali_time = _dt(q["date"], q.get("time")) if q else self.race_time - dt.timedelta(days=1)
        # Qualifying times count as available 2 h after qualifying starts.
        self.quali_available_at = self.quali_time + dt.timedelta(hours=2)
        self.quali = {}  # driverId -> best of Q1/Q2/Q3 in seconds (filled by Snapshot.events)
        self.entrants = [Entrant(r) for r in (result or {}).get("Results", [])]
        self.result_available_at = self.race_time + RESULT_AVAILABILITY_DELAY

    @property
    def key(self):
        return (self.season, self.round)

    def gate_applicable(self, gate):
        return self.gate_times.get(gate) is not None

    def __repr__(self):
        return f"Event({self.season} R{self.round} {self.circuit})"


class Snapshot:
    def __init__(self, path):
        self.path = path
        with open(os.path.join(path, "SNAPSHOT_MANIFEST.json")) as f:
            self.manifest = json.load(f)
        raw = json.dumps(self.manifest, sort_keys=True, separators=(",", ":")).encode()
        self.manifest_sha256 = hashlib.sha256(raw).hexdigest()
        self._cache = {}

    def load(self, name):
        if name in self._cache:
            return self._cache[name]
        meta = self.manifest["files"].get(name)
        if meta is None:
            raise SnapshotIntegrityError(f"{name} not in snapshot manifest")
        with open(os.path.join(self.path, name), "rb") as f:
            raw = f.read()
        got = hashlib.sha256(raw).hexdigest()
        if got != meta["sha256"]:
            raise SnapshotIntegrityError(f"{name}: sha256 {got} != manifest {meta['sha256']}")
        obj = json.loads(raw)
        self._cache[name] = obj
        return obj

    def seasons(self):
        lo, hi = self.manifest["seasons"]
        return list(range(lo, hi + 1))

    def events(self):
        out = []
        for y in self.seasons():
            res = {int(r["round"]): r for r in self.load(f"results_{y}.json")}
            qname = f"qualifying_{y}.json"
            qual = {int(r["round"]): r for r in self.load(qname)} if qname in self.manifest["files"] else {}
            for s in self.load(f"schedule_{y}.json"):
                rnd = int(s["round"])
                if rnd in res:
                    ev = Event(y, s, res[rnd])
                    for row in qual.get(rnd, {}).get("QualifyingResults", []):
                        best = [_laptime(row.get(k)) for k in ("Q1", "Q2", "Q3")]
                        best = [b for b in best if b]
                        if best:
                            ev.quali[row["Driver"]["driverId"]] = min(best)
                    out.append(ev)
        out.sort(key=lambda e: e.race_time)
        return out

    def final_standings(self, season):
        lists = self.load(f"final_driver_standings_{season}.json")
        if not lists:
            return []
        return [d["Driver"]["driverId"] for d in lists[0]["DriverStandings"]]


def _laptime(txt):
    if not txt or ":" not in txt:
        return None
    m, sec = txt.split(":")
    try:
        return int(m) * 60 + float(sec)
    except ValueError:
        return None


def available_before(events, gate_time):
    """Events whose official results were available before gate_time (as-of rule)."""
    return [e for e in events if e.result_available_at <= gate_time]
