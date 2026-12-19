# C03. Historical forecast custody ledger (2026-12-19)

Sprint item C03. It inventories every historical forecast artifact found and classifies it. **Nothing here is scored.** For sealed rounds 12-23 the ledger holds custody metadata only: paths, hashes, times and driver counts. No forecast or result values were read or copied.

**Files:**
- `C03_forecast_custody_ledger.csv`: 60 rows: 7 June items, the June 12 producer test, 48 summary rows for the automated chain (one per event and gate), then Austin, Mexico, São Paulo and PR #311.
- `C03_automated_bundle_locks_2026.csv`: all 212 automated stable-lane bundle locks on main. Each has its gate, lock time, adding commit and commit time, distinct driver count, lane config, and hours from lock to the first qualifying session and to the race.

## New finding: the automated chain did lock forecasts from June to October [C]

The history said the GitHub producer "ran unattended". It did more than that. `history/forecast_bundles/` on main holds **636 bundle lock manifests** (212 per lane x 3 lanes) for **rounds 7-18** (Barcelona to Austin). Each was committed by `github-actions[bot]` seconds after its `forecast_lock_utc`. The gates were `pre_weekend`, `post_fp3`, `post_qualifying`, `race_result` and `post_event`.

- Up to Kuala Lumpur (R16) the lanes were labelled `Engine_2026-06-07_STABLE`. From Singapore (R17) they were labelled `StableBaseline_LanePolicy_v1`. **The producer behind both labels is the same heuristic** (fixed 2025 team prior, no practice pace).
- **Rosters are mostly wrong.** In the R7-R11 development window there are 49 forecast-gate bundles. **Only 4 have the 22-car race roster.** The rest carry 23-33 distinct drivers. They include FP1 reserve drivers (in the R8 Austria `post_fp3` bundle, for example: Crawford, Beganovic, Browning, Hirakawa, Iwasa and Aron).
- **Several locks per gate.** R10 has 4 `pre_weekend` locks and 13 `post_qualifying` locks. R12 has 33 `post_qualifying` locks. Picking "the" forecast afterwards would be selection, so any diagnostic must use the **first** lock at each gate.
- **The D2 timing would have passed.** The R8, R10 and R11 `post_fp3` locks landed 1.0-1.5 h before qualifying, and the R9-R11 `pre_weekend` locks landed before FP1. The roster, producer and missing event-scoped cutoff contract still fail them. That matches PR #311's finding of 0 scientifically eligible events.
- The two R7-R11 pre-weekend bundles that do have a 22-car roster (R10 `70569f4f54` 08:38:23Z, R11 `d1d6664b9e` 06:25:03Z) match the race entry lists in the repo. Neither is the first lock at its gate.

## Classes used

| Class | Meaning | Items |
|---|---|---|
| RETROSPECTIVE_RECONSTRUCTION | Made after the outcome it describes | Monaco qualifying "predictions"; June backtests |
| TEMPORAL_ELIGIBILITY_UNPROVEN | Plausibly before the session, but the only anchor is a Library creation time or a chat lead | Tracker pole call; v3 race row; v7/v9 DNF rows; v29 pre-race call; Barcelona chat forecast |
| CONTEMPORANEOUS_UNLOCKED | A git or GitHub-server anchor proves the bytes existed before the session, but there was no event-scoped cutoff contract, and roster or producer defects remain | Automated bundles R7-R18; Austin; Mexico; São Paulo |
| NOT A FORECAST | Written after the race, or a producer test | `race_result` and `post_event` gates; `manual_forecast_producer_validation` |
| VALID_LOCKED | Hash-bound, event-scoped D2 lock | **None in 2026** |

## Items Codex asked about specifically

- **Monaco timing (CL-002, CL-003).** The v3 Predictions row PRED-MCO-R-002 (labelled 22:01Z; Library record 22:02:17Z) has no DNF field. Verstappen's DNF figure is 5% in v7 (Library 01:06:10Z) and 6% in v9 (02:10:43Z). Both are typed values. Both come after qualifying, so neither fits D2.
- **Points versus finisher top 10.** Every legacy artifact predicts official finishing position, a points band or official top-N. The 2027 target is rank among classified finishers (DR-016, DR-013). Any diagnostic comparison must convert, and must say so.
- **Mexico (CL-058).** The GitHub server recorded branch creation at 17:02:56Z, before the 20:00Z race. File blobs: README `787a00d9`, forecast rows `211b250d`, evidence zip `dcc0e1e5`. Sealed, values not read.
- **São Paulo (CL-059).** The original is the freeze-commit blob `22fc6286` (server push 15:54:04Z). It is unchanged at the branch head. The 15:57Z and 16:09Z commits only added a penalty note and a weather note. The ledger points to the original, not the weather append. Sealed, values not read.
- **Austin (CL-057).** The "pre-race lock 19:15:33Z" Codex found in chat is the automated bundle `20261025T191533Z/post_qualifying`, commit `3db53c008` at 19:17:21Z. It has 28 distinct drivers, so the roster is invalid and it can't be scored. Sealed.

## What it means for 2027

1. Each gate needs one lock: the first valid lock counts, and the rest are logged but never chosen.
2. The race roster must be checked before lock. FP1 reserve drivers are the main known failure.
3. The engine name must belong to the code that produced the forecast. The `Engine_2026-06-07_STABLE` label sat on a producer that never ran the June engine's logic.
4. Original forecasts stay as they are. Any R1-11 diagnostic is a separate artifact, labelled DIAGNOSTIC, and never relabelled as a live score.

Gaps not closed: GitHub server push receipts for the bot commits on main were not pulled. The Actions run metadata for those commits could anchor them, if anyone ever needs that.
