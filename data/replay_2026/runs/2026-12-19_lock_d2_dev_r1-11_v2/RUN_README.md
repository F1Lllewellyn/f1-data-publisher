# 2026-12-19 lock_d2 development replay, 2026 R1-11 (v2: Matt's decisions applied)

Code commit 4d0b1ce9a9e2acc208f893ea76b1888fb09c10df, 10,000 simulations. Applies DR-2026-12-19-REPLAY-Q1-Q5
(docs/replay_2026/DR-2026-12-19-REPLAY-Q1-Q5_decision_record.md). Run v1 is kept unchanged.
RETROSPECTIVE_RECONSTRUCTION, readiness_demonstrated=false, development, not confirmatory.

- Q1 30-min input buffer: all 11 races still lock. Smallest margin between the last admitted
  practice lap and the input cutoff is now 55 min (Australia FP3).
- Q3 hybrid headline (every race counted, MISSED = equal chances): baseline 0.3416, challenger
  0.3166, coverage 11 of 11 for both, so headline = locked-only this time. Locked-only pair over the
  11 races both locked: challenger minus baseline -0.0250 (in-sample).
- Scores match v1 exactly: the 30-min shift admits the same practice sessions and the same past
  results at every round.
- Q2, Q4, Q5: unchanged behaviour (strict end time, v3 features, result-entrant roster proxy).
- Fault harness 22/22 fail closed; provenance unchanged (60 pre-cutoff candidates, 0 sealed files opened).
