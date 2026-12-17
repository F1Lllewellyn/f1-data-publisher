"""Codex C1-R / C2-R regressions: sealed races never enter any fit or feature
history, one-shot diagnostic custody, and fail-closed roster scoring.

Sealing is exercised synthetically by re-pointing the sealed block onto
development rounds (9-23), so no real sealed race is forecast or scored here.
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "model_2027"))

import baseline_2027_grid_v1 as base  # noqa: E402
import challenger_2027_v1 as ch  # noqa: E402
import model2027_data_v1 as data  # noqa: E402
import replay_2027_v1 as replay  # noqa: E402

SNAP = os.path.join(ROOT, "data", "model_2027", "snapshots", "jolpica_2026-12-17")
PRAC = os.path.join(ROOT, "data", "model_2027", "snapshots", "openf1_practice_2026-12-17")
SYNTH_SEALED = tuple(range(9, 24))  # synthetic: R9.. sealed, so R8 is the last open round


class TestSealedNeverTrains(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap = data.Snapshot(SNAP)
        cls.events = cls.snap.events()
        cls.practice = ch.Practice(PRAC)
        cls.r = {e.round: e for e in cls.events if e.season == 2026}

    def _keys(self, evs):
        return {(e.season, e.round) for e in evs}

    def test_later_sealed_target_never_learns_from_earlier_sealed_round(self):
        with mock.patch.object(data, "SEALED_ROUNDS", SYNTH_SEALED):
            target = self.r[10]  # synthetic sealed target; R9 is an earlier sealed round
            for gate in ("pre_weekend", "post_qualifying"):
                p = base.fit_params(target, gate, self.events, self.snap.final_standings)
                used = {tuple(x) for x in p["train_events_static"]} | {tuple(x) for x in p["train_events_dynamic"]}
                self.assertFalse(any(s == 2026 and r >= 9 for s, r in used), (gate, sorted(used)))
                self.assertIn((2026, 8), used)
                fc = ch.forecast(target, gate, self.events, self.snap.final_standings, list(ch.LAYER_ORDER),
                                 self.practice, n_sims=200)
                self.assertFalse(any(s == 2026 and r >= 9 for s, r in fc["params"]["train_events_layers"]))
                for hist in (ch._prior_2026(target, self.events, target.gate_times[gate]),
                             data.available_before(self.events, target.gate_times[gate])):
                    self.assertFalse(any(s == 2026 and r >= 9 for s, r in self._keys(hist)))
            # pre-weekend order of a sealed target is built from the last open round, not R9
            order = base.prior_order(target, self.events, self.snap.final_standings)
            r8 = [x.driver for x in sorted(self.r[8].entrants, key=lambda x: x.position)]
            self.assertEqual([d for d in r8 if d in order][:5], order[:5])

    def test_pu_dnf_history_excludes_sealed(self):
        with mock.patch.object(data, "SEALED_ROUNDS", SYNTH_SEALED):
            with_seal = ch.pu_dnf(self.r[10], "post_qualifying", self.events, 0.2)
        frozen_at_r9 = ch.pu_dnf(self.r[9], "post_qualifying", self.events, 0.2)
        self.assertEqual(with_seal, frozen_at_r9)

    def test_assert_no_sealed_guard(self):
        with self.assertRaises(data.SealedDataError):
            data.assert_no_sealed([e for e in self.events if e.season == 2026 and e.round == 15], "x")


class TestOneShotCustody(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.binding = {"model": "m", "code_commit": "abc", "snapshot_manifest_sha256": "h", "rounds": [12],
                        "n_sims": 10}

    def _freeze(self, binding=None, release="2026-01-01T00:00:00+00:00"):
        with open(os.path.join(self.d, data.FREEZE_FILE), "w") as f:
            json.dump({"binding": binding or self.binding, "release_not_before_utc": release}, f)

    def test_no_freeze_refused(self):
        with self.assertRaises(data.SealedDataError):
            data.claim_sealed_diagnostic(self.binding, self.d)

    def test_second_run_refused_and_receipt_not_overwritten(self):
        self._freeze()
        path = data.claim_sealed_diagnostic(self.binding, self.d)
        with open(path) as f:
            first = f.read()
        with self.assertRaises(data.SealedDataError):
            data.claim_sealed_diagnostic(self.binding, self.d)
        with open(path) as f:
            self.assertEqual(f.read(), first)

    def test_binding_mismatch_refused(self):
        self._freeze()
        other = dict(self.binding, code_commit="different")
        with self.assertRaises(data.SealedDataError):
            data.claim_sealed_diagnostic(other, self.d)

    def test_before_release_point_refused(self):
        future = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=30)).isoformat()
        self._freeze(release=future)
        with self.assertRaises(data.SealedDataError):
            data.claim_sealed_diagnostic(self.binding, self.d)

    def test_token_alone_cannot_run_replay(self):
        out = os.path.join(tempfile.mkdtemp(), "diag")
        with self.assertRaises(data.SealedDataError):
            replay.run(SNAP, (12,), out, unseal_token=data.UNSEAL_TOKEN, n_sims=10, diag_dir=self.d)
        self.assertFalse(os.path.exists(out))

    def test_repo_has_no_freeze_or_receipt_yet(self):
        self.assertFalse(os.path.exists(os.path.join(data.SEALED_DIAG_DIR, data.FREEZE_FILE)))
        self.assertFalse(os.path.exists(os.path.join(data.SEALED_DIAG_DIR, data.RECEIPT_FILE)))


class TestRosterFailClosed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap = data.Snapshot(SNAP)
        cls.events = cls.snap.events()
        cls.e = [e for e in cls.events if e.season == 2026 and e.round == 1][0]
        cls.order = base.grid_order(cls.e)
        cls.probs = replay.floor_uniform(cls.order)

    def test_missing_driver_rejected(self):
        p = {self.order[0]: {"p_win": 1.0, "p_top3": 1.0, "p_top10": 1.0, "exp_pos": 1.0}}
        with self.assertRaises(data.RosterMismatchError):
            replay.score_event(p, self.e)

    def test_extra_driver_rejected(self):
        p = dict(self.probs, ghost={"p_win": 0, "p_top3": 0, "p_top10": 0, "exp_pos": 22})
        with self.assertRaises(data.RosterMismatchError):
            replay.score_event(p, self.e)

    def test_duplicate_in_order_rejected(self):
        with self.assertRaises(data.RosterMismatchError):
            replay.score_event(self.probs, self.e, self.order + [self.order[0]])

    def test_complete_roster_scores_all_drivers(self):
        self.assertEqual(replay.score_event(self.probs, self.e, self.order)["n_drivers"], len(self.e.entrants))

    def test_replay_counts_failed_opportunity(self):
        real = base.forecast

        def drop_one(*a, **k):
            fc = real(*a, **k)
            if fc is not None:
                d = fc["order"].pop()
                fc["probs"].pop(d)
            return fc
        with mock.patch.object(base, "forecast", drop_one):
            rep = replay.run(SNAP, (1,), tempfile.mkdtemp(), n_sims=50)
        s = rep["summary"]["post_qualifying"]
        self.assertEqual((s["n_opportunities"], s["n_failed"], s["n_events"]), (1, 1, 0))
        self.assertEqual(rep["meta"]["evidence_class"], "RETROSPECTIVE_RECONSTRUCTION")


if __name__ == "__main__":
    unittest.main()
