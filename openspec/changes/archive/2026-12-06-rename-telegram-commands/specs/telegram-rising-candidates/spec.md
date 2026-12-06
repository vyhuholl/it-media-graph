# Spec Delta

## MODIFIED Requirements

### Requirement: The Rising Report

The system SHALL provide `itgraph tg rising`, printing each rising channel that has a public username, in rank order. The report SHALL also print how many rising candidates await a resolution, how many were left out and why, and the resolutions of the last 24 hours against the cap. It SHALL make no request to Telegram, take no lease, write nothing, and never print a pending username.

#### Scenario: A ranked channel

- **GIVEN** a rising channel with a username
- **WHEN** the report runs
- **THEN** it prints the channel's rank, username, title, families in the window and before it, and when it was first referred to in the window

#### Scenario: A candidate awaiting a resolution

- **GIVEN** a rising pending username, and a rising channel never resolved
- **WHEN** the report runs
- **THEN** it says two await a resolution
- **AND** neither the username nor the id is printed

#### Scenario: The cap

- **GIVEN** three resolutions by `itgraph tg resolve` and two by the poll loop within the last 24 hours
- **WHEN** the report runs
- **THEN** it says five of the cap were spent, and by which commands

#### Scenario: No session

- **GIVEN** the poll loop holding the session lease
- **WHEN** the report runs
- **THEN** it runs, takes no lease, and makes no request

### Requirement: Resolutions Are Capped Across Every Command

The poll loop SHALL NOT resolve when `resolution_cap` resolutions or more were made in the last 24 hours, counting those of `itgraph tg resolve`, `itgraph tg add` and the loop alike. The cap SHALL NOT stop a command the operator runs.

#### Scenario: The loop stops at the cap

- **GIVEN** ten resolutions by the loop in the last 24 hours, and a rising candidate awaiting an identity
- **WHEN** the loop ticks
- **THEN** it resolves nothing until the oldest of the ten is more than 24 hours old

#### Scenario: A manual run spends the loop's share

- **GIVEN** the operator's `itgraph tg resolve --limit 50` an hour ago
- **WHEN** the loop ticks with a rising candidate awaiting an identity
- **THEN** it resolves nothing

#### Scenario: The operator is not stopped

- **GIVEN** ten resolutions by the loop in the last 24 hours
- **WHEN** the operator runs `itgraph tg add` with a new username
- **THEN** it is resolved

### Requirement: Every Resolution Is Journaled And Names Nothing

Every resolution by `itgraph tg resolve`, `itgraph tg add` or the poll loop SHALL be recorded when its request is made, with its time, its command, whether it asked by id or by username, and what it found: a channel, not a channel, or a failure. The record SHALL NOT hold the username or the id it asked about.

#### Scenario: Each command is journaled

- **WHEN** `itgraph tg resolve`, `itgraph tg add` and the loop each resolve one name
- **THEN** three rows are recorded, one per command

#### Scenario: A person is not recorded

- **GIVEN** a pending username that resolves to a user
- **WHEN** its resolution is recorded
- **THEN** the row says not a channel, and holds no username and no id
