# Spec Delta

## ADDED Requirements

### Requirement: From The Second Verdict The Run Reads On

The second time a run meets a video the pass cannot choose a track for, and every time after, the run SHALL NOT end on it: the failure SHALL be counted, the video named in the run's line, and the run SHALL read on and be recorded as complete. Such a video is shelved. A failure of any other kind SHALL shelve nothing.

#### Scenario: The second time

- **GIVEN** the backfill on, a video inside the horizon that one run has ended on because the pass could not choose its track, and videos past the horizon never read
- **WHEN** the next run meets it and YouTube names the same tracks
- **THEN** the run reads on to the backfill's, and is recorded as complete
- **AND** its line names the video
- **AND** the video is still due and nothing is marked by it

#### Scenario: Another failure shelves nothing

- **GIVEN** a video that has ended two runs by a connection that cannot be made
- **WHEN** a third run meets it and the connection fails again
- **THEN** the run ends as failed, its error naming the video
- **AND** the video is not shelved: the next run asks for it again after those that have not failed

#### Scenario: The route fails on a shelved video

- **GIVEN** a shelved video asked for again at the second age
- **WHEN** the route fails on it
- **THEN** the run ends as failed, its error naming the video
- **AND** the video waits another second age from that attempt

### Requirement: A Shelved Video Is Asked Again At The Second Age

A shelved video SHALL be asked again only by the first run after `youtube_subtitles_second_age_days`, 28 by default, from its last attempt, whatever came of it. It SHALL stay due and unmarked, and `itgraph yt subtitles --skip` SHALL take it like any other video.

#### Scenario: Not before the second age

- **GIVEN** a shelved video whose last attempt was 27 days ago
- **WHEN** a run finds the videos due
- **THEN** the video is not asked for

#### Scenario: A month later

- **GIVEN** a shelved video whose last attempt was 29 days ago
- **WHEN** a run finds the videos due
- **THEN** it is asked for

#### Scenario: It reads at last

- **GIVEN** a shelved video that, asked again at the second age, has a track in its channel's language
- **WHEN** it is read
- **THEN** the track is kept and the reading recorded, as for any other video

#### Scenario: Skipped by hand

- **GIVEN** a shelved video
- **WHEN** `itgraph yt subtitles --skip` is given its id
- **THEN** the video is recorded as unplayable, saying the operator skipped it
- **AND** no later run asks for it

### Requirement: A Shelved Video Comes After Everything Else Due

In the due order a shelved video SHALL come after every other video due — inside the horizon or past it, never read or read once, failed or not.

#### Scenario: After one that failed once

- **GIVEN** a shelved video due again and a video that has failed once by the route, both inside the horizon and both due
- **WHEN** a run reads
- **THEN** the one that failed once is read first, whatever their lengths

### Requirement: A Run's Error Names The Video It Stopped On

Where a run ends on a video — failed, or halted on YouTube's bot check of its page or of its track — its error SHALL begin with the video's id.

#### Scenario: A track refused

- **GIVEN** a video whose track is answered with 403
- **WHEN** the answer arrives
- **THEN** the run ends, and is recorded as halted with an error naming the video

#### Scenario: A track that cannot be read

- **GIVEN** a video whose track's answer cannot be parsed
- **WHEN** it fails
- **THEN** the run ends as failed, and its error names the video

## MODIFIED Requirements

### Requirement: The Channel's Language Decides Where Nothing Else Does

Where a video has generated tracks in more than one language and neither its audio tracks nor YouTube's mark names the video's, the first track in the channel's language SHALL be taken, by hand or generated, where that language is English or Russian. Where it is not, or no track is in it, the first run to meet the video SHALL end as failed, naming the video and the languages it found; the video SHALL stay due and unmarked.

#### Scenario: An English channel

- **GIVEN** a video of an English channel with a track written by hand in German and generated tracks in Arabic and English, neither mark naming the original
- **WHEN** its subtitles are read
- **THEN** the English track is kept

#### Scenario: Nothing in the channel's language

- **GIVEN** a video of an English channel with generated tracks in Arabic and Bengali, neither mark naming the original
- **WHEN** the first run meets it
- **THEN** the run ends as failed, naming the video and Arabic and Bengali
- **AND** the video is still due and nothing is marked by it

#### Scenario: A channel in another language

- **GIVEN** a video of a channel whose language is neither English nor Russian, with generated tracks in Arabic and German, neither mark naming the original
- **WHEN** the first run meets it
- **THEN** the run ends as failed, naming the video

### Requirement: Videos Inside The Horizon Are Read Before The Backfill's

While the backfill is on, a video the poll loop still tracks — from the first age to the end of its horizon — SHALL be read before any video past the horizon, whatever their lengths. A shelved video is the one exception, and comes last. Within each group the order SHALL be as the other requirements say.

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
