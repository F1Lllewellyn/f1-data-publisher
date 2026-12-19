# F1 prediction engine: design reference (what it is, why, and how it did in 2026)

- **Written:** 2026-12-18 by Claude, at Matt's request ("a thorough design review of the engine ... so it can be the shared reference for everyone working on the engine").
- **Scope:** read-only. Nothing live was changed, dispatched, merged or rescheduled to write this.
- **Repo snapshot:** `main` at `b233d2b6c` (2026-12-18).
- **Revised:** 2026-12-18, applying Codex's two corrections (Monaco 6% timing unproven; fantasy outputs overstated).
- **Builds on:** `2026-12-17_2045_Toronto_Claude_Assessment_Prediction_Engine_Architecture.md` (grades and risks; not repeated here) and `2026-12-18_0435_Toronto_Claude_Proposal_Offseason_2026_Replay_Plan.md` (offseason plan; summarised, not redone). Codex's view comes from its existing handoff files. No new Codex review was requested.

## How to read the labels

Every claim carries one of these tags:

- **[D] documented.** A repo document, decision record or handoff file says it. The source is named.
- **[C] checked.** I read the code or data at `b233d2b6c` and saw it myself.
- **[I] inferred.** My reading or judgement. Nothing written down says it. Treat it as a claim to verify.

---

## 0. The engine in one page

**Purpose [D: roadmap §2, MEMORY].** Produce honest race forecasts *before* the outcome is known, lock them, and score them against results. The forecasts feed two products: Race Predictions and Fantasy Predictions. Fantasy is the reason the main forecast has to be ready before qualifying (section 1.2).

**The intended chain [D: roadmap §4]:**

```
sources (OpenF1, F1 live timing, Jolpica, FIA, weather)
  -> capture with provenance (bytes, hashes, first-observed time)
  -> frozen, event-scoped inputs
  -> model run at a gate (pre_weekend, post_fp3 / pre-qualifying, post_qualifying)
  -> LOCK (hash, lock time, input hashes, code commit; never edited)
  -> products: Race Predictions | Fantasy Predictions | Race Reports
  -> outcome boundary -> scoring against floors -> promotion decision
```

**What actually exists at the end of 2026 [C, D: 12-17 assessment]:**

| Link in the chain | 2026 legacy system | 2027 rebuild |
|---|---|---|
| Capture | Many workflows, cron-driven, failed on several weekends (section 9) | Self re-arming dispatch chain. Drilled, but unproven on a real session. **Race sessions only.** |
| Frozen inputs | Producer read broad "latest" files (DR-002 Gate 1 finding) | Hash-checked Jolpica and OpenF1 practice snapshots, offline |
| Model | Hand-weighted heuristic producer, plus the v17/v25 workbooks run by hand | `Baseline_2027_Grid_v1` and `Challenger_2027_v1`, offline only |
| Lock | Bundle locker existed. Locked ledger is **0 lines**. | Designed in the replay plan, not built |
| Scoring | Post-race scoring workflow runs, but output goes only to 90-day Actions artifacts | Replay scorecards, committed with SHA-256 |
| Fantasy | Readiness and risk context only. Picks were made by hand in a separate chat. | Not yet connected to the 2027 models |

**The one-line verdict [I]:** the rules and the custody are strong, and the 2027 model is the right shape. The chain from practice data to a locked pre-qualifying forecast that fantasy can use has never run end to end, live or in replay. Section 1 covers that.

---

## 1. Early signals from FP1-FP3 and the pre-qualifying lock

This is the engine's central idea, so it comes first.

### 1.1 What it is

- **Gates [D: roadmap §10; C: `model2027_data_v1.py`].** A gate is a fixed point in the weekend where a forecast is made using only what was known by then. The gates are:
  - `pre_weekend`: at FP1 start.
  - `post_fp3`: after FP3, before qualifying. This is the **pre-qualifying gate**. DR-002 also proposed a separate `pre_qualifying` gate name, never activated [D: roadmap §7, §10].
  - `post_qualifying`: race start minus 30 minutes.
  - `race_result` and `post_event`: outcome-aware. They are **never** prospective forecasts [D: DR-002 Gate 1].
- **Primary lock point [D: Matt, 2026-12-18, replay plan §1].** The forecast is locked **before qualifying**. That is the headline track record. The post-qualifying forecast is a secondary lock, which shows what qualifying adds.
- **Sprint weekends [D: replay plan §1].** There is only FP1 (2026: China R2, Miami R4, Canada R5, Britain R9, Netherlands R12, Singapore R17). The proposed lock is after FP1 and before sprint qualifying, labelled `LOCK_FP1_ONLY`. That rule is pending Codex review and Matt (default unless he objects, D2).
- **What a lock is [D: replay plan §1; roadmap §11-12].** A forecast that has a payload hash, a lock time, its input hashes and its code commit, and is never edited. Revisions become new records. Only `VALID_LOCKED` forecasts count as blind (DR-002 Gate 2A states: `VALID_LOCKED`, `HOLD`, `MISSED_DEADLINE`, `SUPERSEDED`, `OUTCOME_AWARE_EVALUATION_ONLY`, `TEMPORAL_ELIGIBILITY_UNPROVEN`).

### 1.2 Why it was chosen

1. **Fantasy deadline (the business reason) [D: Matt, 2026-12-18 09:36Z].** "The rationale for practice races is so the prediction comes before fantasy picks are due." The F1 Fantasy game locks teams at the start of qualifying, and at the start of sprint qualifying on sprint weekends [I: from the game's public rules as I know them; confirm against the 2027 rules when they are published]. That is why the sprint lock is set after FP1 and before sprint qualifying: it is the last moment fantasy picks can change. A forecast that arrives after qualifying is too late for the product that needs it most.
2. **Practice is the earliest evidence about this car at this track [D: rev 4 factor 49-50; I].** Under the 2026 rules the cars were new, so last year's order told little. Practice long runs show race pace before qualifying shows one-lap pace.
3. **An honest test [I].** After qualifying, the grid already explains most of the result. The baseline that uses nothing but the grid scores 0.2726, against 0.3416 before the weekend (section 6). A pre-qualifying forecast is where the engine's own reading of the weekend can show value beyond the grid.
4. **Locking is what makes a forecast scoreable [D: DR-002 Gate 1].** The 2026 bundle logic marked a Baku `post_event` bundle as "blind" just because its source rows existed. Only a forecast frozen before the outcome, with its inputs recorded, can be scored honestly.

### 1.3 How early signals are found and read

There have been three generations. They read practice very differently.

| Generation | How practice is read | Source |
|---|---|---|
| Workbooks v9-v25 (hand-run, June 2026) | "FP3 and Q2 momentum" as a weighted input (weight raised from 15 to 22 in the Component Audit). "Friday-dominance decay" (Friday pace counts less as the weekend goes on). Session coverage and a data-quality score as an input gate. Reliability log entries from practice incidents. | [D: rev 4 inventory rows 49-51, from the v25 workbook copy] |
| Legacy GitHub producer `produce_actual_forecast_rows_v1.py` (live in 2026) | **Practice content is not used at all.** At `post_fp3` the rank score is 55% `TEAM_PRIOR` (a fixed 2025-style team order with no Audi or Cadillac), 35% "fallback rank", which is the driver's position when sorted by **car number**, and 10% grid, which is empty before qualifying. Practice data affects only `source_readiness_score`, which checks whether files exist, not what they contain. | [C: lines 59-72, 321-410, 425-428] |
| 2027 challenger (offline) | **Team pace layer.** For each team, the long-run pace deficit from practice sessions that ended before the gate. A long run is a stint of at least 5 laps after dropping the out-lap and last lap, with laps over 107% of the stint median removed. Driver value is the median lap, team value is the better driver, and the deficit is measured to the best team. **FP3 is excluded** (Amendment 1: FP3 runs are mostly qualifying preparation and gave 7-9% deficits). A session counts only if at least 8 teams have a value, and each deficit is capped at 5%. This is blended with the team's mean qualifying deficit over its last 5 qualifyings. **PU reliability layer** (see section 2). | [C: `challenger_2027_v1.py` 66-80, 146-160; D: pre-registration] |

**Consequence [C, I].** In the 2027 design, the pre-qualifying signal is FP1 and FP2 long-run pace plus recent qualifying form. FP3 currently contributes nothing. Whether a better FP3 reading (for example qualifying-simulation pace, or the workbook's "FP3 momentum") adds value is untested. It is a candidate for rank 2 in the replay plan.

### 1.4 How it worked in 2026

- **Live, pre-qualifying rows existed for only 6 events and none were locked [C].** `history/forecasts/` has `post_fp3` folders for Austria, Spa, Hungary, Monza, Madrid and Austin. Their timestamps fall between FP3 and qualifying [I: checked against the usual session times, not against each event's official timetable]. They came from the heuristic producer, which does not read practice. `ledgers/locked_forecast_ledger_v2.jsonl` has 0 lines. Rows only start at Barcelona; nothing exists for Mexico, São Paulo, Las Vegas, Qatar or Abu Dhabi.
- **The workbook engine had no pre-qualifying forecast at Monaco [D: replay plan §2].** Its Monaco rows are post-qualifying. They gave VER a 6% non-finish chance, but he retired on lap 0. Red Bull's own rate over rounds 1-5 was 30%. **Correction (Codex, 2026-12-18):** the row carries a 2026-06-06 22:01Z label, but nothing proves it was written before the race. Treat it as `CONTEMPORANEOUS_UNLOCKED` with unproven timing, not as a pre-race forecast.
- **Offline replay, pre-qualifying gate, rounds 1-11 [C: `challenger_selection_dev_r1-11_v3`].**
  - Only **7 of 11** development rounds have a `post_fp3` gate. Sprint weekends have none in the replay yet.
  - Baseline 0.3478 primary Brier. Team pace kept: -0.0196 (one-sided 95% upper bound -0.0084). PU reliability kept: -0.0023 (bound -0.0002). Final challenger: 0.3260.
  - The baseline beats the uniform floor by 0.061 and the previous-race-order floor by 0.211.
  - All of this is `RETROSPECTIVE_RECONSTRUCTION`, and these development rounds have now been looked at three times (Amendment 3). It suggests practice pace helps. It does not prove it.
- **Gaps found [C, D].**
  - The 2027 capture calendar has **race sessions only** (`configs/live_capture/f1_2027_session_calendar.json`: 24 race entries). Practice is to be added when F1 publishes each event's timetable. Until then nothing captures FP1-FP3 live for 2027.
  - OpenF1 refuses unauthenticated calls during live sessions (HTTP 401). There is a guard for that (`f1_openf1_live_restriction_guard_v27.py`). The OpenF1 pre-race ingest defers from Thursday to Sunday, UTC. [I] So there is no proven path that gets FP1-FP2 data into a model between FP3 and qualifying. That needs either OpenF1 historical data to appear in time (usually minutes after a session, not guaranteed) or the F1 live-timing recorder used by the 2027 capture, extended to practice.
  - The frozen practice snapshot has laps, stints and drivers only. It has no race control, pit or weather data, so car-health signals cannot be built yet.
  - Las Vegas FP1 has only 20 OpenF1 laps.
  - **Gate time mismatch [C, D].** The replay defines `post_fp3` as FP3 start plus 1 h, which is FP3's end. The plan says "lock 1 h after FP3 ends". These need reconciling before 2027. FP3 is excluded from features today, so the choice doesn't change any replay number yet, but it decides the data budget for the live lock.

---

## 2. The signals used and how each is read

| Signal | Gate(s) | How it is read | Status, 2026 evidence | Source |
|---|---|---|---|---|
| Starting grid | post_qualifying | Order of the official grid. Pit-lane starters go to the back. Assumed known at race minus 30 min. | Baseline core. Strongest single signal: 0.2726 Brier. | [C: baseline] |
| Previous race order, then season points order, then last season's standings, then car number | pre_weekend, post_fp3 | Fallback order when there is no grid | Baseline core before qualifying | [C: baseline docstring] |
| Practice long-run deficit (FP1, FP2) | post_fp3, post_qualifying | Section 1.3 | Kept at all three gates | [C] |
| Rolling qualifying deficit (last 5) | all | Team best lap divided by session best, minus 1 | Part of team pace | [C] |
| Field non-finish rate `p_dnf` | all | 2026 entrants only, every eligible entrant in the denominator (DR-017), Jeffreys Beta(0.5, 0.5) | DNF share rose from 12.9% (2025) to 19.7% (2026), t=2.9, so it learns from 2026 only (DR-014). Round 1 starts at 0.5. | [C, D] |
| Non-finish rate by power-unit family | all | `(22 * p_field + dnf_PU) / (22 + starts_PU)`. Families: Mercedes, Ferrari, Honda, Red Bull Ford, Audi. | Kept only pre-qualifying (-0.0023). Dropped before the weekend and after qualifying. | [C] |
| Team-mate gap | all | Driver's qualifying gap to team-mate, shrunk n/(n+5) | **Dropped at every gate** (made scores worse) | [C] |
| Track-type affinity | all | Street, high-speed or technical. Team deficit on this type minus its average, shrunk n/(n+3). | **Dropped at every gate** | [C] |
| Legacy `TEAM_PRIOR` | all (legacy) | Fixed team constants | Stale (no Audi or Cadillac). Not used in 2027 models. | [C] |
| Source readiness | all (legacy) | Weighted presence of 9 source files | A data-quality flag mistaken for a signal (section 1.3). Sets "confidence", which scales the probabilities. | [C] |
| Workbook layers (rev 4 inventory, 54 factors) | hand-run | Static track and weather factors learn from 2022-2026. Car, PU and driver-in-new-car factors learn from 2026 only. Energy and start factors learn from Miami 2026 on. Sparse drivers fall back to team-mate, then team, then field. | Most are not coded yet. Plan ranks 1-6 order them. Lap-1 shuffle is the strongest flagged change (1.20 to 2.09 places, t=4.3). | [D: rev 4, approved 2026-12-17] |
| Market odds | none | Benchmark only, never a feature until proven | No allowed historical source. Proposed to capture at each 2027 lock. | [D: replay plan §3] |
| Public, social and radio signals | none | Watch-level only. Usable only with a timestamp from before the lock. | Mostly lack timestamps, so excluded from replay | [D] |

**Why signals were split by time window [D: rev 4 §5-6].** A 2025 vs 2026 stability test at 21 shared circuits showed what carried over. Pit-lane loss, layout, grid-to-finish disorder, pole conversion, safety-car rate and stops per car held. Lap-1 shuffle, DNF share and (borderline) VSC rate changed. Each signal learns only from the years where it still holds. The point is to avoid both throwing away good history and importing rules from a different formula.

---

## 3. The model and how a forecast is built

### 3.1 2027 baseline (`Baseline_2027_Grid_v1`) [C, D]

1. Take an order known at the gate (section 2).
2. The chance of each finishing order follows a **Plackett-Luce** model with strength `rank^(-beta)`, a power law. One parameter, `beta`, is fitted on 2022 onward, rolling origin. Why the power law: on 2022-2025 it had higher likelihood than the exponential form (-2775.3 vs -2834.6 over 92 races). The exponential form gave pole only about 15% when pole really won 55%. **Disclosed:** the exponential form had already been scored on development rounds before the switch.
3. Every car has the same non-finish chance `p_dnf`.
4. 10,000 seeded simulations give P(win), P(top 3), P(top 10) and expected position.
5. **Target [D: DR-013, DR-016].** Rank among classified finishers. A retired car misses all three targets. If an official P8 retires, the P11 finisher is a top-10 hit. Columns sum to at most 1, 3 and 10.

**Why so simple [D: v24 reset, roadmap Phase A].** Workbook versions v18-v23 added data-driven logic and got worse, so v24 went back to v17. The lesson: every addition must beat a simple floor. The baseline is that floor, and it gives coherent probabilities. The legacy producer's win probabilities summed to about 1.85.

### 3.2 2027 challenger (`Challenger_2027_v1`) [C, D: pre-registration]

Utility `u_i = -beta * log(rank_i) + sum(gamma_l * x_l,i)`. Each layer's `gamma` is fitted by penalised maximum likelihood on 2026 races already finished by the gate. With no 2026 races, the challenger equals the baseline. The PU layer changes each car's DNF chance instead of its utility. Kept layers (v3 runs): team pace at all gates, plus PU reliability pre-qualifying.

### 3.3 Legacy producer (2026 live) [C]

A weighted score of team prior, car-number fallback and grid, plus risk and "degradation" terms. The resulting rank is mapped through fixed curves to win, podium and top-10 probabilities, then multiplied by a "confidence" factor. That is not a probability model, and the outputs were never calibrated. It ran in three lanes: `stable_baseline` (relabelled `StableBaseline_LanePolicy_v1` from 2026-10-05), `control_room_overlay` and `experimental_challenger`. The lanes differ only by constants.

### 3.4 The workbooks (2026 hand-run) [D]

v17 (driver x track x car x weekend reasoning plus Monte Carlo) was the practical engine. v25 holds all tabs v1-v17, plus v24 and v25. They are **frozen as a record** (Matt, 2026-12-17). `Engine_2026-06-07_STABLE` was its name, but **no executable June 7 engine ever existed in the repo**. The pipeline waited on a program that was never there, so it was retired.

### 3.5 How it worked in 2026 [D, C]

- The workbook engine read Monaco qualifying well: the "v24 Monaco lesson", that each track ranks factors differently. It underweighted reliability (China "Verstappen risk underweighted", then Monaco VER).
- The heuristic producer has no measured skill. None of its rows were locked or durably scored.
- The baseline replay beat both floors at every gate. At Monaco VER it would have scored far better than the workbook row, because it carried an honest field non-finish rate (0.23 vs 0.06). The workbook row's pre-race timing is unproven (see 1.4).

---

## 4. Baseline vs challenger (and the retired "stable" engine)

- **What [D: plan CP-2026-12-17-003].** One frozen, simple reference model plus one separately named experimental model. The challenger is never called stable. It replaces the baseline only with Matt's written sign-off, after it wins on locked 2027 races.
- **Why [D: roadmap Phase A, §3].**
  1. The v18-v23 regression showed that experiments mixed into the live model make it worse without anyone noticing.
  2. The 2026 "stable" label did not prove any stable code ran (DR-002 Gate 1 finding 4).
  3. A named, frozen reference makes every gain measurable.
- **2026 result [C].** The challenger improved development Brier by 0.0386 before the weekend, 0.0218 pre-qualifying and 0.0102 post-qualifying. All are in-sample reconstructions on rounds 1-11, now looked at three times. So they are leads, not proof.

---

## 5. Test and promotion rules

| Rule | Why | Source |
|---|---|---|
| **Rolling origin:** every fit uses only races whose results were available before the gate (result + 24 h, qualifying + 2 h, assumed) | Stops future results leaking into a past forecast | [C, D] |
| **Development set:** static years 2022-2025 plus 2026 rounds 1-11 | Enough data to fit while keeping a held-out check | [D: rev 4] |
| **Sealed:** 2026 rounds 12-23 never enter any fit. The one-shot diagnostic is **disabled** until a reviewed custody design exists and Matt authorises it. | Keeps an untouched check. Amended: the rev 4 stability test saw those outcomes, so it is diagnostic only. | [D: DR-011, Amendment 3] |
| **Pre-registration:** layer order, features, thresholds and metric fixed in writing before scoring. Any later change is disclosed as post hoc. | Stops picking whatever happens to score well | [D] |
| **Keep rule:** keep a layer only if the paired event bootstrap (10,000 resamples) one-sided 95% upper bound of (candidate - current) primary Brier is below 0. Each layer is tested once, in order, per gate. | A conservative test that avoids keeping noise | [C] |
| **Primary metric:** event mean of per-driver summed Brier over win, top 3 and top 10. Secondary: log loss and position error. | Proper scoring; rewards calibration | [C] |
| **Floors:** uniform, previous race order, and later the baseline itself | A model must beat trivial guesses | [C] |
| **Fail-closed scoring:** a forecast must cover the exact roster once per driver, otherwise it counts as a failed opportunity | No silent partial scoring | [C] |
| **PASS or NOOP is not a prediction** | A system that abstains cannot claim a record | [D: MEMORY] |
| **Promotion:** at least 8 locked 2027 races beat the baseline under the paired bootstrap, plus Matt's written sign-off | Only live, pre-outcome evidence is confirmatory | [D: rev 4 §6] |
| **Evidence classes:** `RETROSPECTIVE_RECONSTRUCTION` (replay), `CONTEMPORANEOUS_UNLOCKED` (2026 rows as published), `VALID_LOCKED` (live) | Different levels of trust are never mixed | [D: replay plan] |

**How it worked in 2026 [C, D].** The rules caught real problems:
- the Baku false "blind" label;
- a loosely implemented finisher rule, fixed in Amendment 3;
- a bypassable sealed-diagnostic token, now disabled.

The cost is slow evidence. Promotion is mid-season 2027 at best, and only if the lock runs every race. **Open decisions:** D1 (whether to run rounds 12-23 once, or unseal them), whether sealed rounds may train 2027 forecasts, and the 2027 prospective pre-registration (dates, count, effect size, calibration threshold, stopping rule).

---

## 6. Numbers at a glance (development rounds 1-11, v3, primary Brier, lower is better) [C]

| Gate | Events | Uniform floor | Baseline | Challenger | Layers kept |
|---|---|---|---|---|---|
| pre_weekend | 11 | 0.4091 | 0.3416 | 0.3030 | team pace |
| post_fp3 (pre-qualifying) | 7 | 0.4091 | 0.3478 | 0.3260 | team pace, PU reliability |
| post_qualifying | 11 | 0.4091 | 0.2726 | 0.2624 | team pace |

[I] Pre-qualifying is slightly worse than pre-weekend for the baseline. That is because it covers a different set of 7 events, not because practice hurts. Compare within a row, not across rows.

---

## 7. The fantasy work stream

### 7.1 What it is [C, D]

- **A separate product on the same evidence [D: roadmap §10].** "Fantasy Predictions uses the same evidence foundation but requires separate value/risk/budget/constructor/chip/transfer logic and separate evaluation. No automatic transfer or chip execution."
- **What the repo gives fantasy [C].**
  - `latest/readiness_dashboards/fantasy_readiness_state.json`
  - `latest/readiness_handoff/fantasy_predictions_readiness.json`
  - `latest/chat_context/FANTASY_PREDICTIONS_LATEST_SESSION_BRIEF.md`
  - `latest/downstream_consumers/fantasy_predictions/`

  These carry event and session, source readiness, "transfer/chip readiness context", and "value/watch/avoid risk context". The Elite Weekend Engine writes `fantasy_risk_board.csv` (`automatic_transfer_recommendation_allowed=false`). `fantasy_value_backtester.py` grades recommendations (safe, optimal, avoid, caution) against actual points and DNFs, for example `hit_avoided_dnf` or `missed_dnf_risk`.
- **Where picks and strategy are made [I].** Not in the repo. The briefs are written for a "Fantasy Predictions" chat, and the consumption rules say automation only informs it. Chips, transfers, budget and the constructor/driver mix were decided there by hand. Matt says strategy is "far less straightforward than parlaying winners".
- **Current state [C].** The latest fantasy brief (2026-12-18 07:20Z) says `CONTEXT HOLD`, `HOLD_STABLE_ENGINE_NOT_EXECUTED`, event "unknown". So fantasy received no engine forecast from the GitHub chain, only readiness flags.

### 7.2 Why it was designed that way [D, I]

- Fantasy is scored on points per asset against price and budget over a season, not on who wins. It needs expected points and their spread for each driver and constructor, plus DNF risk. Those are different outputs and a different evaluation, so it is a separate contract on shared evidence [D: roadmap §2, §10].
- No automatic transfers or chips: a wrong automated move cannot be undone after the deadline [D: consumption rules; I on the reason].
- [C] **Correction (Codex, 2026-12-18).** The 2027 models output only P(win), P(top 3), P(top 10) and expected position per driver (`simulate()` in `baseline_2027_grid_v1.py`). They do not emit a full finishing-position distribution, a per-driver non-finish chance (the baseline uses one field rate internally; the challenger's PU rate is internal too), positions gained, overtakes, qualifying or sprint results, or constructor totals. Expected fantasy points would need new outputs and new targets, each pre-registered and scored. That is real model work, not a conversion step [I]. It has not been built. Strategy (chips, transfer timing, budget growth) is an optimisation on top of those expected points and is a separate work stream.

### 7.3 How it worked in 2026 [C, I]

No forecast from the engine ever reached fantasy as a locked, pre-deadline number. The 6 pre-qualifying rows in history came from the heuristic, which ignores practice. The risk board ran, but its `reliability_signal_available` flag marks whether data exists, not whether a car is at risk. Monaco VER shows the cost: a fantasy pick needed a pre-qualifying DNF warning, and the only workbook figure found (6%, post-qualifying, timing unproven) did not give one.

**[I] Recommendation.** Treat the fantasy deadline as the hard deadline for the pre-qualifying lock. Lock = qualifying start minus a margin (sprint: sprint qualifying start minus a margin). Add an expected-fantasy-points output to the baseline and challenger, and score it with the existing backtester. Fantasy strategy stays a separate work stream that consumes these.

---

## 8. Evidence custody

- **What [D: archive README, roadmap §12, capture DESIGN].**
  - Eight separate clocks: event, publisher, first observed, ingested, evidence cutoff, generation, deadline, lock. None is inferred from another.
  - Original bytes are kept with SHA-256.
  - The Drive archive (`F1 Engine Evidence Archive`) has an append-only manifest, read-back verification and `SUPERSEDED` instead of delete.
  - Decision records (DR-...), checkpoints (CP-...) and Codex/Claude handoffs are kept as dated files, never overwritten.
  - 2027 capture manifests set `forecast_eligible`, `prediction_locked`, `stable_engine_executed` and `promotion_allowed` to false. A capture proves bytes, nothing more.
- **Why [D].**
  - Madrid: an OpenF1 grid captured before the race missed the FIA pit-lane revision.
  - Baku: a false "blind" label.
  - PR #92: original control packs went missing.
  - Gmail: 107 failed runs between Nov 16 and Dec 16 sent no email.
  - Actions artifacts expire after 90 days.
  - "A file existing does not prove it ran." [roadmap §14]
- **2026 record [D, C].** Rated A- in the 12-17 assessment. Weak points:
  - scores live only in expiring artifacts;
  - the locked ledger is empty;
  - the drill custody check failed when a bot commit moved `main` mid-session (fix PR #410 pending);
  - artifact downloads are blocked on some storage shards.

---

## 9. The workflows that run it

**Counts [C].** 87 workflow files at `b233d2b6c`. 21 have cron schedules.

**Legacy 2026 chain [C, D].**
1. OpenF1 ingest: `openf1-prerace-auto-ingest` (daily 09:15, defers Thursday-Sunday), `openf1-full-historical-auto-ingest`, `openf1-post-race-auto-reliability` (Monday).
2. `f1-openf1-lightweight-source-closure` (Friday-Sunday crons).
3. `f1-session-data-processor-loop-v1`.
4. `f1-actual-forecast-producer-v1`, `f1-forecast-gate-source-writer-v1` and `f1-automated-forecast-gate-orchestrator-v1` (every 15 min, Friday-Sunday).
5. `f1-forecast-bundle-locker-v1` (with a known `--commit-outputs` argument mismatch).
6. `f1-post-race-scoring-loop` (artifact only).
7. Dashboards and the workbook bridge, plus fantasy readiness.

Around that chain: DR-002 shadow pilots (11), one-off race jobs (Vegas, Qatar, Issue 367), and "run now" / "safe test" buttons.

**2027 chain [C, D: capture DESIGN].**
- Armer chains a and b re-arm themselves with `workflow_dispatch`, because GitHub cron was hours late.
- Capture records the session with the F1 live-timing recorder.
- The watchdog runs at window +30 and +120 and opens a tagged issue that @-mentions Matt.
- A Drive copy is made through an Apps Script relay.
- A daily backstop cron re-arms a missing chain.
- `f1-2027-model-offline-tests` runs on pull requests only. The models are **not wired** to capture, lock or fantasy.

**What 2026 showed [D: issues, MEMORY].**
- **Qatar:** zero bytes captured. Cron runs were created 4-10 h late.
- **Las Vegas:** bytes came only from a pre-armed push job. That led to Issue 367, a consolidated recovery, and the Peak meta-validator fix #383.
- **São Paulo:** qualifying capture gap. `latest` still pointed at FP3 (#362, #363).
- **Mexico:** race-day triage, read-only (#361).
- **Austin:** browser dispatches created no run (#317).
- **OpenF1:** collection-budget failures on 2026-10-30 (#355) and provider 429s on Dec 16, fixed by PRs #388, #390 and #392.
- **Autopilot receivers** could run payload code with a write token, so they were disabled.

Each failure pushed the design toward fewer, dispatch-armed, fail-closed workflows with an alert that reaches Matt.

---

## 10. How the parts connect, and where the chain is broken [C, I]

```
2027 capture (race only) ──X── practice capture (missing)
          │
          X  no parser from captured bytes to model inputs
          ▼
frozen snapshots (offline, post hoc) ──► baseline / challenger replay ──► committed scorecards
                                              │
                                              X  no live runner, no lock file, no Drive scorecard
                                              ▼
                                   Race Predictions / Fantasy (X no expected-points output)
```

The missing links, in order:
1. Practice capture or a reliable in-weekend practice fetch.
2. A parser from bytes to model inputs.
3. A live model run at the gate, timed against the fantasy deadline.
4. A lock record plus a durable Drive scorecard.
5. A fantasy expected-points output.

These match rank 0 of the replay plan, with the fantasy output added.

---

## 11. 2026 failures and the design choice each drove

| 2026 record | What went wrong | Design choice it drove |
|---|---|---|
| v18-v23 workbooks | More logic, worse forecasts | Simple baseline, one layer at a time, pre-registration |
| China, Monaco VER | Reliability underweighted (6% vs 30% team rate; the 6% row's pre-race timing is unproven) | 2026-only DNF rate. PU layer. Car-health hazard ranked 1. |
| Monaco qualifying | Track-specific reading beat averaging | Track-family layer (tested, dropped in v1; ranked 4 for retest) |
| Barcelona | Race conversion missed | Race-conversion layer, ranked 6 |
| Canada | Start changes the race | Two-stage post-start forecast; lap-1 layer ranked 3 |
| Madrid grid | OpenF1 grid missed the FIA revision | FIA final-grid authority. Never sort qualifying into a grid. |
| Baku bundle | Post-race bundle marked "blind" | DR-002 forecast states; only `VALID_LOCKED` is blind |
| Stable engine | Label without code | Retired. Named baseline and challenger with code proof. |
| Qatar, Las Vegas, São Paulo, Austin | Capture missed, late or wrong session | Dispatch-armed capture, watchdog, two replicas, verified calendar |
| Gmail silence, bot-run emails | Failures unseen | Watchdog issue @-mention (proven 2026-12-17) |
| Expiring artifacts | Evidence at risk | Drive archive with manifest and read-back |
| Heuristic producer | Ignored practice; probabilities incoherent | Replaced by baseline and challenger (offline so far) |

---

## 12. Open items for Matt (decisions, not code)

1. **D1** (replay plan): run sealed rounds 12-23 once after freezing (recommended), or unseal them now.
2. **Lock time:** set it from the fantasy deadline (qualifying or sprint-qualifying start minus a margin), and reconcile the replay's `post_fp3` definition with it.
3. **Fantasy output:** decide whether to add fantasy-relevant outputs (per-driver non-finish chance, position distribution, then expected points) to the 2027 models as pre-registered layers, scored with the existing backtester. Strategy stays a separate work stream.
4. **2027 pre-registration** before the first live forecast.

## Sources

- Repo: `docs/F1_PROJECT_ROADMAP_AND_CONTINUITY.md`, `docs/live_capture_2027/DESIGN.md`, `scripts/model_2027/` (README, pre-registration, code), `scripts/forecasts/produce_actual_forecast_rows_v1.py`, `data/model_2027/runs/*_v3`, `history/forecasts/`, `ledgers/`, `configs/live_capture/`, `docs/FORECAST_FANTASY_READINESS_DASHBOARD_CONNECTOR_DESIGN.md`, `docs/F1_FORECAST_CONSUMPTION_RULES_2026-06-10.md`, `scripts/elite/elite_weekend_engine_v2.py`, `scripts/fantasy_value_backtester.py`, `latest/chat_context/`, `latest/readiness_dashboards/`; Issues #317, #355, #361-#363, #367, #383.
- Project files: 2026-12-17 architecture assessment, 2026-12-18 replay plan, rev 4 factor inventory, decision records DR-011, DR-013, DR-014, DR-016, DR-017, and the 2027 plan.
- Codex (reused, not re-asked): forensic sweep 2026-12-16, independent audit 2026-12-16, and the 2026-12-17 dispositions listed in the assessment.
