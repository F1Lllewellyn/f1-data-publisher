# C01. Workbook factor catalogue, cross-walked to rev 4 (2026-12-19)

Sprint item C01 from Codex's plan (Drive `15GE9Y-7407C_FcuHZ7Eqq4oMgIi9gefN`). Offline docs only. It changes no frozen history and runs nothing live.

**File:** `C01_factor_catalogue.csv`, 54 rows, one per rev 4 factor. It is a crosswalk, not a new list of ideas. For each factor it gives:
- the first workbook version and sheet where the idea appears
- how strong the workbook evidence is
- whether the 2026 GitHub producer used it
- its 2027 status, with a note
- the origin credit rev 4 already records

**Sources:** the 29 recovered workbooks (lineage `workbook_lineage.csv`, all SHA-256 values match the Library inventory), the history at `docs/ENGINE_EVOLUTION_HISTORY_2026-12-19.md` and its addendum A1, Codex's 22:17 Toronto response, the rev 4 factor table, and `scripts/model_2027/` on main.

## Evidence classes (`workbook_evidence`)

| Class | Meaning | Rows |
|---|---|---|
| DESCRIPTIVE | The workbook holds real descriptive numbers (e.g. 2026 R1-5 non-finish counts), but no sheet turns them into a forecast | 17 |
| NAMED | Named as a factor or column, with no computed values | 17 |
| FRAMEWORK | A procedure or guardrail text, not a factor value | 9 |
| POSTHOC | The values were written after the session they describe (e.g. Monaco qualifying) | 4 |
| IN_SAMPLE | A backtest or grid search that tuned on the same R1-5/R1-6 events it reports | 3 |
| NONE | Not in any workbook; it was added in rev 4 | 4 |

No row is better than IN_SAMPLE. **No workbook factor has out-of-sample evidence.**

## 2027 status (`status_2027`)

| Status | Rows |
|---|---|
| NOT_CODED | 37 |
| RULE (a gate or data rule, not a model term) | 5 |
| CHALLENGER_KEPT: car pace, PU family, reliability hazard | 3 |
| CHALLENGER_DROPPED: team-mate gap, street precision, track-type affinity | 3 |
| BASELINE: grid order and pole conversion, field DNF rate | 2 |
| PARTLY_TESTED: circuit layout and street character (only as the challenger's dropped track class) | 2 |
| PARTLY (new-entrant fallback; FP3 momentum inside the pace layer) | 2 |

46 of 54 factors were never used by the 2026 GitHub producer. The other 8 appear only as fixed priors or readiness scaling.

## Caveats Codex asked for

1. **v14.** No standalone v14 file exists in the Library inventory. The v14 brake layer (Brake Thermal Tracker v14, Brake Track Matrix v14, Brake Tests v14, OpenF1 Brake Inputs v14) survives inside v15. The catalogue cites those rows as "v14 (inside v15)". Whether a v14 file ever existed is UNKNOWN.
2. **v21 "Spain FP3" label.** The label is wrong. Practice Qual KPIs v21 holds R1-R5 practice rows only: Australia latest FP2, China FP1, Japan FP2, Miami FP1, Canada FP1. There are no Monaco or Barcelona practice rows. The FP3 momentum row (rev 4 #49) is therefore POSTHOC/IN_SAMPLE, not a Spain test.
3. **v26/v27 candidate tests.** Their race candidate rows are blank (70 rows), and 39 of 42 qualifying rows equal the baseline. The seven candidates there (race-control disruption, brake thermal window, start and lap 1, driver x track, car x track, weather and track temperature, upgrade and reliability context) were marked "ADVISORY ONLY / RETEST". The catalogue treats them as untested, not rejected.
4. **"Monte Carlo" timing.** The v7/v9 Monte Carlo sheets hold typed values with no formulas, and the Library timestamp is only a creation time. No factor gets credit from those sheets as a forecast.

## How to use it

- To build a challenger layer, start from the NOT_CODED rows whose class is DESCRIPTIVE. They have real 2026 inputs and were never tested.
- To retest a workbook idea, treat POSTHOC and IN_SAMPLE as hypotheses only. Their numbers can't be used as priors.
- The rev 4 "Held?" stability column is left out on purpose. It was computed with sealed R12-23 outcomes (SEALED-EXPOSURE-2).
