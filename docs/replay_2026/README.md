# Offline 2026 replay at the D2 lock gate (sprint items B01-B07)

Status: **EXPERIMENTAL_OFFLINE_NOT_PROMOTED.** Nothing here runs live, changes a
workflow or schedule, or touches the frozen v17/v25 workbooks or the retired
`Engine_2026-06-07_STABLE`. Every output is `RETROSPECTIVE_RECONSTRUCTION` with
`readiness_demonstrated=false`: no 2026 forecast was computed or published at
the time, and nothing here claims otherwise.

Authority: D2 option 1 (Matt, 2026-12-18 22:01Z, DR-2026-12-18-LOCK-D2), replay
addendum (Drive 16mffBnyzX-FUvi2gNfAnPDU66sALdUNe), sealed-block rule
DR-2026-12-17-011 as amended (2026 R12-23 diagnostic-only, execution HOLD),
DR-013/016/017 scoring semantics, Codex sprint plan
`2026-12-18_Claude_Engineering_Validation_Sprint_to_Dec23.md` items B01-B07.

## What each item delivers
| Item | Code | What it does |
|---|---|---|
| B01 D2 gate | `scripts/replay_2026/d2_gate_v1.py` | Deadline = earliest(Q or SQ start, every fantasy-deadline candidate) - 30 min. Admits only this weekend's practice (FP1-3; sprint FP1 only) whose **observed** end (last lap in provider laps) is strictly before the input cutoff = deadline - 30 min (Q1). Missing, empty, untimed, unknown-end, late or mismatched sessions, a roster HOLD or a missing code/config binding give `MISSED_DEADLINE` (in the denominator, never late). Timetable conflicts give `HOLD_IDENTITY_CONFLICT`. Before lock, the forecast roster must equal the race entry list exactly (C04 top fix: rejects FP1 reserves counted as entrants); a failure is MISSED, and the store allows one lock per opportunity. Sealed rounds give `SEALED_NOT_RUN` without reading any data. Schedule identity, input cutoff, input freeze, computation and publication are separate fields; computation/publication are null for 2026. |
| B02 provenance | `provenance_manifest_v1.py` | Read-only manifest of `history/session_data_processor` at an exact commit: path, git blob, size, capture time, session, endpoint, first-adding commit and times, duplicate blobs, row counts (dev rounds only). Sessions are classed `PRE_CUTOFF_CAPTURE_CANDIDATE` / `POST_CUTOFF_HISTORICAL` / `NOT_ADMISSIBLE_AT_LOCK` / `SEALED_METADATA_ONLY`. No newest-snapshot as-of rule. Sealed files are never opened. |
| B03 identity and roster | `crosswalk_v1.py` | Matches each Jolpica round to one OpenF1 meeting and checks format and qualifying-type start against the official formula1.com timetable (authority: official > Jolpica > OpenF1; disagreement = HOLD). Roster: no FIA entry list is retained, so the gate roster is `UNKNOWN_OFFICIAL`; the replay uses the result entrant list (incl. DNS) as a tagged **proxy** and checks it against pre-cutoff practice. |
| B04 scorecard | `scorecard_store_v1.py` | Append-only, hash-chained store. Lock bytes are canonical JSON with no wall-clock time (re-runs are byte-identical). No overwrite; identical re-write is idempotent; different bytes = collision. Scoring refused unless `LOCKED_RECONSTRUCTED`. Only lane `historical_reconstruction` is accepted. |
| B05 firewall | `firewall_v1.py`, `data/replay_2026/dev_view_2026-12-19/` | R1-11 working view, hash-bound to the untouched originals; the replay RUN never opens the mixed files; the one-off view builder does open them to filter by identity (correction 2026-12-22, R416-4). `DevViewSnapshot` refuses every season-2026+ original by default except `schedule_2026.json`. Event-identity guard on every retrieval and fit window, unknown meeting fails closed, AST loader trace, synthetic canary tests, synthetic-only one-shot claim prototype. See `SEALED_ONE_SHOT_CUSTODY_DESIGN_v1.md` and `LEAKAGE_EXPOSURE_RECORD_v1.md`. |
| B06 scoring contract | `scoring_contract_v1.py` | Range, nesting, top-K mass <= min(K, N), missing is not zero, finite losses, roster exactness, common opportunity set for baseline and challenger, Monte Carlo standard errors. Uses the existing `replay_2027_v1.score_event`. |
| B07 fault harness | `fault_harness_v1.py` | 22 scenarios (empty/partial payload, missing/late/equal-cutoff/unknown-end session, mismatched meeting, stale timetable, roster/code not ready, corrupted or extra input file, repeated execution, collision, interrupted write, corrupted receipt, failed archive copy, no-network full replay, byte-identical re-run). Profile of a full dev run. |

## Run
```
python scripts/replay_2026/run_replay_2026_v1.py --out /tmp/replay2026            # dev R1-11, 10,000 sims
python scripts/replay_2026/fault_harness_v1.py --out /tmp/fault_report.json
python -m unittest discover -s tests -p 'test_replay2026_*.py'
```

## Decisions applied
Matt decided the five open choices on 2026-12-19: `DR-2026-12-19-REPLAY-Q1-Q5_decision_record.md`.
Inputs must end 30 min before the publish deadline; unknown session end = MISSED; headline score
counts every race (MISSED = equal chances) with locked-only + coverage beside it; v3 features kept;
result-entrant roster for 2026, FIA entry list from 2027.
