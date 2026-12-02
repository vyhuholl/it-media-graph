# Spec Delta

## MODIFIED Requirements

### Requirement: One Track A Video

The system SHALL read, for every video of a seed channel, at most one caption track: the one in the video's own language, a track written by hand preferred over a generated one, and no translation. Where a video has generated tracks in several languages, the one in the language of its original audio SHALL be its own — as the engine names it from the audio tracks, or else as YouTube marks the track — and without one, the first track in YouTube's order SHALL be taken.

#### Scenario: A track by hand and a generated one

- **GIVEN** a video with a generated track in English and one written by hand in English
- **WHEN** its subtitles are read
- **THEN** the one written by hand is kept

#### Scenario: Translations only

- **GIVEN** a video with a generated track in Russian and tracks written by hand in English and Spanish
- **WHEN** its subtitles are read
- **THEN** the generated Russian track is kept, and neither translation is asked for

#### Scenario: No generated track

- **GIVEN** a video with tracks written by hand in German and French, in that order, and none generated
- **WHEN** its subtitles are read
- **THEN** the German track is kept

#### Scenario: A track that needs a token

- **GIVEN** a video whose only track's address marks a token as required
- **WHEN** its subtitles are read
- **THEN** that track is not asked for
- **AND** the video is recorded as having none

#### Scenario: A video dubbed into other languages

- **GIVEN** a video with generated tracks in Arabic, Bengali and English, and audio tracks whose original is English
- **WHEN** its subtitles are read
- **THEN** the English track is kept, and neither dub is asked for

#### Scenario: The original's address listed after translations

- **GIVEN** a video whose English entries begin with translations made from its Arabic track and end with the English track's own address
- **WHEN** its subtitles are read
- **THEN** the English track is kept, and not dropped as a translation

#### Scenario: No audio track says which is the original

- **GIVEN** a video with generated tracks in Arabic and English, its audio tracks naming no original, the Arabic track carrying a dub's mark and the English one the original's
- **WHEN** its subtitles are read
- **THEN** the English track is kept

### Requirement: A Daily Ceiling Of Videos

A run SHALL read at most `youtube_subtitles_run_videos` videos, 150 by default — an input of the role, as the daily ceiling is. Once the videos read in the last 24 hours reach `youtube_subtitles_daily_videos` — an input of the role, 0 by default — the pass SHALL read none. A video counts as read when YouTube was asked for it, whatever came of it, and once. What a ceiling leaves SHALL stay due.

#### Scenario: The default

- **GIVEN** the daily ceiling at 0 and videos due
- **WHEN** a run finds them
- **THEN** no video is read and no request is made
- **AND** the run is recorded as complete

#### Scenario: The ceiling reached

- **GIVEN** the daily ceiling at 3,000 and 3,000 videos asked for in the last 24 hours
- **WHEN** a run finds 200 more due
- **THEN** it reads none
- **AND** once enough of those are more than 24 hours old, they are read

#### Scenario: A run's own bound

- **GIVEN** 700 videos due and a daily ceiling above that
- **WHEN** a run reads them
- **THEN** it reads 150
- **AND** the next run reads the next 150

#### Scenario: What the day has left

- **GIVEN** the daily ceiling at 5, one video asked for in the last 24 hours and ten videos due
- **WHEN** a run reads
- **THEN** it reads four
- **AND** the next run reads none, saying the day's ceiling is spent

### Requirement: Refusals Are Recorded, Not Retried

A video YouTube will not serve to a caller that is not signed in — private, removed, age-restricted, blocked for the exit's country, members-only — SHALL be recorded as unplayable, with YouTube's reason, and never asked for again. Refusals in a row SHALL end the run and halt collection only once three channels are among them: what YouTube refuses whatever the channel is a route or a page that has changed. Every video refused SHALL stay recorded.

#### Scenario: A private video

- **GIVEN** a video YouTube says is private
- **WHEN** its subtitles are asked for
- **THEN** it is recorded as unplayable with that reason
- **AND** it is not asked for again, at the second age or ever

#### Scenario: Three in a row

- **GIVEN** a run that has read two videos as unplayable in a row, each of another channel
- **WHEN** a third, of a third channel, is refused the same way
- **THEN** the run ends halted, naming the three
- **AND** the three stay recorded with YouTube's reason
- **AND** no later run makes a request until `itgraph yt subtitles --resume` is run

#### Scenario: Three of one channel

- **GIVEN** three videos of one channel in a row, members-only
- **WHEN** they are read
- **THEN** each is recorded unplayable with YouTube's reason
- **AND** the run carries on

#### Scenario: Two, then a good one

- **GIVEN** a run that has read two videos as unplayable in a row, of two channels
- **WHEN** a third answers with a track
- **THEN** the run carries on
- **AND** the two stay recorded

## ADDED Requirements

### Requirement: The Channel's Language Decides Where Nothing Else Does

Where a video has generated tracks in more than one language and neither its audio tracks nor YouTube's mark names the video's, the first track in the channel's language SHALL be taken, by hand or generated, where that language is English or Russian. Where it is not, or no track is in it, the run SHALL end as failed, naming the languages it found; the video SHALL stay due and unmarked.

#### Scenario: An English channel

- **GIVEN** a video of an English channel with a track written by hand in German and generated tracks in Arabic and English, neither mark naming the original
- **WHEN** its subtitles are read
- **THEN** the English track is kept

#### Scenario: Nothing in the channel's language

- **GIVEN** a video of an English channel with generated tracks in Arabic and Bengali, neither mark naming the original
- **WHEN** its subtitles are read
- **THEN** the run ends as failed, naming Arabic and Bengali
- **AND** the video is still due and nothing is marked by it

#### Scenario: A channel in another language

- **GIVEN** a video of a channel whose language is neither English nor Russian, with generated tracks in Arabic and German, neither mark naming the original
- **WHEN** its subtitles are read
- **THEN** the run ends as failed

### Requirement: The Chat Replay Of A Stream Is Not A Track

The engine lists the chat replay of a stream, live or past, among a video's tracks. It is the page's own address and not a caption track: it SHALL NOT be kept, asked for or counted as one.

#### Scenario: A former stream without captions

- **GIVEN** a video that was a live stream and has no caption track, the engine listing its chat replay
- **WHEN** its subtitles are read
- **THEN** it is recorded as having none
- **AND** the replay is not asked for

#### Scenario: A former stream with captions

- **GIVEN** a former live stream with a generated track in English and a chat replay
- **WHEN** its subtitles are read
- **THEN** the English track is kept

### Requirement: Videos Inside The Horizon Are Read Before The Backfill's

While the backfill is on, a video the poll loop still tracks — from the first age to the end of its horizon — SHALL be read before any video past the horizon, whatever their lengths. Within each group the order SHALL be as the other requirements say.

#### Scenario: A new video and an old long one

- **GIVEN** the backfill on, a ten-minute video ten days old that was never read and a five-hour video two years old that was never read
- **WHEN** a run reads
- **THEN** the ten-minute video is read first

#### Scenario: Inside the horizon, one that failed still first

- **GIVEN** the backfill on, a video inside the horizon that has failed once and one past the horizon that has not
- **WHEN** a run reads
- **THEN** the one inside the horizon is read first
