# Design

## Context

See proposal.md — Why. What the pass does today, in `yt/subtitles.py` and `yt/subtitles_pass.py`:

- `_in_the_channel_s` raises `Failure` where of several generated tracks nothing names the video's own and the channel's language settles nothing — its language is neither English nor Russian, or no track is in it. `Failure` is one class for everything that is not YouTube's answer: a connection that cannot be made, a timeout, a proxy that does not answer, an answer that cannot be read.
- `_one_run` answers any `Failure` alike: `record_failure` counts it on the video's row and the run ends. `run_subtitles` records the run `failed` with the first 200 characters of the error's text.
- `record_failure` adds one to `failures` and sets `last_attempt_at`. The row does not say of which kind a failure was.
- `due_videos` orders what is due by the horizon (inside it before past it, with the backfill on), then by `failures` (never failed before failed), then longest first and newest first.
- The daily ceiling counts a video by `last_attempt_at`: asked for, whatever came of it.

In production every run since 2026-12-04 19:07 Moscow time has ended `failed` on one video, and the backfill has not started.

Constraints that shape the approach: nothing is marked by a failure ("A Failure Ends The Run And Leaves The Video Due"); a person skips a video by hand ("A Video Is Skipped By Hand"); a run ends on a route failure because the route may be down and one more request may cost a bot check ("One Bot Check Ends Collection Until A Person Resumes It"); and a schema change is a revision.

## Goals / Non-Goals

**Goals:**

- A video the pass cannot choose a track for holds nothing behind it after the run that first ends on it.
- That first failure stays visible: one run `failed`, its error naming the video.
- Nothing is marked by any failure; a shelved video is read again, and a person may skip it at any time.
- Every run that stops on a video names it, so that `--skip` can be run from the error alone.

**Non-Goals:**

- Marking a video by the number of its failures.
- How a route failure ends a run, or where a video that failed once stands in the order.
- A series or an alert for shelved videos: the run's line and the video's row say it.
- A revision of the failures already stored.

## Decisions

### Decision 1: What the verdict is

`Verdict`, a class of `Failure`, raised by `_in_the_channel_s` alone, for both of its messages. The pass and the row tell it from the route's failures by the class, never by a text.

**Why not count every failure alike and shelve at the second of any kind.** A route failure ends the run because the next request may cost a bot check; the spec keeps a video that failed by the route in the run's path until the route is mended. The verdict is given after the listing came: the next video is as safe to ask for as the last one was.

**Why a class and not the message.** A text matched in the pass and again in the row is one rule in two places, and a wording changed in one of them shelves nothing or everything.

### Decision 2: The row — `verdict_failures`, and shelved at two

`YtSubtitleRead` gains `verdict_failures`, an integer that counts the video's verdict failures, `SHELVED_AT = 2` in `db/yt_subtitles.py`, and `_SHELVED`, one expression — `verdict_failures >= SHELVED_AT` — read by the due list and returned by `record_failure`. `failures` goes on counting every failure that is not YouTube's answer, verdicts included.

**Why a count and not a flag.** "From the second time" is a count compared once. A flag would be set where the count reaches two: the same rule written in the row and in the code that writes it.

**Why a constant and not a setting.** It is the operator's decision, a number like the three refusing channels that halt the pass, not an input a deployment changes.

**Why `failures` goes on counting verdicts.** It is what puts a video that has failed once after those that have not, whatever failed, and what a person reads to find a video that keeps failing.

### Decision 3: A revision of the column, and none of the rows

The revision adds the column, not null, with a default of 0. No row is revised: the kind of a stored failure is not in the database — a video's row keeps one `last_attempt_at`, not one a failure — and a count filled in by a guess would be a guess in the database.

**What that costs in production.** Each video now ending the runs ends one more as failed after the release, and is shelved by the run after; the backfill starts with the run after that. One failed run is under the alert's three hours. A skip by hand before the release makes it moot.

### Decision 4: The due list — shelved last, due again at the second age

In `_due`, a shelved video is due only once `last_attempt_at` lies at or before the second age, `youtube_subtitles_second_age_days` back from the run's start. In `due_videos`, `_SHELVED` is the first key of the order: a shelved video comes after every other video due, and the horizon, `failures` and length order the rest as they do.

**Why `last_attempt_at` and not a column of its own.** It is the last time YouTube was asked for the video, whatever came of it — the moment the operator's cadence counts from. It is also what the daily ceiling already counts by.

**Why the second age and its setting.** It is the operator's decision: asked again as a video is read a second time, for the same reason — YouTube's tracks change with time. A number of its own would be a setting to run a deployment for.

### Decision 5: `record_failure` says whether the video is now shelved

It takes `verdict`, adds one to `verdict_failures` where the failure was one, and returns whether the row is shelved, read back in the same statement. The threshold is read there and in the due list, and nowhere else.

**Why not the pass comparing the counts.** The pass would carry the threshold too, or read the row back after writing it.

### Decision 6: The run reads on

In `_one_run`, a `Verdict` that shelved the video — its second or a later one — is not raised. Any other `Failure` ends the run there, a shelved video's as any other's. Of the verdict that shelves, the video's id goes to the summary, the streak of refusals is cleared as by any video whose page YouTube answered, and the loop takes the next video. The video is not among those the run read — `read` stays the sum of found, none and unreadable — and the day's ceiling counts it as every video asked for. The run is recorded as it is, `complete` with its counts; its line ends `; shelved <id>`, one for each.

**Why not a column on the run's row.** The row holds what the ceilings and the exporter read. A person looking for shelved videos has `verdict_failures` on every video's row, and the line names them as they happen.

### Decision 7: The error names the video

In `_read_video`, whatever `Failure` or `Halt` ends the asking is raised again, of the same class, with the video's id first: `<id>: <what was said>`. The stored error keeps its 200 characters, the id inside them.

**Why there.** Every request for a video is made under `_read_video`, the listing and the tracks alike, so it is the one place that knows the video for all of them: `classify` knows it for the engine's errors alone, `keep` and `fetch_track` for none.

**Why not only the verdict's message.** The operator decided failed and halted alike: a bot check on a track names its video today as little as a verdict does.

**An engine's error already carries the id** in its own text. Twice is cheaper than an exception to the rule.

`RefusedChannels` is raised by the run after a refusal and names its three; `NoRoute` is raised before any video is asked for, and nothing is recorded.

### Decision 8: The tests

Each goes or is rewritten in the same commit as the code it tested.

`tests/test_yt_subtitles_pass.py`, the widest seam:

- New: the scenario "The second time" — the backfill on, a video inside the horizon the first run ends on, naming it, and the next run reading on to the backfill's video, complete, its line naming the shelved one; then the same test carries "Not before the second age" and "It reads at last": 27 days later the run asks for nothing of it, 29 days later it reads, YouTube naming a track in the channel's language at last.
- `test_a_channel_in_another_language_fails_the_run_naming_the_languages` becomes `test_a_channel_in_another_language_fails_the_run_naming_the_video` and asserts that the error begins with the video's id.
- `test_a_failure_ends_the_run_and_marks_nothing` is the scenario "Another failure shelves nothing" already — twelve runs ended by the route, then the video read when the route is mended — and asserts that the first error names the video and that no verdict was counted.
- `test_a_track_refused_is_a_bot_check` asserts that the halted run's recorded error names the video, and `test_the_third_video_s_bot_check_halts_collection` that the recorded error is the id before the check's phrase.
- New: `test_a_track_that_cannot_be_read_fails_the_run_naming_the_video` — the scenario "A track that cannot be read". `FakeEngine` takes the track's body, to answer with a page where a track should be.
- New: `test_a_shelved_video_failing_by_the_route_at_its_second_age_ends_the_run` — the scenario "The route fails on a shelved video": asked again at the second age, a failure of the route's ends the run as on any video, and that attempt starts another second age.

`tests/test_yt_subtitles_db.py`, what the run's test cannot see:

- New: `record_failure` counts a verdict and returns shelved at the second, and a route failure counts none and returns false.
- New: a shelved video is not due at 27 days, due at 29, and then after one that failed once and after the backfill's — the scenarios "A month later", "After one that failed once" and "Inside the horizon, one that is shelved comes last".
- `test_inside_the_horizon_one_that_failed_still_comes_first` stays as it is.

`tests/test_yt_subtitles_engine.py`: `test_where_nothing_names_the_video_s_and_the_channel_cannot` raises `Verdict`.

### Decision 9: The spec

Two requirements are MODIFIED and keep every scenario. `The Channel's Language Decides Where Nothing Else Does` ends the first run only, and names the video. `Videos Inside The Horizon Are Read Before The Backfill's` gains the exception and a scenario for it; its scenario "Inside the horizon, one that failed still first" stays, being true of a video that failed once by either kind. Four are ADDED, one behaviour each: the run reads on from the second verdict; a shelved video is asked again at the second age; it comes after everything else due; a run's error names the video it stopped on.

**Why no REMOVED.** No scenario describes what the code will no longer do.

### Decision 10: The documents

`src/itgraph/README.md`, "Subtitles: `yt subtitles`": "When" says where a shelved video stands and when it is due again; "How it stops" says what the first verdict does and what the second does not, and that the run's error names the video. `deploy/runbook.md`, "Subtitles": the paragraph "A video that keeps failing" is rewritten around the verdict, and "If collection is halted" says the error names the video. The docstrings follow: `YtSubtitleRead`, `_in_the_channel_s`, the pass's module and `_read_video`, and the command's.

## Risks / Trade-offs

- [A verdict YouTube would have answered differently is shelved for a second age] → The second attempt comes early, as now: right after the videos of its group that never failed. Of the four verdict failures seen in production before 2026-12-04, three were read at that attempt.
- [A shelved video costs a listing every second age for as long as nobody skips it] → One listing, about 2 MB, per video per 28 days. `verdict_failures` names every such video.
- [A route failure that repeats on a video inside the horizon still holds the backfill] → As now: the alert at three hours, and the by-hand skip — which the error now names the video for. Not this change's.
- [The first run after the release ends `failed` once more on each video now blocking] → One run each, under the alert's three hours, and only where nobody skipped by hand first.
- [The second age readjusts a shelved video's cadence with the second reading's] → The operator chose the one cadence; the spec says which setting it is.

## Migration Plan

Released and deployed as any release; no revision of rows, no grant, no input of the role, nothing in the infrastructure repository. The downgrade drops the column: a release before this one reads the row without it and ends every run on a shelved video again, as it does today.
