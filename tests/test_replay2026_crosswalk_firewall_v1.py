"""B03 crosswalk/roster and B05 firewall tests (offline)."""
import copy
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "scripts", "replay_2026"))

import crosswalk_v1 as cx  # noqa: E402
import firewall_v1 as fw  # noqa: E402
import replay_common_v1 as rc  # noqa: E402
from model2027_data_v1 import Snapshot  # noqa: E402

INPUTS = os.path.join(REPO, "data/replay_2026/inputs_2026-12-18")
JOLPICA = os.path.join(REPO, "data/model_2027/snapshots/jolpica_2026-12-17")
VIEW = os.path.join(REPO, "data/replay_2026/dev_view_2026-12-19")


def real_crosswalk():
    files, _ = rc.load_manifested_dir(INPUTS)
    sched = Snapshot(JOLPICA).load("schedule_2026.json")
    return sched, json.loads(files["of2026.json"]), cx.load_official_rows(files["lock_timing_2026_2027.csv"])


class Ent:
    def __init__(self, number, driver, constructor):
        self.number, self.driver, self.constructor = number, driver, constructor


class Ev:
    def __init__(self, rnd, entrants, season=2026):
        self.season, self.round, self.entrants = season, rnd, entrants


def two_team():
    return [Ent(1, "a", "t1"), Ent(2, "b", "t1"), Ent(3, "c", "t2"), Ent(4, "d", "t2")]


def sess(nums, name="Practice 1"):
    return {"session_name": name, "drivers": [{"driver_number": n, "name_acronym": f"X{n}", "team_name": "T"} for n in nums]}


class CrosswalkTests(unittest.TestCase):
    def test_real_2026_crosswalk_all_ok_and_r16_label_note(self):
        cw, meta = cx.build_crosswalk(*real_crosswalk())
        self.assertEqual(sorted(cw), list(range(1, 24)))
        self.assertTrue(all(v["identity_status"] == "OK" for v in cw.values()))
        self.assertEqual(cw[16]["openf1"]["meeting_key"], 1308)
        self.assertTrue(any("Bahrain" in n for n in cw[16]["label_notes"]))
        self.assertEqual(meta["cancelled_openf1_meetings"], [1282, 1283])
        self.assertTrue(any("race start" in n for n in cw[4]["label_notes"]))  # Jolpica vs OpenF1 Miami race time

    def test_revised_timetable_or_dst_shift_is_hold(self):
        sched, of, off = real_crosswalk()
        of = copy.deepcopy(of)
        for s in of:
            if s["meeting_key"] == 1288 and s["session_name"] == "Qualifying":
                s["date_start"] = "2026-06-27T15:00:00+00:00"  # provider one hour off (DST-style)
        cw, _ = cx.build_crosswalk(sched, of, off)
        self.assertEqual(cw[8]["identity_status"], "HOLD_IDENTITY_CONFLICT")
        self.assertTrue(any("openf1" in c for c in cw[8]["blocking_conflicts"]))

    def test_format_conflict_and_missing_official_row_hold(self):
        sched, of, off = real_crosswalk()
        off2 = copy.deepcopy(off)
        off2[8]["format"] = "Sprint"
        del off2[9]
        cw, _ = cx.build_crosswalk(sched, of, off2)
        self.assertEqual(cw[8]["identity_status"], "HOLD_IDENTITY_CONFLICT")
        self.assertEqual(cw[9]["identity_status"], "HOLD_IDENTITY_CONFLICT")

    def test_ambiguous_meeting_is_hold(self):
        sched, of, off = real_crosswalk()
        of = copy.deepcopy(of) + [dict(s, meeting_key=9999) for s in of if s["meeting_key"] == 1288]
        cw, _ = cx.build_crosswalk(sched, of, off)
        self.assertEqual(cw[8]["identity_status"], "HOLD_IDENTITY_CONFLICT")

    def test_duplicate_official_row_raises(self):
        files, _ = rc.load_manifested_dir(INPUTS)
        txt = files["lock_timing_2026_2027.csv"].decode()
        lines = txt.splitlines()
        dup = "\n".join(lines + [lines[1]]).encode()
        with self.assertRaises(cx.CrosswalkError):
            cx.load_official_rows(dup)

    def test_wrong_season_rows_ignored(self):
        files, _ = rc.load_manifested_dir(INPUTS)
        self.assertEqual(len(cx.load_official_rows(files["lock_timing_2026_2027.csv"], 2026)), 23)


class RosterTests(unittest.TestCase):
    def test_consistent(self):
        r = cx.reconcile_roster(Ev(3, two_team()), [sess([1, 2, 3, 4])])
        self.assertEqual(r["status"], "ROSTER_PROXY_CONSISTENT")
        self.assertEqual(r["roster_source"], "PROXY_OFFICIAL_RESULT_ENTRANTS_INCL_DNS")

    def test_duplicates_and_empty_hold(self):
        self.assertEqual(cx.reconcile_roster(Ev(3, two_team() + [Ent(1, "z", "t3")]), [sess([1])])["status"], "HOLD_ROSTER")
        self.assertEqual(cx.reconcile_roster(Ev(3, two_team() + [Ent(9, "a", "t3")]), [sess([1])])["status"], "HOLD_ROSTER")
        self.assertEqual(cx.reconcile_roster(Ev(3, []), [])["status"], "HOLD_ROSTER")

    def test_short_roster_unknown_and_reserve_flagged(self):
        ents = two_team()[:3]  # t2 has one entrant
        r = cx.reconcile_roster(Ev(3, ents), [sess([1, 2, 34])], prior_numbers=frozenset({1}))
        self.assertEqual(r["status"], "ROSTER_PROXY_FLAGGED")
        txt = " ".join(r["flags"])
        self.assertIn("exactly two", txt)
        self.assertIn("#34", txt)  # reserve seen only in practice
        self.assertIn("never seen before the cutoff", txt)  # c (#3) unseen and new

    def test_sealed_round_refused(self):
        with self.assertRaises(rc.SealedDataError):
            cx.reconcile_roster(Ev(12, two_team()), [])


def synthetic_snapshot(root):
    """Tiny Jolpica-shaped snapshot with a canary in sealed round 12."""
    def race(rnd, drv):
        return {"round": str(rnd), "Results": [{"Driver": {"driverId": drv}, "Constructor": {"constructorId": "t"},
                                                 "grid": "1", "position": "1", "positionText": "1", "status": "Finished", "number": "1"}]}
    files = {"results_2026.json": [race(1, "dev_driver"), race(12, "CANARY_SEALED_DRIVER")],
             "qualifying_2026.json": [{"round": "1", "QualifyingResults": []}, {"round": "12", "QualifyingResults": [{"Driver": {"driverId": "CANARY_SEALED_Q"}}]}]}
    os.makedirs(root)
    man = {"seasons": [2026, 2026], "files": {}}
    for n, obj in files.items():
        b = json.dumps(obj).encode()
        open(os.path.join(root, n), "wb").write(b)
        man["files"][n] = {"bytes": len(b), "sha256": rc.sha256_bytes(b)}
    open(os.path.join(root, "SNAPSHOT_MANIFEST.json"), "w").write(json.dumps(man))
    proot = root + "_practice"
    os.makedirs(proot)
    pb = json.dumps({"year": 2026, "sessions": [{"meeting_key": 1, "session_key": 10, "session_name": "Practice 1"},
                                                 {"meeting_key": 12, "session_key": 120, "session_name": "CANARY_SEALED_PRACTICE"},
                                                 {"meeting_key": 555, "session_key": 5550, "session_name": "CANARY_UNKNOWN_MEETING"}]}).encode()
    open(os.path.join(proot, "openf1_practice_2026.json"), "wb").write(pb)
    open(os.path.join(proot, "OPENF1_MANIFEST.json"), "w").write(json.dumps(
        {"files": {"openf1_practice_2026.json": {"bytes": len(pb), "sha256": rc.sha256_bytes(pb)}}}))
    return root, proot


class FirewallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_view_excludes_sealed_canaries(self):
        j, p = synthetic_snapshot(os.path.join(self.tmp, "snap"))
        out = os.path.join(self.tmp, "view")
        fw.build_dev_view(j, p, out, {1: 1, 12: 12}, range(1, 12))
        tokens = ["CANARY_SEALED_DRIVER", "CANARY_SEALED_Q", "CANARY_SEALED_PRACTICE", "CANARY_UNKNOWN_MEETING"]
        for root, _, fns in os.walk(out):
            for fn in fns:
                txt = open(os.path.join(root, fn)).read()
                self.assertEqual([t for t in tokens if t in txt], [], fn)
        sessions, _ = fw.load_practice_view(out)
        self.assertEqual([s["session_key"] for s in sessions], [10])

    def test_view_is_immutable_and_tamper_evident(self):
        j, p = synthetic_snapshot(os.path.join(self.tmp, "snap"))
        out = os.path.join(self.tmp, "view")
        fw.build_dev_view(j, p, out, {1: 1}, range(1, 12))
        with self.assertRaises(rc.IntegrityError):
            fw.build_dev_view(j, p, out, {1: 1}, range(1, 12))
        f = os.path.join(out, "jolpica", "results_2026_dev_r1-11.json")
        open(f, "ab").write(b" ")
        with self.assertRaises(rc.IntegrityError):
            rc.load_manifested_dir(os.path.join(out, "jolpica"))

    def test_firewall_guards(self):
        f = fw.Firewall({1279: 1, 1292: 12})
        f.guard(2026, 11, "fit")
        f.guard(2025, 20, "fit")  # other seasons are not sealed
        with self.assertRaises(rc.SealedDataError):
            f.guard(2026, 12, "fit")
        with self.assertRaises(rc.SealedDataError):
            f.guard_meeting(1292, "retrieval")
        with self.assertRaises(rc.SealedDataError):
            f.guard_meeting(4242, "retrieval")  # unknown identity fails closed
        with self.assertRaises(rc.SealedDataError):
            f.guard_feature_window([(2026, 5), (2026, 23)], "window")
        self.assertEqual(sum(not x["allowed"] for x in f.log), 3)

    def test_committed_view_matches_originals_and_holds_only_dev(self):
        snap = fw.DevViewSnapshot(JOLPICA, os.path.join(VIEW, "jolpica"))
        evs = [e for e in snap.events() if e.season == 2026]
        self.assertEqual(sorted(e.round for e in evs), list(range(1, 12)))
        sessions, _ = fw.load_practice_view(VIEW)
        cw, _ = cx.build_crosswalk(*real_crosswalk())
        dev_meetings = {cw[r]["openf1"]["meeting_key"] for r in range(1, 12)}
        self.assertTrue({s["meeting_key"] for s in sessions} <= dev_meetings)
        self.assertEqual(len({s["meeting_key"] for s in sessions}), 11)

    def test_dev_view_snapshot_refuses_mismatched_lineage(self):
        tmpv = os.path.join(self.tmp, "v")
        shutil.copytree(os.path.join(VIEW, "jolpica"), tmpv)
        m = json.load(open(os.path.join(tmpv, "MANIFEST.json")))
        m["lineage"]["results_2026_dev_r1-11.json"]["source_sha256"] = "0" * 64
        open(os.path.join(tmpv, "MANIFEST.json"), "w").write(json.dumps(m))
        with self.assertRaises(rc.IntegrityError):
            fw.DevViewSnapshot(JOLPICA, tmpv)

    def test_replay_package_has_no_network_imports(self):
        d = os.path.join(REPO, "scripts", "replay_2026")
        tr = fw.trace_loaders([os.path.join(d, f) for f in os.listdir(d) if f.endswith(".py")])
        net = [t for t in tr if t["kind"] == "network_import"]
        # Only the fault harness imports socket, and only to DISABLE it (NoNetwork).
        self.assertEqual([(t["file"].split("/")[-1], t["name"]) for t in net], [("fault_harness_v1.py", "socket")])

    def test_one_shot_claim_prototype(self):
        appr = {"claim_id": "SYN1", "approved_input_sha256": {"a": "1"}, "approved_code_sha256": "c", "synthetic": True,
                "targets": [[2099, 1]]}
        c = fw.OneShotClaim(os.path.join(self.tmp, "claims"), appr)
        with self.assertRaises(fw.OneShotClaimError):
            c.write_output("x", {})
        with self.assertRaises(fw.OneShotClaimError):
            c.claim({"a": "2"}, "c")
        with self.assertRaises(fw.OneShotClaimError):
            c.claim({"a": "1"}, "other")
        c.claim({"a": "1"}, "c")
        with self.assertRaises(fw.OneShotClaimError):
            c.claim({"a": "1"}, "c")
        p = c.write_output("diag", {"v": 1})
        self.assertEqual(oct(os.stat(p).st_mode & 0o777), "0o444")
        with self.assertRaises(FileExistsError):
            c.write_output("diag", {"v": 2})
        with self.assertRaises(fw.OneShotClaimError):
            fw.OneShotClaim(self.tmp, dict(appr, synthetic=False))
        with self.assertRaises(fw.OneShotClaimError):
            fw.OneShotClaim(self.tmp, dict(appr, targets=[[2026, 12]]))


if __name__ == "__main__":
    unittest.main()
