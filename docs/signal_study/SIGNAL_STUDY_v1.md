# Signal discovery study v1: which pre-qualifying signals predicted results, 2023-2026

Status: offline research. Nothing live changed. Putting any finding into the 2027 model is Matt's decision.
Run: `data/signal_study/run_2026-12-19_v1/`. Code: `scripts/signal_study/`. Tests: `tests/test_signal_study.py`.
Split: fit on 2023-2025 (70 race weekends), check on 2026 held rounds 1-11. 2026 rounds 12-23 were never fetched.

## 1. Answer first

| Rank | Signal (pre-lock, D2 rule) | Predicts qualifying: rho, 2023-25 [95% CI] | 2026 R1-11 | Adds beyond recent form? (partial rho, 2023-25) |
|---|---|---|---|---|
| 1 | FP3 best lap vs session best (`fp3_short_pct`) | 0.65 [0.59, 0.70] | 0.93 | yes, 0.45 |
| 2 | Recent qualifying form, last 3 events (`prior_q3`) | 0.65 [0.62, 0.69] | 0.81 | baseline |
| 3 | Best short run in any pre-lock session (`fp_best_short_pct`) | 0.62 [0.58, 0.67] | 0.90 | yes, 0.39 |
| 4 | Team's recent qualifying form (`prior_team_q3`) | 0.61 [0.57, 0.65] | 0.84 | a little, 0.18 |
| 5 | Middle-sector best (`fp_s2_pct`) | 0.57 [0.53, 0.62] | 0.86 | yes, 0.34 |
| 6 | FP2 long-run pace (`fp2_long_pct`) | 0.52 [0.45, 0.58] | 0.78 | yes, 0.28 |
| 7 | Best long run, any session (`fp_best_long_pct`) | 0.43 [0.37, 0.48] | 0.68 | yes, 0.26 |
| - | Team-mate practice gap | 0.22 [0.19, 0.25] | 0.07 | 0.09 |
| - | FP3 minus FP2 "momentum" | 0.11 [0.04, 0.19] | 0.11 | 0.09 |
| - | Speed-trap maximum | 0.11 [0.06, 0.17] | 0.34 | 0.08 |
| - | Practice degradation slope | 0.10 [0.04, 0.16] | 0.02 | 0.06 |
| - | Practice laps vs field | 0.05 [-0.01, 0.11] | 0.23 | 0.02 |

rho is the mean per-weekend Spearman correlation, oriented so that positive means the signal pointed the right way. The CI comes from a bootstrap over weekends.

**Race finish among classified cars** ranks the same way, a little weaker: FP3 short run 0.63, best short run 0.60, recent form 0.66, best long run 0.42. FP2 long runs are the exception at 0.55. **Long runs never beat short runs, even for the race.**

**DNFs:** nothing we can see before qualifying predicts them. The best AUC in 2023-25 was 0.55 (recent form), with practice laps at 0.53 and team DNF history at 0.51. 0.5 is a coin flip.

**Blend:** a ridge blend of short run, long run, speed trap, team-mate gap and form, fitted on 2023-25, scored 0.895 on 2026 R1-11. The best short run on its own scored 0.900, and recent form on its own 0.806. Over 11 weekends the blend added nothing beyond the best short run. Leave-one-year-out inside 2023-25 gives 0.67, 0.76 and 0.73.

**What this means for the model:** use short-run pace (FP3 when it exists) plus recent form. Practice adds real information beyond form (partial rho 0.39 in 2023-25 and 0.61 in 2026). Degradation slope, momentum, speed trap and lap count carry almost nothing.

## 2. What changes the strength by track (`track_effects.json`, 2023-25)

- **Sprint weekends are the biggest factor.** Under D2 only FP1 counts before the lock. Practice-to-qualifying rho falls by 0.17 [0.08, 0.26] and practice-to-finish by 0.29 [0.18, 0.39]. Mean rho is 0.49 on sprint weekends against 0.67 on normal ones. The "weak tracks" in the per-circuit table (Interlagos, Shanghai, Austin, Lusail) are mostly sprint venues. That is weekend format, not the track.
- **Full-throttle share:** at power tracks practice predicts qualifying better, by +0.07 rho per 10 points of full-throttle share [+0.01, +0.14].
- Street circuits, straight length and air density did not change predictiveness.
- **How far qualifying sets the race (H08):** each safety car lowered the qualifying-to-finish rho by 0.08 [0.03, 0.14]. On-track passes and pit-lane loss showed no measurable effect. Track width could not be tested (section 4).

## 3. Physics layers: competing explanations tested against each other

### 3a. Air density vs sea level ("place = air")
Density comes from OpenF1 station pressure, air temperature and humidity (humid-air equation) for every session, as σ = ρ / 1.225 (ISA sea level). Mexico City is σ 0.74 (range 0.74-0.76). Interlagos is 0.88, Spielberg 0.88 and Austin 0.92. Most tracks sit between 0.93 and 0.99. Altitude back-calculated from pressure (Mexico 2,144 m, Interlagos 794 m) matches published values to within about 100 m.

Physics prior: drag and downforce scale with ρ. At top speed P = ½ρC_dA v³, so v ∝ (P/ρ)^(1/3). If engine power scales as ρ^a, the elasticity of top speed with density is (a−1)/3. That is −1/3 if the turbo fully keeps power and 0 if power falls with density.

| Design | Elasticity d ln v / d ln σ [95% CI] | Reading |
|---|---|---|
| Same driver, same weekend, across sessions | −0.005 [−0.63, 0.62] | Weather moves σ by only 0.4% inside a weekend, too little to measure |
| Same circuit, across years | −0.92 [−1.89, 0.05] | Direction right, CI wide |
| Across circuits, layout controlled (straight length, full-throttle share, apex speed) | **−0.47 [−0.69, −0.25]** | Rules out power falling with density (a = 1). Consistent with the turbo keeping most of its power (a ≈ 0), as Mercedes and F1 describe. Wing level is not observed |

**Does density change which car is fast, or is it layout?** I tested team pace relative to its own season mean against team × density and against team × layout, scored by leave-one-event-out R². Density scored −0.12, layout −0.05 and both together −0.19. **Neither predicts which team gains or loses out of sample.** In-sample, 3 of 30 team-season density slopes reach p < 0.05, about what chance gives. Across circuits, density correlates with full-throttle share at 0.28 and with apex speed at 0.31. Only Mexico has really thin air, so its altitude and its layout cannot be separated. **The data cannot yet tell density from layout for team-specific aero effects.**

### 3b. Sun vs track temperature vs degradation
Physics prior: the sun heats the track, and the tyre takes heat from the track surface and from sliding. Air temperature acts mainly through convection. If the sun works only through track temperature, then once track temperature is in the model, air temperature and the solar proxy (track minus air) add nothing.

Degradation is the slope of representative lap time against tyre age within a stint, plus 0.055 s/lap for fuel burn (prior). It includes drivers managing tyres to target lap times, so it is observed degradation, not pure wear.

| Data | Track temp effect, s/lap per °C [95% CI] | Air temp, given track temp | Reading |
|---|---|---|---|
| Practice long runs, 1,222 runs, meeting fixed effects (2023-25) | +0.0008 [−0.0027, +0.0043] | −0.0067 [−0.020, +0.007] | No measurable temperature effect inside a weekend |
| Race stints, 2,302 stints, circuit fixed effects, stint-order control (2023-25) | +0.0013 [−0.0007, +0.0033]; track only +0.0014 [+0.0002, +0.0027] | +0.0002 [−0.003, +0.004] | Small track-temperature effect; air adds nothing |
| Race stints, quadratic | rises to about 40 °C, then flattens (lin +0.0097, quad −0.00012, both p < 0.02) | | Hints at an operating window. Compound allocation varies by track, so treat with caution |

Without control for the stint's start lap, the race model showed a negative track-temperature effect. Track temperature falls through the race while later stints behave differently. **Stint order is a confounder.**

**Bigger driver:** the circuit itself. Compound alone explains 2% of the variance in race-stint degradation. Adding the circuit takes it to 23%. Temperature inside a circuit is a second-order effect.

**Direct radiation test (added 2026-12-20, Open-Meteo hourly ERA5-based reanalysis, about 25 km grid, joined at each run's mid-time):**

| Step in the causal chain | Estimate [95% CI] | Data |
|---|---|---|
| Sun heats the track: track minus air temp per +100 W/m² shortwave | **+1.57 °C [1.25, 1.88]** practice (2023-25); +2.08 [1.13, 3.02] 2026; race +1.43 [0.68, 2.18] | meeting or circuit fixed effects |
| Radiation's extra effect on degradation, holding track and air temp | practice −0.005 s/lap per 100 W/m² [−0.017, +0.008]; race −0.002 [−0.009, +0.004] | same models as above |
| Radiation alone on degradation | practice −0.002 per 100 W/m² (p = 0.35) | |

**Answer to "did the sun cause it, or track temperature?"** Both, in sequence. The sun drives track temperature: about 1.5 °C of track-over-air heating for every 100 W/m². Once track temperature is known, sunshine adds nothing measurable to degradation, and neither does air temperature. **Measure track temperature; the sun is already in it.** For forecasting before the session, solar and cloud forecasts are still useful, because they predict what track temperature will be. Within a circuit the temperature effect on degradation is small next to the circuit itself.

Cross-check against the ChatGPT SunCloud zip is still pending: it is too big for the Drive connector, and Matt has been asked to attach it.

## 4. Track profile index (`track_profile_index.csv`, 24 layout versions; `track_profile_by_year.csv`, 80 circuit-years; `track_corners.csv`)
Derived from the 3 fastest qualifying laps per weekend (OpenF1 car_data at about 3.7 Hz plus location, decimetre units, scale checked as 0.100 m per unit). Fields: racing-line lap length, derived corners (heading change ≥ 25°), left/right split, angle, radius, apex speed and peak lateral g per corner, slow/medium/fast corner mix, total turning, longest and second straights, full-throttle and braking share, heavy braking zones, DRS share, top and average speed, elevation range and maximum gradient. Weekend fields: σ median/min/max, pressure, altitude from pressure, air and track temperature, humidity, wind ranges, rain sessions, pit-lane loss, SC/VSC/red-flag counts, track-limit deletions, on-track gains and the FP1-to-qualifying grip gain.

Precision: the racing-line length runs 1-2% below the official centreline length (Sakhir 5,366 m vs 5,412 m). Derived corner counts can vary by 1-2 between laps and do not match the official numbering.

**Not measurable from this data:**
- **Track width.** Positions from different cars and laps lie within about 0.2 m laterally of a single line, so OpenF1 positions are map-matched. No public per-circuit width table was found; the FIA minimum is 12 m (S03).
- **Asphalt abrasion and severity.** Pirelli publishes 1-5 ratings only as preview graphics.
- **Kerbs and bumps.** They need ride-height data.

All three are recorded as gaps in `variable_catalogue.csv`.

## 5. Variables and hypotheses
- `variable_catalogue.csv`: 50 variables with mechanism, whether we can measure each, our field, source and C01 link. Each is tagged with its origin: MATT (13), COORD (suggested by the coordinator, 12) or RESEARCH (added from the literature, 25). 37 are derivable now, 10 partly, 2 not measurable, 1 is a fixed prior.
- `sources.csv`: 22 sources, each marked "read" or "search_only".
- `hypothesis_register.csv`: H01-H09.
- `confound_crossref.csv`: 21 variable pairs marked as mediator, collinear, confounded across circuits, same construct and so on.

## 6. Limits
- 2023-25 car pace relationships come from a different rules era than 2026. 2026 practice-to-qualifying correlations are much higher (0.90 vs 0.62) because the field is more spread out. Treat 2026 numbers as a direction check over 11 weekends, not as calibration.
- Fuel loads and run plans in practice are unknown.
- Long runs come from OpenF1 stints, with laps within −3%/+2.5% of the stint median.
- Wind direction has not yet been projected onto the straights.
- Recent form crosses season boundaries.

## 7. Recommended next steps (Matt decides what enters 2027)
1. Model core: short-run pace (FP3, else best available) plus recent form. Weight practice less on sprint weekends.
2. Drop degradation slope, FP3-FP2 momentum and speed trap as pre-qualifying predictors unless a later test shows value.
3. Keep air density as a physics term for top speed and cooling. There is no evidence yet for team-specific density effects.
4. Add Pirelli severity ratings and an official length/width table as sourced fields. Cross-check the radiation join against the SunCloud zip once it can be opened.
