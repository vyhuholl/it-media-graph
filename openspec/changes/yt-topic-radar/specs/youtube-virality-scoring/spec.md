# Spec Delta

## MODIFIED Requirements

### Requirement: Scoring Reads Only Collected Data

The scoring pass and the refresh SHALL make no request to YouTube, book no quota and need no API key, and SHALL change nothing but the baseline runs, the YouTube alert queue and — for a long-form video of a channel labelled `en` — the radar's candidates with the urgent enrichment queue.

#### Scenario: No key

- **GIVEN** an environment with no YouTube API key and restored readings
- **WHEN** the refresh and the scoring pass run
- **THEN** both complete, and no request leaves the cluster

#### Scenario: Collected data is untouched

- **WHEN** the scoring pass runs
- **THEN** no video, reading, channel record or quota row is changed

#### Scenario: A candidate written with its alert

- **GIVEN** a long-form video of a channel labelled `en` that crosses the threshold
- **WHEN** the scoring pass runs
- **THEN** its alert and its radar candidate are written in one transaction, and the video is in the urgent enrichment queue

#### Scenario: Nothing else is written

- **GIVEN** a short-form video that crosses the threshold
- **WHEN** the scoring pass runs
- **THEN** its alert is written and no radar candidate is
