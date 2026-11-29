# Spec Delta

## MODIFIED Requirements

### Requirement: Nothing Is Removed By Age

The system SHALL NOT remove YouTube data because of its age: channel and video payloads, readings, comment threads, lookups, featured readings, search runs and results, the walk's records, and video embeddings stay until YouTube stops returning the object or the operator removes them. An answer that decides what to ask YouTube next — a lookup, a featured reading, a search run and its results — SHALL be read only while younger than `youtube_answers_fresh_days` (30 by default); an older one is kept unread and replaced when asked again.

#### Scenario: An old payload is kept

- **GIVEN** a channel whose payload was fetched 90 days ago
- **WHEN** any YouTube command runs
- **THEN** the payload is still there, with the channel record and its review

#### Scenario: Old videos and readings are kept

- **GIVEN** a video whose payload was fetched 31 days ago, with readings taken 32 and 31 days ago
- **WHEN** any YouTube command runs
- **THEN** the video, both readings and its embedding are still there

#### Scenario: Old comment threads are kept

- **GIVEN** a video whose comment threads were read 60 days ago
- **WHEN** any YouTube command runs
- **THEN** the threads are still there

#### Scenario: An old lookup is kept and not read

- **GIVEN** a lookup fetched 31 days ago
- **WHEN** what is answered is read
- **THEN** that lookup is not among the answers
- **AND** it is still stored, until the name is looked up again and the answer replaced

#### Scenario: An old featured list and search run are kept and not read

- **GIVEN** a featured reading fetched 31 days ago and a search run made 31 days ago
- **WHEN** a candidates report is made
- **THEN** neither is read as evidence
- **AND** both are still stored, the run with its results

#### Scenario: Walk records are kept

- **GIVEN** a walk that ended 90 days ago
- **WHEN** any YouTube command runs, whether or not the walk is enabled
- **THEN** its record remains

### Requirement: Videos That Disappear

The system SHALL remove at once a tracked video YouTube no longer returns when asked for by id, with its readings, its comment threads and its embedding. One missing video MUST NOT cost the other videos in the same request their reading.

#### Scenario: A deleted or private video

- **GIVEN** a tracked video with readings and comment threads
- **WHEN** a request for it is answered without it
- **THEN** its payload, every reading of it, its comment threads and its embedding are removed

#### Scenario: One missing video in a batch

- **GIVEN** a request for fifty videos, one of which YouTube no longer returns
- **WHEN** the answer arrives
- **THEN** the other forty-nine are read
- **AND** only the missing one is removed

#### Scenario: A batch answered not found

- **GIVEN** a request for several videos answered not found as a whole
- **WHEN** the poll loop handles it
- **THEN** each video in it is asked for alone
- **AND** only those YouTube does not return are removed

### Requirement: Data From YouTube Is Stored Once

The system SHALL store data read from the API in one place: a channel's and a video's as its latest payload, a reading's counters as that reading, a video's comment threads as their rows, a comment reading's counts as that reading, the channel behind a linked video, handle or legacy name as its lookup, a seed's featured channels as its featured readings, and a search's channels as its results. A title, handle, description or statistic MUST NOT be copied into another table, column or log record. What is worked out from a video's data SHALL be stored and removed with its payload.

#### Scenario: The title lives in the payload alone

- **GIVEN** a channel with a stored payload
- **WHEN** the database is searched for that channel's title
- **THEN** it is found in the channel payloads' table and nowhere else

#### Scenario: A newer payload replaces the old one

- **WHEN** a channel's payload is fetched again
- **THEN** the stored payload is replaced, not added to
- **AND** its fetch time becomes the time of the new fetch

#### Scenario: Removing a video removes everything about it

- **GIVEN** a tracked video with readings
- **WHEN** its payload is removed
- **THEN** its title, its readings, its schedule and the record of how it was found are gone with it

#### Scenario: A reading holds counters only

- **WHEN** a reading is stored
- **THEN** it holds the video's id, the moment, and the views, likes and comments
- **AND** no title or description

#### Scenario: A comment thread holds comments only

- **WHEN** a thread is stored
- **THEN** it holds the thread's id, its place in YouTube's order, and its comments — each its text, its dates, its like count and whether the video's channel wrote it
- **AND** no title or description of the video, and nothing about an author

#### Scenario: A lookup holds a channel id only

- **WHEN** a lookup is stored
- **THEN** it holds the name looked up, the channel id YouTube named or that it named none, and the moment
- **AND** no title, handle read from the API, description or statistic

#### Scenario: A featured reading holds channel ids only

- **WHEN** a seed's sections are read
- **THEN** the reading holds the seed's id, the channel ids its sections list, and the moment
- **AND** no section type or title, and nothing about the listed channels

#### Scenario: A newer featured reading is stored beside the old one

- **WHEN** a seed's sections are read again
- **THEN** a new reading is appended, and the readings before it are unchanged

#### Scenario: A search result holds a channel id only

- **WHEN** a search's results are stored
- **THEN** each holds its run, its position and a channel id
- **AND** no title, description or video id

#### Scenario: Removing a run removes its results

- **GIVEN** a search run with results
- **WHEN** the run is removed
- **THEN** nothing in the database says which channels it returned

### Requirement: Each Refresh Is Recorded

Every run of `itgraph yt refresh` SHALL record when it started and ended, how it ended — complete, stopped for quota, or failed — and how many late readings were due and how many were taken, and how many videos' comments were due and how many were read. A run that ends without a record of completing SHALL NOT count as complete. The records SHALL be kept.

#### Scenario: A complete run

- **WHEN** a refresh does everything that was due
- **THEN** a record of it is stored as complete, with its counts

#### Scenario: A run stopped for quota

- **GIVEN** a general pool spent part way through the late readings
- **WHEN** the refresh ends
- **THEN** its record says it stopped for quota
- **AND** it does not count as complete

#### Scenario: A run that fails

- **GIVEN** a refresh whose request fails for a reason other than quota
- **WHEN** it ends
- **THEN** its record says it failed

#### Scenario: A run that cannot start

- **GIVEN** no API key configured
- **WHEN** a refresh is run
- **THEN** no request is made
- **AND** its record says it failed, naming the missing key

#### Scenario: The comments in the record

- **WHEN** a refresh finds 180 videos' comments due and reads 130 of them
- **THEN** its record counts 180 due and 130 read
