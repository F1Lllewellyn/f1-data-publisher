# Leakage trace and exposure record v1 (2026-12-19)

Sealed values were not inspected to write this. Each entry says what path could
carry R12-23 information and what the replay does about it.

| # | Path | Exposure | Mitigation in this replay |
|---|---|---|---|
| 1 | `data/model_2027/snapshots/jolpica_2026-12-17/results_2026.json`, `qualifying_2026.json` | Aggregate files mix R1-11 and sealed R12-23 outcomes. `Snapshot.events()` in the v1-v3 runs parsed all rounds into memory (never used in fits: `available_before`/`assert_no_sealed` guarded them). | Replay reads the R1-11 working view `data/replay_2026/dev_view_2026-12-19/jolpica/`, built once by identity filter and hash-bound to the originals. `DevViewSnapshot` never opens the originals' 2026 files during a replay run (deny-by-default for any season-2026+ file except `schedule_2026.json`, 2026-12-22). Correction 2026-12-22 (R416-4): `build_dev_view` DOES open the mixed originals once, to filter them by round identity; it prints, scores and summarises nothing. Originals unchanged. |
| 2 | `data/model_2027/snapshots/openf1_practice_2026-12-17/openf1_practice_2026.json` | Holds practice laps for all 23 rounds (not outcomes, but retrieval of sealed rounds is blocked). | Replay reads the practice view (R1-11 meetings only); every session passes `Firewall.guard_meeting`; an unknown meeting fails closed. |
| 3 | `history/session_data_processor/` (meetings 1292-1302, 1308) | Sealed-round captures, including qualifying and race endpoints. | Provenance manifest records git-tree metadata only for these; `sealed_files_opened` is asserted 0. |
| 4 | Rev 4 stability check (2026-12-16/17) | Saw R12-23 outcomes; already recorded by the diagnostic-only amendment. | No change: block stays diagnostic-only, never an independent test. |
| 5 | Model fit windows | Baseline/challenger history comes from `available_before` / `quali_history_before`. | Replay re-checks every fit window with `Firewall.guard_feature_window` and fails if any result used is not strictly before the cutoff. |
| 6 | Jolpica schedule | Pre-season calendar metadata for all 23 rounds (no outcomes). | Allowed: used for identity and the D2 deadline only. |

Loader trace: `loader_trace.json` in each run lists every I/O call in
`scripts/replay_2026` and `scripts/model_2027`; the only network-module import is
`socket` in `fault_harness_v1.py`, used to disable sockets.
