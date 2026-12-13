# Spec Delta

## MODIFIED Requirements

### Requirement: The Stock Is Off Until Switched On

While the backfill is off, scheduled selection SHALL pick a video only while the poll loop still tracks it, unless the video is in the urgent queue. Switched on, a video of any age with a stored track SHALL be due. The switch SHALL be an input of the role, off by default.

#### Scenario: Off

- **GIVEN** the backfill off, and a video 60 days old with a stored track that was never summarized and is not urgently queued
- **WHEN** a run finds videos due
- **THEN** the video is not asked for

#### Scenario: Off, and a video the loop still tracks

- **GIVEN** the backfill off, and a video 10 days old with a stored track that was never summarized
- **WHEN** a run finds videos due
- **THEN** its subtitles are summarized

#### Scenario: Off, and an urgent video past the horizon

- **GIVEN** the backfill off, and a video 60 days old in `yt_urgent_videos` with a stored searchable track
- **WHEN** a scheduled run finds videos due
- **THEN** the queued urgent video is summarized

#### Scenario: On

- **GIVEN** the backfill on, and a video 60 days old with a stored track that was never summarized
- **WHEN** a run finds videos due
- **THEN** its subtitles are summarized

### Requirement: Videos Inside The Horizon Are Summarized Before The Stock's

Except for queued urgent videos (which come first FIFO by `queued_at`), while the backfill is on, a video the poll loop still tracks SHALL be summarized before any video past its horizon, whatever their lengths. Within each group the order SHALL be as the other requirements say.

#### Scenario: Urgent queued video beats inside-horizon and stock videos

- **GIVEN** the backfill on, a due inside-horizon video, a stock video, and an urgent video queued in `yt_urgent_videos`
- **WHEN** a run summarizes
- **THEN** the urgent queued video is summarized first

#### Scenario: A new video and an old long one

- **GIVEN** the backfill on, a ten-minute video ten days old that was never summarized and a five-hour video two years old that was never summarized
- **WHEN** a run summarizes
- **THEN** the ten-minute video is summarized first

## ADDED Requirements

### Requirement: A Video Is Summarized Out Of Turn With Fetch

`itgraph yt summarize --fetch <url|id>` SHALL summarize that single stored video from its searchable track, bypassing `run_videos`, `daily_videos`, `monthly_tokens`, `run_minutes`, and `backfill_enabled`, while honoring the API key check, an open halt, existing current-track summaries or refusals, and active `waiting_until` cooldowns, and recording its run row. `--fetch` SHALL be mutually exclusive with `<ref>`, `--limit`, `--resume`, and `--retry`.

#### Scenario: Fetch bypasses daily and monthly ceilings

- **GIVEN** `youtube_summaries_daily_videos` at `0`, `youtube_summaries_monthly_tokens` at `0`, and a stored video with a searchable track
- **WHEN** `itgraph yt summarize --fetch <url|id>` runs
- **THEN** the video is summarized, a run row with spent tokens is recorded, and the summary is printed

#### Scenario: Missing searchable track rejected

- **GIVEN** a stored video in `yt_raw_videos` with no stored subtitle track
- **WHEN** `itgraph yt summarize --fetch <id>` runs
- **THEN** no provider request is made and the command exits non-zero saying no searchable track is stored

#### Scenario: Already summarized or refused under current track and model

- **GIVEN** a video already summarized or refused under its current searchable track and configured model
- **WHEN** `itgraph yt summarize --fetch <id>` runs
- **THEN** no provider request is made and the existing summary or refusal status is reported

#### Scenario: Mutually exclusive options rejected

- **WHEN** `itgraph yt summarize --fetch <id> --limit 1` runs
- **THEN** the command exits non-zero before reaching the database or provider
