# Pre-registration: Challenger_2027_v1 layers (written before any challenger scoring)

- Written: 2026-12-17, by Claude, before any challenger layer was fitted or scored.
- Status: EXPERIMENTAL_OFFLINE_NOT_PROMOTED. Never labelled stable. Not wired live.
- Governs: rev 4 (HA-2026-12-17-008, DR-2026-12-17-010) and Matt's 2026-12-17 02:33 UTC
  decision that 2026 rounds 12-23 are a sealed diagnostic, with locked 2027 races the
  only confirmatory evidence.
- Reference: Baseline_2027_Grid_v1 (this folder). Its development scores were seen
  before this file was written; no challenger score had been seen.

## Model form
Plackett-Luce utility for driver i at a gate:
`u_i = -beta * log(rank_i) + sum_l gamma_l * x_l,i`.
`beta` is the baseline's static, pooled, rolling-origin value (not refitted).
Each kept layer's `gamma_l` is fitted jointly by penalised maximum likelihood on
2026 races whose results were available before the gate (rolling origin), with a
Gaussian penalty `gamma^2 / (2 * 1.0^2)`. With no 2026 races, every gamma is 0,
so the challenger equals the baseline. Layer 2 changes the per-car DNF chance
instead of the utility. 10,000 seeded simulations, same target semantics as the baseline.

## Layers, in this fixed order
1. **Team pace** (dynamic, 2026 only). `x = -(pace deficit, %)`, the mean of the
   components available at the gate:
   - rolling qualifying deficit: team best lap / session best - 1, mean of the last
     up-to-5 2026 qualifyings before the gate;
   - weekend long-run deficit (post_fp3, post_qualifying): from OpenF1 practice
     sessions that ended before the gate. Long run = stint with >= 5 laps after
     dropping the pit-out lap and the stint's last lap, laps over 107% of the stint
     median removed; driver value = median lap; team value = best driver;
     deficit = team / best team - 1, averaged over sessions;
   - weekend qualifying deficit (post_qualifying only).
   Teams with no component get 0 (field level).
2. **Reliability by power unit** (dynamic, 2026 only). Per-car DNF chance =
   `(22 * p_field + dnf_PU) / (22 + starts_PU)`, from 2026 races before the gate,
   where p_field is the baseline's p_dnf. PU families: Mercedes (mercedes, mclaren,
   williams, alpine), Ferrari (ferrari, haas, cadillac), Honda (aston_martin),
   Red Bull Ford (red_bull, rb), Audi (audi). Jolpica 2026 gives no retirement cause,
   so every non-classified car counts; disclosed as a limitation.
3. **Teammate gap** (driver in the new car, 2026 only). `x = -(driver's mean
   qualifying gap to teammate, %)` over 2026 qualifyings before the gate with the
   same team, shrunk by `n / (n + 5)` toward 0 (rev 3: minimum 5, team level below).
4. **Track-type affinity** (team, 2026 only). Circuit types, fixed now:
   - street: albert_park, baku, jeddah, madring, marina_bay, miami, monaco, vegas, villeneuve
   - high_speed: americas, losail, monza, red_bull_ring, silverstone, spa, suzuka
   - technical: bahrain, catalunya, hungaroring, imola, interlagos, rodriguez, ricard,
     sepang, shanghai, yas_marina, zandvoort
   `x = -(team's mean qualifying deficit on this type - team's mean deficit on all
   types, %)` over 2026 races before the gate, shrunk by `n_type / (n_type + 3)`.

## Selection rule (fixed)
- Development events: 2026 rounds 1-11. Gates are tested separately and never pooled.
- Layers are tested once each, in the order above. The candidate is the current
  model plus the next layer. It is kept at that gate only if the paired event
  bootstrap (10,000 resamples, seed fixed by gate and layer) of
  `candidate - current` primary Brier has a one-sided 95% upper bound below 0.
  Otherwise it is dropped at that gate and the next layer is tested against the
  unchanged current model.
- Primary: event mean of the per-driver summed Brier over win, top 3, top 10.
- The final Challenger_2027_v1 is whatever survives. If nothing survives at a gate,
  the challenger equals the baseline there, and that is reported as the result.
- No feature, prior, type list or threshold here changes after scores are seen
  without a new dated revision, disclosed as post-hoc.

## Not in v1
Weather, safety-car and other static circuit factors, energy/start factors (from
Miami 2026 on), driver wet skill: later challengers, each under its own pre-registration.

## Amendment 1 (2026-12-17, before any challenger score; after inspecting feature values only)
Inspecting the long-run component at Suzuka 2026 (no outcomes, no scores) showed
FP3 "long runs" are mostly qualifying preparation and produce 7-9% team deficits.
Changes to the weekend long-run component only:
- Practice 3 is excluded.
- A session counts only if at least 8 teams have a long-run value.
- Per-session team deficits are capped at 5%.
Nothing else changes. Disclosed as a pre-scoring amendment.

## Amendment 2 (2026-12-17, Matt's decisions after development scores were seen)
Matt decided Codex's two open questions on 2026-12-17 09:40 UTC (records
DR-2026-12-17-013 and DR-2026-12-17-014). Both apply to the baseline and the challenger:
- **Target:** win / top 3 / top 10 mean a classified finish in position 1 / <= 3 / <= 10.
  Non-classified cars are misses, and top-K mass may be below K.
- **Reliability:** the field DNF rate learns from 2026 only, with a neutral Jeffreys
  Beta(0.5, 0.5) regulariser, and no 2022-2025 history. Layer 2 still shrinks each PU
  family toward that 2026 field rate with weight 22 entrant opportunities (see Amendment 4).
The selection procedure was re-run unchanged under these definitions. Because the
first selection's scores were already known, this re-run is disclosed as a repeat
on the same development rounds, not an independent test.

## Amendment 3 (2026-12-17, implementation correction after Codex 10:27 UTC review)
No new rule. DR-2026-12-17-013 was implemented too loosely: a retired car with a numeric
official rank still counted as a finisher. A finisher now needs a numeric rank AND a
finishing status (Finished, Lapped, +N Lap(s)), and top-K hits use rank among finishers.
This affects 5 retirements in development rounds 1-11 (R6 sainz, R7 leclerc, antonelli,
bearman, R9 max_verstappen), all outside the top 10, through the beta fit, the DNF rate
and the PU layer. Selection was re-run unchanged (v3 runs). This is the third look at the
same development rounds; earlier v1 and v2 outputs are kept unchanged.
The sealed diagnostic is disabled outright (hard HOLD) until a reviewed custody design and
Matt's execution authorisation exist.

## Amendment 4 (2026-12-17, Matt's clarifications after Codex 13:26 UTC review)
No change to code behaviour, scores or selection. Matt confirmed what v3 already does:
- **C3-A (DR-2026-12-17-016):** top-K means rank among finishers, not the official F1
  position. An official P8 retirement promotes the official P11 finisher to rank 10, a hit.
  Expected top-K mass is E[min(K, finishers)].
- **C4-A (DR-2026-12-17-017):** the non-finish rate (baseline p_dnf and the PU layer) counts
  every eligible entrant on the gate roster, including cars that do not start. It is
  non-finish risk from the gate roster, not start-conditional reliability.
Only labels, comments and tests changed (the metadata string that said "2026 starts only"
was wrong and is corrected). The v3 development runs are not re-scored: their numbers
already follow both rules; their stored dnf_prior label carries the old wording and is
superseded by this amendment.
