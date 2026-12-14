# youtube-urgent-enrichment Specification

## Purpose

Out-of-turn single-video enrichment (`--fetch`) and priority queuing (`yt_urgent_videos`) so selected YouTube videos get subtitles, summaries, embeddings, and top comments ahead of scheduled age gates and backlogs without breaking regular checks or safety halts.

## Requirements

### Requirement: An Urgent Queue Holds Videos Waiting For Priority Passes

The system SHALL maintain an urgent enrichment queue keyed by stored video id with its queue timestamp. Enqueueing an already queued video SHALL succeed idempotently without creating duplicate entries, queueing an unknown video SHALL fail cleanly, and removing the video payload SHALL cascade-remove its queue entry.

#### Scenario: Queueing a stored video twice

- **GIVEN** a stored video in `yt_raw_videos`
- **WHEN** the video is enqueued for urgent enrichment twice
- **THEN** the queue holds a single entry for that video

#### Scenario: Queueing a missing video

- **GIVEN** a video id absent from `yt_raw_videos`
- **WHEN** enqueueing it for urgent enrichment is attempted
- **THEN** the call is rejected and no queue row is stored

#### Scenario: Disappearing video leaves the queue

- **GIVEN** a video present in the urgent queue
- **WHEN** the video is deleted from `yt_raw_videos`
- **THEN** its entry in the urgent queue is removed with it

### Requirement: Scheduled Subtitle And Summary Passes Prioritize The Urgent Queue

Hourly `itgraph yt subtitles` and `itgraph yt summarize` runs SHALL process due videos from the urgent queue FIFO (`queued_at` ascending) ahead of all regular scheduled videos, bypassing `<48h` age gates, poll horizons, backfill switches, and failure/shelved ordering while still honoring halts, 429 cooldowns, ceilings, and budgets.

#### Scenario: Urgent video beats scheduled backlog

- **GIVEN** an unbackfilled backlog and a 6-hour-old video queued in the urgent queue while backfill is off
- **WHEN** the scheduled `itgraph yt subtitles` pass runs with room under ceilings
- **THEN** the queued 6-hour-old video is processed before any scheduled video

#### Scenario: Scheduled summary runs out of backlog order for queued track

- **GIVEN** a video in the urgent queue with a newly stored searchable track, and a 2-hour video inside the scheduled horizon
- **WHEN** the scheduled `itgraph yt summarize` pass runs
- **THEN** the urgent video is summarized before scheduled videos regardless of duration or backfill setting

### Requirement: Urgent Queue Entries Clear Once Priority Work Finishes

An entry in the urgent queue SHALL remain queued while priority subtitle or summary work may still run, and SHALL be removed automatically once a queued video reaches a terminal state for those passes — its summary is stored or refused under the current track/model, or subtitle reading yields no searchable track (`none` or `unplayable`).

#### Scenario: Subtitles finish with a track

- **GIVEN** a queued video whose subtitles are fetched during `itgraph yt subtitles`, storing a searchable track
- **WHEN** the subtitles pass finishes with that video
- **THEN** the video remains in the urgent queue so the next `itgraph yt summarize` pass summarizes it out of turn

#### Scenario: Summary completes or subtitles yield no track

- **GIVEN** a queued video whose summary is stored, refused, or whose urgent subtitle attempt finds no track (`none` or `unplayable`)
- **WHEN** the corresponding pass completes on that video
- **THEN** the video is removed from the urgent queue

### Requirement: Single-Video Fetch Bypasses Scheduled Gates Yet Obeys Global Safety Guards

Single-video `--fetch` flows in subtitles, summaries, embeddings, and YouTube comments SHALL verify the video exists in `yt_raw_videos` before external calls, bypass age gates (`48h` / `7d`), `backfill_enabled`, and daily/per-run/token/time ceilings, and still obey missing-route/key checks, open halts, `429` cooldowns (`waiting_until`), subtitle 30-day byte budgets, and general API quota caps/exhaustion.

#### Scenario: Urgent fetch while halted

- **GIVEN** an open halt recorded by `itgraph yt subtitles` or `itgraph yt summarize`
- **WHEN** `itgraph yt subtitles --fetch <id>` or `itgraph yt summarize --fetch <id>` runs
- **THEN** no external request is made and the command exits non-zero reporting the open halt

#### Scenario: Urgent fetch during 429 cooldown

- **GIVEN** an active `waiting_until` timestamp from an earlier `429` rate-limit run
- **WHEN** `itgraph yt summarize --fetch <id>` runs before `waiting_until`
- **THEN** no provider request is made and the command exits reporting the wait

#### Scenario: Urgent fetch for an unknown video

- **GIVEN** a video id not present in `yt_raw_videos`
- **WHEN** `--fetch <id>` runs on `yt subtitles`, `yt summarize`, `embed`, or `yt comments`
- **THEN** the command exits non-zero without making external requests

### Requirement: In-Process Urgent Enrichment Entry Points Mirror CLI Fetches

Subtitles, summaries, single-video embedding, and YouTube comment fetching SHALL expose reusable Python entry points keyed by `video_id` so callers such as CLI `--fetch` and downstream radar passes invoke the exact same preconditions, persistence rules, and guard behavior without spawning subprocesses.

#### Scenario: Calling urgent helpers programmatically

- **GIVEN** a stored video needing enrichment
- **WHEN** an in-process caller invokes the single-video subtitles, summary, embedding, or comment routine directly
- **THEN** the routine enforces the same preconditions, quota/halt guards, and database updates as the corresponding `--fetch` CLI command
