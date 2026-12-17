"""Offline tests for Challenger_2027_v1 features, fitting and the selection runner (no network)."""
import copy
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "model_2027"))

import challenger_2027_v1 as ch  # noqa: E402
import replay_2027_v1 as replay  # noqa: E402
import select_challenger_2027_v1 as sel  # noqa: E402
from model2027_data_v1 import SealedDataError, Snapshot  # noqa: E402

SNAP = os.path.join(ROOT, "data", "model_2027", "snapshots", "jolpica_2026-12-17")
PRAC = os.path.join(ROOT, "data", "model_2027", "snapshots", "openf1_practice_2026-12-17")


class TestModel2027Challenger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap = Snapshot(SNAP)
        cls.events = cls.snap.events()
        cls.dev = [e for e in cls.events if e.season == 2026 and e.round <= 11]
        cls.practice = ch.Practice(PRAC)

    def test_every_2026_constructor_has_a_pu_family(self):
        teams = {x.constructor for e in self.events if e.season == 2026 for x in e.entrants}
        self.assertEqual(teams - set(ch.PU_FAMILY), set())

    def test_every_circuit_has_a_track_type(self):
        circuits = {e.circuit for e in self.events}
        self.assertEqual(circuits - set(ch.TRACK_TYPE), set())

    def test_round1_pre_weekend_has_no_2026_signal(self):
        e = self.dev[0]
        f = ch.features(e, "pre_weekend", self.events, ("team_pace", "teammate_gap", "track_affinity"), self.practice)
        for name, vals in f.items():
            self.assertTrue(all(v == 0.0 for v in vals.values()), name)
        fc = ch.forecast(e, "pre_weekend", self.events, self.snap.final_standings,
                         list(ch.LAYER_ORDER), self.practice, n_sims=500)
        self.assertTrue(all(g == 0.0 for g in fc["params"]["gammas"].values()))

    def test_features_ignore_future_events(self):
        """Corrupting every later event's qualifying must not change a forecast's features."""
        e = self.dev[6]
        layers = ("team_pace", "teammate_gap", "track_affinity")
        before = ch.features(e, "post_qualifying", self.events, layers, self.practice)
        mutated = copy.deepcopy(self.events)
        for m in mutated:
            if m.race_time > e.race_time:
                m.quali = {d: 1.0 + i for i, d in enumerate(m.quali)}
        target = [m for m in mutated if m.key == e.key][0]
        after = ch.features(target, "post_qualifying", mutated, layers, self.practice)
        self.assertEqual(before, after)

    def test_practice_respects_gate(self):
        e = [x for x in self.dev if not x.sprint][1]
        self.assertEqual(self.practice.for_event(e, e.gate_times["pre_weekend"]), {})
        lr = self.practice.for_event(e, e.gate_times["post_fp3"])
        self.assertGreaterEqual(len(lr), 5)
        self.assertGreaterEqual(min(lr.values()), 0.0)
        self.assertLessEqual(max(lr.values()), ch.LONGRUN_CAP_PCT)

    def test_pu_dnf_uses_2026_only_and_shrinks(self):
        e = self.dev[5]
        p = ch.pu_dnf(e, "post_qualifying", self.events, 0.2)
        self.assertTrue(all(0.0 < v < 1.0 for v in p.values()))
        r1 = ch.pu_dnf(self.dev[0], "post_qualifying", self.events, 0.2)
        self.assertTrue(all(abs(v - 0.2) < 1e-12 for v in r1.values()))

    def test_c4_pu_opportunities_include_dns(self):
        # DR-2026-12-17-017: PU-family opportunities count every entrant, DNS included
        r1 = self.dev[0]
        p_field = 0.2
        p = ch.pu_dnf(self.dev[1], "post_qualifying", self.events, p_field)
        for x in self.dev[1].entrants:
            fam = ch.PU_FAMILY.get(x.constructor, x.constructor)
            opp = [y for y in r1.entrants if ch.PU_FAMILY.get(y.constructor, y.constructor) == fam]
            dnf = sum(not y.finished for y in opp)
            want = (ch.PU_PRIOR_OPPORTUNITIES * p_field + dnf) / (ch.PU_PRIOR_OPPORTUNITIES + len(opp))
            self.assertAlmostEqual(p[x.driver], want, places=12)

    def test_challenger_probabilities_coherent(self):
        e = self.dev[7]
        fc = ch.forecast(e, "post_qualifying", self.events, self.snap.final_standings,
                         list(ch.LAYER_ORDER), self.practice, n_sims=1000)
        s = replay.coherence(fc["probs"])
        self.assertLessEqual(s["win"], 1.0 + 1e-9)
        self.assertLessEqual(s["top3"], 3.0 + 1e-9)
        self.assertLessEqual(s["top10"], 10.0 + 1e-9)
        self.assertGreater(s["top10"], 9.0)
        self.assertEqual(fc["model"], "Challenger_2027_v1")
        self.assertNotIn("STABLE", fc["status"].replace("NOT_PROMOTED", ""))
        for s_, r in fc["params"]["train_events_layers"]:
            self.assertTrue(s_ == 2026 and r < e.round)

    def test_selection_refuses_sealed_rounds(self):
        with self.assertRaises(SealedDataError):
            sel.run(SNAP, PRAC, tempfile.mkdtemp(), rounds=(11, 12), n_sims=10)


if __name__ == "__main__":
    unittest.main()
