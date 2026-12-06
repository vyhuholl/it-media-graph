# Proposal

## Why

Every subtitles run since 19:07 on 2026-12-04 has ended `failed` on one and the same video: of its several generated tracks nothing names the video's own, and by "The Channel's Language Decides Where Nothing Else Does" that ends the run and leaves the video due and unmarked. The video is inside the poll loop's horizon, and a video inside the horizon that has failed is read before the whole backfill — so 33 runs in a row ended on it after reading only the fresh videos, and of the 61,723 videos past the horizon waiting for a first reading, none has been asked for since. The alert on three hours without a complete run said so; the run's error named the languages it found but not the video, which had to be found through `yt_subtitle_reads`.

The operator's decisions of 2026-12-06: from the second such failure the video goes behind the entire backfill and the run reads on; a video so shelved is asked again once a second age; and a run's error names the video it stopped on, whether it ended failed or halted.

## What Changes

- **The pass's own failure is told from the route's.** Where of several generated tracks nothing names the video's own and the channel's language settles nothing, the failure raised is the pass's verdict: it cannot choose a track. Every other failure is as it was.
- **The first verdict still ends the run** as failed, and the error names the video and the languages it found.
- **From the second, the video is shelved.** The run counts the failure, names the video in its line and reads on, and is recorded as complete. A shelved video is asked again only by the first run after the second age — `youtube_subtitles_second_age_days`, 28 by default — from its last attempt, after every other video due, whatever its group. It stays due and unmarked, and `itgraph yt subtitles --skip` takes it like any other.
- **A route failure shelves nothing.** A connection that cannot be made, a timeout, a proxy that does not answer, an answer that cannot be read: the run ends as failed, the video stays due and is read again after those that have not failed, as now, however many times it has failed.
- **A run's error names the video it stopped on** — failed, or halted on YouTube's bot check of its page or of its track. A run halted on refusals from three channels names the three, as it does.
- **Schema**: `verdict_failures` on `yt_subtitle_reads` counts a video's verdict failures, in a revision of its own. `failures` goes on counting every failure that is not YouTube's answer.
- **Documents follow**: the spec, the README, the runbook.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `youtube-subtitles`: what ends a run when the pass cannot choose a track — the first time the run, from the second nothing; where a shelved video stands in the due order and when it is due again; the horizon's precedence over the backfill, which a shelved video loses; and that a run's error names the video it stopped on.

## Impact

- **Code**: `yt/subtitles.py` — the verdict as a failure of its own; `yt/subtitles_pass.py` — the run reads on past a shelved video and its errors name the video; `db/yt_subtitles.py` — the due list and `record_failure`; `db/models.py` — the column; one revision.
- **Schema**: one column, with a default, on `yt_subtitle_reads`. No grant is written: the reader holds `SELECT` on the table.
- **Monitoring**: none. A shelved video ends no run, so `itgraph_youtube_subtitles_last_run_timestamp_seconds{outcome="complete"}` moves again and `ItgraphSubtitlesNotCompleting` clears by itself; a single first verdict still ends one run as failed, which is under the rule's three hours.
- **In production**: the rows already stored do not say of which kind their failures were, so nothing is revised. Each video now ending the runs ends one more as failed after the release and is shelved by the next — unless it is skipped by hand first. The backfill then starts at the run after.

## Assumptions

**Not covered by the requirements.** Chosen here rather than by the operator, to be settled in `design.md`:

- `failures` goes on counting verdict failures: it is what puts a video that has failed once after those that have not, and what a person reads to find one.
- No revision of stored rows: a failure's kind was not recorded, and a count filled in by a guess would be a guess in the database.
- The run's record gains no column: a shelved video is not among those the run read, and the run's line names it.
- The count that shelves a video is of verdict failures alone: a route failure followed by a verdict is one verdict, and a video is shelved by its second.
- A shelved video asked again at the second age and failing by the route ends the run as any route failure does, and waits another second age.
