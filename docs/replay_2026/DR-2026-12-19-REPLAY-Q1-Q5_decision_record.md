# DR-2026-12-19-REPLAY-Q1-Q5: replay policy decisions (Matt, 2026-12-19)

**Decided by:** Matt Llewellyn (CEO), in his main chat, 2026-12-19 13:19-13:29Z, relayed with his own
words to the replay thread. **Recorded:** 2026-12-19 by Claude. Scope: the offline 2026 replay and
the 2027 lock design. Nothing here changes what runs live. Codex reviews after 2026-12-23.
Questions: `PROPOSALS_FOR_MATT_v1.md`.

| Q | Question | Decision | Matt's words (time UTC) |
|---|---|---|---|
| Q1 | Input-freeze buffer before the publish deadline | **Option 2: 30-minute buffer.** Practice data must end at least 30 min before the publish deadline (so at least 60 min before Q/SQ start, or before the fantasy deadline if that is earlier). | "Confirm 30-minute buffer" (13:29:33) |
| Q2 | Practice session whose real end is unknown | **Option 1:** not admitted, so the race is MISSED. A scheduled end is never proof. | "Go with option 1" (relayed by the coordinator as the Q2 answer) |
| Q3 | How a MISSED race counts | **Hybrid.** Headline score counts every race, with a MISSED race scored as *equal chances*; the headline is the number used for promotion. A locked-only score with coverage is reported beside it. Locked-only model-vs-model comparisons use only races both models locked. *Equal chances* must be defined for each market before any 2027 race (draft below). | "Is there a hybrid solution?" / "Propose the hybrid to F1 Engine" / "Approve the hybrid" (13:24-13:26) |
| Q4 | Re-select challenger features at lock_d2 | **Option 1:** keep the v3 features (team pace + PU reliability); no re-selection. | "Go with option 1" (13:27:35) |
| Q5 | Source of the gate roster | **Option 1 for the 2026 replay** (race entrants incl. DNS, tagged proxy); **option 2 from 2027** (capture the FIA entry list before FP1 and use it as the lock roster). | "Go with 1 then 2" (13:28:22) |

## Applied in the replay (offline)
- Q1: `d2_gate_v1.INPUT_FREEZE_MARGIN = 30 min`; `input_cutoff_utc = publish_deadline_utc - 30 min`.
  Models' gate time is the input cutoff.
- Q2: unchanged (already strict).
- Q3: `scoring_contract_v1.hybrid_scorecard`; scorecard `hybrid` block gives the headline and the
  locked-only score with coverage per model, and locked-only pairs over races both models locked.
  In the 2026 replay *equal chances* = the existing uniform floor.
- Q4: unchanged (layers read from the v3 selection report).
- Q5: unchanged for 2026. The 2027 FIA entry-list capture is a new source to build; not built here.
- Run v1 (made before these decisions) is kept unchanged; run v2 applies them.

## Draft *equal chances* definitions for 2027 markets (for Codex review, then Matt before any 2027 race)
N = drivers on the gate entry list (Q5 option 2).
- **Pole:** 1/N for every driver.
- **Win / top 3 / top 10 (rank among finishers, DR-016):** K/N for every driver (the replay's uniform floor).
- **Expected finishing position:** (N + 1) / 2.
- **Non-finish (DNF/DNS, DR-017 denominator):** the same probability for every driver, equal to the
  field non-finish rate learned from 2026 entrants with the Jeffreys prior (DR-014) as of the lock.
  Recommended over 0.5, which would be an extreme penalty in a market where about 1 in 5 cars fails to finish.
