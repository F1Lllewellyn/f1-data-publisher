"""B02 provenance manifest (synthetic git repo) and end-to-end replay integration tests."""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "scripts", "replay_2026"))

import fault_harness_v1 as fh  # noqa: E402
import provenance_manifest_v1 as pm  # noqa: E402
import run_replay_2026_v1 as rr  # noqa: E402
from replay_common_v1 import parse_utc  # noqa: E402


def git(repo, *a, env=None):
    subprocess.check_call(["git", "-C", repo, *a], stdout=subprocess.DEVNULL, env=env)


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "t@example.invalid")
        git(self.repo, "config", "user.name", "t")

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def add(self, rel, obj, when):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            json.dump(obj, f)
        env = dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        git(self.repo, "add", rel, env=env)
        git(self.repo, "commit", "-q", "-m", rel, env=env)

    def test_classification_duplicates_and_sealed_metadata_only(self):
        base = "history/session_data_processor"
        laps = [{"lap": i} for i in range(5)]
        self.add(f"{base}/2026_1288_dev_x/20260627T121728Z/practice_3_11310/raw/openf1_laps.json", laps, "2026-06-27T12:20:00+00:00")
        self.add(f"{base}/2026_1288_dev_x/20260627T204145Z/practice_3_11310/raw/openf1_laps.json", laps, "2026-06-27T20:45:00+00:00")
        self.add(f"{base}/2026_1288_dev_x/20260627T204145Z/qualifying_11311/raw/openf1_laps.json", [1], "2026-06-27T20:46:00+00:00")
        self.add(f"{base}/2026_1292_sealed_y/20260821T120000Z/practice_1_11343/raw/openf1_laps.json", [{"secret": 1}], "2026-08-21T12:01:00+00:00")
        m2r = {1288: 8, 1292: 12}
        cut = {8: parse_utc("2026-06-27T13:30:00Z")}
        tt = {8: [{"session_key": 11310, "session_name": "Practice 3"}, {"session_key": 11309, "session_name": "Practice 2"}],
              12: [{"session_key": 11343, "session_name": "Practice 1"}]}
        res = pm.build(self.repo, "HEAD", m2r, cut, tt)
        cls = {(s["capture_utc"], s["session_dir"]): s["classification"] for s in res["sessions"]}
        self.assertEqual(cls[("2026-06-27T12:17:28Z", "practice_3_11310")], "PRE_CUTOFF_CAPTURE_CANDIDATE")
        self.assertEqual(cls[("2026-06-27T20:41:45Z", "practice_3_11310")], "POST_CUTOFF_HISTORICAL")
        self.assertEqual(cls[("2026-06-27T20:41:45Z", "qualifying_11311")], "NOT_ADMISSIBLE_AT_LOCK")
        self.assertEqual(cls[("2026-08-21T12:00:00Z", "practice_1_11343")], "SEALED_METADATA_ONLY")
        sealed = [f for f in res["files"] if f["sealed"]]
        self.assertTrue(sealed and all(not f["content_read"] and f["row_count"] == "" and f["sha256"] == "" for f in sealed))
        self.assertEqual(res["summary"]["sealed_files_opened"], 0)
        dev = [f for f in res["files"] if not f["sealed"] and "practice_3" in f["path"]]
        self.assertEqual({f["row_count"] for f in dev}, {5})
        self.assertEqual(sum(1 for f in res["files"] if f["duplicate_of_earlier_blob"]), 1)
        cov = res["coverage"][8]["sessions"]
        self.assertEqual({c["session_key"]: c["status"] for c in cov}, {11310: "PRESENT", 11309: "MISSING_IN_SDP"})
        self.assertEqual(res["summary"]["dev_rounds_with_sdp"], [8])
        out = os.path.join(self.repo, "out")
        pm.write_outputs(res, out)
        inv = json.load(open(os.path.join(out, "sealed_metadata_inventory_r12-23.json")))
        self.assertNotIn("secret", json.dumps(inv))

    def test_unknown_meeting_is_treated_as_sealed(self):
        self.add("history/session_data_processor/2026_4242_unknown/20260101T000000Z/practice_1_1/raw/openf1_laps.json", [1],
                 "2026-01-01T00:01:00+00:00")
        res = pm.build(self.repo, "HEAD", {}, {}, {})
        self.assertTrue(all(f["sealed"] and not f["content_read"] for f in res["files"]))


class IntegrationTests(unittest.TestCase):
    def test_dev_replay_offline_deterministic_and_complete(self):
        with tempfile.TemporaryDirectory() as t:
            nn = fh.no_network_replay(t, n_sims=300)
            self.assertTrue(nn["pass"], nn)
            det = fh.determinism(t, n_sims=300)
            self.assertTrue(det["pass"], det)
            led = json.load(open(os.path.join(t, "detA", "d2_opportunity_ledger.json")))
            st = {r["round"]: r["status"] for r in led["records"]}
            self.assertEqual(sorted(st), list(range(1, 24)))
            self.assertTrue(all(st[r] == "SEALED_NOT_RUN" for r in range(12, 24)))
            self.assertTrue(all(st[r] in ("LOCKED_RECONSTRUCTED", "MISSED_DEADLINE", "HOLD_IDENTITY_CONFLICT") for r in range(1, 12)))
            fwlog = json.load(open(os.path.join(t, "detA", "firewall_log.json")))
            self.assertEqual(fwlog["refused"], 0)
            summ = json.load(open(os.path.join(t, "detA", "scorecard_summary.json")))
            self.assertEqual(summ["common_opportunity_problems"], [])
            self.assertFalse(summ["labels"]["confirmatory"])
            locks = os.path.join(t, "detA", "store", "locks")
            for fn in os.listdir(locks):
                rec = json.load(open(os.path.join(locks, fn)))
                self.assertFalse(rec["readiness_demonstrated"])
                if rec["status"] == "LOCKED_RECONSTRUCTED":
                    cut = parse_utc(rec["timestamps"]["input_cutoff_utc"])
                    for s in rec["sessions"]:
                        if s.get("admitted"):
                            self.assertLess(parse_utc(s["observed_end_utc"]), cut)
                    for name in ("baseline", "challenger"):
                        lr = rec["forecasts"][name]["params"]["latest_result_used_utc"]
                        self.assertLess(parse_utc(lr), cut)
                        self.assertFalse(any(k[0] == 2026 and k[1] >= 12 for k in rec["forecasts"][name]["params"]["train_events_dynamic"]))

    def test_run_refuses_existing_output(self):
        with tempfile.TemporaryDirectory() as t:
            open(os.path.join(t, "x"), "w").close()
            with self.assertRaises(SystemExit):
                rr.run(t, n_sims=10, with_provenance=False)


if __name__ == "__main__":
    unittest.main()
