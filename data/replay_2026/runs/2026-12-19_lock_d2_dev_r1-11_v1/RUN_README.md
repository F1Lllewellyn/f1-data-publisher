# 2026-12-19 lock_d2 development replay, 2026 R1-11 (v1)

Code commit 45b94d8f7fa9f781085a4236534569c41ad50f74, 10,000 simulations, Python 3.13.
`RETROSPECTIVE_RECONSTRUCTION`, `readiness_demonstrated=false`, development scope,
**not confirmatory**. The challenger's layers were chosen on these same rounds (v3,
post_fp3), so the gap below is in-sample and is not evidence that the challenger is better.

## Opportunity ledger (23 rounds)
- R1-11: 11 opportunities, 11 `LOCKED_RECONSTRUCTED`, 0 MISSED, 0 HOLD.
  Smallest margin between the last admitted practice lap and the cutoff: 85 min (Australia FP3).
- R12-23: `SEALED_NOT_RUN`, metadata only; no sealed file was opened.
- Identity: all 23 rounds agree across formula1.com, Jolpica and OpenF1 on format and
  qualifying-type start. Notes: R16 is filed by OpenF1 under country "Bahrain" (Kuala Lumpur);
  Jolpica gives the R4 Miami race start as 20:00Z, OpenF1 17:00Z (not used by D2; it does affect
  the 2027 package's post-qualifying gate and result-availability heuristic, worth a separate check);
  the Britain fantasy-lock source conflict cannot move the deadline (Sprint Qualifying is earlier).
- Roster: proxy (race entrants incl. DNS). 6 rounds consistent, 5 flagged only for
  practice-only reserve drivers.

## Scores at lock_d2 (event mean primary Brier, lower is better)
| | all 11 | normal (7) | sprint (4) |
|---|---|---|---|
| Baseline_2027_Grid_v1 | 0.3416 | 0.3481 | 0.3303 |
| Challenger_2027_v1 (team pace + PU) | 0.3166 | 0.3226 | 0.3060 |
| Uniform floor | 0.4091 | | |
| Gate-order floor | 0.5372 | 0.5584 | 0.5000 |
Challenger minus baseline: mean -0.0250, paired bootstrap 90% interval [-0.0343, -0.0158] (in-sample).
The normal-weekend baseline (0.3481) matches the v3 post_fp3 baseline (0.3478) on the
same 7 rounds, as expected: the baseline uses no practice data.

## Provenance of committed session data (B02)
722 bot snapshots, 27,479 files, 22,165 files are byte duplicates of earlier ones.
Development coverage exists only for R7-R11. Practice snapshots captured and committed before
the D2 cutoff exist for: R7 FP2/FP3, R8 FP2/FP3, R10 FP1/FP2/FP3, R11 FP1/FP2. Only **R10** has
every required practice session captured before its cutoff. Capture times are bot-written and
commit times are client-supplied, so these are candidates, not proof of as-of availability.

## Fault harness (B07) and profile
22/22 scenarios fail closed as expected, including a full replay with sockets disabled and a
byte-identical re-run. Full run: 12.5 s elapsed, 7.8 s CPU, 165 MB peak RSS on the build
container. Most of the time is simulation (about 6.8 s) and refitting beta for each forecast,
which the challenger repeats (about 2.5 s duplicated). No race-day latency claim is made.

## Files
`store/` append-only lock and score records plus hash-chained `LEDGER.jsonl` and
`RUN_MANIFEST.json`; `d2_opportunity_ledger.json`, `crosswalk_2026.json`,
`roster_reconciliation_r1-11.json`, `scorecard_summary.json`, `firewall_log.json`,
`loader_trace.json`, `fault_harness_report.json`, `provenance/`. Checksums in `SHA256SUMS`.
