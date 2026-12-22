# f1-data-publisher — Forensic Index and Relationship Map

Snapshot: main `3b2a8382fa` (2026-12-18 21:37Z), GitHub API read 2026-12-18 22:30–23:10Z.
Scope: read-only. No workflow, code, artifact, branch or setting was changed to produce this.
Detail tables live next to this file in `docs/forensic_index_2026-12-18/`:

| File | What it holds |
|---|---|
| `workflows.csv` | All 92 registered workflows (87 on main + 5 branch-only): role, state, triggers, cron, secrets, scripts, artifacts up/down, git writes, run totals, last run/success, last-30 outcome mix |
| `scripts.csv` | 212 executable files: lines, last commit, which workflows/scripts/tests reference them, repo paths and hosts they touch, status (wired / library / test-only / no static reference) |
| `data_stores_committed.csv` | Every committed data folder under latest/, history/, data/, _archive/ and config dirs: files, MB, last commit, referencing workflows/scripts/tests |
| `artifacts_by_family.csv` | All 2,860 live Actions artifacts grouped into 50 families: count, GB, largest, oldest/newest, first/last expiry, newest artifact and run id |
| `branches.csv` | All 252 branches: ahead/behind main, unique files, linked PRs, class (merged / squash-residual / open PR / closed / no PR) |
| `relationships.csv` | Producer → artifact/store → consumer edges with mechanism and status |
| `tools/` | The scripts that generated the tables (re-run to refresh; paths assume a clone at /home/user/repo and API dumps in /home/user/fx/api) |

**Rule for every future thread: read this file before searching for a data asset, building a fetcher, or declaring something missing.** If you find something not listed here, add a dated correction file beside it rather than editing history.

Earlier findings reused, not redone: project-memory `repo-review-findings.md` (Dec 16 review), `docs/ENGINE_DESIGN_REFERENCE_2026-12-18.md` (PR #411), `telemetry-archive.md`, `post-race-reviews-2026.md`.

---

## 1. Headline numbers

| Thing | Count | Note |
|---|---:|---|
| Workflows registered | 92 | 87 files on main, 5 only on branches; 2 disabled (autopilot receivers), 90 active |
| …that run on a schedule or chain | 26 | 5 legacy loops run every 15–30 min all year, 2 more every 15 min on weekends |
| …one-shot 2026 event workflows still active | 15 | 5 have dated crons (Nov 8, 21–22, 27–29) that recur every year |
| Executable scripts | 212 | 72 have no static reference anywhere, 8 more only from tests (51 are June `scripts/autopilot/*.mjs`) |
| Tests | 92 files | 31 failing functions on main (Dec 17), mostly stale pins |
| Committed files | ~122k | `history/` alone is 113,845 files, 7.9 GB checkout |
| Live Actions artifacts | 2,860 | **325 GB**; anything created before 2026-09-19 has already expired |
| Releases | 8 | Monthly "Season Archive", ~100 KB each, elite-chain summaries only |
| Branches | 252 | 166 fully merged, 57 squash-merged residue, 10 open PR, 10 closed PR, 8 with no PR |
| PRs | 244 | 223 merged, 11 closed, 10 open |
| Issues | 166 | 12 open (4 are 2027 capture drill alerts) |
| Git LFS | none | no `.gitattributes` |

---

## 2. System map (who feeds whom)

```
EXTERNAL SOURCES                  PRODUCERS (workflow → script)                       STORES                                     CONSUMERS
api.openf1.org ─┬─ openf1-prerace-auto-ingest (daily 09:15) ─────────────► artifact openf1-prerace-auto-* ─────┐
                ├─ openf1-full-historical-auto-ingest (Wed 10:10) ───────► artifact openf1-full-historical-* ──┼─► elite-weekend-engine-run (Fri) ─► artifact elite-weekend-engine-v2
                ├─ openf1-post-race-auto-reliability (Mon 10:35) ────────► artifact openf1-post-race-auto-* ───┘        │ (HOLD on provenance → fails)          ├─► workbook-control-room-bridge ─► dry-forecast-cycle ─► forecast-use-dry-review
                │                                                                                                       │                                         ├─► post-race-scoring-loop (TBD template)
                │                                                                                                       │                                         └─► season-archive-publisher ─► Release (100 KB)
                ├─ session-data-processor / autorepair loops (to Dec 6) ─► git history/session_data_processor (2.3 GB) ─► 1B output contract v16 reader
                ├─ openf1-lightweight-source-closure (Fri–Sun) ──────────► git history/openf1_lightweight_* (5.5 GB, to Oct 26), then artifact ─► cross-car-microdelta (all no_action)
                ├─ forecast-gate-orchestrator (15 min Fri–Sun, season=2026) ► artifact 500 MB/run (93 GB) ─► nobody
                └─ model_2027/fetch_openf1_practice_snapshot ────────────► git data/model_2027/snapshots/openf1_practice ─► challenger_2027_v1
api.jolpi.ca ──── model_2027/fetch_jolpica_snapshot ─────────────────────► git data/model_2027/snapshots/jolpica ─► baseline/challenger/replay 2027
F1 live timing (F1_USERNAME/PASSWORD) ─ f1-2027-live-capture (×2 replicas) ► artifact f1-2027-capture-* ─► drive-copy ─► Apps Script relay ─► Drive
                                         ▲ armer ◄ backstop (every 2 h)                                       └─► watchdog ─► issue [F1-2027-CAPTURE-MISSED]
fia.com ───────── dr002 FIA grid scripts / Vegas doc53 ──────────────────► artifacts dr002-* (expire Jan 2027); PR #310 branch holds 23 grid overlays
peak-elite-control-room (30 min) ─► artifact runtime (89 GB) + latest/peak_elite ─► 1b-output-contract-v22 (workflow_run) ─► artifact diagnostics (70 GB) + latest/1b_output_contract, chat_context
workbook-kpi-refresh (15 min) ─► latest/history/workbook_kpi_refresh_applier ─► readiness-dashboard (15 min) ─► latest/readiness_dashboards, chat_context (human / ChatGPT context)
Every PR ─► f1_ai_pr_log_advisory_reviewer ─► (observed on PR #412: posts "AI review skipped: OPENAI_API_KEY is not configured"; secret not independently verified) ─► PR comment
```

The full edge list with status is `relationships.csv` (27 edges).

---

## 3. "Where is X?" — the lookup table

| You need | Where it actually is | Status / caveat |
|---|---|---|
| 2026 high-frequency telemetry (car_data, location) | Actions artifact `openf1-full-historical-auto-final-2026-24` (id 14473417201, run 44373882746, 728 MB, expires 2027-02-16); copy in project files `f1-archive/telemetry_2026_run24/` | Rounds 1–19 only. Not in Drive yet. Vegas/Qatar/Abu Dhabi missing (see risk R2) |
| 2026 laps, stints, pit, intervals, position, weather, race control, results, grid per session | **Committed**: `history/session_data_processor/<event>/<timestamp>/<session>/raw/openf1_*.json` — 17 events Barcelona→Abu Dhabi, 11 endpoints, 722 snapshots | Massive duplication: the same session saved hundreds of times. Rounds 1–6 not here |
| 2026 lightweight OpenF1 tables (CSV, incl. team radio) | **Committed**: `history/openf1_lightweight_source_closure/<ts>/data/*.csv` — 297 snapshots Jun 10–Oct 26 | After Oct 26 only in artifacts `openf1-lightweight-source-closure` (20 live, expire Dec 21–Jan 17) |
| 2026 results/qualifying/schedule 2022–2026 | **Committed**: `data/model_2027/snapshots/jolpica_2026-12-17/` | Frozen, hash-manifested; the 2027 models' only historical input |
| 2026 practice laps for the challenger | **Committed**: `data/model_2027/snapshots/openf1_practice_2026-12-17/` | Re-fetched; overlaps `history/session_data_processor` |
| Official FIA final grids 2026 (23 documents = 17 Race + 6 Sprint, 17 meetings; 6 Race grids not covered) | Drive copy: 05_continuity/2026-12-18_unmerged_branch_evidence, file A_pr310…tar. Original: **unmerged** branch `audit/2026-10-17-historical-session-reconciliation-01` (PR #310): `audit/2026-10-17/F1_2026_OFFICIAL_FINAL_GRID_OVERLAYS.json` | Relevant to the "never derive grids from qualifying" rule. PDFs not committed (copyright); URLs + SHA-256 are |
| 2026 85-session coverage audit + recovery archive | Same branch: `F1_2026_SESSION_COVERAGE.csv`, `recovery/F1_2026_HISTORICAL_RECOVERY_EVIDENCE_2026-10-17.tar.gz` (sha256 ed720215…) | Says 85/85 sessions clean through Oct 17 |
| Any scored 2026 backtest | Drive copy: same folder, B_pr311…tar. Original: **unmerged** branch `audit/2026-10-17-historical-scientific-backtest-01` (PR #311) | Phase 2 HOLD: 0 eligible events; diagnostic-only n=4 (MAE 3.34 vs team prior 4.77) |
| Prospective 2026 forecasts made before a race | Legacy: `latest/forecasts`, `history/forecast_bundles` (to Oct 26). Mexico/São Paulo: Drive copy same folder (D1/D2 tars); originals on **unmerged, no-PR** branches `experimental/2026-11-01-mexico-prospective-evidence-only`, `experimental/2026-11-08-sao-paulo-prospective-benchmark-v1` | Locked ledger `ledgers/` is effectively empty; none of these were scored |
| 2026 post-race reviews | Not in the repo. Drive, rounds 1–7 only (see memory `post-race-reviews-2026.md`) | |
| v17/v25 workbooks | Drive (frozen). `workbooks/` has one 36 KB file | |
| 2027 live capture output | Artifacts `f1-2027-capture-*` + Drive copy via relay | Drill artifacts only so far |
| Pre-2026 telemetry | Nowhere | Confirmed absent (telemetry-archive.md) |
| Secrets in use | OPENF1_USERNAME/PASSWORD (1 DR-002 wf), F1_USERNAME/PASSWORD (6 wfs incl. 2027 capture), GDRIVE_RELAY_URL/SECRET, F1_WORKFLOW_PAT (disabled receivers only), OPENAI_API_KEY | Secret list API is blocked to this session; list is from workflow text |

---

## 4. Workflows by role

Counts (from `workflows.csv`): legacy 2026 engine loop 17 · one-shot 2026 event 15 · manual/legacy 14 · manual "button" 14 · DR-002 shadow pilot 10 · CI 7 · 2027 live capture 5 · branch-only 5 · OpenF1 ingest 3 · disabled 2.

**Current, intended to matter in 2027:** the five `f1-2027-live-capture*` workflows, the two 2027 CI workflows, and the three OpenF1 ingests.

**Running all year with no 2027 role (busy work):** `f1-workbook-kpi-refresh-scheduled` (1,711 runs), `f1-forecast-fantasy-readiness-dashboard-scheduled` (1,672), `f1-autorepair-scheduled-session-workbook-recovery-v1` (1,590), `f1-1b-output-contract-after-control-room-v22` (1,542), `f1-peak-elite-control-room-one-click-v1` (1,487), `f1-automated-forecast-gate-orchestrator-v1` (856, weekends), `f1-live-source-feed-capture-experimental` (836, weekends). Since Nov 25 the bot made 188 commits (121 since Dec 1), almost all from these; 85 of them touched `history/workbook_kpi_refresh_applier`.

**Silent or misleading "success":**
| Workflow | What it hides |
|---|---|
| `openf1-full-historical-auto-ingest` | Dec 3 and Dec 10 cron started Thursday; Thu–Sun guard exited 0 with no artifact |
| `f1-dry-forecast-cycle`, `f1-forecast-use-dry-review`, `f1-workbook-control-room-bridge`, `f1-post-race-scoring-loop` | Show "skipped"/success when parent elite run failed; whole chain idle since Nov 20 |
| `f1-automated-forecast-gate-orchestrator-v1` | Green = monitoring ran; locks HOLD by design since Nov 14; no consumer for its 500 MB artifacts |
| `f1-cross-car-microdelta-forensics-v0-experimental` | 147 runs, all `no_action` |
| `f1-post-race-scoring-loop` | Succeeds while writing a TBD template |
| `f1-forecast-fantasy-readiness-dashboard-scheduled` | `git add … || true` |

**Failing:** `elite-weekend-engine-run` (last success Nov 20; HOLD_ARCHITECTURE_SCOPE provenance), `f1-openf1-lightweight-source-closure` (16/30), `openf1-prerace-auto-ingest` (11/30), `f1-2027-live-capture-watchdog` (20/30, expected — negative drills), `f1-qatar-2026-original-packet-watchdog`.

**Branch-only registered workflows:** `f1-efficient-historical-artifact-access-feasibility-test`, `f1-persistence-bridge-contract-regression-pr`, `f1-retained-zip-central-directory-index-isolated-proof`, `f1-sp2026-live-preflight-one-shot`, `real-historical-zip-member-range-proof`.

**Hard-coded season:** 18 workflow lines pass 2026 as the season (e.g. orchestrator `--season 2026`). They will keep working on 2026 data in 2027 unless changed.

---

## 5. Scripts

212 executables: 74 wired to a workflow, 58 imported by other scripts, 8 referenced only by tests, **72 with no static reference** (80 counting test-only):
- 51 `scripts/autopilot/*.mjs` (v30–v33, June 15–18): only ever run through the now-disabled autopilot receivers. Five are 1-line stubs.
- Root/installer leftovers: `install_f1_github_automation_clean.py`, `installer/*.ps1`, `F1_Peak_Elite_System_Installer_v1/*.cmd`.
- Small June utilities never wired: `fantasy_value_backtester.py`, `model_disagreement_board_scorer.py`, `track_zone_mapper.py`, `append_locked_forecast_ledger_v2.py`.
- 2027: `scripts/model_2027/fetch_openf1_practice_snapshot_v1.py` (manual fetcher, by design).

Static reference = the filename appears in a workflow or another script. Scripts launched via loops or variables can be misclassified; check `scripts.csv` before deleting anything.

---

## 6. Branches and PRs that hold value not on main

| Branch | PR | Holds | Why it matters |
|---|---|---|---|
| `audit/2026-10-17-historical-session-reconciliation-01` | #310 open | FIA final grids (17 Race + 6 Sprint documents), 85-session coverage, recovery tar.gz, Miami FP1 dedupe | Authoritative grids for replay/scoring; complete 2026 coverage claim |
| `audit/2026-10-17-historical-scientific-backtest-01` | #311 open | Backtest eligibility audit, saved-forecast diagnostics | The only 2026 accuracy evidence of the legacy producer |
| `audit/2026-10-17-high-frequency-telemetry-repair-01` | #312 open | Telemetry coverage CSV, ingest selection fix | Coverage map for the telemetry artifact |
| `test/2026-10-24-retained-zip-central-directory-index-01` | #316 open | 23k-line index of a retained telemetry ZIP | Lets a thread read one member without downloading 700 MB |
| `audit/2026-10-18-event-input-provenance-01` | #313 open | Driver-identity validation fix | |
| `experimental/2026-11-01-mexico-prospective-evidence-only` | none | Mexico pre-race forecast rows + evidence.zip | A prospective forecast never scored |
| `experimental/2026-11-08-sao-paulo-prospective-benchmark-v1` | none | Frozen São Paulo forecast, FIA doc 57 correction, weather update | Same |
| `audit/fia-final-grid-hold-20260920`, `audit/grid-provenance-checkpoint-20260916` | none | Grid provenance checkpoint doc + acceptance script | Grid-source history |
| `experimental/2026-10-31-mexico-targeted-telemetry-01`, `…-openf1-normal-incremental-budget-01` | #360/#357 closed | Kept on Matt's decision | |
| `dr002-pre2b7k4r32-…` | #289 open | K4R32 HOLD doc | |
| `repair/2026-11-14-persistence-guard-contract-alignment-v1` | #366 open | CI guard | |

166 branches have zero commits that are not on main (all `autopilot/*`, most `dr002-*`, `repair/*`): safe-prune candidates once Matt agrees; none was touched.

---

## 7. Dead ends, missing producers, duplicates

**Produced, never meaningfully consumed**
1. 2026 telemetry (full-historical artifact). Its only consumer (elite engine) counts rows and has failed since Nov 27. Neither 2027 model nor the replay reads it.
2. Forecast-gate orchestrator artifacts: 93 GB, no reader.
3. Peak-elite runtime + 1B diagnostics artifacts: 159 GB, read only by each other.
4. Cross-car microdelta outputs: all `no_action`.
5. `history/session_data_processor` (2.3 GB, 11 endpoints, 17 events): read by the legacy 1B reader only; the 2027 challenger re-fetched practice data instead.
6. FIA final grids, coverage audit, backtest and two prospective forecasts: on unmerged branches, invisible to anyone searching main.

**Consumers whose producer is missing or broken**
1. `f1-post-race-scoring-loop` needs locked forecasts; the locked ledger is empty, so it scores nothing.
2. Elite chain (bridge → dry cycle → dry review) needs elite output; elite HOLDs every week.
3. 2027 challenger pre-qualifying signal needs live FP1/FP2 data; the 2027 capture calendar is race-only (design reference).
4. Rounds 8–23 post-race reviews: no producer at all.

**Duplicates**
1. Same OpenF1 session data in four places: `history/session_data_processor` (×722), `history/openf1_lightweight_source_closure` (×297), prerace artifacts (~400 MB/day, same cumulative content), `data/model_2027/snapshots/openf1_practice`.
2. Triplets per feature: scheduled / run-now button / safe-test button for KPI refresh, dashboard, autorepair, session processor, forecast automation (14 button workflows, last used June 12).
3. 2027 capture has two replicas by design (keep).
4. Prerace `final` and `checkpoint` artifacts are near-identical copies (~13 GB each family).

---

## 8. Risks

| # | Risk | Evidence | Deadline | Recommendation |
|---|---|---|---|---|
| R1 | **325 GB of live artifacts.** If the account hits its Actions storage quota, new uploads fail, including 2027 captures | `artifacts_by_family.csv`; top 3 families = 252 GB | Ongoing | Matt decision: cut retention or stop the off-season loops (orchestrator, peak-elite, 1B v22). Brief, not PR |
| R2 | Vegas/Qatar/Abu Dhabi telemetry not found in any inspected retained evidence (blocked shards and expired artifacts remain unverified). Checked 2026-12-18: prerace checkpoints #167, #187, #188, #189 (digest-matched) hold only 13 sessions from rounds 1–4; all 70 later selected sessions are `HOLD_PROVIDER_BUDGET:run_time_budget_exhausted`. #169/#174/#180/#181 sit on blocked shards but are the same size class | §8 note | — | ~~Nothing to rescue~~ (superseded 2026-12-22): not found in inspected evidence; unverified/blocked or expired evidence remains unresolved; no deletion or zero conclusion. Later finding: a second artifact pass on 2026-12-19 found Vegas, Qatar and Abu Dhabi race telemetry and Vegas FP1/FP2 in other artifacts and archived them in Drive 02_run_artifacts/2026-12-18_artifact_rescue_pass2. Note (corrected 23:40Z): runs #187–#189 executed pre-#388 code (head 7c5677c18 and earlier); the post-merge runs on Dec 17–18 were Thu/Fri defers. The fixes are untested in a natural run until Mon 2026-12-21 |
| R3 | Telemetry run 24 sole durable copy is project files, not Drive | telemetry-archive.md | artifact expires 2027-02-16 | Finish Drive copy (split parts) |
| R4 | Prerace daily artifacts expiring from tomorrow | first expiry 2026-12-19 | daily | Low value (cumulative duplicates); keep the newest final (#164, Jan 19) |
| R5 | Unmerged PR #310/#311 evidence lived only on branches | §6 | done | Copied 2026-12-18 to Drive 05_continuity/2026-12-18_unmerged_branch_evidence (folder 1uLICEdKxacNHlQimcJkkRWKl_5Np7ZB1), 7 files hash-verified on read-back; also project files f1-evidence/2026-12-18_unmerged_branch_evidence/ |
| R6 | Dated one-shot crons recur yearly (Qatar Nov 27–29, Vegas Nov 21–22, SP Nov 8) and use F1 credentials | `workflows.csv` cron column | Nov 2027 | Disable after documenting (Matt's disable rule applies) |
| R7 | Season hard-coded 2026 in 18 workflow lines | grep | 2027 round 1 | Fix only in workflows that survive the 2027 path |
| R8 | Bot-dispatched failures send no email; elite failing 4 weeks went unnoticed | drive-evidence-archive.md | ongoing | Watchdog issue path for any workflow that remains |
| R9 | Off-season OpenF1 traffic from many concurrent workflows | orchestrator, closure, live feed, prerace all call api.openf1.org on weekends | hypothesis | Candidate cause of the Dec 16 429; check before blaming the provider |
| R10 | ~~PR text sent to OpenAI~~ Corrected 2026-12-18 23:00Z; narrowed 2026-12-22: on the inspected runs (PR #412) the reviewer posted "AI review skipped: OPENAI_API_KEY is not configured". Secret configuration was not independently verified, and no conclusion about egress on other runs is drawn | `f1_ai_pr_log_advisory_reviewer.yml` | — | Retire with the other legacy noise |

---

## 9. Recommendations (ordered)

1. **Make this index the entry point.** Project memory points here; threads read it first and add dated corrections.
2. **Rescue before expiry:** branch evidence copied to Drive (done). Prerace checkpoints checked: ~~no late-season telemetry exists (done)~~ (superseded 2026-12-22): late-season telemetry not found in inspected evidence; unverified/blocked or expired evidence remains unresolved; no deletion or zero conclusion. The 2026-12-19 second pass found and archived late-season race telemetry in other artifacts (Drive 02_run_artifacts/2026-12-18_artifact_rescue_pass2). Still open: Drive copy of telemetry run 24.
3. **Decision brief for Matt:** retire the off-season legacy loops (orchestrator, peak-elite, 1B v22, KPI refresh, dashboard, autorepair, live feed, microdelta) to stop 325 GB of growth and bot churn, following the document-preserve-prove disable rule. This changes what runs live, so it is Matt's call.
4. **Use what exists:** point the 2027 replay and challenger at `history/session_data_processor` (dedupe to one snapshot per session) and the PR #310 FIA grids, instead of new fetches.
5. **Prune later:** 166 fully merged branches and the 72 unreferenced scripts, after Matt agrees; nothing deleted now.

---

## 10. Method and limits

- Workflows parsed with PyYAML; secrets, scripts, artifact names and git writes extracted by pattern. Run history: last 30 runs per workflow via REST.
- Artifacts: full listing (29 pages). Expired artifacts are no longer listed by GitHub, so anything before 2026-09-19 is invisible here.
- Branches: REST compare `main...branch` (files list capped at 300 per branch).
- Scripts: static name matching; dynamic invocation can hide a reference.
- Not inspected: contents of artifacts (download shards vary), Actions caches, repository secrets list (blocked), billing/quota.
- Correct as of the snapshot; re-run `tools/` to refresh.

---

## Corrections 2026-12-18 23:45Z (after Codex response HA-2026-12-18-FX-001, Drive 1ghFfyLyNXRRep5kLBNuzPxPwu8nKLowY)
- FIA overlay on PR #310 = 23 documents: **17 Race + 6 Sprint** across 17 meetings (verified by parsing `target_session_type`), not 23 race grids. Six 2026 Race grids are not represented. Historical-only (`non_prospective=true`).
- Prerace resume (relationships.csv): restore wiring exists and is unit-tested. Checkpoints #167, #187–#189 plateau at 13 sessions, **but all ran pre-#388 code** (run 49884394049 head 7c5677c18, before merge abb4ee607). No post-fix natural run yet; first is Mon 2026-12-21 09:15 UTC. (Corrects Claude's earlier claim that the stall persisted after #388/#390/#392.)
- AI PR reviewer: "AI review skipped: OPENAI_API_KEY is not configured" observed on PR #412; secret configuration itself not independently inspected.
- Bot commit counts: 188 commits since Nov 25 (121 since Dec 1). The earlier "680" counted file paths, not commits.
- Telemetry wording: "not found in inspected retained evidence", not "does not exist".
- Artifact sizes are API `size_in_bytes` at catalog time 2026-12-18 ~22:40Z, not billing.
- Static no-reference and branch classes are inventory only, not permission to delete.

## Status addendum 2026-12-19 03:30Z
- Workflow states changed after the snapshot: on 2026-12-18 at 23:33Z, Matt approved disabling (record DR-2026-12-18-DISABLE-001, Drive 04_decision_records 1t4_hW-2Tg3DB-diZiKAUYJXaogMgTeYu), and 18 workflows were set to `disabled_manually`: the orchestrator, peak-elite, 1B v22, and the 15 dated one-shots. The repo then had 72 active and 20 disabled workflows. Stage 2 (KPI refresh, dashboard, autorepair, live feed, microdelta) is gated for no earlier than 2026-12-19 23:34Z. `workflows.csv` still shows the pre-disable state.
- Missing is not zero: an empty cell or an absent row in these tables means "not observed by this inventory", never a count of zero.
- 2026-12-19 23:46Z: stage 2 done after the gate passed (addendum A2, Drive 1PXppwBAP2MaMyORRtRI9FO64mjTPhL8l). Disabled: KPI refresh, dashboard, autorepair, live feed, microdelta. Totals afterwards: 68 active, 25 disabled_manually.
- 2026-12-21: A06 done. The first natural prerace run after the fixes (run 50874537052, head c181b8c76) finished COMPLETE, with coverage VERIFIED on 176 of 176 cells (Abu Dhabi FP1-3 and Q) and validation SAME_RUN_SAME_COMMIT. Restore reported NO_RESUME_CHECKPOINT, so merging from a real resume artifact is still untested in a natural run. The evidence is in Drive 02_run_artifacts (1ualdGlybWRXF9G2UmB8ZxDEDKRCfyRX8), with all files read back. Abu Dhabi is sealed R23: custody only.
