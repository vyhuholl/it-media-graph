# Spec Delta

## MODIFIED Requirements

### Requirement: Videos That Disappear

The system SHALL remove at once a tracked video YouTube no longer returns when asked for by id, with its readings, its comment threads, its subtitle tracks, its video embedding, its subtitle embeddings, its summary, its urgent queue entry, its radar candidate and its deliveries to subscribers, and the record of its attempts. One missing video MUST NOT cost the other videos in the same request their reading.

#### Scenario: A deleted or private video

- **GIVEN** a tracked video with readings, comment threads, two subtitle tracks, their embeddings, a summary, an urgent queue row and a radar candidate with two deliveries
- **WHEN** its payload is removed
- **THEN** its payload, every reading of it, its comment threads, its subtitle tracks, its embeddings, its summary, its urgent queue row, its radar candidate and its deliveries are removed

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
