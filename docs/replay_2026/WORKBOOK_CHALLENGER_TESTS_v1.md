# Workbook ideas as named challenger tests on the 2026 replay bench (plan v1)

**Added:** 2026-12-19 03:55Z, on Matt's approval relayed from the project chat
(2026-12-19 ~03:45Z). This is Addendum 2 to the offseason replay plan
(Drive 1MUYoYtyB4_YmqKJPdz9sgyAQ01_DLrj_; Addendum 1 = lock rule D2).
Offline only. Sealed 2026 R12-23 stay sealed. Adding any of these ideas to the
2027 model is a separate decision for Matt.

## Common rules for all four tests
- **Bench:** `scripts/replay_2026/` (PR #416). Each test is a named challenger
  variant scored by the same D2 gate, append-only store and scoring contract.
- **Reference:** the frozen v17-style baseline, `Baseline_2027_Grid_v1`
  (the coded descendant of v17, grid/prior order + one DNF rate). At the scored
  `lock_d2` gate no qualifying data is allowed, so the baseline uses its
  pre-weekend prior order there, not the v17 qualifying order.
- **Scored on:** locked pre-race forecasts only: `LOCKED_RECONSTRUCTED`
  opportunities, 2026 R1-11, with every MISSED/HOLD opportunity kept in the
  denominator. Primary metric and paired event bootstrap exactly as the
  existing replay (DR-013/016/017). Pre-registered before running, run once,
  no tuning after seeing results.
- **Honest limit:** R1-11 already chose the v3 challenger layers, so every
  result here is a development diagnostic, not confirmatory. Only locked 2027
  races can support promotion.
- **Code location when built:** `scripts/replay_2026/challengers/` (one module
  per test), pre-registration in this file, outputs in
  `data/replay_2026/runs/<date>_workbook_tests_v1/`.

## The four tests
| ID | Workbook idea | Test definition (to pre-register) | Gate / lane | C01 catalogue row |
|---|---|---|---|---|
| WB-T1 | Post-start update | Update win/top-3/top-10 after lap 1 from lap-1 position changes. | **Cannot** be a pre-qualifying lock: it needs race data. Run as a separate unscored `post_start` diagnostic lane against the baseline's post-qualifying forecast. It never counts toward the scored D2 gate. | pending (C01 is being written in the evolution-history thread; link added when filed) |
| WB-T2 | FP3 pace | Add FP3 long/short-run pace to the team-pace layer. Today's challenger excludes FP3 by pre-registration amendment 1, so this is a true untested variant. Normal weekends only (sprint weekends have no FP3). | `lock_d2`, scored | pending |
| WB-T3 | Track-type weights | Workbook race-type templates as track-type weights. Overlaps the existing `track_affinity` layer, which failed selection in v3 at every gate (upper bound +0.0012 to +0.0037). Test the workbook's own weighting, not a re-run of that layer. | `lock_d2`, scored | pending |
| WB-T4 | Midfield conversion | Adjustment for how often cars starting in the midfield (prior-order 6-15) convert to points/top-10 finishes. | `lock_d2`, scored | pending |

## Target date
- **Bench ready:** PR #416 merged (needs green CI and Codex no-open review;
  Codex is paused until after Wed 2026-12-23).
- **Target run date: Monday 2026-12-28**, or the first working day after PR #416
  merges if that is later. Pre-registration of WB-T1..T4 is committed before
  that run; results go to Matt as a short brief, with any 2027 adoption as a
  separate decision.
