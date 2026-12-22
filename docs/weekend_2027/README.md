# 2027 race-weekend pipeline (offline build, v1)

Status: **EXPERIMENTAL_OFFLINE_NOT_PROMOTED.** Nothing here is scheduled, dispatched or wired
to a live workflow. Mode `live_2027` raises `LivePathNotEnabled`: switching the lock path on is
Matt's decision and comes to him as a decision brief first. Built 2026-12-20 on Matt's go
("Yes, start the build"), stacked on PR 416 (replay bench) and PR 393 (models).

## What one weekend run does

| Stage | Code | Rule |
|---|---|---|
| 1 plan | `weekend_pipeline_v1.plan_weekend` | Timetable from the verified crosswalk. Publish deadline = earliest of Q/SQ start and every fantasy-deadline candidate, minus 30 min (D2 option 1). Input cutoff = deadline minus 30 min (Q1). Sealed rounds stop here with `SEALED_NOT_RUN`, reading nothing. |
| 2 entry list | `weekend_sources_v1` | 2027: the FIA entry list (schema `weekend_entry_list_v1`, names its document URL and SHA-256), captured **before FP1 starts**, else MISSED. 2026: the Q5 result-entrant proxy, identity fields only, tagged `PROXY_RESULT_ENTRANTS_2026`. |
| 3 capture | `SdpHistoryPracticeSource` (2026), `OpenF1RestPracticeSource` (2027 path) | One capture per required practice session (FP1-3; FP1 only on sprint weekends). Raw bytes of sessions/laps/stints/drivers kept with SHA-256. **C1**: a capture counts only if durable strictly before the input cutoff. **C2**: it must start at or after the scheduled end and after its own last lap, so a mid-session pull never passes as complete. |
| 4 gate | `d2_gate_v1.compute_gate` (unchanged from PR 416) | Observed session end (last lap) before cutoff (Q2: unknown end = MISSED), roster ready, code/config binding present. Any entry-list or capture problem demotes to `MISSED_DEADLINE`. |
| 5 freeze | `inputs/FROZEN_INPUTS.json` | Entry list, admitted sessions, earlier weekends' practice history, history snapshot digests and the code/config binding, written once (0444) and hashed. Nothing is read after this. |
| 6 forecast | `forecast_from_frozen` | Baseline_2027_Grid_v1 and Challenger_2027_v1 on the frozen inputs only. The race being forecast is an identity-only `ForecastEvent`: reading its grid, position, status or qualifying raises `OutcomeFieldError`. Entry-list check (C04): forecast roster must equal the entry list. |
| 7 lock | `ScorecardStore` (PR 416) | Canonical bytes, written once, hash-chained ledger, read back and re-hashed. Computation must fit in the 30-min freeze window, so the lock is in by the publish deadline. Not ready = MISSED, never late. |
| verify | `verify_weekend_v1.py` | Independent re-read: store chain (V1), lock digest (V2), raw captures re-derive the frozen sessions (V3), timing recomputed (V4), frozen files (V5), roster = entry list (V6), forecasts recomputed byte-identical (V7), clean MISSED record (V8). Exit 0 locked, 2 clean not-locked, 1 failure. |
| score | `weekend_pipeline_v1.py score` | After the race only, development rounds only, joins the lock to the classification. |

## Run

```
python scripts/weekend_2027/weekend_pipeline_v1.py run --season 2026 --round 10 --out /tmp/wk
python scripts/weekend_2027/verify_weekend_v1.py --out /tmp/wk
python scripts/weekend_2027/weekend_pipeline_v1.py score --out /tmp/wk          # after the race
python scripts/weekend_2027/crosscheck_openf1_v1.py --out /tmp/wk --report /tmp/x.json   # network: real OpenF1
python -m unittest discover -s tests -p 'test_weekend2027_*.py'
```

## First milestone: Belgium 2026 (R10), end to end

Run `data/weekend_2027/runs/2026-12-20_belgium_r10_v1/`. It uses the 2026 bot's own captures
committed under `history/session_data_processor`, not data fetched later:

| Session | Bot capture | Durable (commit) | Last lap | Input cutoff |
|---|---|---|---|---|
| FP1 | 07-17 14:16:56Z | 14:17:18Z | 12:37Z | 07-18 13:00Z |
| FP2 | 07-18 09:45:39Z | 09:46:03Z | 07-17 16:20Z | 07-18 13:00Z |
| FP3 | 07-18 12:39:06Z | 12:39:25Z | 11:38Z | 07-18 13:00Z |

Locked, verifier all PASS, and both forecasts are byte-identical to the PR 416 bench's R10 lock
(same 10,000 simulations), so the pipeline reproduces the bench from contemporaneous captures.
Labels stay `RETROSPECTIVE_RECONSTRUCTION`, `readiness_demonstrated=false`: capture times are the
bot's own claims, the clock after capture is simulated, and R10 is an in-sample development round.

## Findings

1. **Only Belgium would have locked in 2026.** Run on rounds 7-11 (the rounds with bot captures),
   the pipeline locks R10 only. R7 (no FP1 capture), R8 (no FP1), R9 Britain sprint (no FP1) and
   R11 (no FP3 before the cutoff) are `MISSED_DEADLINE`. Cron-timed practice capture misses most
   weekends, which supports the D01 matrix item F2 (dispatch-timed practice capture, Matt's decision).
2. **FP3 margin was 21 minutes.** Belgium FP3 ended 11:38Z; the bot's capture became durable 12:39Z,
   21 min before the 13:00Z cutoff. That is the real 2026 latency on the one weekend that worked.
3. **OpenF1 revises data after the session.** The REST cross-check (2026-12-20, real provider): laps
   and drivers identical to the bot's July captures; `tyre_age_at_start` changed on 5/6/13 stints in
   FP1/FP2/FP3. Current models do not read that field, but a later fetch is not the same evidence as
   a capture made before the cutoff.
4. **History matters for the challenger.** Without earlier weekends at their own D2 gate, the
   team-pace weight silently falls to 0. The pipeline carries that history in the freeze, and a test
   pins the R10 result to the bench.

## Not built yet (and why)

- ~~FIA entry list fetch~~ built 2026-12-20 (`fia_entry_list_v1.py`, below). Not yet wired into a
  2027 trigger; it runs by hand or in tests.
- **Driver ID mapping for new 2027 drivers.** The entry list must give model driver/constructor IDs;
  unmapped entries fail validation (MISSED). The rev 4 new-driver fallback is model work.
- **Live triggers and the 2027 lock lane.** No workflow, no schedule. The store keeps refusing
  `prospective_locked`. Both are live changes for Matt.
- **Lock-time custody.** The 2027 lock needs a GitHub commit plus Drive copy before the deadline; the
  PR 398 relay is the natural path. Design only after the live decision.

## FIA entry list (added 2026-12-20, `fia_entry_list_v1.py`)

`capture_entry_list(event_slug)` reads the FIA F1 documents page, takes the single entry-list PDF
whose file name names the event (none or several = HOLD), and records URL, page and document
SHA-256 and the capture time. `parse_entry_list` keeps race entrants and FP1-only reserves apart.

The parser reads font sizes because the PDF marks some car numbers with superscript footnote digits.
Plain text extraction glues them on: on the 2026 Abu Dhabi list Russell 63 reads "632", Stroll 18
"184", Alonso 14 "143", the FP1 reserves "136", "272", "334", "435", and Hadjar 6 reads **"61"**, a
valid-looking wrong number. Small-size runs are kept as footnotes instead, and every number is then
checked against the reference roster. `map_entry_list` turns rows into model IDs (TLA to driver,
team text to constructor). A new driver, an unknown team or a number that differs from the reference
is a HOLD, so the race is MISSED rather than forecast on a guessed roster (Abu Dhabi 2026: Camara,
#51, was not in the R1-11 reference and holds). Tested on the real Abu Dhabi PDF (fixture,
sha256 07feff9f...) and fetched live from www.fia.com on 2026-12-20 (22 entrants, 4 FP1-only).

## Entry list v2: driver register and 2026 check (added 2026-12-22)

Font size alone is not enough. The Belgium 2026 list puts Alonso's footnote inside the number run
("141"), Hungary does the same on five rows ("121", "435", "773", "812", "874"), and Belgium's reserve
row is set entirely in the small font. Each row now keeps its possible readings, and the frozen Jolpica
driver register (`data/weekend_2027/registry/`) confirms the number by driver code. Structure check:
every team has exactly 2 entrants. See `NEW_DRIVER_HANDLING_v1.md` for new drivers.

2026 rounds 2-11: the FIA entry list equals the race entrant list in every round (car, driver, team),
and its FP1-only reserves match the replay's practice-only drivers. Belgium re-run with the official
list (`--fia-pdf 2026_belgian_grand_prix_-_entry_list.pdf`): LOCKED, verifier all PASS, forecasts
identical to the proxy run.

**Publication window (2027 design input):** FIA published the entry list 55-205 min before FP1 in 2026
(China 55, Belgium 94, Hungary 115, Monaco 120, Austria 205). The before-FP1 capture must run inside that
window, which needs on-demand timing, not cron (same decision as D01 item F2).

## Codex review fixes R418-1..3 (added 2026-12-22, code ffb1c5c43)

Codex review 2026-12-22_0854_Toronto (Drive 1RaZ5JKlLrVT5-U_4ByZ-WeJzoRKQOu6r) held this PR on three points.

- **R418-1 capture admission.** `normalise_session` refuses a session row or any laps/stints/drivers
  row with a missing or conflicting session_key/meeting_key (nothing is stripped before the check).
  `capture_checks` now requires: the planned session (key, meeting, name, scheduled start);
  capture start <= durable receipt < input cutoff (Codex's 13:00 capture / 12:00 receipt is refused);
  capture start at or after the scheduled end, the provider's own date_end and the last valid lap;
  every timed lap with a parseable UTC start inside the session and a finite positive duration
  (`lap_end_evidence`, fail closed; at least one valid lap). The end is recorded as
  OBSERVED_LAST_VALID_LAP_PROXY, never a certified session end. REST captures get a durable time
  only from `LocalAtomicArchive` (O_EXCL write, fsync, read-back); a returned fetch is not a receipt.
  A live lane still needs a trusted server-side receipt (Matt decision, not built).
- **R418-2 entry list.** `entry_list_identity` applies to every source (proxy, FIA, caller-supplied):
  season/round/meeting = plan; the frozen 2026 field (11 constructors x 2 = 22); unique cars and
  drivers; for FIA documents the heading (e.g. 2026BELGIANGRANDPRIX), the Title "Entry List", an
  www.fia.com decision-document URL and the digest in the frozen list manifest. The FIA mapper
  refuses a document whose heading is not the target event before assigning identity. 2027 has no
  frozen field yet, so every 2027 list HOLDs until it is set from an official source.
  `verify_frozen` re-reads and checks every frozen input and the schedule/history/selection digests
  and code binding before either model runs.
- **R418-3 verifier.** New checks: V0 outer WEEKEND_RUN.json = store-bound RUN_MANIFEST.json; V4a
  timetable recomputed from the crosswalk; V4d captured = planned required = admitted sessions; V4b
  re-runs the capture rules against the crosswalk session rows; V5b/V5c history digests and the
  earlier-weekend history re-derived; V6a entry list identity; V7a gate re-run; V9 code binding
  (`--allow-code-drift` for runs made on older code; V7 still recomputes the forecasts).
  `score` runs the verifier first and refuses to score on any failure. Write-once outputs use O_EXCL.

New run `data/weekend_2027/runs/2026-12-22_belgium_r10_v2` (proxy and FIA list): both LOCKED, all
checks pass, forecasts identical to v1 and to the PR 416 bench R10 lock. The v1 run is kept and also
passes the new verifier with `--allow-code-drift`. Still stacked on PR 416; R416-1 (observed end)
is that PR's fix, and this pipeline's own lap check is stricter and independent of it.
