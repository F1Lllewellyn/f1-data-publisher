# C04. Failure taxonomy for development, rounds 1-11 only (2026-12-19)

Sprint item C04. **Evidence from rounds 1-11 only.** Rounds 12-23 are not reviewed, and no sealed outcome is used. Nothing is scored as live. The counts below use every eligible entrant or opportunity, not chosen anecdotes. Monaco is one case inside those counts, not proof of cause.

**Sources [C]:**
- the Jolpica results snapshot on main (`data/model_2027/snapshots/jolpica_2026-12-17/results_2026.json`)
- the baseline replay scorecard v3 (`data/model_2027/runs/2026-12-17_baseline_dev_r1-11_v3/`)
- the C02 coverage table
- the C03 bundle lock table
- the history and addendum A1

## Taxonomy, with R1-11 evidence

| # | Failure class | Definition | R1-11 evidence (all opportunities) | Prevention | Measurable regression test |
|---|---|---|---|---|---|
| F1 | **Forecast miss** | A valid, on-time forecast that scored badly | Baseline replay, all 22 entrants x 11 events. Mean primary Brier **0.348 at post_fp3** and **0.273 post-qualifying**; a uniform guess scores 0.409. Pre-qualifying gates beat uniform by only 0.06 (90% CI -0.080 to -0.042, 7 events). Grid information is most of the skill. Worst single event: R5 Canada post-qualifying, 0.393, close to uniform. | Treat the pre-qualifying gap as the main science target (practice pace, car health). Judge every layer against the frozen baseline. | Replay scorecard per gate with a CI; a challenger counts only if its upper 95% bound on (challenger − baseline) is below 0 |
| F1a | Forecast miss: non-finish risk | Non-finish probability too low or too high | **51 of 242** entrants did not finish (21%), 7 of them DNS. **10 of 55** starters from grid P1-P5 did not finish (18%). Through R1-5 it was 5 of 25 top-5 starters and 24 of 110 overall (one fewer than an earlier count of 25 that used a different source). The June workbook typed 5-6% for Monaco P2. | Learn the non-finish rate from 2026 entrants with the Jeffreys prior (DR-014); no hand-typed per-driver DNF numbers | Calibration test: predicted vs observed non-finish rate by decile, with a tolerance band; a lint that fails on literal per-driver DNF constants |
| F2 | **Missing input** | A needed input did not exist at lock time, or was never used | The June workbooks had no practice data for Monaco or Barcelona (v21 covered R1-5 only). The 2026 producer never read practice pace. In the October 17 recovery, R1-6 stints were empty in 17 of 30 sessions and race pit in 4 of 6 races. | An input manifest per gate that lists required endpoints and row minimums; a lock without them is MISSED | Fixture test: remove one required endpoint and the gate must emit MISSED_DEADLINE, never a forecast |
| F3 | **Late capture** | Data captured after it was needed, or only in a later backfill | Live capture began at Barcelona FP2 (R7). **All 30 sessions of R1-R6, and 5 sessions in R7-R11 (Barcelona FP1, Austria FP1, Britain FP1 and Sprint, Hungary FP3), exist only through the October 17 recovery.** For R1-R11, every practice snapshot used in replay was fetched on 2026-12-17. | 2027 live capture with fetch time and hash recorded before the cutoff (PR 389/410/414 scope) | Each capture record must have fetched_utc < cutoff_utc and a SHA-256; replay rejects anything else |
| F4 | **Stale or ambiguous publication** | The published forecast is not the one that was locked, or several locks compete | R7-R11 forecast gates: **49 locks across 5 events, with up to 15 at a single gate** (R11 post-qualifying). No pre-race-labelled lock was made after the race started. Several locks per gate, plus a moving `latest/` pointer, make "the" forecast ambiguous. | One lock per gate: the first valid one counts, and later ones are logged as superseded and never selectable | A second lock attempt at the same gate is refused, or written as SUPERSEDED, and the scorer reads only the first |
| F5 | **Mislabelled scope** | The label claims a model, session or method that wasn't used | The `Engine_2026-06-07_STABLE` label appears on **every** R7-R11 bundle, from a heuristic producer that never ran the June engine. The v21 "Spain FP3" label covered R1-5 practice. "Monte Carlo" sheets were typed values. The pipeline contract versions v16-v27 collide with workbook v16-v29. | Engine name and version come from the code's own constant and hash, never from configuration text | Bundle metadata must include the producer's git SHA and model ID, and a test fails if the model ID is not registered in `scripts/model_2027` |
| F6 | **Target mismatch** | The forecast and the scorer measure different things | Legacy artifacts predict official position, points band and official top-N. The 2027 target is rank among classified finishers (DR-013, DR-016). The v26/v27 "losses" were blank rows, scored as zero. | One target definition in code, shared by the forecaster and the scorer | Scorer unit tests (already in `tests/test_model2027_*`) plus a test that a forecast missing any driver row fails rather than scoring zero |
| F7 | **Source failure** | The provider returned errors, headers only or partial lists | R1-R11: driver lists short in 5 of the 30 recovered R1-6 sessions (8-19 of 22). Race control empty in 10 of 21 R1-6 practice and qualifying sessions. The library enrichment is patchy by endpoint. Repo snapshots R7-R11 have no error files. | Classify every pull as COMPLETE, PARTIAL, HEADER_ONLY or ERROR. A roster check against the entry list is required. | A roster test: the forecast roster must equal the race entry list (22) before lock. This alone would have rejected **45 of 49** R7-R11 legacy locks. |
| F8 | **Custody loss** | Evidence existed but was lost or held only in one fragile place | The June workbooks lived only in the ChatGPT Library until December 18. No v14 file. Post-race reviews after R7 are missing. Actions artifacts from before 2026-09-19 have expired. | The Drive archive with manifest and read-back, already in place. Forecasts committed with a hash at lock. | Manifest audit: every forecast ID in the ledger resolves to a Drive or git object whose SHA matches |

## The roster defect (F7) dominates the legacy record

In R7-R11, 45 of 49 forecast-gate locks carried 23-33 distinct drivers, usually because FP1 reserve drivers were treated as race entrants. That one defect makes the legacy chain unscoreable even where its timing would have met D2 (R8, R10 and R11 `post_fp3` locks landed 1.0-1.5 h before qualifying). The fix is cheap: check the forecast against the race entry list before lock. It belongs in the 2027 lock gate.

## What to build first, in order

1. **Roster equality before lock (F7).** It removes the biggest known defect, cheaply.
2. **One lock per gate, first valid wins (F4).**
3. **An input manifest with MISSED on gaps (F2), plus capture before the cutoff (F3).** Both are mostly in the live capture PRs.
4. **Producer identity from code (F5).**
5. **The science target: pre-qualifying skill (F1).** This is where the model can actually improve.

F6 and F8 already have controls in place: the scorer tests and the Drive archive.
