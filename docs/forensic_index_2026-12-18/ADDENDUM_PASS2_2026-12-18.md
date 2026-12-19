# Forensic index — addendum, pass 2 (2026-12-18 23:40Z – 2026-12-19 00:10Z)

Extends `docs/REPO_FORENSIC_INDEX_2026-12-18.md` (PR #412). Read that first; this file adds what pass 1 did not open.
Scope: read-only. No workflow, code, artifact, branch, issue or setting in GitHub was changed. The only writes were
copies of sole-copy artifacts into the Drive evidence archive and project files.

Detail tables in `docs/forensic_index_2026-12-18/pass2_2026-12-18/`:

| File | What it holds |
|---|---|
| `artifact_contents_by_family.csv` | All 50 artifact families: what is inside, % of member paths already committed on main, sole-copy verdict, what was rescued |
| `artifacts_opened.csv` | The 280 artifacts whose ZIP directory was read (every family, every artifact in families of 15 or fewer, oldest/middle/newest/largest of the rest) |
| `artifact_rescue_manifest.csv` | The 128 files copied to Drive: artifact id, run id, head sha, expiry, SHA-256, GitHub digest match |
| `comment_threads.csv` | All 411 issues and PRs: human comment count, last disposition line, flags (ChatGPT Library file, accuracy metrics, artifact ids, FIA docs, prospective) |
| `tools/zipindex.py`, `tools/extract_members.py` | Read a ZIP's directory, or extract chosen members, by HTTP range request without downloading the whole artifact |

---

## 1. New finds (most important first)

| # | Find | Evidence | Status now |
|---|---|---|---|
| N1 | **Las Vegas, Qatar and Abu Dhabi RACE telemetry exists.** The Monday `openf1-post-race-auto-*` runs fetched car_data + location for sessions 11420 (Vegas race), 11428 (Qatar race), 11436 (Abu Dhabi race). This corrects risk R2, which only checked the daily pre-race runs | Job logs of runs 45277021321, 46537769703, 47949324435 (`car_data sk=11420: 100%` etc.); artifacts 14866738820, 15435297370, 16118747359 (`-27/-28/-29`), each 44 parquet + manifests | **Copied to Drive and project files, digest-verified** |
| N2 | **Las Vegas FP1 and FP2 telemetry exists** (11413, 11414) in `openf1-prerace-auto-final-2026-164`, not in the run-24 copy | artifact 14662276982 (expires 2027-01-19) | **88 members extracted, copied to Drive (2 parts, read back OK)** |
| N3 | **Spa FP1 (11327) and Singapore Sprint Qualifying (11379) telemetry** are missing from run 24 but present in older full-historical artifacts | `openf1-full-historical-auto-final-2026-21` (12844908027, expires 2027-01-26) | **88 members extracted, copied to Drive** |
| N4 | Telemetry coverage is therefore **100 sessions**, not 93: run 24 (93, rounds to São Paulo) + N1 (3 races) + N2 (2) + N3 (2). Still missing anywhere: Vegas FP3/qualifying, all non-race Qatar and Abu Dhabi sessions | session-key sweep across every readable OpenF1 artifact | Gap is now precise |
| N5 | **The 4 biggest families (orchestrator 92 GB, peak-elite 89 GB, 1B v26 diagnostics 70 GB, session processor 30 GB) are mirrors of files already on main.** 99.9–100% of member paths exist in git; the rest are `_runtime/` logs | `artifact_contents_by_family.csv`, column `pct_member_paths_in_git_main` (path match; content of `latest/` files can differ by snapshot time) | Letting them expire loses no data |
| N6 | **The only real 2026 live-timing capture**: 304 KB of original live-timing packets + packet index from Vegas weekend | `f1-vegas-2026-live-packets` 14691046649; the other Vegas/Qatar packet artifacts hold a custody manifest only (no packets) | Copied to Drive |
| N7 | Original OpenF1 responses for Vegas qualifying and Vegas FP3, and the Vegas FP3 event-source closure | 14695067547, 14687985533, 14687558263, 14688131319 | Copied to Drive |
| N8 | **Evidence held only in ChatGPT Library** (cited in GitHub comments, not in GitHub or Drive): `libfile_f57ff808…` Las Vegas FP1/FP2 late-capture custody ZIP (sha256 `2eb9488b…53a3`, Issue #367); `libfile_2ecdb674…` Netherlands telemetry checkpoint 046–054 (sha256 `41a80f9c…add6`, PR #312); `libfile_4df223e2…` telemetry signal-quality validation bundle (sha256 `3e8c531a…1b29`, PR #312). Issue #165 also says the June v17/v24 workbook bytes were taken from ChatGPT Library | `grep libfile_` over all comments | **Not recoverable from here.** Matt can download them from ChatGPT and drop them into Drive |
| N9 | **Telemetry data-quality rule recorded only in a PR comment**: OpenF1 car_data has out-of-contract values (throttle=104, brake=104, gear>8). Netherlands race 11353 alone: 97,054 throttle=104 and 97,622 brake=104 rows. PR #312's fix masks them (no clamping) | PR #312 comment, 2026-10-18 | Any 2027 telemetry feature must apply the same mask |
| N10 | **The v17/v25 workbooks contain no practice-based reasoning.** Their own Session Coverage sheet says practice rows = 0 and Weight Updates says "hold practice weight low until practice ingestion complete" | v25 sheets `Session Coverage v17`, `Calibration Learnings v17`, `Weight Updates v17` | Corrects the earlier belief that the workbooks are the only 2026 practice reasoning |
| N11 | The workbooks' backtest is **retrospective, not blind** (rounds 1–5, built 2026-06-07): winner 4/5, mean absolute rank error 4.0 pre-race, 2.98 after DNS updates. The Monaco qualifying "predictions" are stamped 17:45Z after qualifying (hindsight). The Monaco race baseline at 22:01Z on Jun 6 is a genuine pre-race forecast | v25 `Backtest Summary v17`, `Accuracy Metrics v17`, `Predictions`, `Prediction Scorecard` | Not usable as accuracy evidence; Monaco race baseline is one scoreable pre-race record |
| N12 | The v24 sheets already state today's rules: v17 core stays default unless a candidate beats it (G1), separate scoring per prediction mode with no future info (G4), track-family proof (G3), data-quality filter before use (G6) | v25 `v24 Data Guardrails`, `v24 Candidate Promotion` | Consistent with the 2027 baseline/challenger design |
| N13 | Drive "F1 Reports" (26 files) is mostly saved third-party articles: 9 formula1.com "Winners and Losers" PDFs, 14 "Tech Weekly" PDFs. Own work: Barcelona post-race placemat (2 PDFs) and an **Austria pre-race prediction placemat** (PNG, created 2026-06-15, before the Austria weekend: predicted order + risk radar) | Drive folder 1G7aTPXNlhV4eh7ry0DUTSMsbQj-OGfrC | One more unscored pre-race record (round 8). No other F1 files exist in Drive outside the archive and F1 Reports |
| N14 | **Only one repository is reachable, and it is public.** `F1Lllewellyn/f1-data-publisher` is the only repo the Claude GitHub App can see; public search finds no other public repo under the account. Private repos not granted to the app are invisible from here | `list_repos`, `search/repositories?q=user:F1Lllewellyn` | Matt to confirm there are no others |
| N15 | Comment threads add no hidden decisions beyond what pass 1 and the Drive decision records hold. 355 of 528 comments are process records (work orders, Developer/Adviser reviews, Work Results) posted from Matt's account by ChatGPT agents; 173 are the skipped AI reviewer. 51 PR reviews are all "Science / Architecture Adviser" acceptances. Open threads #155, #323, #354, #356, #361, #362, #363, #367 are legacy work orders whose last state is HOLD or "evidence only" | `comment_threads.csv` | Nothing to act on beyond N8/N9 |

## 2. Corrections to pass 1

- **R2** ("Vegas/Qatar/Abu Dhabi telemetry not found"): wrong for the three races and Vegas FP1/FP2 (N1, N2). Still true for Vegas FP3/qualifying and Qatar/Abu Dhabi non-race sessions.
- **§3 lookup, 2026 high-frequency telemetry**: add the Drive rescue folder (below) for 11327, 11379, 11413, 11414, 11420, 11428, 11436.
- **R1** (storage quota): unchanged in size, but N5 shows the bulk is duplicate data, so cutting retention or stopping those loops loses nothing. Note: the repo being public keeps standard-runner minutes free (GitHub billing docs); docs do not state that artifact storage is free.
- **R3** (run 24 sole copy in project files): resolved by Matt's own upload to Drive `02_run_artifacts` at 2026-12-18 23:15Z (manifest row RA-2026-12-18-TELEM-001-R1, byte size matched). TELEM-002 (run 19) is no longer needed: its sessions are run-24 sessions plus 11327/11379, now archived here (row TELEM-002-R1).
- **Post-race reviews memory note**: the 11 `elite-weekend-engine-v2` artifacts are now readable. They hold `reliability_warning_board.csv` etc., but only engine status boards with an empty locked ledger, not race reviews.

## 3. Where the rescued copies are

- Drive: `02_run_artifacts/2026-12-18_artifact_rescue_pass2` (folder `1iTAQQC76dQgnTNje4GenBlkGtvLpkf8W`). Main bundle `artifact_rescue_2026-12-18.tar` in 9 parts (tar sha256 `aeae682e52284017b78cab5e2f04236397b25a2d177fce88cb6343a67fcebc12`), plus `extract_14662276982_sessions_11413_11414.zip` in 2 parts (sha256 `401f5c6ef8f8dd17730bb5e186a707e2c31d0f94478760fbe3b51dd75c51a5e1`). Every part was downloaded back from Drive and hash-matched.
- Project files: `f1-evidence/2026-12-18_artifact_rescue_pass2/` (same parts, the Vegas FP extract, and the newest `openf1-lightweight-source-closure` artifact 17269741461).
- Manifest rows: RA-2026-12-18-RESCUE2-001..003, RA-2026-12-18-TELEM-002-R1, CP-2026-12-18-INDEX2-001 (Drive manifest 16h9sssxO0BJ_2yYo6-NxncxBrP0F6x6I, 131 rows).
- Not copied, on purpose: mirror families (N5), pre-race daily artifacts (subsets of run 24 + N2/N3), `openf1-post-race-auto-final-2026-30` (re-run of 11436), checkpoint twins of finals, 2027 drill families (archived by the live-capture thread).

## 4. Risks and recommendations

| # | Risk | Recommendation |
|---|---|---|
| P1 | Three evidence files live only in ChatGPT Library (N8) | Matt: download the three `libfile_` items from ChatGPT and put them in Drive `01_source_captures`. About 5 minutes, one time |
| P2 | Repo is public: forecasts, decision records and capture design are world-readable | Keep public for now (free Actions minutes; nothing secret is committed). Decide only if forecasts become commercially sensitive |
| P3 | Telemetry quality rule exists only in a PR comment (N9) | Carry the mask into any 2027 telemetry code; record it in the engine design reference |
| P4 | 252 GB of duplicate artifacts keep growing until stage 2 of the workflow retirement | No new action; the retirement already approved stops the growth |
| P5 | Remaining telemetry gap (N4) cannot be filled from GitHub | Re-fetch from OpenF1 only if a 2027 model needs those sessions; otherwise record as permanent gap |
| P6 | Two unscored pre-race records found (Monaco race baseline Jun 6, Austria placemat Jun 15) | Add them to the offseason replay's list of legacy forecasts, as diagnostics only |

## 5. Method and limits

- ZIP directories were read with HTTP range requests (central directory only), so 280 artifacts were indexed without downloading 325 GB. Whole-artifact downloads were checked against the GitHub API `digest`; extracts were CRC-checked per member.
- Artifact download hosts `productionresultssa0,1,4,5,7,8,11,13,15,16,19,31` were added to the environment allowlist (Matt approved 2026-12-18 23:42Z); every artifact tried was then readable.
- "In git" is a path match against `git ls-tree origin/main` at `44914a6c2`, not a byte comparison.
- Comments: all 528 issue/PR comments, 411 bodies and 51 PR reviews read by pattern search and per-thread last disposition; not every comment was read in full.
- Workbooks: v17 (sha256 `6db052ab…3192`) and v25 (sha256 `b66bbf81…b83e`) from Drive `07_historical_project_sources`, parsed with openpyxl; 110 and 120 sheets.
