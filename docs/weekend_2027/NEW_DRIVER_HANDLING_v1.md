# New drivers in 2027: identity is solved, model placement is a proposal (v1, 2026-12-22)

Status: identity matching built (PR 418). Model placement: **proposal for Codex review, then Matt**
(it changes a pre-registered model rule). Nothing here runs live.

## 1. Identity (built)

The FIA entry list gives car number, three-letter code, name and team. `fia_entry_list_v1` maps each
race entrant to a model driver ID through a driver register built from Jolpica season driver lists
(`data/weekend_2027/registry/`, frozen with SHA-256). The register, not the PDF text, decides the car
number, because FIA footnote digits are glued onto numbers in several ways (section "FIA entry list" in
README). A code missing from the register, a number the register does not confirm, a conflicting code,
an unknown team, or a list that is not N teams x 2 cars is a HOLD, and the weekend is MISSED.

For 2027 the register must load the 2027 Jolpica driver list once it is published (empty on
2026-12-22) plus the 2026 list. A rookie Jolpica has not listed yet holds the weekend, by design.

Every entrant with no race result before the weekend is flagged `new_to_model` in the entry list.

Checked on 2026 rounds 2-11: the FIA list equals the race entrant list exactly, and the FP1-only
reserves on each list are exactly the practice-only drivers the replay flagged.

## 2. What the models do with a new driver today

- **Baseline_2027_Grid_v1, pre-weekend order** (`prior_order`): last race of this season, then this
  season's points, then last season's final standings. A driver in none of those goes to the **back,
  ordered by car number**.
- **Challenger_2027_v1**: team features (team pace, PU reliability) follow the constructor, so a new
  driver gets their team's value. Driver features (team-mate gap, track affinity) shrink to 0 with no
  history. That is the neutral value.

2026 round 1 as an example (order before the weekend): Perez P20, Lindblad P21, Bottas P22. Lindblad
(Racing Bulls) sits behind both Cadillacs, while his team-mate Lawson is P14. The order also follows the
driver, not the car: Hadjar is placed by his 2025 Racing Bulls standing (P12) in his first Red Bull race.

## 3. The approved rule this differs from

The rev 4 test plan (Matt, 2026-12-17) says new drivers fall back to the team-mate, then the team,
then the field, until they reach a minimum. The baseline's back-of-order rule is the "field" step
alone.

## 4. Proposal (needs Codex, then Matt, before the first 2027 forecast)

**P-ND1, recommended.** In `prior_order`, after the chain, place each `new_to_model` driver directly
behind their team-mate. If the team-mate is also new, use the team's best car in last season's
constructor order. Use the back of the order only if neither exists. This applies until the driver has
one race result in the season. It is the rev 4 rule applied to the gate order, and it changes no
fitted parameter.

**P-ND2, follow-up.** Drivers who change team (2027 moves) keep their own standing today. Rev 4's
"driver-in-new-car" factor learns from 2026 only. Whether the gate order should move such a driver
toward the new team is a modelling choice for Matt, with too little data to test before 2027.

Evidence limits: 2026 has three new drivers at one race (round 1). Any score change from P-ND1 on 2026
is anecdotal. The case for P-ND1 is consistency with the approved plan, not measured accuracy. If
adopted, it goes in as a pre-registration amendment (like amendments 1-4 of Challenger_2027_v1) and is
tested only on locked 2027 races.
