# top-comments Specification

## Purpose
The comments layer: the top comments of every Telegram post and YouTube video that has any, read twice and kept as text with nothing about who wrote them, and the top of a thread worked out from what is stored.

## Requirements

### Requirement: Everything With Comments Is Read

The system SHALL read the comments of every Telegram post and every YouTube video of a seed channel that has any. On Telegram a post has comments when it carries a comment thread; on YouTube a video has them when the newest comment count the system holds for it is above zero. A post or video without comments SHALL cost no request.

#### Scenario: A post without a thread

- **GIVEN** a post that carries no comment thread
- **WHEN** its reading ages pass
- **THEN** nothing is asked of Telegram for it

#### Scenario: A video without comments

- **GIVEN** a video whose newest comment count is zero
- **WHEN** its reading ages pass
- **THEN** no unit is booked for it

#### Scenario: A post with comments

- **GIVEN** a post carrying a thread, in a channel whose discussion chat the account can read
- **WHEN** its reading age arrives
- **THEN** the thread is asked for

### Requirement: A Telegram Thread Is Read Whole

The system SHALL read a Telegram post's thread to its end and store every comment it read. Each comment SHALL be a unit of its own that keeps the id of the comment it answers when it answers one. No tree SHALL be built or stored, and what a comment answers SHALL NOT decide its standing.

#### Scenario: A thread longer than one page

- **GIVEN** a thread of 250 comments
- **WHEN** it is read
- **THEN** three pages are asked for, each after a gap, and 250 comments are stored

#### Scenario: A comment answering another

- **GIVEN** a thread in which one comment answers another
- **WHEN** it is stored
- **THEN** that comment holds the id of the one it answers and its own text
- **AND** nothing groups the two

### Requirement: Nothing Is Joined To Read Comments

The system MUST NOT join, subscribe to or leave any chat or channel in order to read comments. A discussion chat that refuses to be read SHALL be recorded as unreadable and counted, and its posts SHALL NOT be asked for again. A failure that is not a refusal SHALL leave the post due.

#### Scenario: A chat that refuses

- **GIVEN** a channel whose discussion chat answers a read with a refusal
- **WHEN** the read ends
- **THEN** the chat is recorded as unreadable and counted
- **AND** no later turn asks for a post of that channel
- **AND** no request to join or subscribe was made

#### Scenario: A failure that is not a refusal

- **GIVEN** a read that fails on a timeout
- **WHEN** the failure is handled
- **THEN** the chat is not recorded as unreadable
- **AND** the post is still due

### Requirement: A Video's Comments Are Its Top Threads

The system SHALL read a YouTube video's comments as the first page of its comment threads in YouTube's relevance order, up to 50 threads in one request. A thread SHALL be stored as its top-level comment with the replies the page carries; further replies SHALL NOT be asked for. The request SHALL name `relevance` itself, since time is the order the API falls back to.

#### Scenario: A video with more threads than a page

- **GIVEN** a video with 240 threads
- **WHEN** its comments are read
- **THEN** one request is made and 50 threads are stored, in YouTube's order
- **AND** no second page is asked for

#### Scenario: A video with fewer threads than the cap

- **GIVEN** a video with 12 threads
- **WHEN** its comments are read
- **THEN** 12 threads are stored

#### Scenario: A thread with replies

- **GIVEN** a thread whose page carries three replies out of forty
- **WHEN** the thread is stored
- **THEN** it holds its top-level comment and those three replies
- **AND** the other thirty-seven are not asked for

### Requirement: A Reply By The Video's Author Is Marked

The system SHALL mark each YouTube comment whose author is the video's own channel with one boolean, decided from the channel ids. It SHALL request no display name, avatar or channel URL, and SHALL remove every author's channel id from what it stores, the video's own channel included.

#### Scenario: The author's reply under a stranger's comment

- **GIVEN** a thread whose top-level comment is a stranger's and whose second reply is the video's author's
- **WHEN** the thread is stored
- **THEN** the author's reply is marked and the other two comments are not
- **AND** no comment holds a display name, avatar, channel URL or channel id of an author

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

### Requirement: Telegram Comments Are Read When No Channel Is Due

The poll loop SHALL read Telegram comments, one thread per idle moment and each request after a gap, when no channel is due. A due poll SHALL come before a due thread. A rate limit met reading comments SHALL hold the whole schedule as one met polling does.

#### Scenario: A due channel and a due thread

- **GIVEN** a channel due and a post whose thread is due
- **WHEN** the loop ticks
- **THEN** the channel is polled and the thread is not read in that tick

#### Scenario: Nothing due but a thread

- **GIVEN** no channel due, no seed awaiting its walk, and a post whose thread is due
- **WHEN** the loop ticks
- **THEN** that thread alone is read, each of its requests preceded by a gap

#### Scenario: A long rate limit on a thread

- **GIVEN** a thread whose read is answered with a rate limit longer than the loop sleeps off
- **WHEN** it is handled
- **THEN** every poll is postponed past the wait, as for a poll that met it
- **AND** the loop carries on

### Requirement: YouTube Comments Are Read By The Daily Refresh

`itgraph yt refresh` SHALL read the comments that are due after its other steps, from the general pool and never from the poll loop's reserve. The units a quota day's comment reads book SHALL NOT exceed a configurable ceiling, 3,000 by default; what the ceiling leaves unread SHALL be due again the next day. A video YouTube no longer returns SHALL be removed as any other request removes it.

#### Scenario: The refresh ends with the comments

- **GIVEN** a video whose comments are due
- **WHEN** the daily refresh runs
- **THEN** after its other steps it reads that video's comments
- **AND** their units are booked to the general pool

#### Scenario: The ceiling is reached

- **GIVEN** more comments due than the ceiling covers
- **WHEN** the ceiling's last unit is booked
- **THEN** no further comment is read that day
- **AND** the next day's refresh reads them

#### Scenario: A video gone

- **GIVEN** a video whose comments are due and which YouTube no longer returns
- **WHEN** its comments are asked for
- **THEN** the video is removed with its readings and its embeddings, as any other request removes it

### Requirement: A Video YouTube Withholds Is An Empty Reading

A video whose threads YouTube will not give — one only members may see, among them — SHALL be recorded as an empty reading, as one whose comments are turned off is, and the run's record SHALL count it as refused and not as read.

#### Scenario: A video YouTube will not give the threads of

- **GIVEN** a video whose threads YouTube answers with `forbidden`, and another due behind it
- **WHEN** the refresh runs
- **THEN** an empty reading is recorded for it and the next video is asked
- **AND** the run's record counts it as refused

### Requirement: A Run Of Nothing But Refusals Fails

A run whose first ten asks are all refused, none read before them, SHALL stop as failed, having recorded fewer than ten.

#### Scenario: Nothing but refusals

- **GIVEN** ten videos due, each answered `forbidden`
- **WHEN** the refresh runs
- **THEN** the run is recorded as failed
- **AND** fewer than ten empty readings are recorded, and no video behind them is asked

### Requirement: The Backfill Is Off Until Switched On

While the backfill is off, comments SHALL be read only for posts and videos young enough for their poll loop still to track them. Switched on, older ones SHALL be read too, the newest first, under a limit for each day that SHALL be configurable.

#### Scenario: Off

- **GIVEN** the backfill off and a post 60 days old with comments, never read
- **WHEN** the loop finds no channel due
- **THEN** the post is not read

#### Scenario: On

- **GIVEN** the backfill on and two old posts with comments, 60 and 20 days old
- **WHEN** the loop finds room to read them
- **THEN** the 20-day-old post is read first
- **AND** no more are read that day than the limit allows

### Requirement: Each Raw Layer Keeps Comments Its Own Way

Telegram SHALL store every comment it read as a reading — a row per comment per read, never updated — and a record of each read. YouTube SHALL store a row per thread, replaced by a later read and removed with its video, and a record of each read. A stored comment SHALL hold its text, its date, its likes or reactions and, on Telegram, the id of the comment it answers.

#### Scenario: A Telegram thread read twice

- **GIVEN** a thread read at 48 hours and again at 7 days
- **THEN** the first reading's rows are unchanged beside the second's

#### Scenario: A YouTube thread read again

- **GIVEN** a thread stored with 40 likes and read again with 55
- **THEN** one row holds it, with 55

#### Scenario: A thread no longer returned

- **GIVEN** a stored thread that a later read of its video does not return
- **THEN** its row is removed

### Requirement: The Top Is Worked Out And Never Stored

The system SHALL work out a post's or a video's top comments from what is stored each time it is asked, and store no ranking. Their number SHALL be `clamp(ceil(k·C), floor, cap)`, with `C` the item's own comment count — on YouTube its number of threads — and `k`, `floor` and `cap` configurable, defaulting to 0.25, 10 and 50. On YouTube what is collected SHALL reach the cap and no further.

#### Scenario: A short thread

- **GIVEN** a post with 4 comments
- **WHEN** its top is worked out
- **THEN** all 4 are the top

#### Scenario: A middle-sized thread

- **GIVEN** a post with 60 comments
- **WHEN** its top is worked out
- **THEN** the top is 15 comments

#### Scenario: A long thread

- **GIVEN** a video with 800 threads
- **WHEN** its top is worked out
- **THEN** the top is 50 threads

### Requirement: How The Top Is Ordered

On Telegram the top SHALL be ordered by reactions, and where they are equal the older comment first; a thread without reactions SHALL therefore yield its earliest comments. On YouTube it SHALL be YouTube's relevance order, as stored.

#### Scenario: A group without reactions

- **GIVEN** a thread of 30 comments, none with reactions
- **WHEN** the top is worked out
- **THEN** the top is the 10 earliest comments, oldest first

#### Scenario: Equal reactions

- **GIVEN** two comments with 3 reactions, one posted before the other
- **WHEN** the top is worked out
- **THEN** the older comes first

#### Scenario: A video

- **GIVEN** a video whose threads were stored in YouTube's relevance order
- **WHEN** the top is worked out
- **THEN** the top is the first of them, in that order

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
