# 2027 models: baseline and challenger (experimental, offline)

Status: **EXPERIMENTAL_OFFLINE_NOT_PROMOTED.** Nothing here is stable, nothing is
wired into live forecast publishing, and nothing touches
`Engine_2026-06-07_STABLE` (retired) or the frozen v17/v25 workbooks.

## Protocol
- Rev 4 factor split (HA-2026-12-17-008), approved by Matt, DR-2026-12-17-010.
- Matt, 2026-12-17 02:33 UTC, on Codex finding C1: 2026 rounds 12-23 stay
  **sealed** from all fitting and selection. They are run once, at the
  pre-registered point, and reported as a **diagnostic only**, labelled
  `SEALED_DIAGNOSTIC_POST_SELECTION_CONTAMINATED`. Locked 2027 races are the
  only confirmatory evidence.
- Sealed rounds never enter any fit, prior or feature history, including
  when a later sealed round is the target (`available_before` and
  `quali_history_before` exclude them; `assert_no_sealed` guards every fit).
  For a sealed target the models are therefore frozen at round 11, and the
  pre-weekend order comes from the last open round.
- Running the diagnostic needs the token **and** a committed
  `data/model_2027/sealed_diagnostic/FREEZE_v1.json` (exact code commit,
  snapshot hashes, model, rounds, release point) that the run must match.
  The run claims `RECEIPT_v1.json` with exclusive create, refuses a second
  run and refuses to overwrite output. Neither file exists yet: the
  diagnostic is not authorised.
- Development set: static years 2022-2025 plus 2026 rounds 1-11, rolling origin.
- Pre-registered challenger layer order (rev 1 P3): team pace, power-unit
  reliability, teammate gap, track-type affinity. A layer stays only if the
  development paired event bootstrap gives a one-sided 95% upper bound of
  (challenger - baseline) primary Brier below 0, tested once, in order.

## Files
| File | What it does |
|---|---|
| `fetch_jolpica_snapshot_v1.py` | Freezes Jolpica results, qualifying, schedules and final standings with a SHA-256 manifest |
| `model2027_data_v1.py` | Loads the snapshot (hash-checked), gate times, as-of rule, sealed-round guard |
| `baseline_2027_grid_v1.py` | Baseline_2027_Grid_v1: power-law Plackett-Luce on the gate order + one DNF rate, 10,000 seeded simulations |
| `replay_2027_v1.py` | As-of replay, floors, scoring and paired event bootstrap |

## P0 eligibility inventory for the baseline's inputs
| Input | Gate | Source | Known before gate? | Reproducible? |
|---|---|---|---|---|
| Starting grid (`grid`, 0 = pit lane) | post_qualifying | Jolpica results | Yes: the grid is set after qualifying and penalties; gate = race start - 30 min | Yes, frozen snapshot |
| Previous race official order | pre_weekend, post_fp3 | Jolpica results | Yes: race + 24 h <= gate | Yes |
| Season race-points order | pre_weekend, post_fp3 | derived from the above | Yes | Yes |
| Previous season final standings | pre_weekend round 1 fallback | Jolpica driverStandings | Yes | Yes |
| Past results for fitting beta and p_dnf | all | Jolpica results | Only races with result + 24 h <= gate are used (checked fail-closed) | Yes |

Every retrospective output carries `evidence_class: RETROSPECTIVE_RECONSTRUCTION`
and the availability assumptions below in its metadata. None of these gates is
demonstrated as-of: there are no contemporaneous receipts.

Scoring fails closed: a forecast must cover exactly the event roster, once per
driver. A mismatch is counted as a failed opportunity in the denominator
(`n_opportunities`, `n_failed`), never partially scored.

Known limitations, disclosed:
- The entrant roster is taken from the official result, so a driver withdrawn
  before the race but after the gate is still forecast and scored (as a non-finisher).
- Jolpica does not publish revision timestamps. The 24-hour delay stands in for
  "official classification available"; later stewarding changes are in the snapshot.
- Grid penalties applied after qualifying are reflected in the grid, which is
  correct for the post_qualifying gate (race start - 30 min).
- The baseline uses no FP data, so post_fp3 equals pre_weekend by design. It exists
  so the challenger's post_fp3 layers have a like-for-like reference.

## Target semantics (DR-2026-12-17-012)
Win / top 3 / top 10 mean a classified finish in position 1 / <= 3 / <= 10.
Retired, withdrawn, disqualified and other non-classified cars are misses for
all three. When fewer than K cars finish, the expected top-K mass is below K,
and the simulation follows the same rule. The DNF rate learns from 2026 only,
with a neutral Jeffreys prior (DR-2026-12-17-013).

## Run
```
python scripts/model_2027/replay_2027_v1.py --snapshot data/model_2027/snapshots/jolpica_2026-12-17 --out /tmp/replay
python -m unittest discover -s tests -p 'test_model2027_*.py'
```
