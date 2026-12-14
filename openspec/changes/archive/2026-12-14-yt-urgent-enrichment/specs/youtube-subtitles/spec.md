# Spec Delta

## MODIFIED Requirements

### Requirement: A New Video Is Read At Its First Age

In scheduled collection, a video SHALL be read the first time by the first run after it is `youtube_subtitles_first_age_hours` old, 48 by default. An urgent fetch or urgent queue entry MAY read a younger video earlier; unless that early attempt recorded the video as unplayable, its scheduled reading after the first age SHALL still run.

#### Scenario: Too young

- **GIVEN** a video 47 hours old and not urgently queued
- **WHEN** a run finds videos due
- **THEN** it is not asked for

#### Scenario: Past the first age

- **GIVEN** a video 49 hours old
- **WHEN** a run finds videos due
- **THEN** its subtitles are read

#### Scenario: Urgent fetch before the first age keeps the 48-hour check

- **GIVEN** a 10-hour-old video fetched urgently whose result was stored or empty (`none`)
- **WHEN** a scheduled run runs once the video passes 48 hours of age
- **THEN** the video is due for its scheduled first reading

#### Scenario: Urgent fetch finding an unplayable video stops future checks

- **GIVEN** a 10-hour-old video fetched urgently that YouTube refuses as unplayable
- **WHEN** a scheduled run runs after 48 hours
- **THEN** the video stays unplayable and is not asked for again

### Requirement: Videos Inside The Horizon Are Read Before The Backfill's

Except for queued urgent videos (which come first FIFO by `queued_at`), while the backfill is on, a video the poll loop still tracks — from the first age to the end of its horizon — SHALL be read before any video past the horizon, whatever their lengths. A shelved video is the one exception, and comes last. Within each group the order SHALL be as the other requirements say.

#### Scenario: Urgent queued video beats inside-horizon and backfill videos

- **GIVEN** the backfill on, a due video inside the horizon, a long backfill video, and a video in `yt_urgent_videos`
- **WHEN** a run reads
- **THEN** the queued urgent video is read first

#### Scenario: A new video and an old long one

- **GIVEN** the backfill on, a ten-minute video ten days old that was never read and a five-hour video two years old that was never read
- **WHEN** a run reads
- **THEN** the ten-minute video is read first

#### Scenario: Inside the horizon, one that failed still first

- **GIVEN** the backfill on, a video inside the horizon that has failed once and one past the horizon that has not
- **WHEN** a run reads
- **THEN** the one inside the horizon is read first

#### Scenario: Inside the horizon, one that is shelved comes last

- **GIVEN** the backfill on, a video inside the horizon that is shelved and due again, and one past the horizon that has never been read
- **WHEN** a run reads
- **THEN** the backfill's is read first, and the shelved one after every other video due

### Requirement: A Stored Track Is Read Back By Link

`itgraph yt subtitles` given a YouTube link or a video id SHALL print what is stored of that video — for each track, which it is, its language, how it came to be, when it was read, and each line with its start — and SHALL make no request to YouTube. Where nothing is stored it SHALL say why, reading the newest available scheduled or urgent outcome.

#### Scenario: By link

- **GIVEN** a video whose track was read
- **WHEN** `itgraph yt subtitles` is given its link
- **THEN** it prints which track it is, the language, the kind of track, the time of the reading, then each line with its start
- **AND** YouTube is not asked for anything

#### Scenario: A video with two tracks

- **GIVEN** a Russian video with its Russian track and its English dub's captions stored
- **WHEN** `itgraph yt subtitles` is given its id
- **THEN** it prints the English track first and the Russian one after, each with its kind

#### Scenario: Nothing read yet

- **GIVEN** a video that was never read
- **WHEN** `itgraph yt subtitles` is given its id
- **THEN** it says that no subtitles have been read

#### Scenario: None, and unplayable

- **GIVEN** one video recorded as having no track and one as unplayable
- **WHEN** `itgraph yt subtitles` is given each id
- **THEN** it says so for each, and for the second the reason YouTube gave

#### Scenario: Urgent none before scheduled reading

- **GIVEN** a young video whose only subtitle attempt was an urgent fetch finding no captions (`none`)
- **WHEN** `itgraph yt subtitles` is given its id
- **THEN** it reports that no captions were found and when the urgent check ran

## ADDED Requirements

### Requirement: A Video Is Read Out Of Turn With Fetch

`itgraph yt subtitles --fetch <url|id>` SHALL fetch subtitles for that single stored video, bypassing the first-age gate, `backfill_enabled`, `run_videos`, and `daily_videos`, while honoring an open halt, the 30-day byte budget, and the subtitles proxy route. `--fetch` SHALL be mutually exclusive with `<ref>`, `--limit`, `--resume`, and `--skip`.

#### Scenario: Fetch a young video under zero daily ceiling

- **GIVEN** `youtube_subtitles_daily_videos` at `0` and a stored 6-hour-old video
- **WHEN** `itgraph yt subtitles --fetch <url|id>` runs
- **THEN** its subtitles are fetched through the isolated proxy and a run row is recorded

#### Scenario: Mutually exclusive flags rejected

- **WHEN** `itgraph yt subtitles --fetch <id> --limit 1` runs
- **THEN** the command exits non-zero before accessing the database or proxy

#### Scenario: Urgent fetch meets bot check

- **WHEN** `itgraph yt subtitles --fetch <id>` receives a bot check, 429, or 403
- **THEN** it records a `halted` run and future runs remain halted until `itgraph yt subtitles --resume`
