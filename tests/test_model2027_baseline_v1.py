"""Offline tests for Baseline_2027_Grid_v1 and the as-of replay harness (no network)."""
import json
import math
import os
import random
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "model_2027"))

import baseline_2027_grid_v1 as base  # noqa: E402
import replay_2027_v1 as replay  # noqa: E402
from model2027_data_v1 import (  # noqa: E402
    SEALED_ROUNDS, UNSEAL_TOKEN, SealedDataError, Snapshot, SnapshotIntegrityError, available_before,
    check_unsealed)

SNAP = os.path.join(ROOT, "data", "model_2027", "snapshots", "jolpica_2026-12-17")


class TestModel2027Baseline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap = Snapshot(SNAP)
        cls.events = cls.snap.events()
        cls.dev = [e for e in cls.events if e.season == 2026 and e.round <= 11]

    def test_snapshot_integrity_detects_tamper(self):
        tmp = tempfile.mkdtemp()
        try:
            for f in os.listdir(SNAP):
                shutil.copy(os.path.join(SNAP, f), tmp)
            with open(os.path.join(tmp, "results_2026.json"), "ab") as f:
                f.write(b" ")
            with self.assertRaises(SnapshotIntegrityError):
                Snapshot(tmp).load("results_2026.json")
        finally:
            shutil.rmtree(tmp)

    def test_sealed_rounds_refused_by_default(self):
        sealed = [e for e in self.events if e.season == 2026 and e.round in SEALED_ROUNDS]
        self.assertEqual(len(sealed), 12)
        with self.assertRaises(SealedDataError):
            check_unsealed(sealed)
        with self.assertRaises(SealedDataError):
            check_unsealed(sealed, "wrong-token")
        check_unsealed(sealed, UNSEAL_TOKEN)  # only the exact token passes
        with self.assertRaises(SealedDataError):
            replay.run(SNAP, (12,), tempfile.mkdtemp(), n_sims=10)

    def test_dev_training_never_sees_sealed_or_future_results(self):
        for e in self.dev:
            for gate in ("pre_weekend", "post_qualifying"):
                p = base.fit_params(e, gate, self.events, self.snap.final_standings)
                self.assertLessEqual(p["latest_result_used_utc"], e.gate_times[gate])
                for s, r in p["train_events_static"] + [list(x) for x in p["train_events_dynamic"]]:
                    self.assertFalse(s == 2026 and r >= e.round, (e, gate, s, r))
                    self.assertFalse(s == 2026 and r in SEALED_ROUNDS)

    def test_dynamic_dnf_learns_from_2026_only(self):
        e = self.dev[4]
        p = base.fit_params(e, "post_qualifying", self.events, self.snap.final_standings)
        self.assertTrue(all(s == 2026 for s, _ in p["train_events_dynamic"]))
        self.assertEqual(len(p["train_events_dynamic"]), e.round - 1)
        self.assertGreaterEqual(min(s for s, _ in p["train_events_static"]), 2022)

    def test_probabilities_are_coherent(self):
        """DR-2026-12-17-013: only finishers place, so sums are at most 1/3/10."""
        for e in self.dev[:3]:
            fc = base.forecast(e, "post_qualifying", self.events, self.snap.final_standings, n_sims=2000)
            sums = replay.coherence(fc["probs"])
            self.assertLessEqual(sums["win"], 1.0 + 1e-9)
            self.assertLessEqual(sums["top3"], 3.0 + 1e-9)
            self.assertLessEqual(sums["top10"], 10.0 + 1e-9)
            n = len(fc["order"])
            self.assertAlmostEqual(sum(p["exp_pos"] for p in fc["probs"].values()), n * (n + 1) / 2, places=6)
            for p in fc["probs"].values():
                self.assertLessEqual(p["p_win"], p["p_top3"])
                self.assertLessEqual(p["p_top3"], p["p_top10"])

    def test_sums_exact_without_attrition_and_short_with_heavy_attrition(self):
        order = [f"d{i}" for i in range(20)]
        full = replay.coherence(base.simulate(order, 1.4, 0.0, seed=1, n_sims=500))
        self.assertEqual((full["win"], full["top3"], full["top10"]), (1.0, 3.0, 10.0))
        short = replay.coherence(base.simulate(order, 1.4, 0.7, seed=1, n_sims=2000))
        self.assertLess(short["top10"], 7.0)  # E[min(10, Bin(20, 0.3))] is about 6
        self.assertGreater(short["top10"], 5.0)

    def test_non_classified_car_is_a_miss_even_inside_top10(self):
        e = [x for x in self.dev if any(not y.classified and y.position <= 10 for y in x.entrants)]
        e = e[0] if e else None
        if e is None:  # synthetic: force a retired car into P10
            e = self.dev[0]
            import copy
            e = copy.deepcopy(e)
            x = sorted(e.entrants, key=lambda y: y.position)[9]
            x.position_text = "R"
        x = [y for y in e.entrants if not y.classified and y.position <= 10][0]
        probs = replay.floor_uniform([y.driver for y in e.entrants])
        probs[x.driver] = {"p_win": 0.0, "p_top3": 0.0, "p_top10": 0.0, "exp_pos": float(x.position)}
        hit = dict(probs)
        hit[x.driver] = {"p_win": 0.0, "p_top3": 0.0, "p_top10": 1.0, "exp_pos": float(x.position)}
        self.assertLess(replay.score_event(probs, e)["primary_brier"], replay.score_event(hit, e)["primary_brier"])

    def test_dnf_rate_uses_no_pre_2026_history(self):
        r1 = base.fit_params(self.dev[0], "post_qualifying", self.events, self.snap.final_standings)
        self.assertEqual(r1["p_dnf"], 0.5)  # Jeffreys prior, no 2026 starts yet
        self.assertEqual(r1["dnf_starts_2026"], 0)

    def test_seeded_determinism(self):
        e = self.dev[0]
        a = base.forecast(e, "pre_weekend", self.events, self.snap.final_standings, n_sims=1000)
        b = base.forecast(e, "pre_weekend", self.events, self.snap.final_standings, n_sims=1000)
        self.assertEqual(a["probs"], b["probs"])

    def test_targets_have_exact_cardinality(self):
        for e in self.dev:
            pos = sorted(x.position for x in e.entrants)
            self.assertEqual(pos, list(range(1, len(pos) + 1)), e)
            # non-classified cars sit after every classified car
            cls = [x.position for x in e.entrants if x.classified]
            non = [x.position for x in e.entrants if not x.classified]
            if non:
                self.assertLess(max(cls), min(non))

    def test_post_fp3_not_applicable_on_sprint_weekends(self):
        for e in self.dev:
            self.assertEqual(e.gate_applicable("post_fp3"), not e.sprint, e)

    def test_beta_fit_recovers_synthetic_value(self):
        rng = random.Random(7)
        true_beta = 1.3
        ranked = []
        for _ in range(300):
            keys = [(-true_beta * math.log(i + 1) - math.log(-math.log(rng.random() or 1e-300)), i) for i in range(20)]
            ranked.append([i for _, i in sorted(keys, reverse=True)])
        self.assertAlmostEqual(base.fit_beta(ranked), true_beta, delta=0.12)

    def test_floors_and_scoring(self):
        e = self.dev[0]
        order = base.grid_order(e)
        uni = replay.score_event(replay.floor_uniform(order), e)
        self.assertGreater(uni["primary_brier"], 0)
        perfect = {x.driver: {"p_win": float(x.position == 1), "p_top3": float(x.position <= 3),
                              "p_top10": float(x.position <= 10), "exp_pos": float(x.position)} for x in e.entrants}
        self.assertEqual(replay.score_event(perfect, e)["primary_brier"], 0.0)

    def test_paired_bootstrap_sign(self):
        bs = replay.paired_bootstrap([-0.05] * 8 + [-0.01] * 3, seed=1, n_boot=2000)
        self.assertLess(bs["upper95_one_sided"], 0)

    def test_output_identity_never_stable(self):
        self.assertEqual(base.MODEL_ID, "Baseline_2027_Grid_v1")
        self.assertNotIn("STABLE", base.STATUS.replace("NOT_PROMOTED", ""))
        out = tempfile.mkdtemp()
        rep = replay.run(SNAP, (1, 2), out, n_sims=200)
        self.assertEqual(rep["meta"]["scope"], "DEVELOPMENT")
        with open(os.path.join(out, "baseline_replay_forecasts.json")) as f:
            txt = f.read()
        self.assertNotIn("Engine_2026-06-07", txt)
        self.assertNotIn("stable_baseline", txt)
        json.loads(txt)


if __name__ == "__main__":
    unittest.main()
