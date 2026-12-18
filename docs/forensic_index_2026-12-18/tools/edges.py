import csv
O='/home/user/repo/docs/forensic_index_2026-12-18/relationships.csv'
E=[
# producer, artifact/store, consumer, mechanism, status
('openf1-prerace-auto-ingest.yml (daily 09:15)','Actions artifact openf1-prerace-auto-final/-checkpoint (~400 MB/day, 60-90 d)','elite-weekend-engine-run.yml via scripts/elite/download_latest_openf1_artifacts.py (pre_race profile)','API artifact download','consumer HOLDs on provenance; elite run failed 4 Fridays running'),
('openf1-prerace-auto-ingest.yml','same artifact (checkpoint)','openf1-prerace-auto-ingest.yml next run (resume)','download-artifact same workflow','working; real-run proof due Mon 2026-12-21'),
('openf1-full-historical-auto-ingest.yml (Wed 10:10)','Actions artifact openf1-full-historical-auto-final (728 MB; 2026 car_data+location)','elite-weekend-engine-run.yml (full_historical profile)','API artifact download','only row counts used (reliability_signal_available flag); consumer HOLDs -> DEAD END in practice'),
('openf1-full-historical-auto-ingest.yml','run-24 copy','/mnt/project-files f1-archive/telemetry_2026_run24 (8 parts)','manual copy 2026-12-18','not yet in Drive'),
('openf1-post-race-auto-reliability.yml (Mon 10:35)','Actions artifact openf1-post-race-auto-final/-checkpoint','elite-weekend-engine-run.yml (post_race profile); f1-post-race-scoring-loop.yml (workflow_run trigger)','API download / workflow_run','elite HOLD; scoring loop writes TBD template'),
('elite-weekend-engine-run.yml (Fri 11:05)','Actions artifact elite-weekend-engine-v2 (reliability_warning_board.csv etc.)','f1-workbook-control-room-bridge.yml, f1-forecast-use-dry-review.yml, f1-post-race-scoring-loop.yml (workflow_run); download_latest_elite_artifact.py; season archive','workflow_run + API download','chain SKIPPED when elite fails (all 4 since Nov 27)'),
('f1-workbook-control-room-bridge.yml','artifact f1-workbook-control-room-bridge','f1-dry-forecast-cycle.yml (workflow_run)','workflow_run','skipped with parent'),
('f1-dry-forecast-cycle.yml','artifact f1-dry-forecast-cycle','f1-forecast-use-dry-review.yml (workflow_run)','workflow_run','skipped with parent'),
('elite chain artifacts','GitHub Release F1_2026_Season_Archive_* (monthly, ~100 KB, 5 assets)','humans only','f1-season-archive-publisher.yml (1st of month)','archives only small elite-chain outputs; no OpenF1 data, no forecasts'),
('f1-peak-elite-control-room-one-click-v1.yml (every 30 min)','artifact f1-peak-elite-control-room-runtime (~250 MB each, 89 GB live) + git latest/peak_elite','f1-1b-output-contract-after-control-room-v22.yml (workflow_run)','workflow_run','running all off-season'),
('f1-1b-output-contract-after-control-room-v22.yml','artifact f1-1b-control-room-output-contract-context-v26-diagnostics (~200 MB each, 70 GB live); git latest/1b_output_contract, downstream_consumers, chat_context','readiness dashboard, chat_context readers','git','running all off-season'),
('f1-automated-forecast-gate-orchestrator-v1.yml (every 15 min Fri-Sun, --season 2026 hard-coded)','artifact f1-automated-forecast-gate-orchestrator-v1 (~500 MB each, 93 GB live)','none found','-','DEAD END; HOLDs locks by design since Nov 14; latest/forecasts not committed since 2026-10-26'),
('f1-session-autorepair-integrated-loop-v1.yml / f1-session-data-processor-loop-v1.yml','git latest/ + history/session_data_processor (722 snapshots x 11 OpenF1 endpoints, 17 events Barcelona-Abu Dhabi, 2.3 GB)','f1-1b output contract v16 reader; cross-car microdelta; post-race-reviews search','git','huge duplication; not used by 2027 models (they refetch)'),
('f1-openf1-lightweight-source-closure.yml','git history/openf1_lightweight_source_closure (297 snapshots, 5.5 GB, Jun 10-Oct 26) then artifacts only','f1-cross-car-microdelta-forensics (workflow_run); 1B readers','git / workflow_run','commits stopped 2026-10-26; 16 of last 30 runs failed'),
('f1-cross-car-microdelta-forensics-v0-experimental.yml','git latest/+history/cross_car_microdelta_forensics','none (all 137+ runs no_action)','git','DEAD END'),
('f1-live-source-feed-capture-experimental.yml (every 15 min Fri-Sun)','git history/live_source_feed_capture + artifact','latest/live_source_feed_capture_status only','git','running off-season'),
('f1-workbook-kpi-refresh-scheduled.yml (every 15 min)','git latest/+history/workbook_kpi_refresh_applier (30,864 files)','f1-forecast-fantasy-readiness-dashboard-scheduled.yml','git','busy off-season (680 commits since Nov 25)'),
('f1-forecast-fantasy-readiness-dashboard-scheduled.yml (every 15 min)','git latest/readiness_dashboards, chat_context','humans / ChatGPT context','git','busy off-season'),
('f1-2027-live-capture-backstop.yml (every 2 h) -> armer -> live-capture (2 replicas) -> watchdog','artifact f1-2027-capture-<session>-<replica>-<run>-<attempt>','f1-2027-live-capture-drive-copy.yml -> Apps Script relay (GDRIVE_RELAY_URL/SECRET) -> Drive; watchdog -> issues [F1-2027-CAPTURE-MISSED]','workflow_dispatch chain','current 2027 path; calendar race-only (no practice capture yet)'),
('scripts/model_2027/fetch_jolpica_snapshot_v1.py','data/model_2027/snapshots/jolpica_2026-12-17 (committed)','baseline_2027_grid_v1, challenger_2027_v1, replay_2027_v1','file read','current; offline only'),
('scripts/model_2027/fetch_openf1_practice_snapshot_v1.py','data/model_2027/snapshots/openf1_practice_2026-12-17 (committed)','challenger_2027_v1','file read','DUPLICATE fetch: same practice laps already committed under history/session_data_processor'),
('DR-002 shadow pilots (10 workflows, Oct 2026)','dr002-* artifacts (expire Jan 2027) + docs/DR002_*','none downstream','-','frozen experiment'),
('scripts/forecasts/produce_actual_forecast_rows_v1.py (legacy heuristic)','latest/forecasts, latest/forecast_outputs, history/forecast_bundles (to 2026-10-26)','forecast bundle locker -> ledgers/ (locked ledger empty)','git','legacy; win probs sum ~1.85'),
('branch audit/2026-10-17-historical-session-reconciliation-01 (PR #310 open)','FIA final-grid overlays for 23 races, 85-session coverage, recovery tar.gz','nothing on main','unmerged','ORPHANED VALUE'),
('branch audit/2026-10-17-historical-scientific-backtest-01 (PR #311 open)','2026 backtest eligibility + diagnostic scores (MAE 3.34 vs team prior 4.77, n=4)','nothing on main','unmerged','ORPHANED VALUE'),
('branches experimental/2026-11-01-mexico-prospective-evidence-only, experimental/2026-11-08-sao-paulo-prospective-benchmark-v1 (no PR)','pre-race forecast rows / frozen prospective forecast','nothing on main; never scored','unmerged','ORPHANED prospective forecasts'),
('f1_ai_pr_log_advisory_reviewer.yml (every PR)','PR text/logs sent to OpenAI (OPENAI_API_KEY)','PR comment','pull_request','outbound data flow; 519 runs'),
]
with open(O,'w',newline='') as f:
    c=csv.writer(f); c.writerow(['producer','artifact_or_store','consumer','mechanism','status']); c.writerows(E)
print(len(E))
