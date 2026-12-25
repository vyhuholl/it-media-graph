# Spec Delta

## ADDED Requirements

### Requirement: A Re-embed Puts The Texts Before The Tracks

Where a run finds more due than its selections cover in one pass, the posts, the videos' texts and the summaries SHALL be embedded before a subtitle track is chunked, and the tracks due SHALL be taken newest-read first. A night's increment SHALL be embedded whole, as before.

#### Scenario: Another model configured

- **GIVEN** every vector made by another model
- **WHEN** the embedding job runs
- **THEN** the posts, the videos' texts and the summaries are embedded first, and the first track is chunked only once none of them is due

#### Scenario: The newest track first

- **GIVEN** tracks read three months ago and one read an hour ago, all due
- **WHEN** the job takes the tracks to chunk
- **THEN** the hour-old one is among them

#### Scenario: A track due while the run is among the tracks

- **GIVEN** a run among the tracks, and a track read while it runs
- **WHEN** the next tracks are taken
- **THEN** the new one goes before the tracks read earlier

#### Scenario: A night's increment

- **GIVEN** the day's posts, videos and summaries, and the day's tracks
- **WHEN** the job runs
- **THEN** all of them are embedded, as before
