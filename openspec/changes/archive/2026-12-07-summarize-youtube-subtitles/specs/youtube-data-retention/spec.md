# Spec Delta

## MODIFIED Requirements

### Requirement: Nothing Is Removed By Age

YouTube data SHALL NOT be removed by age: channel and video payloads, readings, comment threads, subtitle tracks, lookups, featured readings, search runs and results, walk records, all embeddings, summaries stay until YouTube stops returning the object or the operator removes them. Answers guiding next requests — lookups, featured readings, search runs and results — SHALL be read only while younger than `youtube_answers_fresh_days` (30 by default); older ones stay unread until replaced.

#### Scenario: An old payload is kept

- **GIVEN** a channel whose payload was fetched 90 days ago
- **WHEN** any YouTube command runs
- **THEN** the payload is still there, with the channel record and its review

#### Scenario: Old videos and readings are kept

- **GIVEN** a video whose payload was fetched 31 days ago, with readings taken 32 and 31 days ago
- **WHEN** any YouTube command runs
- **THEN** the video, both readings and its embeddings are still there

#### Scenario: Old comment threads are kept

- **GIVEN** a video whose comment threads were read 60 days ago
- **WHEN** any YouTube command runs
- **THEN** the threads are still there

#### Scenario: An old subtitle track is kept

- **GIVEN** a video whose subtitle track was read 60 days ago and embedded
- **WHEN** any YouTube command runs
- **THEN** the track is still there, with its embedding

#### Scenario: An old summary is kept

- **GIVEN** a video whose summary was written 60 days ago, and the record of a refusal on another
- **WHEN** any YouTube command runs
- **THEN** the summary is still there, and so is the record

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

The system SHALL remove at once a tracked video YouTube no longer returns when asked for by id, with its readings, its comment threads, its subtitle tracks, its video embedding, its subtitle embeddings, its summary and the record of its attempts. One missing video MUST NOT cost the other videos in the same request their reading.

#### Scenario: A deleted or private video

- **GIVEN** a tracked video with readings, comment threads, two subtitle tracks, their embeddings and a summary
- **WHEN** its payload is removed
- **THEN** its payload, every reading of it, its comment threads, its subtitle tracks, its embeddings and its summary are removed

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
