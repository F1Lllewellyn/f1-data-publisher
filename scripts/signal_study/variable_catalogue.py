#!/usr/bin/env python3
"""Writes the variable catalogue, the hypothesis register and the confound cross-reference.
Static research content; measured values are joined in by report.py."""
import csv, sys
OUT = sys.argv[1]

SRC = {
 "S01": ("F1.com Tech Tuesday: why it's the air that poses the biggest challenge in Mexico", "https://www.formula1.com/en/latest/article/tech-tuesday-why-its-the-air-that-poses-the-biggest-challenge-in-mexico.6qKZ7LcCKBT7xPTihVjIoq", "read"),
 "S02": ("Mercedes-AMG F1: what impact does high altitude have on an F1 car", "https://www.mercedesamgf1.com/news/what-impact-does-high-altitude-have-on-an-f1-car", "read"),
 "S03": ("Motorsport.com/Autosport: FIA Grade 1 circuit requirements (width >= 12 m, length 3.5-7 km)", "https://www.autosport.com/f1/news/requirements-to-host-f1-race/10773569/", "read"),
 "S04": ("F1.com: 2026 regulations explained - power units (350 kW MGU-K, harvesting, overtake mode)", "https://www.formula1.com/en/latest/article/2026-regulations-explained-all-you-need-to-know-about-f1s-new-power-units.14jfv7a36905uDJDdNyfQd", "read"),
 "S05": ("van Kesteren & Bergkamp (2023) Bayesian analysis of F1 race results: driver vs constructor, J. Quant. Anal. Sports", "https://pmc.ncbi.nlm.nih.gov/articles/PMC10660124/", "read"),
 "S06": ("Evaluating the predictive power of qualifying performance in F1 (arXiv 2507.10966)", "https://arxiv.org/html/2507.10966v1", "read"),
 "S07": ("A state-space approach to modelling tyre degradation in F1 (arXiv 2512.00640)", "https://arxiv.org/html/2512.00640v1", "read"),
 "S08": ("Heilmeier et al., TUM: race simulation for F1 (tyre degradation, fuel mass, pit loss, overtaking)", "https://mediatum.ub.tum.de/node?id=1462798", "search_only"),
 "S09": ("Pirelli: F1 for dummies - how tyres are chosen (track severity factors)", "https://www.pirelli.com/global/en-ww/race/racingspot/formula-1/formula-1-for-dummies-the-choice-of-tyres-in-formula-1-53864/", "search_only"),
 "S10": ("Brembo circuit brake facts (braking difficulty, energy per lap), e.g. Dutch GP", "https://www.conceptcarz.com/a51358/brembo-formula-1-dutch-grand-prix.aspx", "search_only"),
 "S11": ("Red Bull: F1 technique - wind and car aerodynamics", "https://www.redbull.com/au-en/f1-technique-wind-on-car-aerodynamics", "search_only"),
 "S12": ("F1technical: track surfaces and grip in F1", "https://www.f1technical.net/features/9625", "search_only"),
 "S13": ("Autosport: Silverstone one second faster with new surface", "https://www.autosport.com/f1/news/135113/silverstone-one-second-faster-with-new-surface", "search_only"),
 "S14": ("GPblog: Canada safety car history (39 deployments)", "https://www.gpblog.com/en/news/why-canada-is-the-most-unpredictable-circuit-in-f1-the-safety-car-was-needed-39-times", "search_only"),
 "S15": ("Loughborough: thermo-frictional tyre model incl. flash temperature", "https://repository.lboro.ac.uk/articles/A_thermo-frictional_tyre_model_including_the_effect_of_flash_temperature/9224234/files/16803722.pdf", "search_only"),
 "S16": ("Tremlett & Limebeer (2016) Optimal tyre usage for a Formula One car, Vehicle System Dynamics", "https://ui.adsabs.harvard.edu/abs/2016VSD....54.1448T", "search_only"),
 "S17": ("SAE 2026-01-0268 Predicting the impact of FIA 2026 PU regulations on F1 car performance", "https://saemobilus.sae.org/papers/predicting-impact-fia-2026-power-unit-regulations-performance-formula-1-car-2026-01-0268", "search_only"),
 "S18": ("Williams F1: how altitude affects a Formula 1 car", "https://williamsf1.com/posts/ffcf0d74-0d2c-4b62-9dde-1c7a0e291a91/how-altitude-affects-an-f1-car", "search_only"),
 "S19": ("Autosport: high-downforce track vs power track", "https://www.autosport.com/f1/news/high-downforce-track-vs-power-track-f1/6130208/", "search_only"),
 "S20": ("Physics: ISA standard atmosphere rho0 = 1.225 kg/m3; drag/downforce = 1/2 rho v^2 C A; humid-air density (Magnus)", "https://en.wikipedia.org/wiki/International_Standard_Atmosphere", "textbook"),
 "S21": ("Autosport: why standing waves and tyre graining in Vegas (cold track)", "https://www.autosport.com/f1/news/why-standing-waves-and-tyre-graining-will-be-huge-challenges-in-vegas/10545955/", "search_only"),
 "S22": ("This repo: C01 factor catalogue (54 rev 4 factors)", "f1-checkpoints/2026-12-19_evolution_history/sprint_C01_C04/C01_factor_catalogue.csv", "read"),
}
# id, layer, variable, mechanism / physics prior, measurable (DERIVED=we compute it; SOURCED=external table; PARTIAL; NO), our field, sources, C01 rows, origin (MATT / COORD / RESEARCH)
V = [
 ("V01","track_geometry","Lap length","Sets lap time scale, fuel per lap, tyre energy per lap","DERIVED","lap_length_m","S03;S08","1","MATT"),
 ("V02","track_geometry","Corner count, direction (L/R)","More corners = more tyre lateral energy; L/R balance loads one side of the car","DERIVED","corners_n, corners_left","S09","1;2","MATT"),
 ("V03","track_geometry","Corner angles (heading change)","Larger turns at low speed = traction and rear tyre load","DERIVED","track_corners.csv angle_deg; mean_corner_angle_deg","S16","2","MATT"),
 ("V04","track_geometry","Corner radii","Apex speed ~ sqrt(mu g R) for mechanical-grip corners; aero adds with v^2","DERIVED","radius_m; median_corner_radius_m","S16;S20","2","RESEARCH"),
 ("V05","track_geometry","Corner speed mix (slow/medium/fast)","Low-speed = mechanical grip/traction; high-speed = downforce","DERIVED","corners_slow_lt120 / med / fast_ge200; median_apex_kph","S19","2","MATT"),
 ("V06","track_geometry","Straight lengths","Drag and power sensitivity; 2026 energy deployment and super clipping; overtake mode gain","DERIVED","longest_straight_m, second_straight_m, straights_over_500m","S04;S19","1;28;30","MATT"),
 ("V07","track_geometry","Full-throttle share","Power sensitivity; fuel use; 2026 energy deficit","DERIVED","full_throttle_share","S19;S04","1;28","RESEARCH"),
 ("V08","track_geometry","Braking share and heavy braking zones","Brake thermal load; 2026 MGU-K harvesting opportunity","DERIVED","braking_share, heavy_brake_zones","S10;S04","22;28","COORD"),
 ("V09","track_geometry","Elevation range and gradient","Gradient changes load and traction; uphill braking/downhill exits","DERIVED","elevation_range_m, max_grade_pct","S02","1","RESEARCH"),
 ("V10","track_geometry","Track width","Wider = more line choice, more overtaking, less wall risk","PARTIAL","line_spread_* (lower bound from 3 race traces); FIA min 12 m; no per-circuit official table found","S03","10;13","MATT"),
 ("V11","track_geometry","Peak lateral g per corner","Tyre lateral energy -> wear and temperature","DERIVED","track_corners.csv peak_lat_g (noisy at 3.7 Hz)","S16;S15","21","RESEARCH"),
 ("V12","track_geometry","Average and top speed","Downforce level chosen; drag sensitivity","DERIVED","avg_speed_kph, top_speed_kph","S19","1","RESEARCH"),
 ("V13","track_surface","Asphalt abrasion / macro roughness","Abrasion drives wear; smoother = less grip, more graining","NO","Pirelli severity ratings (1-5) exist in preview graphics, not machine-readable here","S09;S12","9","COORD"),
 ("V14","track_surface","Resurfacing year","New asphalt changes grip and wear, often by ~1 s/lap","PARTIAL","detected as a step change in lap time between years at same layout; no event log","S13;S12","9","RESEARCH"),
 ("V15","track_surface","Kerbs and bumps","Ride height limits (ground effect); kerb strike damage; setup compromise","NO","needs vertical acceleration or ride-height data (not public)","S12","9","COORD"),
 ("V16","track_surface","Grip evolution (rubbering-in) through the weekend","Lap time falls as rubber builds; green tracks favour some cars","PARTIAL","fp1_to_q_best_gain_pct (mixes fuel/programme); within-session slope possible","S12","9;50","COORD"),
 ("V17","environment","Air density vs sea level (sigma = rho/1.225)","Downforce and drag scale with rho; turbo partly compensates power loss; cooling scales with rho","DERIVED","air_density, sigma_* from station pressure, temperature and humidity","S01;S02;S18;S20","4;5","MATT"),
 ("V18","environment","Altitude","Sets typical pressure; same info as sigma but fixed by place","DERIVED","altitude_m_from_pressure (hypsometric, +-~100 m)","S02","4","MATT"),
 ("V19","environment","Air temperature","Convective cooling of tyres, brakes, PU; density","DERIVED","air_temp","S15;S16","6;7","MATT"),
 ("V20","environment","Track temperature","Tyre-track conduction; tyre operating window; thermal degradation","DERIVED","track_temp","S15;S16;S09","8;21","MATT"),
 ("V21","environment","Solar radiation / cloud","Heats the track (and car surfaces); acts mainly through track temperature","PARTIAL","track_minus_air (proxy); direct radiation needs Open-Meteo (host not allowed yet)","S15","8","MATT"),
 ("V22","environment","Humidity","Small density effect; engine knock/combustion; cooling","DERIVED","humidity","S20","6","RESEARCH"),
 ("V23","environment","Wind speed and direction","Changes effective airspeed: balance shifts, top speed on straights","PARTIAL","wind (speed); direction vs straight heading not yet joined","S11","11","COORD"),
 ("V24","environment","Rain / wet running","Crossover to inters; driver wet skill; randomness","DERIVED","rain flags per session","S05","12;44","RESEARCH"),
 ("V25","environment","Cold track / graining risk","Low track temp = graining, poor warm-up","DERIVED","track_temp_min","S21","8;21","RESEARCH"),
 ("V26","race_dynamics","Pit-lane time loss","Sets strategy space (number of stops)","DERIVED","pit_loss_s_median","S08","3;20","COORD"),
 ("V27","race_dynamics","Safety car / VSC / red flag rate","Randomises results; cheap stops","DERIVED","sc_deployments, vsc_deployments, red_flags","S14;S08","15;16","COORD"),
 ("V28","race_dynamics","Overtaking difficulty","How much qualifying sets the result","DERIVED","onTrack_gains_excl_lap1_pits; quali->finish rho by circuit","S06;S08","13;14","COORD"),
 ("V29","race_dynamics","Track limits enforcement","Lap deletions; penalties","DERIVED","track_limit_deletions","S12","24","RESEARCH"),
 ("V30","race_dynamics","Lap-1 shuffle / distance to first braking zone","Start gains and incidents","PARTIAL","start-to-T1 distance derivable from geometry; not yet computed","S08","17","RESEARCH"),
 ("V31","race_dynamics","Fuel mass effect","Lap time falls ~0.03 s/kg as fuel burns; masks degradation","PRIOR","fixed prior 0.055 s/lap added back to slopes","S07;S08","21","RESEARCH"),
 ("V32","tyre","Compound and compound step (C1-C6)","Softer = faster, more deg","DERIVED","compound per stint (OpenF1)","S09","21","RESEARCH"),
 ("V33","tyre","Observed degradation slope","Includes driver management to target lap times, not pure wear","DERIVED","deg_s_per_lap (fuel-corrected)","S07","21;45","MATT"),
 ("V34","car","Car pace (short run)","Constructor explains ~88% of result variance in 2014-2021","DERIVED","fp*_short_pct","S05","27","RESEARCH"),
 ("V35","car","Car pace (long run)","Race pace on heavy fuel","DERIVED","fp*_long_pct","S06","27","RESEARCH"),
 ("V36","car","Straight-line speed / drag level","Low drag helps power tracks and overtaking","DERIVED","fp_st_max","S19","27","RESEARCH"),
 ("V37","car","Sector profile (car strength by corner type)","Car suits slow or fast corners","DERIVED","fp_s1/s2/s3_pct","S19","48","RESEARCH"),
 ("V38","car","Downforce sensitivity to density","Cars differ in how much they lose with thin air (cooling, aero efficiency)","DERIVED","P3 team x sigma test","S01;S18","5","MATT"),
 ("V39","power_unit_2026","Energy harvest vs deploy balance","350 kW MGU-K; harvest under braking/part throttle/super clipping; long straights expose deficits","PARTIAL","braking_share, full_throttle_share, straights (layout proxies); no ERS state data","S04;S17","28;29;30","COORD"),
 ("V40","power_unit_2026","Overtake mode effectiveness","Most effective on long straights after detection point","PARTIAL","longest_straight_m (layout proxy)","S04","30","COORD"),
 ("V41","power_unit","Turbo compensation at altitude","Turbo spins faster but cannot fully restore sea-level power","DERIVED","P1 implied power-density exponent a","S01;S02","4;5","RESEARCH"),
 ("V42","cooling","Cooling demand","Hot air and thin air reduce cooling; bigger openings cost drag","PARTIAL","air_temp x sigma interaction; no cooling-spec data","S01;S02","33","RESEARCH"),
 ("V43","brakes","Brake thermal load","Energy per lap and cooling air; glazing at altitude","PARTIAL","heavy_brake_zones, braking_share x sigma","S10;S01","22","COORD"),
 ("V44","driver","Team-mate gap","Driver share of performance","DERIVED","tm_short_gap","S05","41","RESEARCH"),
 ("V45","driver","Recent qualifying form","Strong baseline","DERIVED","prior_q3, prior_team_q3","S05;S06","14;27","RESEARCH"),
 ("V46","weekend","FP3 vs FP2 momentum","FP3 closest to quali conditions; strongest practice session in 2010-2023","DERIVED","fp3_minus_fp2_short, fp3_short_pct","S06","49;50","RESEARCH"),
 ("V47","weekend","Practice running lost (laps vs field)","Reliability and preparation","DERIVED","fp_min_laps_ratio, fp_total_laps","S08","35;51","COORD"),
 ("V48","weekend","Session conditions match (practice vs quali)","FP sessions at a different time of day than quali mislead","DERIVED","track_temp difference FP vs Q (event_weather)","S16","49","RESEARCH"),
 ("V49","weekend","Sprint format (only FP1 before lock)","Less pre-lock information","DERIVED","sprint_weekend","S22","25","RESEARCH"),
 ("V50","reliability","Team DNF history","Reliability hazard","DERIVED","prior_dnf_team","S05","23;35","RESEARCH"),
]
with open(f"{OUT}/variable_catalogue.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["var_id","layer","variable","mechanism_or_prior","measurable_now","our_field","sources","c01_rows","origin"]); w.writerows(V)
with open(f"{OUT}/sources.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["source_id","title","url","how_used"]); [w.writerow([k, *v]) for k, v in SRC.items()]

# hypothesis register with competing explanations
H = [
 ("H01","Did the sun cause tyre degradation, or track temperature?","V21 sun -> V20 track temp -> tyre temp -> V33 deg (mediation)","V19 air temp; V31 fuel; stint order; V13 abrasion; driver management","Physics: sun acts through track temperature; if so, air temp and solar terms add nothing once track temp is in the model","Practice long runs with meeting FE (temps vary inside a weekend) + race stints with circuit FE and stint-order control; radiation term once Open-Meteo is allowed","P2"),
 ("H02","Does air density (place = air) change aero performance, or is it track layout?","V17 sigma -> downforce and drag (both ~ rho)","V05/V06/V07 layout; wing level choice; V42 cooling; car concept","Physics: F = 1/2 rho v^2 C A, so -25% density = -25% downforce and drag at the same wing (S01, S02)","Within driver-weekend: top speed vs sigma (P1). Team pace residual vs team x sigma against team x layout (P3), leave-one-event-out","P1;P3"),
 ("H03","Does the turbo restore lost power at altitude?","V41","V36 drag level; tow; wind","v ~ (P/rho)^(1/3): elasticity -1/3 if power is fully kept, 0 if power ~ rho","P1 within driver-weekend elasticity -> implied exponent a","P1"),
 ("H04","Which practice signal predicts qualifying best: short run, long run, FP3, FP2?","V34;V35;V46","fuel loads and programmes unknown; sprint weekends (FP1 only)","S06: FP3 strongest practice session 2010-2023","Per-event Spearman, fit 2023-2025, check 2026 R1-11, partial vs prior form","A"),
 ("H05","Does practice add anything beyond recent form?","V34;V45","constructor dominance (S05: ~88%)","If constructor pace is stable, form already captures most","Partial rank correlation vs prior_q3 per event","A"),
 ("H06","Do practice signals predict race finish once qualifying is unknown?","V35;V33","overtaking difficulty V28; SC V27; reliability","S06: quali rho 0.76 with finish; practice weaker","Spearman vs classified finish rank; by street/permanent","A"),
 ("H07","Do lost practice laps flag DNF risk?","V47","crashes in practice vs mechanical; team history V50","Reliability issues often show on Friday","AUC of laps ratio vs DNF","A"),
 ("H08","Does track width / overtaking ease decide how far qualifying sets the result?","V10;V28","street circuits; pit loss V26; SC V27","Wider tracks allow more lines","Correlate line spread with on-track gains and with quali->finish rho by circuit","T"),
 ("H09","Is cold track (graining) or hot track (overheating) the deg driver?","V25;V20","compound selection by Pirelli follows expected severity","Tyres have a temperature window; deg rises outside it on both sides","Add quadratic track temp term to H01 models","P2"),
]
with open(f"{OUT}/hypothesis_register.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["hyp_id","question","causal_path","competing_or_confounding","physics_prior","test_design","analysis_block"]); w.writerows(H)

# confound cross-reference: pairs that overlap
X = [
 ("V21","V20","MEDIATOR","Sun heats the track; track temp is the measured channel"),
 ("V19","V20","COLLINEAR","Air and track temps move together within a day"),
 ("V17","V18","SAME_CONSTRUCT","Altitude fixes typical sigma; weather moves it +-3%"),
 ("V17","V05","CONFOUNDED_ACROSS_CIRCUITS","Only a few high-altitude circuits; their layouts are unique"),
 ("V17","V06","CONFOUNDED_ACROSS_CIRCUITS","Mexico has a long straight and thin air"),
 ("V17","V42","MEDIATOR","Thin air reduces cooling -> teams open bodywork -> drag"),
 ("V17","V43","MEDIATOR","Thin air reduces brake cooling"),
 ("V31","V33","MASKS","Fuel burn makes laps faster and hides wear"),
 ("V33","V45","CONFOUNDED","Faster cars manage tyres differently"),
 ("V10","V28","MECHANISM","Width allows lines; overtaking also depends on straights and DRS/overtake mode"),
 ("V06","V40","MECHANISM","Overtake mode gain grows with straight length"),
 ("V06","V39","MECHANISM","Long straights expose 2026 energy deficits (super clipping)"),
 ("V08","V39","MECHANISM","Braking zones are harvest opportunities"),
 ("V34","V35","SAME_CONSTRUCT","Both measure car pace, on different fuel"),
 ("V34","V46","SAME_CONSTRUCT","FP3 short run is a short-run pace reading"),
 ("V13","V33","CAUSE","Abrasion drives wear (not measurable yet)"),
 ("V14","V16","CONFOUNDED","New surface and rubbering both change grip"),
 ("V27","V28","INTERACTS","Safety cars bunch the field and create passes"),
 ("V26","V28","INTERACTS","High pit loss -> one-stop -> track position matters more"),
 ("V23","V36","CONFOUNDED","Headwind lowers measured top speed"),
 ("V48","V46","CONFOUNDED","FP3 is usually at quali time of day"),
]
with open(f"{OUT}/confound_crossref.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["var_a","var_b","relationship","note"]); w.writerows(X)
print("catalogue", len(V), "hypotheses", len(H), "pairs", len(X), "sources", len(SRC))
