# Open choices found while building the replay

**Status 2026-12-19: DECIDED by Matt.** See `DR-2026-12-19-REPLAY-Q1-Q5_decision_record.md` (Q1 option 2, Q2 option 1, Q3 hybrid, Q4 option 1, Q5 option 1 for 2026 then option 2 from 2027). The table below is the original proposal, kept for the record.

Each item is a policy choice the approved D2 rule does not settle. The replay
uses the strict reading shown under "Applied now" until Matt decides.

| # | Question | Applied now (strict) | Recommendation |
|---|---|---|---|
| P1 | Input-freeze margin before the publish deadline | None: inputs must end before the publish deadline itself | Set a 30-min freeze margin for 2027 (inputs must end by deadline - 30 min) so the run has a fixed processing window. R1-11 would all still lock (smallest observed margin 85 min, Australia). The Dec 18 lock-timing evidence shows the tightest 2026 round overall (Madrid, 55-min overrun) would still have had about 34 minutes. |
| P2 | Practice session whose real end is unknown | Not admitted, so the race is MISSED | Keep strict. A scheduled end is not proof the data existed. |
| P3 | How a MISSED opportunity is scored | Counted in the denominator, not scored; coverage reported beside the mean | Report coverage plus the mean over locked races, and also score each MISSED race as the uniform floor, so a model can't look better by missing. |
| P4 | Challenger layers at `lock_d2` | Carried from the v3 post_fp3 selection (team pace + PU reliability), not re-selected | Keep the carried layers for the R1-11 replay; re-selection would be another in-sample fit on the same 11 races. |
| P5 | Official entry list (gate roster) | Race-result entrants used as a tagged proxy (incl. DNS) | For 2027, capture the FIA entry list before FP1 as the gate roster (a source-policy change, so Matt's decision). |
