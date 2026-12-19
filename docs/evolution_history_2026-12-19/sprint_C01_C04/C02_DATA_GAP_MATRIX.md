# C02. Data availability and gap matrix (2026-12-19)

Sprint item C02. Offline only: no new provider pulls and no sealed outcome values. Rounds 12-23 appear only as "present or absent" metadata.

**Files:**
- this note
- `C02_session_coverage_2026.csv`, one row per official 2026 session: 23 held rounds, 115 sessions. Bahrain and Jeddah (meetings 1282/1283) are listed by OpenF1 but were not held, so they are left out.

**How it was checked [C]:**
- The session list comes from the OpenF1 `/v1/sessions?year=2026` listing (metadata only).
- Each session was matched against five stores. Presence was checked by file listing, and completeness by data-row counts for rounds 1-11 only.
  1. **Model snapshot.** `data/model_2027/snapshots/openf1_practice_2026-12-17/`. It holds laps, stints and drivers for practice sessions only (SHA in `OPENF1_MANIFEST.json`), fetched 2026-12-17.
  2. **Repo processor.** `latest/session_data_processor/` on main (11 OpenF1 endpoints per session).
  3. **October 17 recovery tar.** `F1_2026_HISTORICAL_RECOVERY_EVIDENCE_2026-10-17.tar.gz`, from PR #310's branch. Its SHA-256 `ed720215…c303` matches the Drive copy. It was extracted and read locally, so it is no longer "listing only".
  4. **Library OpenF1 enrichment zip.** Membership from Codex's member inventory (Drive `1IR5rmy7icCLNSV-7g5JaBzRk7YLtSPt2`). The zip itself is over the 10 MB connector limit and was not opened.
  5. **Library FastF1 targeted zip** (member inventory).

## 1. Session coverage, 2026

| Store | Sessions present | Notes |
|---|---|---|
| Model snapshot (practice) | **57 of 57 practice sessions** | Complete for laps and stints. Las Vegas FP1 has only 20 laps, because OpenF1 published only 20. It is a retrospective fetch (Dec 17), not a capture at the time. |
| Repo processor | 71 (Barcelona FP2 onward) | Rounds 7-11 complete for laps, stints, pit, weather, race control and results. Mexico FP3 (sealed) is header-only for 6 endpoints. Empty intervals outside races and empty starting grids on race sessions are normal OpenF1 behaviour, not gaps. |
| October 17 tar | 39, exactly the sessions the repo lacks (all of R1-R6, plus Barcelona FP1, Austria FP1, Britain FP1/Sprint, Hungary FP3, Baku FP1/FP3, Singapore Sprint, Kuala Lumpur FP1) | Laps present in every session. **In R1-R6, stints are empty in 17 of 30 sessions, pit is empty in 6 of 9 races and sprints (4 of 6 races), and race control is empty in 10 of 21 practice/qualifying sessions.** Driver lists are short in 5 R1-6 sessions (8-19 of 22). |
| Repo and tar together | **110 of 115** | Missing: Las Vegas FP1, Qatar FP1/FP3, Abu Dhabi FP1/FP3. All are sealed rounds and all are practice, which the model snapshot holds. |
| Library enrichment | 48 sessions (2026 testing plus R1-R6, Barcelona FP1-2) | Endpoint coverage is patchy (header-only or missing files vary by session). Sakhir and Jeddah are driver lists only. The Monaco race is drivers only. |
| FastF1 targeted | 4: China, Miami and Canada races, Monaco qualifying | Monaco race and Japan absent, as Codex said |
| High-frequency telemetry (car_data/location) | 100 sessions (see `repo-forensic-index-pass2`) | Missing: Las Vegas FP3/Q, and Qatar and Abu Dhabi non-race sessions |

**Lap-level data exists for every one of the 115 sessions in at least one store.** For the R1-11 development window, every practice session is in the model snapshot. Every R1-11 qualifying, sprint and race session has laps and results in the repo or the tar.

## 2. Pre-2026 data

| Season | What exists | Gap |
|---|---|---|
| 2022 | Jolpica results, qualifying and schedule (model snapshot) | **No lap, stint, weather or telemetry data anywhere.** Rev 4's "track and weather factors learn from 2022-2026" can only use results-level data for 2022. |
| 2023 | Jolpica results; SunCloud FastF1 cache for **22 events / 104 sessions** with Open-Meteo weather; Library OpenF1 enrichment 113 sessions | The enrichment is marked PARTIAL. Per-endpoint file counts run 26-106 of 113 (e.g. intervals 26, starting grid 27). |
| 2024 | Jolpica; SunCloud **5 events / 22 sessions** (Bahrain to China only); enrichment 123 sessions | Weather from SunCloud for 5 events only. Enrichment weather files 104/123. |
| 2025 | Jolpica; enrichment 123 sessions | **No SunCloud weather.** Enrichment weather files 101/123. |

The SunCloud and enrichment zips are over the connector's 10 MB limit. They are hashed in Drive, but their contents have not been opened or row-counted. That has to happen before any feature uses them.

## 3. Feature by feature: minimum data, what is available at the D2 lock, coverage, source status

D2 lock = practice data only, published 30 minutes before the earliest of Q/SQ or the fantasy deadline. "Available at D2" means the input exists before that cutoff on a normal weekend. On a sprint weekend that leaves FP1 only.

| Feature (rev 4 #) | Minimum data and provenance needed | Available at D2? | 2026 coverage (R1-11 dev) | Source status | Priority |
|---|---|---|---|---|---|
| Grid order (baseline, #14) | Official starting grid | **No.** Grid comes after Q. The D2 baseline needs a practice-based order or the prior. | Results present; FIA grids x23 in PR #310 (historical only) | Jolpica in use. FIA overlay needs Matt's source-policy decision. | Known design gap. Already in the replay plan. |
| Field DNF rate (#23) | Classified status per entrant, all prior 2026 rounds | Yes (prior rounds) | Complete (Jolpica) | In use | Done |
| Team pace from practice (#27) | Practice laps with lap time, compound and stint, timestamped before cutoff | Yes | 57/57 practice sessions (snapshot) | OpenF1, in use | High. Kept in challenger. |
| PU family and reliability (#32, #35) | Status per entrant plus PU mapping | Yes | Complete | Jolpica, in use | Kept in challenger |
| Long-run race pace (part of #27; #45) | Practice stints of 5 or more laps with compound | Yes | Snapshot stints complete; the tar's practice stints are partly empty, so **use the snapshot** | OpenF1 | High |
| Tyre degradation (#21) | Stints plus lap times; track temperature helps | Partly. Weather is missing from the snapshot. | Weather present in repo/tar for all R1-11 sessions | OpenF1 weather exists in the processor stores | Medium. Join weather to practice laps. |
| Track and weather (#4-#9, #11, #12) | Session weather, 2022-2026 | Forecast weather only (not captured in 2026) | 2026 actuals complete. 2023 good, 2024 thin, 2025 enrichment only, 2022 none. | SunCloud/enrichment unopened | Medium. Open and row-count the zips first. |
| Start and lap 1 (#17, #31) | Grid plus lap-1 positions (positions/intervals) | No (needs grid) | Race positions present; R1-6 intervals present only for 3 races | OpenF1 | Low for D2; relevant to post-start updates |
| Safety car and disruption (#15, #16, #18) | Race control messages | Prior rounds only | R1-6 practice/qualifying race control empty in 11 sessions; races complete | OpenF1 | Low |
| Pit loss and strategy (#3, #20, #37) | Pit endpoint, races | Prior rounds only | **R1-R6 race pit missing in 4 of 6 races** (Australia, Miami, Canada, Monaco). The enrichment zip lists pit files for 3 of those 4. Monaco race is absent everywhere. | OpenF1 | Medium. Fill from enrichment once opened, or by a scoped OpenF1 re-pull (needs approval). |
| Brake and energy deployment (#22, #28) | car_data telemetry | Yes in principle (practice telemetry) | 100 sessions of telemetry; FastF1 KPIs only for 4 sessions | Telemetry in Drive; car_data quality rule (mask throttle/brake 104, gear >8) | Low until a simple layer proves value |
| Fantasy deadline (D2 rule) | Official fantasy deadline per round | Must be known before the weekend | 2026 rule known (Q, or Sprint start on sprint weekends) | formula1.com | Done (lock-timing note) |

## 4. Gaps ranked by scientific value, then cost

1. **Practice data provenance (high value, low cost).** The only complete practice store is a retrospective fetch from Dec 17. For replay that is fine. For the 2027 live lock, the live capture design must record fetch time and a hash before the cutoff (PR 389/410 scope). There is nothing to fetch now.
2. **D2 has no grid (high value, design).** The baseline is a grid model, but D2 locks before qualifying. The replay must define the pre-Q order (practice pace or prior). This is a design gap, not a data gap, and belongs to the replay thread (B01).
3. **Open and row-count the pre-2026 zips (medium value, low cost).** SunCloud, OpenF1 enrichment and FastF1 need a hash-verified local read. Matt can download them, or a bounded job can read them from Drive. No new provider is needed.
4. **R1-R6 race pit and stints (medium value, low cost).** Fill from the enrichment zip after step 3. A scoped OpenF1 re-pull of 4 race sessions would be a new pull and needs an explicit OK.
5. **2022 lap and weather data (low value).** Results-level 2022 is enough for the static track factors rev 4 allows. Don't chase it.
6. **Sealed-round gaps (Las Vegas FP1, Qatar/Abu Dhabi FP1/FP3, Mexico FP3 repo copy).** These don't affect development. The snapshot holds the practice laps anyway.

No gap blocks the D2 replay on R1-11.
