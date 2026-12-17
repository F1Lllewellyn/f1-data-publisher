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
    SEALED_ROUNDS, SealedDataError, Snapshot, SnapshotIntegrityError, available_before,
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

    def test_sealed_rounds_refused_with_no_override(self):
        sealed = [e for e in self.events if e.season == 2026 and e.round in SEALED_ROUNDS]
        self.assertEqual(len(sealed), 12)
        for tok in (None, "wrong-token", "I_AM_THE_PREREGISTERED_ONE_SHOT_2026_H2_DIAGNOSTIC"):
            with self.assertRaises(SealedDataError):
                check_unsealed(sealed, tok)
            with self.assertRaises(SealedDataError):
                replay.run(SNAP, (12,), tempfile.mkdtemp(), unseal_token=tok, n_sims=10)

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

    def _synthetic_event(self, status_by_pos):
        """Copy of dev round 1 with chosen (positionText, status) at given official ranks."""
        import copy
        e = copy.deepcopy(self.dev[0])
        for x in e.entrants:
            if x.position in status_by_pos:
                x.position_text, x.status = status_by_pos[x.position]
        fin = sorted((x for x in e.entrants if x.finished), key=lambda x: x.position)
        e.finisher_rank = {x.driver: i for i, x in enumerate(fin, start=1)}
        return e

    def test_numeric_retired_dns_dsq_are_misses_inside_top10(self):
        for ptext_status in (("8", "Retired"), ("8", "Disqualified"), ("8", "Engine"), ("W", "Did not start"),
                             ("D", "Disqualified"), ("R", "Lapped")):
            e = self._synthetic_event({8: ptext_status})
            x = [y for y in e.entrants if y.position == 8][0]
            self.assertFalse(x.finished, ptext_status)
            probs = replay.floor_uniform([y.driver for y in e.entrants])
            miss = dict(probs, **{x.driver: {"p_win": 0.0, "p_top3": 0.0, "p_top10": 0.0, "exp_pos": 8.0}})
            hit = dict(probs, **{x.driver: {"p_win": 0.0, "p_top3": 0.0, "p_top10": 1.0, "exp_pos": 8.0}})
            self.assertLess(replay.score_event(miss, e)["primary_brier"], replay.score_event(hit, e)["primary_brier"])
            # the official P11 car moves up to finisher rank 10 and becomes a top-10 hit
            p11 = [y for y in e.entrants if y.position == 11][0]
            if p11.finished:
                self.assertEqual(e.finisher_rank[p11.driver], 10)

    def test_c3_top10_is_rank_among_finishers_not_official_position(self):
        # DR-2026-12-17-016 (Codex C3-A): official P8 retires, official P11 is a top-10 hit
        e = self._synthetic_event({p: (str(p), "Finished") for p in range(1, 12)} | {8: ("8", "Retired")})
        p8 = [y for y in e.entrants if y.position == 8][0]
        p11 = [y for y in e.entrants if y.position == 11][0]
        self.assertTrue(p11.finished)
        self.assertEqual(e.finisher_rank[p11.driver], 10)
        probs = replay.floor_uniform([y.driver for y in e.entrants])
        hit = dict(probs, **{p11.driver: {"p_win": 0.0, "p_top3": 0.0, "p_top10": 1.0, "exp_pos": 11.0}})
        miss = dict(probs, **{p11.driver: {"p_win": 0.0, "p_top3": 0.0, "p_top10": 0.0, "exp_pos": 11.0}})
        self.assertLess(replay.score_event(hit, e)["primary_brier"], replay.score_event(miss, e)["primary_brier"])
        self.assertNotIn(p8.driver, e.finisher_rank)
        # with >= 10 finishers there are exactly 10 top-10 hits
        self.assertGreaterEqual(len(e.finisher_rank), 10)
        self.assertEqual(sum(r <= 10 for r in e.finisher_rank.values()), 10)

    def test_c4_nonfinish_denominator_counts_every_entrant_including_dns(self):
        # DR-2026-12-17-017 (Codex C4-A): p_dnf = (non-finishers + 0.5) / (entrants + 1),
        # entrants include cars that did not start (round 1 has two DNS: W / Did not start)
        r1 = self.dev[0]
        dns = [x for x in r1.entrants if x.position_text == "W"]
        self.assertGreaterEqual(len(dns), 1)
        self.assertTrue(all(not x.finished for x in dns))
        r2 = base.fit_params(self.dev[1], "post_qualifying", self.events, self.snap.final_standings)
        n = len(r1.entrants)
        nonfin = sum(not x.finished for x in r1.entrants)
        self.assertEqual(r2["dnf_opportunities_2026"], n)
        self.assertAlmostEqual(r2["p_dnf"], round((nonfin + 0.5) / (n + 1.0), 6), places=9)
        self.assertIn("incl. DNS", r2["dnf_prior"])
        self.assertNotIn("starts only", r2["dnf_prior"])

    def test_lapped_and_plus_laps_are_finishers(self):
        e = self._synthetic_event({9: ("9", "Lapped"), 10: ("10", "+2 Laps")})
        self.assertTrue(all(y.finished for y in e.entrants if y.position in (9, 10)))

    def test_real_dev_numeric_retirements_are_non_finishers(self):
        cases = {(6, "sainz"), (7, "leclerc"), (7, "antonelli"), (7, "bearman"), (9, "max_verstappen")}
        found = {(e.round, x.driver) for e in self.dev for x in e.entrants
                 if x.position_text.isdigit() and x.status == "Retired"}
        self.assertEqual(found, cases)
        for e in self.dev:
            for x in e.entrants:
                if (e.round, x.driver) in cases:
                    self.assertFalse(x.finished)
                    self.assertNotIn(x.driver, e.finisher_rank)
            fin = [x for x in e.entrants if x.finished]
            self.assertEqual(sorted(e.finisher_rank.values()), list(range(1, len(fin) + 1)))
            # beta-fit finishing order and DNF count use the same definition
            self.assertEqual(len(base.finishing_ranks(e, base.grid_order(e))), len(fin))

    def test_unknown_classification_holds(self):
        import model2027_data_v1 as data
        row = {"Driver": {"driverId": "x"}, "Constructor": {"constructorId": "y"}, "grid": "1", "position": "1",
               "positionText": "?", "status": "Finished", "number": "1"}
        with self.assertRaises(data.OutcomeHoldError):
            data.Entrant(row)
        with self.assertRaises(data.OutcomeHoldError):
            data.Entrant(dict(row, positionText="1", status=""))

    def test_dnf_rate_uses_no_pre_2026_history(self):
        r1 = base.fit_params(self.dev[0], "post_qualifying", self.events, self.snap.final_standings)
        self.assertEqual(r1["p_dnf"], 0.5)  # Jeffreys prior, no 2026 starts yet
        self.assertEqual(r1["dnf_opportunities_2026"], 0)

    def test_seeded_determinism(self):
        e = self.dev[0]
        a = base.forecast(e, "pre_weekend", self.events, self.snap.final_standings, n_sims=1000)
        b = base.forecast(e, "pre_weekend", self.events, self.snap.final_standings, n_sims=1000)
        self.assertEqual(a["probs"], b["probs"])

    def test_targets_have_exact_cardinality(self):
        for e in self.dev:
            pos = sorted(x.position for x in e.entrants)
            self.assertEqual(pos, list(range(1, len(pos) + 1)), e)
            # exactly min(K, finishers) hits exist for each target
            n_fin = len(e.finisher_rank)
            for k in (1, 3, 10):
                self.assertEqual(sum(r <= k for r in e.finisher_rank.values()), min(k, n_fin))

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
