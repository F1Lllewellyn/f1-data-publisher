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
- The sealed diagnostic is **disabled (hard HOLD)**: replay and selection
  refuse rounds 12-23 with no override. Codex showed the earlier token +
  local freeze/receipt path could be bypassed. Re-enabling needs a separately
  designed and reviewed custody mechanism (strict freeze schema, both frozen
  models, all input hashes, a canonical one-shot claim that holds across
  workspaces) and Matt's execution authorisation.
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
| Starting grid (`grid`, 0 = pit lane) | post_qualifying | Jolpica results | Assumed (reconstruction): official grid assumed known at race start - 30 min | Yes, frozen snapshot |
| Previous race official order | pre_weekend, post_fp3 | Jolpica results | Assumed (reconstruction): race + 24 h <= gate | Yes |
| Season race-points order | pre_weekend, post_fp3 | derived from the above | Assumed, as above | Yes |
| Previous season final standings | pre_weekend round 1 fallback | Jolpica driverStandings | Yes (published months before) | Yes |
| Past results for fitting beta and p_dnf | all | Jolpica results | Assumed: only races with result + 24 h <= gate are used (checked fail-closed against that assumption) | Yes |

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

## Target semantics (DR-2026-12-17-013)
A finisher has a numeric official rank AND a finishing status (Finished,
Lapped, +N Lap(s)). Win / top 3 / top 10 mean rank 1 / <= 3 / <= 10 among
finishers (DR-2026-12-17-016, Codex C3-A): this is rank among finishers, not
necessarily the official F1 position, so if an official P8 car retires the
official P11 finisher is finisher rank 10 and counts as a top-10 hit. Retired (even with a numeric rank), withdrawn, disqualified and
other non-classified cars are misses for all three. An unknown positionText or
an empty status stops loading (HOLD) rather than being guessed. When fewer than K cars finish, the expected top-K mass is below K,
and the simulation follows the same rule. The DNF rate learns from 2026 only,
with a neutral Jeffreys prior (DR-2026-12-17-014). It is the non-finish risk of
an eligible entrant on the gate roster: its denominator counts every entrant,
including cars that do not start (DR-2026-12-17-017, Codex C4-A), so it is not
start-conditional reliability. The PU layer uses the same opportunities.

## lock_d2 gate (2026-12-19)
The challenger's practice pace component also applies at the `lock_d2` gate used by the offline
2026 replay (`scripts/replay_2026/`, D2 decision 2026-12-18). Existing gates and the v1-v3 runs are unchanged.

## Run
```
python scripts/model_2027/replay_2027_v1.py --snapshot data/model_2027/snapshots/jolpica_2026-12-17 --out /tmp/replay
python -m unittest discover -s tests -p 'test_model2027_*.py'
```
