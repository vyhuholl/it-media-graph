# Spec Delta

## MODIFIED Requirements

### Requirement: A List For Each Week That Has Ended

The system SHALL provide `itgraph tg weekly`, which computes one list for one week and stores it. A week SHALL run from Monday 00:00 to the next Monday 00:00 in Moscow time, and a post SHALL belong to the week of its publication. Without `--week`, the week SHALL be the last one that has ended before the run.

#### Scenario: A post of Sunday evening

- **GIVEN** a post published on Sunday at 23:00 Moscow time
- **WHEN** the list is computed on the Monday after
- **THEN** the post is scored for that week's list

#### Scenario: A post of Monday just after midnight

- **GIVEN** a post published on Monday at 00:30 Moscow time
- **WHEN** the list is computed at 10:00 that Monday
- **THEN** the post is in neither that list nor any earlier one

#### Scenario: A run late by days

- **GIVEN** no list computed on Monday
- **WHEN** the pass runs on Wednesday
- **THEN** it computes the list of the week that ended on that Monday

### Requirement: Computing A List Reads Only Collected Data

`itgraph tg weekly` SHALL make no request to Telegram and take no session lease. It SHALL write nothing but the list tables. With `--preview` it SHALL print the list by ids and scores and write nothing. Its logs SHALL name channel and message ids only.

#### Scenario: No request

- **WHEN** the pass runs
- **THEN** no request leaves the process, no session is opened, and only the list tables change

#### Scenario: A preview

- **WHEN** the pass runs with `--preview`
- **THEN** it prints the list's ranks, scores, signals, channel and message ids and others, and the database is unchanged

#### Scenario: Beside a running collector

- **GIVEN** the poll loop holding the session lease
- **WHEN** the pass runs
- **THEN** it computes the list as anywhere else
