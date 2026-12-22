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

    def test_demotions_keep_ledger_store_and_hybrid_identical(self):
        """R416-2: entry-list demotion and a forecast failure are MISSED everywhere, unscored, still counted."""
        import d2_gate_v1 as d2
        import baseline_2027_grid_v1 as base
        real_check, real_fc = d2.check_entry_list, base.forecast

        def check(order, roster):
            return ["synthetic reserve-inflated roster"] if getattr(check, "rnd", None) == 3 else real_check(order, roster)

        def forecast(ev, *a, **k):
            check.rnd = ev.round
            if ev.round == 5:
                raise ValueError("synthetic model failure")
            return real_fc(ev, *a, **k)
        d2.check_entry_list, base.forecast = check, forecast
        try:
            with tempfile.TemporaryDirectory() as t:
                summ, _ = rr.run(os.path.join(t, "o"), n_sims=200, with_provenance=False)
                led = json.load(open(os.path.join(t, "o", "d2_opportunity_ledger.json")))
                st = {r["round"]: r["status"] for r in led["records"]}
                self.assertEqual((st[3], st[5]), (d2.MISSED, d2.MISSED))
                rec5 = [r for r in led["records"] if r["round"] == 5][0]
                self.assertTrue(any("forecast failed" in x for x in rec5["reasons"]))
                store = os.path.join(t, "o", "store")
                for r in led["records"]:
                    lock = json.load(open(os.path.join(store, "locks", f"{r['opportunity_id']}.json")))
                    self.assertEqual(lock["status"], r["status"])
                    self.assertEqual(os.path.exists(os.path.join(store, "scores", f"{r['opportunity_id']}.json")),
                                     r["status"] == d2.LOCKED)
                h = summ["hybrid"]
                self.assertEqual(h["n_opportunities"], 11)
                self.assertEqual(h["models"]["baseline"]["coverage"], f"{sum(st[r] == d2.LOCKED for r in range(1, 12))} of 11")
                self.assertEqual(h["models"]["baseline"]["n_scored_as_equal_chances"], 2)
                self.assertEqual(summ["ledger_store_hybrid_consistency"]["status"], "PASS")
                self.assertEqual(summ["n_scored"], 9)
        finally:
            d2.check_entry_list, base.forecast = real_check, real_fc

    def test_input_binding_covers_actual_inputs(self):
        st = rr.load_input_state()
        rnd = 7
        keys = sorted(st["session_sha"])[:2]
        b = rr.input_binding(st, rnd, keys, "c" * 64)
        self.assertEqual(set(b["components"]["admitted_practice_session_sha256"]), {str(k) for k in keys})
        for mutate in (lambda s: s["session_sha"].__setitem__(keys[0], "0" * 64),
                       lambda s: s.__setitem__("jolpica_view_sha", "0" * 64),
                       lambda s: s.__setitem__("inputs_sha", "0" * 64),
                       lambda s: s.__setitem__("selection_sha", "0" * 64),
                       lambda s: s["cw"].__setitem__(rnd, dict(s["cw"][rnd], round=99))):
            s2 = rr.load_input_state()
            mutate(s2)
            self.assertNotEqual(rr.input_binding(s2, rnd, keys, "c" * 64)["sha256"], b["sha256"])
        self.assertNotEqual(rr.input_binding(st, rnd, keys, "d" * 64)["sha256"], b["sha256"])
        with self.assertRaises(Exception):
            rr.input_binding(st, rnd, [999999], "c" * 64)

    def test_run_refuses_existing_output(self):
        with tempfile.TemporaryDirectory() as t:
            open(os.path.join(t, "x"), "w").close()
            with self.assertRaises(SystemExit):
                rr.run(t, n_sims=10, with_provenance=False)


if __name__ == "__main__":
    unittest.main()
