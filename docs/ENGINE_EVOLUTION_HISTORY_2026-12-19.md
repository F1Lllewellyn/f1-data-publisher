# F1 prediction engine: evolution history, June to December 2026

- **Written:** 2026-12-19 by Claude, at Matt's request ("Do it. Fully forensic and study the logic and ask questions to codex if clarification is required").
- **Scope:** read-only on code and live systems. Nothing was dispatched, merged, rescheduled or changed to write this.
- **Repo snapshot:** `main` at `f5c42af88` (2026-12-19 01:37Z), full history (8,835 commits).
- **Primary new evidence:** all 29 recovered workbooks (v1 original to v29), downloaded from Drive and read sheet by sheet, formulas included. All 29 SHA-256 values match Codex's Library inventory. Per-file lineage: `docs/evolution_history_2026-12-19/workbook_lineage.csv`.
- **Builds on, does not redo:** the engine design reference rev1 (PR #411), the forensic index and pass-2 addendum (PRs #412, #413), the ChatGPT Library recovery review, the 2026 post-race signals review, the roadmap and continuity spine (`docs/F1_PROJECT_ROADMAP_AND_CONTINUITY.md` §5), and the December decision records.

## How to read the labels

- **[D] documented.** A file says it. The file is named.
- **[C] checked.** I read the workbook cells, code or git history myself.
- **[I] inferred.** My judgement. Treat it as a claim to verify.

---

## 0. The arc in one page

| # | Stage | Dates (UTC) | What the engine was | Outcome |
|---|---|---|---|---|
| 0 | Fantasy tracker | to 2026-06-06 00:49 | A Word document with a pole ranking and fantasy picks, made by hand in ChatGPT | First genuinely pre-session forecast found. Pole call Leclerc; actual Antonelli. |
| 1 | Workbook sprint, v1 to v29 | 2026-06-06 21:38 to 06-07 12:24 | One Excel workbook rebuilt 29 times in **about 15 hours**, the night after Monaco qualifying | A rich factor vocabulary, but forecasts were hand-written and in practice followed the grid |
| 2 | Narrative calibration | 06-08 to 06-16 | Post-race debrief PDF, Winners & Losers ledger, placemats | Layers "promoted" by narrative, not by score |
| 3 | GitHub automation (ChatGPT/Codex-built) | 06-07 to 06-24 | Capture, readiness and a new heuristic forecast producer, unrelated to the workbook logic | Plumbing worked; the producer never read practice and was never calibrated |
| 4 | Unattended running | 06-24 to 09-16 | About 12 weeks with no human commits; bots made ~5,000 commits | Rows produced from a fixed team prior; nothing locked or durably scored |
| 5 | Integrity era (DR-002, Issue 367) | 09-16 to 11-30 | Provenance, custody, grid authority, lock contracts | Strong evidence rules. **No change to model logic after 2026-06-11.** |
| 6 | Reset and rebuild (Claude with Codex review) | 12-16 to 12-19 | Retire the June 7 name, rev 4 factor plan, coded baseline and challenger, lock rule D2 | First coded, tested, probability-coherent models. Offline only. |

**The three things to remember [I]:**

1. **The model logic was designed in one night and then never touched again for six months.** Everything after June 11 was capture, custody and governance. The workbook's reasoning never became code. The GitHub producer that actually ran was a separate heuristic that ignored practice data.
2. **Most of the workbook's evidence was in-sample.** Its "backtests" were reconstructions with the outcomes already known, on 5 races and 6 qualifying sessions. Two layers credited as Monaco successes (Friday-dominance decay, FP3/Q2 momentum) were added after qualifying to explain a pre-session miss.
3. **The one rule that survived every stage is the right one:** new logic must beat a simple, frozen baseline on forecasts it did not see. The workbook stated it (v24, v26). The 2027 rebuild is the first stage that actually enforces it with code, a proper score and a sealed test.

---

## 1. Stage 0: the Fantasy Master Tracker (to 2026-06-06 00:49Z)

**What it was [C: `F1_Predictions_Fantasy_Master_Tracker_2026.docx`, Drive `1gAC5OWePFQmAcxp9dFXIGYgwlhIP79y1`].** A short planning document: driver, team and track "fingerprints", a fantasy model (value per million, transfers, chips, price changes) and one record, the **Monaco 2026 baseline**:

- Pole ranking: Leclerc, Russell, Antonelli, Hamilton, Norris.
- Fantasy: Leclerc 3x, Hamilton 2x, Ferrari, Haas. Transfers Perez to Bearman, Lindblad to Lawson.

**Timing [D: Library review F1].** Library time 2026-06-06 00:49Z. That is after FP2 and before FP3 and qualifying. It is the only practice-stage forecast found from the whole season, and the timing rests only on the Library timestamp (open Codex question LIBREC-002 Q1).

**How it did [C].** Pole was Antonelli (ranked 3rd). Leclerc qualified 4th. The ranking followed Ferrari's Friday pace.

**Why it matters [I].** This is the honest pre-session record that the later workbook "backtests" should be compared against. It missed. Nineteen hours later the workbook explained the miss with a new "Friday-dominance decay" layer and scored itself as having called pole correctly (section 2.2).

---

## 2. Stage 1: the workbook sprint, v1 to v29 (2026-06-06 21:38Z to 06-07 12:24Z)

### 2.1 Shape of the sprint [C: workbook_lineage.csv]

All 29 workbooks were created inside one 15-hour window, from the evening after Monaco qualifying to 37 minutes before the Monaco race. There is no v14 file; its brake sheets appear first in v15 (Codex question E1).

| Versions | Created (UTC) | Theme | Sheets |
|---|---|---|---|
| v1 (original), v1 update, v2, v3 | 06-06 21:38 to 22:02 | Schema, weights, scorecard, race templates, Monaco qualifying entered, Monaco race baseline | 26 to 33 |
| v4 to v6 | 06-06 22:08 to 06-07 00:57 | Jolpica raw laps (R1-R5), KPI summaries | 35 to 50 |
| v7 to v9 | 00:57 to 02:10 | Probability scoring, "Monte Carlo", SunCloud weather, True Pace and Race Conversion indices | 58 to 72 |
| v10 to v16 | 02:30 to 04:59 | Hypothesis libraries: Ferrari starts, engineering themes, social signals, balance, brakes, FastF1 KPIs, air density | 75 to 102 |
| v17 | 05:10 | Backtest and calibration | 110 |
| v18 | 05:36 | OpenF1 integrated | 119 |
| v19 to v23 | 05:52 to 06:23 | A separate slim branch (13 to 41 sheets, **no formulas**): context calibration, qualifying specialist, practice engine, dynamic weights, ensemble | 13 to 41 |
| v24, v25 | 06:29, 06:34 | Operational reset to v17; density restored | 116, 120 |
| v26, v27 | 06:43, 06:47 | Candidate test lab, Canada narrow test | 125, 130 |
| v28, v29 | 11:18, 12:23 | Fastest-lap patterns; Monaco pre-race report | 136, 143 |

Formula counts stay between 334 and 475 from v2 on. Almost all are scorecard bookkeeping (hit or miss, absolute error, Brier). **No workbook contains a formula that turns factors and weights into a forecast** [C]. Predictions, probabilities and "Monte Carlo" outputs are typed values.

### 2.2 v1 to v3: the factor model as designed [C]

**Model Weights (v1).** Ten features, with a default weight and four track-type columns:

| Feature | Default | Street | Power | High-deg | Wet |
|---|---|---|---|---|---|
| Car/chassis pace | 0.25 | 0.18 | 0.24 | 0.22 | 0.18 |
| Driver style / aggressive precision | 0.08 | 0.18 | 0.06 | 0.07 | 0.14 |
| FP3/Q2 momentum | 0.07 | 0.14 | 0.08 | 0.08 | 0.10 |
| Reliability / shared component risk | 0.08 | 0.06 | 0.10 | 0.08 | 0.08 |
| Strategy quality | 0.08 | 0.07 | 0.08 | 0.10 | 0.12 |
| Clean/dirty-air sensitivity | 0.08 | 0.10 | 0.08 | 0.10 | 0.08 |
| Tyre compound performance | 0.08 | 0.05 | 0.07 | 0.14 | 0.10 |
| Weather / driver-weather fit | 0.05 | 0.07 | 0.05 | 0.08 | 0.16 |
| Team operations | 0.05 | 0.05 | 0.05 | 0.05 | 0.06 |
| Market benchmark | 0.05 | 0.04 | 0.05 | 0.04 | 0.04 |

Note that reliability was given *less* weight at street circuits (0.06) than by default.

**Race Type Templates (v2).** Five archetypes (precision street, aero benchmark, power/deployment, high-degradation thermal, mixed/weather chaos), each with its own qualifying, race-pace, driver, strategy, reliability, traffic and weather weights. The precision-street template gave reliability 7 of 100.

**Component Audit (v2).** The first "learning" table. Weights were raised from Monaco qualifying: FP3/Q2 momentum 15 to 22, Friday-dominance decay 8 to 12, aggressive precision 18 to 25, wall-risk 6 to 10, and a new Canada "two-stage tyre update" 0 to 15.

**Confidence Framework (v2).** Labels for probability bands (high 70-100%, medium 45-69%, low 20-44%) plus "chaos-", "reliability-" and "strategy-sensitive" flags.

**Timing of the Monaco qualifying "predictions" [C].** The v3 `Predictions` sheet labels its Monaco qualifying rows "Backtest after model upgrades", timestamp 17:45Z. Qualifying had finished about three hours earlier. The update log (21:55Z) says "Current model would have nailed Antonelli P1 and Verstappen P2". These are post-hoc reconstructions, honestly labelled at the time. Later summaries (v7 `Probability Scoring`, v7 `Model Alerts`, the 06-07 context summary) describe them as the model having called pole, and credit the Friday-decay and momentum layers. The only true pre-session call (Stage 0) had Leclerc on pole.

**Monaco race baseline [C: v3 `Predictions`, 22:01Z].** Antonelli win 48%, Verstappen P2 23%, Hamilton P3 13%, Leclerc P4 9%, Hadjar P5 4%, Russell P6 3%. That is the grid order. This one is genuinely before the race (memory and pass-2 note), but only by Library timestamp.

### 2.3 v4 to v9: data, KPIs and the indices [C]

- **Data.** Jolpica 2026 rounds 1-5: 5,272 race laps, 129 qualifying rows, 110 results, 136 pit stops (`Data Quality Score v9`). SunCloud 2023-2024 lap-weather join (67,798 rows) with radiation fields all zero, so the sun hypothesis could not be tested. OpenF1 enrichment: 0 rows, pending.
- **True Pace Index (v9).** Team trimmed median race lap, fastest-5 average and gap to best, scaled 0 to 100. Mercedes 90.3, Ferrari 83.4, McLaren 82.0, Red Bull 72.4, down to Aston Martin 0.
- **Race Conversion Index (v9).** Grid, finish, positions gained, points and finish rate per team. Red Bull: 70% finish rate, 3 DNFs in 10 starts.
- **Reliability KPIs (v6).** DNF/DNS share by team from result status: Aston Martin 50%, McLaren 40%, Audi 30%, **Red Bull 30%**, and by driver Verstappen 20%, Hadjar 40%.
- **"Monte Carlo Simulator v7" and "Monte Carlo Race Output v9".** Typed win, podium, points and DNF percentages per driver. No simulation exists in the file. **Verstappen DNF: 5% (v7), 6% (v9)**, Antonelli 4-5%.
- **Feature Weight Calibration (v9).** True Pace 20 to 22, FP3/Q2 momentum 8 to 14, aggressive precision 6 to 12, Friday decay 5 to 10, reliability hazard 8 to 10, with guardrails such as "Do not overreact to single isolated component issue".

**The key loss [C].** The workbook already held the right reliability number. Its own KPI sheet put Red Bull at 30% non-finish over rounds 1-5, but the race sheet typed 5-6% for Verstappen at Monaco. He retired on lap 0. The data and the forecast were never joined, because nothing in the workbook computed a forecast from its data. The 2027 baseline's field non-finish rate (0.23 for Monaco) is the coded fix for exactly this (design reference §3.5).

### 2.4 v10 to v16: hypothesis libraries [C]

Seven layers were added in under three hours: Ferrari start/turbo readiness (v10), engineering themes and team innovation matrix (v11), public and social signals (v12), balance state (v13), brake thermal (v14, inside v15), FastF1 KPIs (v15) and elevation/air density (v16).

Each is a **test plan**, not a model input. The test sheets list hypothesis, metric, needed data, confirmation pattern, false-positive risk and "weight change if confirmed / if rejected". 23 test rows across these sheets carry a "Pending" status. The one with real numbers is the Ferrari start hypothesis: Ferrari works +1.80 places on lap 1, Ferrari family +1.73, non-Ferrari +0.29, over rounds 1-5 (06-07 context summary). It was kept "low-to-medium, start/restart only".

**Why it matters [I].** These libraries are the origin of the rev 4 54-factor inventory (approved 2026-12-17). They were good questions. None was ever tested in 2026.

### 2.5 v17: the backtest that set the baseline [C]

`Backtest Summary v17` is candid: "Retrospective v16/v17 model reconstruction using currently available 2026 data; not a fully blind pre-season record." "Practice session data is not yet populated materially."

Results (rounds 1-5): winner hit 4 of 5, top-10 overlap 7.4 of 10, mean rank error 4.0 (pre-race); 2.98 after removing known DNS cars.

**What v17 actually was [C: `Race Backtest v17` against `Qual Conversion v17`].**

- The predicted winner was the pole-sitter in all 5 rounds.
- The predicted top 5 was the qualifying top 5, in a slightly different order, in all 5 rounds (in China it swapped in Norris for the non-starting Piastri).
- Pole won 4 of the 5 races. So the 80% winner rate was pole conversion, not model skill.

So the "v17 core" that later became `Engine_2026-06-07_STABLE` was, in effect, a grid-order forecast with small hand adjustments. That is not a criticism. Grid order is a strong forecast. It is the reason the 2027 baseline is a grid model, and it means **the 2027 baseline is the faithful, coded descendant of v17** [I].

v17's own learnings were sound: reliability and the post-start update were underweighted, midfield conversion was underweighted, and practice data was missing so practice weight should stay low.

### 2.6 v18 to v23: the experimental branch [C]

v18 loaded OpenF1 (weather density, clean air, stints, race control, pit strategy; 166 KB of race-control rows alone). v19 to v23 were then built as separate slim workbooks with no formulas.

| Version | Change | Race baseline (win / top-10 / rank err) | Qualifying pre-session (pole / top-10 / rank err) |
|---|---|---|---|
| v19 context calibration | Valid-lap filter by race control, traffic, tyre age, weather | 0.8 / 7.2 / 3.90 | 0 / 7.33 / 3.80 |
| v20 qualifying specialist | Separate Q1-live and Q2-to-Q3-live modes | 0.8 / 7.2 / 3.90 | 0.333 / 7.83 / 2.95 |
| v21 practice engine | OpenF1 practice KPIs: best lap, top-3 average, session-normalised delta, lap count | unchanged | 0.333 / 7.83 / 2.88 |
| v22 dynamic weights | Race-type classifier, qualitative weight grid | 0.8 / 7.4 / 3.90 | 0.167 / 7.5 / 3.20 |
| v23 ensemble | Factor gates, plus a grid search of 12 weight sets | 0.8 / 7.2 / 3.90 | 0.333 / 8.5 / 2.53 |

Findings:

1. **The race model never changed in the branch.** The race numbers are identical from v19 to v23. Only the qualifying modes moved, on 6 sessions.
2. **v23's best result is in-sample.** `Candidate Search v23` scored 12 weight combinations on the same 6 qualifying sessions and picked the best. The winning weights were practice delta 0.45, driver precision 0.05, team 0.05. In other words, the search favoured raw practice pace over the narrative layers [C]. The 2027 challenger later found the same thing with a proper test: team practice pace is the layer that survives (design reference §1.3).
3. **v21's practice label is odd.** It says it used OpenF1 laps "through Spain FP3", which had not happened yet (open question LIBREC-002 Q4).
4. **Live-qualifying modes use information from the session being predicted.** v20's 50-67% pole rate is "after Q2", which is not a pre-session forecast. v24's guardrail G4 recognised this.

### 2.7 v24 to v29: the reset and the last Monaco call [C]

**v24 Operational Reset (06:29Z).** "Use v17 as the current operational prediction engine because later practical formulas did not consistently beat it on race-specific predictions." New data became advisory until it passed a promotion test. Six guardrails (G1 v17 default; G2 no averaging override; G3 track-family proof; G4 separate prediction modes; G5 explainability; G6 data-quality gate). A `Race Weekend Workflow` sheet set the stages: pre-weekend, after FP1-FP3 ("advisory practice notes", "do not overreact to raw practice pace"), after qualifying, after the race.

**Correction to the record [C].** The reset's stated reason does not match the workbooks' own numbers. The race metrics of v19-v23 were identical to v17's, so nothing beat or lost to v17 on races. The only regression was v22's pre-session qualifying (1 pole in 6 instead of 2), and v17 had no pre-session qualifying mode at all. The reset was a sound instinct (keep the simple thing, test additions), but "v18-v23 got worse" is stronger than the evidence. The roadmap (§5 Phase A) and the design reference (§3.1) repeat the stronger claim. They should cite this section instead.

**v25 (06:34Z).** Density restored as a gated, explainable context modifier only (weight grid by altitude, heat, track type).

**v26 Candidate Test Lab (06:43Z).** Seven candidates tested one at a time against the v25 baseline, with the rule "same or better in every tracked area". Every candidate failed on races. **But the test was broken [C]:** in `v26 Candidate Details` every candidate's race rows have no predicted drivers, so every race metric is 0 and fails automatically. On qualifying, every candidate except car-by-track scored exactly the baseline's numbers (0.167 / 2 / 3.5 / 7.83 / 3.02), meaning the candidates changed nothing. v27 (Canada only) has the same blank race rows. **"No candidate ever passed" is an artifact of an incomplete test, not evidence against the candidates** (Codex question E2).

**v28 (11:18Z).** Fastest-lap pattern KPIs for 103 driver-races: fastest-5 rank, early/mid/late medians, late fade. Kept advisory.

**v29 Monaco Pre-Race Report (12:23Z, race 13:00Z).** Final call Antonelli, Verstappen, Hamilton, Leclerc, Hadjar, which is the grid order. Win 46 / 28 / 12 / 8 / 2%. Verstappen "DNF/incident exposure: Medium". Race-day sources were news reports and the Guardian live blog.

### 2.8 How the workbook era did [C, D]

| Forecast | Timing evidence | Call | Result |
|---|---|---|---|
| Monaco pole (tracker) | Library time, before FP3 | Leclerc, Russell, Antonelli | Antonelli, Verstappen, Hamilton. Missed. |
| Monaco qualifying (v3) | Labelled "backtest", after qualifying | Antonelli, Verstappen, Leclerc, Hamilton | Not a forecast |
| Monaco race baseline (v3) | 22:01Z the night before | Grid order, ANT 48% | ANT won. VER (23%) retired lap 0. HAM 2nd, HAD 3rd. |
| Monaco race call (v29) | 12:23Z, before the race | Grid order, ANT 46%, VER 28% | Same |
| Rounds 1-5 races (v17) | Reconstruction | Pole order | 4 of 5 winners (pole won 4 of 5) |

None of these was locked. All except the v3/v29 race rows are reconstructions. The workbook era produced no scoreable track record.

---

## 3. Stage 2: narrative calibration (2026-06-08 to 06-16)

**Monaco post-race debrief PDF (06-08) [C: Drive `1f_ZfVcgCgLipJpg1rIxuNze95JJ-jwR6`].** A seven-page report. It lists "Reliability early-warning board" under **What worked**, although Verstappen was rated 5-6% and "Medium" before the race. It "promotes" the reliability triage board, a forecast cone, a fantasy catastrophe layer, a red-team challenge and driver-car interaction layers, none of which had passed the v24/v26 test written the day before. Its Barcelona release gate ("the first serious report should come after P1 and only after the 30-minute post-session data/source-readiness gate") is an early form of the 2027 practice-stage lock.

**Winners & Losers ledger and placemats (06-15/16) [D: post-race-reviews-2026].** 99-row retrospective ledger, Barcelona and Austria placemats. Reviews stop at round 7.

**Lesson [I].** Calibration by narrative let any outcome confirm the model. The fix, a score computed against a locked forecast, did not exist until December.

---

## 4. Stage 3: GitHub automation (2026-06-07 to 06-24)

**Origin [C].** First commit `4e7c22a12`, 2026-06-08 00:26Z ("Add F1 public data publisher"), 11 hours after the Monaco race. The code was written in ChatGPT/Codex and uploaded by Matt (695 commits under his name, mostly "Add files via upload" or installer-patch style; [I] on authorship).

**What was built, June 10-13 [C, D: roadmap §5 Phases B-E].** OpenF1 high-frequency ingest and autopilot, Elite Weekend Engine, season archive, control-room forecast and scoring patch, lightweight source closure, live source-feed capture, Forecast Bundle Locker, gate source writer and orchestrator, session-data processor, readiness dashboards, Peak-Elite system, "1B" source-readiness and output-contract bridges, and on 06-13/14 the Gmail/Pipedream autopilot receivers.

**Version-number collision [C].** The "1B output contract v16 ... v27" and later "v28A" in the repo are pipeline contract versions written on 06-12/13. They have nothing to do with workbook v16-v29. Anyone reading "v22" or "v25" must check which series is meant.

**The forecast producer that actually ran [C: `scripts/forecasts/produce_actual_forecast_rows_v1.py`, added 06-11 21:17 -04:00, logic unchanged since].**

- `TEAM_PRIOR`: a fixed team order (McLaren 0.10, Ferrari 0.12, Red Bull 0.13, Mercedes 0.14, Aston Martin 0.30 ... Sauber 0.46). That is a 2025 order. It has no Audi or Cadillac, and it ranks Mercedes 4th although every workbook from v9 had Mercedes first.
- Score (lower is better) = grid weight x grid + prior weight x (team prior x 20) + uncertainty weight x fallback rank + reliability risk x 2 + degradation x 0.35. Gate weights: pre-weekend 0 / 0.70 / 0.25, post-FP3 0.10 / 0.55 / 0.35, post-qualifying 0.62 / 0.28 / 0.10. The fallback rank is the order drivers appear in the file, effectively car number.
- Probabilities: fixed curves from rank (win = 0.42 x e^(-5.4x), podium = 0.72 x e^(-3.2x), top 10 logistic), then multiplied by a "confidence" equal to the share of source files present. Win probabilities summed to about 1.85.
- Three lanes (`stable_baseline`, `control_room_overlay`, `experimental_challenger`) differ only by constants.

**The gap that defined the next six months [C, I].** None of the workbook's logic was carried into code: not the True Pace Index, not race-type templates, not the reliability KPIs, not the v21 practice KPIs. The name `Engine_2026-06-07_STABLE` pointed at the v17/v24/v25 workbook procedure run by hand in ChatGPT, while the GitHub chain ran an unrelated heuristic under a label that implied the stable engine. DR-002 Gate 1 found this in September; Matt retired the name on 2026-12-17.

---

## 5. Stage 4: unattended running (2026-06-24 to 09-16)

**What happened [C: git].** The last human commit before the gap is `426936608` (06-24). The next is on 09-16/20. In between, `github-actions[bot]` made most of July's 1,877 and August's 3,222 commits: snapshots, dashboards, capture outputs, workbook-chain refreshes.

**What the engine produced [C, D: design reference §1.4].** Forecast rows exist in `history/forecasts/` from Barcelona to round 16. Six events have `post_fp3` rows timed between FP3 and qualifying. They came from the heuristic producer. `ledgers/locked_forecast_ledger_v2.jsonl` has 0 lines. Post-race scoring went only to 90-day Actions artifacts, now expired for this period.

**Lesson [I].** Automation without a scored, locked output looks like progress and teaches nothing. Twelve weeks of the season, roughly rounds 8 to 14, left no usable evidence about forecast skill. Whether model work continued in ChatGPT chats during this period is unknown (Codex question E4).

---

## 6. Stage 5: the integrity era (2026-09-16 to 11-30)

**What drove it [D: roadmap §5 Phases F-G; DR-002 docs].**

- **Madrid grid:** an OpenF1 grid captured before the race missed the FIA pit-lane revision. Rule: never sort qualifying into a grid; FIA final grid is the authority.
- **Safe-push failures:** stale scheduled checkouts and a hidden worktree mutation, fixed without weakening guards (PRs #117-#121).
- **DR-002 Gate 1 audit (late September):** a Baku `post_event` bundle was marked blind; copy times were taken as first-observed times; the producer read season-wide "latest" files (28 rows for a 22-car Baku field); `stable_baseline` did not prove any stable code ran; the model's priors and curves were unvalidated.
- **Gates 2A to 2B-7 and K4 (October):** forecast states (`VALID_LOCKED`, `HOLD`, `MISSED_DEADLINE` ...), receipts and verifiers, attested capture, lock and outcome-boundary shadows, FIA grid candidates, OpenF1 weather and drivers adapters. On 10-05 the stable lane was relabelled `StableBaseline_LanePolicy_v1`.
- **Issue #367 (November):** Las Vegas came only from a pre-armed push job and Qatar captured zero bytes, because GitHub cron ran 4-10 hours late. Recovery work bound consumers to original source custody and added watchdogs.

**What did not happen [C].** No commit between 06-12 and 12-16 changed how a forecast is computed. The producer changed once (10-03), to add an inactive frozen-input mode. The Elite engine changed once (11-20), for custody checks. The roadmap made this explicit: model science is "deliberately separate from DR-002" (§13), to be done "once integrity is strong enough".

**Lesson [I].** The integrity work was necessary and is the strongest part of the project. But it was sequenced as a precondition for any model work, so the 2026 season passed with the model frozen at its June state. Integrity and a minimal scored model can, and in 2027 should, run in parallel.

---

## 7. Stage 6: reset and rebuild (2026-12-16 to 12-19)

**Decisions [D: decision records in Drive 04_decision_records and project memory].**

- 12-16/17: full repo review; OpenF1 ingest budget fixes (PRs #388, #390, #392); autopilot receivers disabled; Gmail failure alerts restored.
- 12-17: `Engine_2026-06-07_STABLE` retired; v17/v25 workbooks frozen as a record; 2027 gets a simple baseline plus a separately named challenger.
- 12-17: rev 4 test plan approved: 54 factors drawn from the workbook layers plus 2026 rules; a 2025 vs 2026 stability test at 21 circuits decides which years each factor learns from; 2026 rounds 12-23 sealed (diagnostic only); promotion only on locked 2027 races.
- 12-17: target = rank among classified finishers (DR-013, DR-016); reliability learns from 2026 only with a Jeffreys prior (DR-014); denominator is every entrant (DR-017).
- 12-17: PR #393 merged: `Baseline_2027_Grid_v1` and `Challenger_2027_v1`, offline.
- 12-18: lock rule D2: the scored forecast uses practice data only and is published 30 minutes before the earlier of qualifying (sprint qualifying on sprint weekends) or the fantasy deadline.
- 12-18: staged disable of 23 off-season workflows (stage 1 done).

**The models [C: `scripts/model_2027/`; design reference §3].**

- Baseline: Plackett-Luce on a known order with strength rank^(-beta), one fitted beta, one field non-finish rate, 10,000 seeded simulations, coherent P(win), P(top 3), P(top 10), expected position.
- Challenger: adds pre-registered layers one at a time, each kept only if a paired bootstrap shows a gain. Kept: team practice long-run pace (FP1/FP2) plus recent qualifying deficit; PU-family reliability at the pre-qualifying gate. Dropped: team-mate gap, track-type affinity.
- Development scores (rounds 1-11, reconstruction, looked at three times): baseline 0.3416 / 0.3478 / 0.2726 and challenger 0.3030 / 0.3260 / 0.2624 for pre-weekend / pre-qualifying / post-qualifying.

---

## 8. How each idea travelled

| Idea | Born | 2026 fate | 2027 status |
|---|---|---|---|
| Grid order as the race anchor | v3, v17 (pole order) | Workbook calls were grid order; producer weighted grid 0.62 post-qualifying | **Baseline** (power-law Plackett-Luce) |
| Team pace from laps | v9 True Pace Index | Never in code | **Challenger team-pace layer** (practice long runs + qualifying deficit) |
| Practice KPIs before qualifying | v21 (best lap, top-3 average, session delta) | Never in code; producer ignored practice | Challenger uses FP1/FP2 long runs; FP3 excluded (untested) |
| Reliability from current-season status | v6 Reliability KPIs, v9 conversion index | Typed 5-6% for VER at Monaco despite 30% team rate | **Field non-finish rate, 2026 only**; PU-family layer kept pre-qualifying |
| Race-type templates and track families | v1 weights, v2 templates, v22 classifier | Narrative only | Track-type affinity tested, **dropped** in v1; ranked 4 for retest |
| Driver style / aggressive precision | v1 (0.08, street 0.18), v2 audit | Credited from post-hoc Monaco reconstruction | Team-mate gap tested, **dropped** |
| FP3/Q2 momentum, Friday-dominance decay | v1/v2, justified after Monaco qualifying | Credited from post-hoc reconstruction | FP3 excluded; rank 2 for retest |
| Ferrari start advantage | v10 (+1.8 places lap 1) | Advisory | Lap-1 shuffle is rev 4's strongest regime change (t=4.3), ranked 3 |
| Post-start / post-DNS update | v2 Canada audit, v17 | Improved rank error 4.0 to 3.0 in reconstruction | Proposed two-stage post-start forecast (not built) |
| Hypothesis test libraries (v10-v16) | June 7 | All pending | Became the rev 4 54-factor inventory |
| Market benchmark | v1 (0.05) | Never logged | Benchmark only; capture odds at each 2027 lock |
| Separate prediction modes (G4) | v24 | Mixed in producer lanes | Gates and evidence classes; only `VALID_LOCKED` counts |
| Promote only if better than baseline | v24, v26 (broken test) | Not enforced | **Enforced** by pre-registration, bootstrap rule, sealed test |
| Lock before results | v24 workflow, Barcelona release gate | Locked ledger empty all season | Lock rule D2 approved; lock runner not built |
| Fantasy model (value per million, chips, transfers) | Tracker, 06-06 strategy docs | Picks by hand in a separate chat | Separate work stream; no expected-points output yet |

---

## 9. What worked, and what was lost

**Logic that worked and carried forward [C, I].**

1. Grid order is the strongest single signal, and a forecast that follows it is hard to beat. v17 knew this implicitly; the 2027 baseline makes it explicit and scoreable.
2. Current-season team pace from laps. True Pace (v9) and the v23 search both pointed to raw pace over narrative layers; the 2027 challenger confirmed team practice pace with a proper test.
3. The discipline itself: one change at a time, separate modes, a frozen default, explicit guardrails. v24/v26 wrote it down; December enforced it.

**Logic that was lost or never used [C, I].**

1. **Reliability numbers.** Computed in v6/v9, never fed into the forecast. Monaco VER was the cost. Now coded.
2. **The workbook's track-specific reasoning.** Never coded, never tested. The one coded test (track-type affinity) dropped it, but on a simple version. The workbook's richer form (race-type templates with different weights per factor) remains untested.
3. **Practice KPIs (v21).** Built, then demoted to "advisory notes" by v24 and never coded in the live producer. The 2027 challenger rebuilt a version of it from scratch.
4. **The post-start update.** The clearest measured gain in the workbook era (rank error 4.0 to 3.0). Not in any 2027 plan beyond a mention.
5. **Midfield conversion / attrition.** v17 flagged it for points and fantasy. Not in the 2027 models.
6. **Six months of season data as forecasts.** Rounds 7-23 have no locked forecast and, after round 7, no review. The 2026 season can only be replayed, not scored live.

---

## 10. Recommendations for 2027

1. **Run the narrow loop every race from round 1: practice capture, baseline and challenger at the D2 lock, lock record, Drive scorecard.** Integrity rules apply to it, but do not wait for every integrity gate before scoring a forecast. 2026 shows the cost of sequencing them.
2. **Keep the baseline as the v17 descendant and treat everything else as a challenger layer.** Do not reintroduce hand-written forecasts or typed probabilities anywhere in the scored path.
3. **Retest the four workbook ideas that were never fairly tested, in the rev 4 order:** a post-start update (secondary, scored separately), FP3/qualifying-simulation pace, race-type templates (as per-factor weights, not one affinity term), and midfield conversion for points. Pre-register each.
4. **Score everything that is published.** Narrative reviews are fine, but each must sit next to the locked forecast and its computed score, so a review cannot call a miss a success.
5. **Correct two statements in existing docs** by dated addendum, not edits: the roadmap §5 Phase A and design reference §3.1 claim that v18-v23 "got worse"; the race model was unchanged and the only regression was on 6 qualifying sessions. The v26/v27 "no candidate passed" result was an incomplete test.
6. **Build the fantasy expected-points output on the same locked forecast,** as the design reference recommends, before the 2027 season starts.

---

## 11. Questions filed to Codex

Filed in the Drive cross-agent handoff folder as `2026-12-18_2215_Toronto_Claude_Request_Evolution_History_Questions.md` (request HA-2026-12-18-EVO-001). They do not repeat LIBREC-002 (timestamps, large zips, in-chat forecasts, v21 label).

- **E1.** Was there ever a v14 workbook, or did the v14 brake sheets go straight into v15?
- **E2.** How were the v17-v27 "Race Backtest" and "Candidate Details" tables produced (a Python script in ChatGPT, or by hand)? Were the blank candidate race rows in v26/v27 a known gap or an error? Can the script be recovered?
- **E3.** What exactly was `Engine_2026-06-07_STABLE` meant to be: the v24/v25 workbook file, the ChatGPT procedure, or something else? Why was the GitHub producer built with a fresh `TEAM_PRIOR` instead of porting v17/v25 logic?
- **E4.** Between 2026-06-24 and 2026-09-16 there were no human commits. Was model or forecast work done elsewhere in that period, and was the pause a decision?
- **E5.** Was keeping Verstappen's Monaco DNF at 5-6% a deliberate rule (for example the v9 guardrail against reacting to isolated failures), or an oversight?

## 12. Evidence

- Workbooks: Drive `01_source_captures/2026-12-18_chatgpt_library_recovery` (`1H4FV9Tr_Vu9DJOasoy-3AlG-eSqeEZdd`). File ids, Library times, sizes, SHA-256 and new sheets per version: `docs/evolution_history_2026-12-19/workbook_lineage.csv`. 29 of 29 hashes match Codex's inventory.
- Sheet dumps were made with `docs/evolution_history_2026-12-19/dump_workbook_sheets.py` (openpyxl, formulas kept).
- Other Drive files read: Fantasy Master Tracker (`1gAC5OWePFQmAcxp9dFXIGYgwlhIP79y1`), context summary 06-07 (`1v4CX2ZyV9jkr3eE19dsArruJPRnTzsyn`), Monaco debrief PDF (`1f_ZfVcgCgLipJpg1rIxuNze95JJ-jwR6`).
- Repo: `scripts/forecasts/produce_actual_forecast_rows_v1.py` (lines 59-72, 321-445), `docs/F1_PROJECT_ROADMAP_AND_CONTINUITY.md`, `scripts/model_2027/`, git history (`git log --author`, per-month counts).
- Prior syntheses reused: engine design reference rev1, forensic index and pass 2, Library recovery review (HA LIBREC), post-race signals review, decision records DR-2026-12-17-010 to -018 and DR-2026-12-18-LOCK-D2.
