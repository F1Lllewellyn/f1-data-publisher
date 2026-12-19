# Addendum A2 to the engine evolution history (2026-12-19)

A dated addition found while doing sprint item C03. The original history and addendum A1 stay as they are.

| ID | Section | Correction | Evidence |
|---|---|---|---|
| A2-1 | §5 (Stage 4) | §5 already notes forecast rows from Barcelona to round 16. The full count is larger: **636 locked bundle manifests (212 per lane x 3 lanes) for rounds 7-18**, through Austin. They cover the gates `pre_weekend`, `post_fp3`, `post_qualifying`, `race_result` and `post_event`. Each was committed to main by `github-actions[bot]` within seconds of its lock time. | `history/forecast_bundles/` on main; `C03_automated_bundle_locks_2026.csv` |
| A2-2 | §4 (the producer) | Up to R16 those bundles carry the label `Engine_2026-06-07_STABLE`, and from R17 `StableBaseline_LanePolicy_v1`. Both come from the same heuristic producer. The finding "no model-logic change from 06-11 to 12-16" stands. | Bundle metadata `engine_lane_config` |
| A2-3 | §6 (why nothing was scoreable) | The main reason, alongside the missing cutoff contract that PR #311 cited, is **the roster**. In R7-R11, 45 of 49 forecast-gate locks list 23-33 distinct drivers, because FP1 reserve drivers were included. Several gates also have many locks each (up to 15), so no single forecast is defined. | C03 and C04 (`F7`, `F4`) |
| A2-4 | §9 and §10 (lessons and recommendations) | Add a lesson: check the forecast roster against the race entry list before lock, and allow one lock per gate. | C04 build order |
