# Spec Delta

## MODIFIED Requirements

### Requirement: Comments Are Read Twice, Then Never

The system SHALL read a post's comments 48 hours and 7 days after publication and a video's 7 and 28 days after, and not again. A scheduled reading SHALL be taken at the first opportunity past its age and recorded with the time it was taken, an empty reading included. Urgent reads before 7 days SHALL preserve both scheduled reads; urgent reads past an unpaid age count for that age too.

#### Scenario: A post's two readings

- **GIVEN** a post with comments, published 48 hours ago
- **WHEN** the loop finds no channel due
- **THEN** its thread is read
- **AND** it is read again once it is 7 days old, and never after

#### Scenario: A reading taken late

- **GIVEN** a post 9 days old with comments, whose thread was never read
- **WHEN** the loop finds no channel due
- **THEN** it is read once, recorded at the time it was taken
- **AND** not again

#### Scenario: A video's two readings

- **GIVEN** a video with comments, published 7 days ago
- **WHEN** the daily refresh runs
- **THEN** its comments are read
- **AND** read again once it is 28 days old, and never after

#### Scenario: An urgent read before 7 days preserves scheduled reads

- **GIVEN** a 10-hour-old video whose comments are fetched urgently
- **WHEN** `itgraph yt refresh` runs at 7 days and at 28 days
- **THEN** the video still receives its 7-day reading and its 28-day reading

#### Scenario: An urgent read at 10 days counts for the first scheduled reading

- **GIVEN** a 10-day-old video with no scheduled readings yet, whose comments are fetched urgently
- **WHEN** `itgraph yt refresh` runs before the video reaches 28 days
- **THEN** it does not re-read the video at 7 days again
- **AND** it still reads the video once it reaches 28 days

#### Scenario: A thread that is empty

- **GIVEN** a post whose count says it has comments and whose thread returns none
- **WHEN** it is read
- **THEN** the reading is recorded as storing nothing
- **AND** the post is not asked for again at that age

### Requirement: A Thread Is Read Back By Link

`itgraph comments` SHALL print the top comments of a Telegram post or a YouTube video given by link or id, from the newest reading across urgent and scheduled reads alone, and make no request to either platform. `--limit` SHALL print that many instead of the worked-out number, and never more than is stored. Where nothing has been read it SHALL say so.

#### Scenario: A post by link

- **GIVEN** a post whose thread was read
- **WHEN** `itgraph comments` is given its link
- **THEN** it prints the post's channel and date, then its top comments, each with its date, its reactions and its text
- **AND** Telegram is not asked for anything

#### Scenario: A video by id

- **GIVEN** a video whose threads were read
- **WHEN** `itgraph comments` is given its id
- **THEN** it prints the top threads in YouTube's order, each reply under its thread, the video's author's own marked
- **AND** no unit is booked

#### Scenario: A video read urgently before its 7-day check

- **GIVEN** a young video whose only comment reading is an urgent read
- **WHEN** `itgraph comments` is given its link or id
- **THEN** it prints the top threads from that urgent reading

#### Scenario: Nothing read

- **GIVEN** a post whose thread was never read
- **WHEN** `itgraph comments` is given its link
- **THEN** it says that no comments have been read

#### Scenario: A limit

- **GIVEN** a thread whose worked-out top is 15
- **WHEN** `itgraph comments --limit 3` is given its link
- **THEN** it prints 3 comments

## ADDED Requirements

### Requirement: A Video's Comments Are Read Out Of Turn With Fetch

`itgraph yt comments --fetch <url|id>` SHALL fetch the first relevance-ordered page of comment threads (up to 50) for that stored video using the general quota pool, bypassing the 7-day first age, `backfill_enabled`, and daily comment unit ceilings while honoring missing-key checks, pool caps, and daily exhaustion. Invoking `itgraph yt comments` without `--fetch` SHALL print command help and exit cleanly without touching the database or API.

#### Scenario: Bare yt comments prints help

- **WHEN** `itgraph yt comments` is invoked without `--fetch`
- **THEN** it prints CLI usage help and exits cleanly with no API or database call

#### Scenario: Fetch bypasses the 7-day age gate and comments daily ceiling

- **GIVEN** a stored 6-hour-old video with comments and the daily comments unit ceiling already spent while general pool units remain
- **WHEN** `itgraph yt comments --fetch <url|id>` runs
- **THEN** one unit is booked under the `comments` command, the threads are stored, and an urgent reading is recorded

#### Scenario: Withheld comments recorded as empty urgent reading

- **GIVEN** a stored video whose comment threads YouTube answers with `commentsDisabled` or `forbidden`
- **WHEN** `itgraph yt comments --fetch <id>` runs
- **THEN** an empty urgent reading (`0` stored) is recorded and the command exits without failing
