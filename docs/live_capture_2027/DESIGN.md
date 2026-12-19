# 2027 live capture: design and decision

Status: proposed in this PR, not yet proven live. Written 2026-12-17.

## Problem

GitHub cron does not fire on time for this repository. The Dec 2026 review
found 15/30-minute schedules running only 1-3 times a day, created 4-10 hours
late. Every Qatar 2026 custody and watchdog run started after its session had
ended and captured 0 bytes. Las Vegas 2026 got real bytes only from a
push-triggered job that was already running and slept until the session.
The 2026 workflows also recorded 5-minute slices with hard-coded dates.

## Trigger options considered

| Option | Start accuracy | New credentials or infra | Cost (public repo) | Verdict |
|---|---|---|---|---|
| GitHub cron per session | Hours late, often skipped | None | Free | Rejected: this is what failed |
| Push-triggered pre-armed job | Exact, but one job lasts at most 6 h | None | Free | Proven for Vegas, but cannot cover a 3-day weekend alone |
| External scheduler (e.g. Cloud Scheduler) calling `workflow_dispatch` | Exact | A PAT stored outside GitHub, a cloud account | Near free | Good, but adds a credential and a second system to watch |
| Self-hosted runner or VM | Exact | A machine to keep alive | Paid | Rejected: more to maintain |
| **Self re-arming dispatch chain** | Exact (dispatch starts in seconds) | None: uses `GITHUB_TOKEN` | Free (public repo) | **Recommended** |

## Recommendation: self re-arming dispatch chain

GitHub's documentation says events sent with `GITHUB_TOKEN` do not create new
runs, except `workflow_dispatch` and `repository_dispatch`, which always do.
That lets a run start its own successor.

1. **Armer** (`f1-2027-live-capture-armer.yml`). Each run reads the calendar,
   picks the next action, sleeps until it (at most 5 h 20 min, inside the 6 h
   job limit), dispatches it, then dispatches its own successor with a cursor
   naming the action it just did. The re-arm step runs even if the dispatch
   failed. Actions are:
   - `capture`: 10 minutes before the window opens.
   - `watchdog`: 30 minutes after the window closes.
   - `rearm`: nothing due inside 5 h 20 min, sleep and pass on.
   - `dormant`: nothing due inside 4 days, so the chain stops.
2. **Finite redundancy.** Two independent chains, `a` and `b`, each start
   their own capture replica. That makes two full-window recordings per
   session, and two watchdog checks. Nothing else is added.
3. **Capture** (`f1-2027-live-capture.yml`). This records the whole window
   with the existing authenticated FastF1 3.9.2 recorder, run as a
   supervised child. The window runs from 15 minutes before the start to 90
   minutes after (practice), 105 (sprint and sprint qualifying), 120
   (qualifying) or 210 (race). It keeps original bytes, a byte-offset
   observation log and a custody manifest.
4. **Missed-window alert** (`f1-2027-live-capture-watchdog.yml`). This fails
   unless at least one artifact's bytes match its manifest hash and were
   first observed inside the window. On failure it opens a
   `[F1-2027-CAPTURE-MISSED]` issue that @-mentions Matt; that mention is
   the alert. Correction 2026-12-17: GitHub's "Run failed" email goes only
   to whoever started the run, and these runs are started by
   github-actions[bot], so no failure email is sent (past runs: owner 2/2,
   bot 0/6). Second-copy failures open a `[F1-2027-CAPTURE-CUSTODY]` issue.
   **Drive second copy (PR #398).** Each capture run, once its GitHub
   artifact is kept, starts a separate `f1-2027-live-capture-drive-copy.yml`
   run that copies that exact artifact to Drive (45-min budget, 60-min job).
   The +30 watchdog reports a copy still running as
   `PENDING_SECOND_COPY_IN_PROGRESS` (not a pass). Each chain also
   dispatches the watchdog again **120 minutes after the window** (phase
   `terminal`, Matt 2026-12-17 "Add the later check"). There a copy that is
   missing, queued, stuck, cancelled, failed, from unreviewed code or with an
   inconsistent receipt fails custody and opens a tagged
   `[F1-2027-CAPTURE-CUSTODY]` issue, independently of the copy run's own
   alert job. The first-copy download in the copy run is capped at 256 MiB
   (watchdog `MAX_ZIP`); a larger artifact fails the copy and is reported.
   A copy run counts only on the capture run's branch, and either on its
   commit or on a commit that **descends** from it (GitHub compare: ahead,
   nothing behind, merge base = capture commit) on which every repository
   file the copy run executes has the same git blob. That file set is
   derived at each commit: the copy workflow, each `python scripts/...py`
   it runs, and the transitive closure of local modules they import
   (today: watchdog, relay, calendar, live-capture). Dynamic imports,
   packages, symlinks, unreadable files or unknown lineage fail closed.
   The copy workflow must also keep its reviewed shape (Codex R1, 2026-12-18):
   remote `owner/repo@ref` actions only, no `shell:`, `working-directory:`
   or `defaults:` override, and every shell command is either
   `python scripts/<file>.py ...` or one of `set`, `echo`, `printf`, `exit`,
   `true`, `false`, `grep`, `test`/`[` and `gh api`. Anything else (a
   sourced or `bash`-run helper, `./x`, a local action, `python -c/-m`,
   command substitution, heredocs) makes the code set unverifiable, so a
   copy on a later commit is not trusted. Same-commit copies are unaffected.
   Because text parsing cannot prove everything Actions runs (a quoted
   `"run"` key, `BASH_ENV`, ...), the copy workflow must also be a reviewed
   version: its git blob must be on `REVIEWED_COPY_WORKFLOW_BLOBS` in the
   watchdog (today only 67ae06ae, from PR 398). A workflow that is identical at
   both commits but not listed is still untrusted. Editing the copy workflow
   therefore needs review and a new entry. This is a conservative
   approved-shape boundary, not a general proof of what a workflow executes.
   Matt approved this direction on 2026-12-18 (decision P410-PROV,
   option 1) after drill 2026-12-18 showed commit equality failing custody
   when a scheduled dashboard commit moved main mid-session. An alert for
   an untrusted copy says no *trusted* second copy is established; it does
   not claim the copy is physically missing.
   If only one replica verifies, it reports `OK_SINGLE_REPLICA_ONLY`.
5. **Backstop** (`f1-2027-live-capture-backstop.yml`). This is the only cron,
   and it needs to be right within days, not minutes. It re-arms a missing
   chain when a session is within 4 days, so that cron delay is harmless. A
   chain restarted this way skips actions scheduled more than 6 hours ago.
   The backstop fails and opens an issue if a chain was broken, or if a
   session starting within 14 days is still unverified.

## Verified calendar

`configs/live_capture/f1_2027_session_calendar.json` stores each session's
local start time and IANA timezone. The UTC start is computed with zoneinfo,
never typed by hand. A session is VERIFIED only if:

- at least two distinct sources attest it, and at least one is official;
- every attested local time matches the calendar;
- every attested UTC time matches the computed one.

Any other session is UNVERIFIED and is never armed. Overlapping windows,
unknown timezones, and wall-clock times that do not exist or are ambiguous
because of daylight saving all fail the whole file.

Seeded from the 9 December 2026 announcement: race sessions only. The
sources are formula1.com (official), Motorsport.com and RacingNews365.
23 of 24 races verify. **Australia does not.** RacingNews365 prints
05:00 BST, which is 04:00Z. But Melbourne's daylight saving ends at 03:00
local on 4 April 2027, so 15:00 local is 05:00Z. The session stays
unarmed until an official timetable settles it. Practice, sprint
qualifying, sprint and qualifying sessions are added when F1 publishes
each event's timetable with dates.

## Custody clocks (kept distinct)

| Field | Meaning | At capture |
|---|---|---|
| `event_time_utc` | When the on-track event happened | Always `null`, with `event_time_status=NOT_DERIVED_AT_CAPTURE`. A later parser binds it. The watchdog rejects a manifest that claims it. |
| `publisher_time_first_utc` / `_last_utc` | Timestamps the publisher stamped on messages | Parsed from the raw lines, or `null` |
| `first_observed_utc` / `last_observed_utc` | When this recorder saw bytes on disk | From 15 s polling; the full log is in `observation_checkpoints.csv` |
| `ingested_utc` | When the bytes were hashed and the manifest written | Must be at or after `first_observed_utc` |

Every manifest has `source_complete`, `forecast_eligible`,
`prediction_locked`, `stable_engine_executed`, `promotion_allowed` and
`production_published` set to `false`. A capture proves original bytes, and
nothing about Engine_2026-06-07_STABLE or any forecast.

## What this PR does not change

It does not modify, disable or reschedule any existing workflow, the 2026
Qatar or Vegas jobs, or the autopilot receivers. Nothing is retired. It needs
no new secrets: capture uses the existing `F1_USERNAME` / `F1_PASSWORD`, and
drills get none.

## Proof plan before relying on it

`workflow_dispatch` only works once the workflow file is on `main`, so a live
proof needs the merge. After merging:

1. **Drill.** Dispatch the armer twice (chains `a` and `b`), each with
   `drill_anchor` set to now, rounded to the minute. Drill sessions start 25
   and 50 minutes later, use a synthetic recorder, and never call the provider
   or receive credentials. Expected result within about 1 h 30 min: two
   capture runs per drill session, two watchdog runs ending
   `OK_ORIGINAL_BYTES_RETAINED`, then both chains dormant.
2. **Negative drill.** Cancel one chain's capture during the window. Its
   watchdog must still pass on the other replica (`OK_SINGLE_REPLICA_ONLY`).
   Then cancel both, and expect a `[F1-2027-CAPTURE-MISSED]` issue whose
   @-mention reaches Matt's Gmail (no "Run failed" email: bot-started run).
3. **Backstop.** Dispatch it by hand. Off-season it should report `OK` and
   start no chain.

## Known limits and next steps

- Artifacts expire after 90 days. They need copying to the Drive archive.
  This cloud session cannot download Actions artifacts, so this needs a
  workflow-side upload or a manual copy.
- The calendar is not yet cross-checked against the provider's own schedule
  (OpenF1 or the live-timing index). Add that check once 2027 entries exist
  there, about a week before each event, to keep provider pulls minimal.
- A runner that dies with no re-arm leaves one chain. The other chain and
  the backstop cover this; the backstop re-arms within its cron delay.

_Drill note 2026-12-18 13:3xZ: this line was committed mid-drill (anchor
13:28Z) on purpose, after the session-1 captures started, so their Drive
copies run on a later, descendant commit with identical executed code._
