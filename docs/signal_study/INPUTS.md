# Signal study inputs (2026-12-19)

| Input | Source | Retrieved | Scope | Provenance |
|---|---|---|---|---|
| Practice/quali/sprint/race laps, stints, weather; drivers | api.openf1.org | 2026-12-19 13:49-21:33Z | 2023-2025 all race weekends; 2026 held rounds 1-11 | `data/signal_study/run_2026-12-19_v1/capture_manifest.csv` (URL, UTC time, bytes, SHA-256 per response); raw gz store archived to Drive (see report) |
| Qualifying car_data + location (3 fastest laps), race_control, position | api.openf1.org | 2026-12-19 21:34-22:01Z | same | same manifest |
| Race results, qualifying, sprint | api.jolpi.ca (Ergast mirror) | 2026-12-19 | 2023-2025 full seasons; 2026 rounds 1-11 only, fetched per round | same manifest |
| Hourly solar radiation / cloud (shortwave, direct, diffuse, cloud cover, 2 m temp; UTC) | archive-api.open-meteo.com (ERA5-based reanalysis, ~25 km) | 2026-12-20 00:11-00:17Z (first attempt 2026-12-19 21:03Z hit the shared daily limit) | all 81 weekends, Friday to Sunday; coordinates from Jolpica circuit records | same manifest |
| F1_2023_2025_SunCloud_Backfill_v1_COMPLETED.zip (Drive 1NaHiBZIZ0fFSpg92JNuxboBVJ8L_aItv, 45.8 MB) | ChatGPT Library recovery | NOT OPENED | - | Over the Drive connector's 10 MB limit; the repo's Drive relay (PR 398) is write-only; Matt asked to attach it in the thread |

## What the ChatGPT Library zips are (read from their small v1 packages, 2026-12-19)
- `F1_2023_2026_OpenF1_Enrichment_Ingest_v2_FAST`: pulled weather, intervals, position, stints, pit and race_control for Race, Qualifying, Sprint and Sprint Qualifying only. It **skipped practice sessions and laps**, so it cannot supply practice signals. Superseded for this study by the direct OpenF1 capture.
- `F1_2023_2025_SunCloud_Backfill_v1`: FastF1 laps and session weather joined to Open-Meteo hourly cloud cover and shortwave/direct/diffuse radiation; classifies sessions sunny/overcast at shortwave >= 450 / <= 150 W/m2. Its own script notes the hourly join uses an approximate (UTC-naive) time shift. When opened it will be cross-checked against our direct Open-Meteo pull.

## Sealed data
2026 held rounds 12-23 were never requested from either API (capture scripts stop at held round 11; `analyse_signals.py` asserts no such rows).
