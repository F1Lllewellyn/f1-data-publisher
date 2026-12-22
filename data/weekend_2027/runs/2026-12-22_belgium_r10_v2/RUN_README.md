# Belgium 2026 (R10) weekend run, pipeline v1 after Codex R418-1..3 fixes

Code commit ffb1c5c43, 10,000 simulations, mode replay_2026. RETROSPECTIVE_RECONSTRUCTION,
readiness_demonstrated=false, in-sample development round, not confirmatory. The earlier
run (2026-12-20_belgium_r10_v1, code ab98cc78e) is kept unchanged.

- `run/`: entry list = Q5 result-entrant proxy (22). LOCKED_RECONSTRUCTED, lock sha256
  4592262adf218913b5c0dbce69e77df3b9b921f4465b3b870457fefc3bc8af67.
- `run_fia/`: entry list = frozen FIA Belgian entry list (heading 2026BELGIANGRANDPRIX,
  Title Entry List, document sha256 32982dad...), mapped through the frozen Jolpica register.
  Entry list vs proxy: SAME. LOCKED_RECONSTRUCTED, lock sha256
  ad6ae896e81902d75ecb60bf5b52bd6dafb42c72f681c3dac2e207a255cf80ba.
- Both pass the stricter verifier (VERIFY_REPORT.json, VERIFY_REPORT_fia.json): outer receipt =
  store manifest, timetable recomputed from the crosswalk, session membership, capture identity,
  C1/C2 and lap evidence, history/selection/schedule digests, earlier-weekend history re-derived,
  entry list identity and 2026 field, gate re-run, code binding, forecasts recomputed byte-identical.
- Forecasts (baseline and challenger) are identical to the v1 run, which equals the PR 416 bench
  R10 lock. Only binding fields differ (code_config_sha256, frozen_inputs_sha256, captures, common_inputs).
- The v1 run also passes the new verifier with --allow-code-drift (its code differs; V7 recomputes).
- Other rounds (2,000 sims, OTHER_ROUNDS_R7-R12_summary.jsonl): R7, R8, R9, R11 MISSED (practice not
  captured by the bot before the cutoff), R12 SEALED_NOT_RUN. Same statuses as v1.
- Capture times are the 2026 bot's own claims (snapshot folder + committer time). Not a proof of
  real-time availability, not a prospective lock, not evidence of accuracy.
