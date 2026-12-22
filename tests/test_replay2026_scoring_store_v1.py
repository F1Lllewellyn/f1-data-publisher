"""B06 scoring contract and B04 scorecard store tests (offline, synthetic)."""
import math
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts", "replay_2026"))

import fault_harness_v1 as fh  # noqa: E402
import scoring_contract_v1 as sc  # noqa: E402
import baseline_2027_grid_v1 as base  # noqa: E402
from replay_common_v1 import IntegrityError  # noqa: E402
from scorecard_store_v1 import CollisionError, ScorecardStore, StoreError  # noqa: E402


class E:
    def __init__(self, driver, position, finished):
        self.driver, self.position, self.finished = driver, position, finished


class Ev:
    def __init__(self, rows):
        self.entrants = [E(d, p, f) for d, p, f in rows]
        fin = sorted((x for x in self.entrants if x.finished), key=lambda x: x.position)
        self.finisher_rank = {x.driver: i for i, x in enumerate(fin, start=1)}

    def __repr__(self):
        return "SyntheticEvent"


def roster(n=12):
    return [f"d{i}" for i in range(n)]


class ScoringContractTests(unittest.TestCase):
    def test_simulated_forecast_satisfies_contract(self):
        r = roster()
        probs = base.simulate(r, 1.0, 0.1, seed=7, n_sims=2000)
        self.assertEqual(sc.validate_forecast(probs, r), [])
        for t, k in sc.TARGETS:
            self.assertLessEqual(sum(p[f"p_{t}"] for p in probs.values()), min(k, len(r)) + 1e-9)

    def test_seeded_simulation_is_deterministic(self):
        r = roster()
        self.assertEqual(base.simulate(r, 1.2, 0.2, 11, 1500), base.simulate(r, 1.2, 0.2, 11, 1500))

    def test_all_retired_fixture(self):
        r = roster()
        probs = base.simulate(r, 1.0, 1.0, seed=3, n_sims=500)
        self.assertEqual(sc.validate_forecast(probs, r), [])
        for t, _ in sc.TARGETS:
            self.assertEqual(sum(p[f"p_{t}"] for p in probs.values()), 0.0)
        ev = Ev([(d, i + 1, False) for i, d in enumerate(r)])
        s = sc.score(probs, ev, r)
        self.assertTrue(all(math.isfinite(v) for v in s.values() if isinstance(v, float)))

    def test_missing_is_not_zero_and_bad_values_caught(self):
        r = roster(4)
        good = {d: {"p_win": 0.25, "p_top3": 0.75, "p_top10": 1.0, "exp_pos": 2.5} for d in r}
        self.assertEqual(sc.validate_forecast(good, r), [])
        bad = dict(good)
        del bad["d0"]
        self.assertTrue(any("missing drivers" in v for v in sc.validate_forecast(bad, r)))
        bad = {d: dict(v) for d, v in good.items()}
        bad["d1"]["p_top3"] = None
        self.assertTrue(any("missing (missing is not zero)" in v for v in sc.validate_forecast(bad, r)))
        bad = {d: dict(v) for d, v in good.items()}
        bad["d1"]["p_win"] = float("nan")
        self.assertTrue(any("finite" in v for v in sc.validate_forecast(bad, r)))
        bad = {d: dict(v) for d, v in good.items()}
        bad["d1"]["p_win"] = 0.9
        self.assertTrue(any("nesting" in v for v in sc.validate_forecast(bad, r)))
        self.assertTrue(any("exceeds" in v for v in sc.validate_forecast(bad, r)))
        bad = {d: dict(v) for d, v in good.items()}
        bad["d2"]["exp_pos"] = 9
        self.assertTrue(any("exp_pos" in v for v in sc.validate_forecast(bad, r)))
        self.assertTrue(any("duplicate" in v for v in sc.validate_forecast(good, r + ["d0"])))
        with self.assertRaises(sc.ContractViolation):
            sc.assert_valid(bad, r)

    def test_rank_among_finishers_dr016(self):
        # official P1 retired: P2 is finisher rank 1 and gets the win credit
        r = ["a", "b", "c"]
        ev = Ev([("a", 1, False), ("b", 2, True), ("c", 3, True)])
        sure_b = {"a": {"p_win": 0, "p_top3": 0, "p_top10": 0, "exp_pos": 3.0},
                  "b": {"p_win": 1, "p_top3": 1, "p_top10": 1, "exp_pos": 1.0},
                  "c": {"p_win": 0, "p_top3": 1, "p_top10": 1, "exp_pos": 2.0}}
        self.assertLess(sc.score(sure_b, ev, r)["primary_brier"], 0.34)

    def test_common_opportunity_check(self):
        a = [{"season": 2026, "round": 1, "gate": "lock_d2", "roster": ["x"], "gate_order": ["x"], "input_binding_sha256": "h"}]
        self.assertEqual(sc.common_opportunity_check(a, [dict(a[0])]), [])
        self.assertTrue(sc.common_opportunity_check(a, [dict(a[0], gate_order=["y"])]))
        self.assertTrue(sc.common_opportunity_check(a, [dict(a[0], round=2)]))
        self.assertTrue(sc.common_opportunity_check(a, [dict(a[0], input_binding_sha256="z")]))

    def test_mc_standard_error(self):
        self.assertAlmostEqual(sc.mc_standard_error(0.5, 10_000), 0.005)
        self.assertEqual(sc.mc_summary({"a": {"p_win": 0.0, "p_top3": 0.0, "p_top10": 0.0}}, 100)["win"], 0.0)


class HybridTests(unittest.TestCase):
    def test_headline_scores_missed_as_equal_chances_and_pairs_use_both_locked(self):
        S = lambda x: {"primary_brier": x}
        opps = [{"opportunity_id": "a", "scores": {"baseline": S(0.3), "challenger": S(0.2)}, "equal_chances": S(0.4)},
                {"opportunity_id": "b", "scores": {"baseline": S(0.3)}, "equal_chances": S(0.4)},  # challenger missed
                {"opportunity_id": "c", "scores": {}, "equal_chances": S(0.4)}]  # both missed
        h = sc.hybrid_scorecard(opps, ["baseline", "challenger"], ["a", "b", "c"])
        b, c = h["models"]["baseline"], h["models"]["challenger"]
        self.assertAlmostEqual(b["headline_primary_brier"], (0.3 + 0.3 + 0.4) / 3)
        self.assertAlmostEqual(c["headline_primary_brier"], (0.2 + 0.4 + 0.4) / 3)
        self.assertAlmostEqual(c["locked_only_primary_brier"], 0.2)
        self.assertEqual(c["coverage"], "1 of 3")
        pair = h["locked_only_pairs"]["challenger_minus_baseline"]
        self.assertEqual(pair["n_both_locked"], 1)
        self.assertAlmostEqual(pair["mean_locked_only"], -0.1)
        self.assertAlmostEqual(pair["mean_full_denominator"], ((0.2 - 0.3) + (0.4 - 0.3) + 0) / 3)

    def test_missing_equal_chances_score_fails_closed(self):
        with self.assertRaises(sc.ContractViolation):
            sc.hybrid_scorecard([{"opportunity_id": "x", "scores": {}, "equal_chances": None}], ["baseline"], ["x"])

    def test_whitelist_rejects_duplicate_omitted_unknown_and_nonfinite(self):
        S = lambda x: {"primary_brier": x}
        o = lambda i, **k: dict({"opportunity_id": i, "scores": {"baseline": S(0.3)}, "equal_chances": S(0.4)}, **k)
        good = [o("a"), o("b")]
        self.assertEqual(sc.hybrid_scorecard(good, ["baseline"], ["a", "b"])["n_opportunities"], 2)
        bad = {
            "duplicate_entry": ([o("a"), o("a"), o("b")], ["a", "b"]),
            "duplicate_replacing_omitted": ([o("a"), o("a")], ["a", "b"]),
            "omitted": ([o("a")], ["a", "b"]),
            "unknown_extra": ([o("a"), o("b"), o("z")], ["a", "b"]),
            "duplicate_whitelist": (good, ["a", "a", "b"]),
            "empty_whitelist": ([], []),
            "nan_score": ([o("a"), o("b", scores={"baseline": S(float("nan"))})], ["a", "b"]),
            "inf_floor": ([o("a"), o("b", equal_chances=S(float("inf")))], ["a", "b"]),
            "metric_missing": ([o("a"), o("b", scores={"baseline": {}})], ["a", "b"]),
            "bool_metric": ([o("a"), o("b", equal_chances=S(True))], ["a", "b"]),
            "unknown_model": ([o("a"), o("b", scores={"oracle": S(0.0)})], ["a", "b"]),
        }
        for name, (opps, ids) in bad.items():
            with self.assertRaises(sc.ContractViolation, msg=name):
                sc.hybrid_scorecard(opps, ["baseline"], ids)

    def test_skipping_a_hard_race_cannot_improve_the_headline(self):
        S = lambda x: {"primary_brier": x}
        full = [{"opportunity_id": "a", "scores": {"baseline": S(0.30)}, "equal_chances": S(0.40)},
                {"opportunity_id": "b", "scores": {"baseline": S(0.38)}, "equal_chances": S(0.40)}]
        skip = [full[0], {"opportunity_id": "b", "scores": {}, "equal_chances": S(0.40)}]
        h_full = sc.hybrid_scorecard(full, ["baseline"], ["a", "b"])["models"]["baseline"]
        h_skip = sc.hybrid_scorecard(skip, ["baseline"], ["a", "b"])["models"]["baseline"]
        # Skipping only helps the headline if the model would have done worse than equal chances there.
        self.assertLess(h_full["headline_primary_brier"], h_skip["headline_primary_brier"])
        self.assertLess(h_skip["locked_only_primary_brier"], h_full["locked_only_primary_brier"])  # why locked-only is not the promotion number


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.rec = fh._status(fh._cw(), fh._practice())

    def tearDown(self):
        for root, dirs, files in os.walk(self.tmp):
            for f in files:
                os.chmod(os.path.join(root, f), 0o644)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_write_verify_duplicate_collision(self):
        st = ScorecardStore(os.path.join(self.tmp, "s"))
        a = st.put_lock(self.rec)
        self.assertEqual(st.put_lock(dict(self.rec)), a)
        with self.assertRaises(CollisionError):
            st.put_lock(dict(self.rec, flags=["x"]))
        st.put_score(self.rec["opportunity_id"], {"baseline": {"primary_brier": 0.3}})
        v = st.verify()
        self.assertEqual(v["files"], 2)
        self.assertEqual(v["entries"], 3)

    def test_scoring_refused_unless_locked(self):
        st = ScorecardStore(os.path.join(self.tmp, "s"))
        missed = fh._status(fh._cw(), fh._practice()[:2])
        st.put_lock(missed)
        with self.assertRaises(StoreError):
            st.put_score(missed["opportunity_id"], {"x": 1})

    def test_lane_and_claims_refused(self):
        with self.assertRaises(StoreError):
            ScorecardStore(os.path.join(self.tmp, "p"), lane="prospective_locked")
        st = ScorecardStore(os.path.join(self.tmp, "s"))
        with self.assertRaises(StoreError):
            st.put_lock(dict(self.rec, readiness_demonstrated=True))
        ts = dict(self.rec["timestamps"], publish_utc="2026-06-27T13:00:00Z")
        with self.assertRaises(StoreError):
            st.put_lock(dict(self.rec, timestamps=ts))

    def test_tamper_and_chain_break_detected(self):
        root = os.path.join(self.tmp, "s")
        st = ScorecardStore(root)
        st.put_lock(self.rec)
        led = os.path.join(root, "LEDGER.jsonl")
        b = open(led, "rb").read()
        open(led, "wb").write(b.replace(b'"WRITTEN"', b'"WRITTEX"'))
        with self.assertRaises(IntegrityError):
            st.verify()
        open(led, "wb").write(b)
        st.verify()
        open(os.path.join(root, "locks", "stray.json"), "w").write("{}")
        with self.assertRaises(IntegrityError):
            st.verify()

    def test_fault_scenarios_all_fail_closed(self):
        res = fh.scenarios(self.tmp)
        bad = [r for r in res if not r["pass"]]
        self.assertEqual(bad, [])
        self.assertGreaterEqual(len(res), 20)


if __name__ == "__main__":
    unittest.main()
