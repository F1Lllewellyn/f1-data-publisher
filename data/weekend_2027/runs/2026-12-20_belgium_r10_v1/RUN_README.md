# Belgium 2026 (R10) weekend run, pipeline v1 (first milestone)

Code commit ab98cc78e, 10,000 simulations, mode replay_2026. RETROSPECTIVE_RECONSTRUCTION,
readiness_demonstrated=false, in-sample development round, not confirmatory.

- Inputs: the 2026 bot's own practice captures (history/session_data_processor), durable
  FP1 07-17 14:17:18Z, FP2 07-18 09:46:03Z, FP3 07-18 12:39:25Z; input cutoff 07-18 13:00Z;
  publish deadline 13:30Z (Q 14:00Z). Entry list = Q5 result-entrant proxy (22).
- Result: LOCKED_RECONSTRUCTED, lock sha256 205b56c048a9d176... Verifier: all checks PASS,
  forecasts recomputed byte-identical (VERIFY_REPORT.json). Forecasts equal the PR 416 bench R10 lock.
- Score after the race (in-sample): primary Brier baseline 0.3599, challenger 0.3152,
  order floor 0.5455, uniform floor 0.4091.
- Other rounds with bot captures (OTHER_ROUNDS_R7-R12_summary.jsonl, 2,000 sims): R7, R8, R9, R11
  MISSED_DEADLINE (a required practice session not captured before the cutoff); R12 SEALED_NOT_RUN.
- OPENF1_CROSSCHECK_2026-12-20.json: the same three sessions fetched today from OpenF1 with the
  2027 REST capture path. Laps and drivers identical; tyre_age_at_start revised on 5/6/13 stints.
