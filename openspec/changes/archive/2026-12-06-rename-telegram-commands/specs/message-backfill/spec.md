# Spec Delta

## MODIFIED Requirements

### Requirement: Quota-Free History Walk

The system SHALL walk a channel's history without issuing any request that carries a per-day quota. In particular a walk MUST NOT resolve a username. `contacts.resolveUsername` SHALL be issued only by the resolution pass, by `itgraph tg add`, and by the poll loop resolving the head of the rising ranking under its cap — never by a walk, a poll or the metadata pass.

#### Scenario: The peer comes from the session's own cache

- **GIVEN** an in-scope channel whose peer the session can supply
- **WHEN** backfill walks it
- **THEN** the peer is obtained from the session's entity cache
- **AND** no username is resolved

#### Scenario: A walk resolves no username, whatever the metadata state

- **GIVEN** an in-scope channel with no stored extended information
- **WHEN** backfill walks it
- **THEN** no username resolution is requested
- **AND** no extended-information request is made
- **AND** its history is fetched

#### Scenario: A channel with no cached peer is skipped rather than resolved

- **GIVEN** an in-scope channel whose peer the session cannot supply
- **WHEN** backfill walks it
- **THEN** no username resolution is requested
- **AND** the channel is recorded as skipped, with the reason
- **AND** the run continues with the remaining channels

#### Scenario: Resolution stays confined to its own command

- **WHEN** a backfill run completes, whatever it skipped or failed on
- **THEN** it has issued no username resolution

### Requirement: New Seeds Are Walked Without An Operator

The poll loop SHALL walk every seed in scope whose walk is not complete, back to the configured cutoff and under the per-channel ceiling, through the same per-channel progress the history walk keeps. How the channel became a seed SHALL NOT matter. A seed whose walk is complete SHALL NOT be walked again by the loop, whatever its depth.

#### Scenario: A seed marked from the command line is walked

- **GIVEN** a channel marked as a seed, never walked, whose peer the session holds
- **WHEN** the poll loop runs with no poll due
- **THEN** its history is fetched back to the configured cutoff, as `itgraph tg backfill` would fetch it
- **AND** its walk is recorded complete to that cutoff

#### Scenario: A seed added with its review is walked

- **GIVEN** a channel added by username and marked a seed in the same command
- **WHEN** the poll loop runs with no poll due
- **THEN** its history is fetched back to the configured cutoff

#### Scenario: The ceiling bounds a new seed

- **GIVEN** a new seed with more history above the cutoff than the ceiling allows
- **WHEN** the loop walks it
- **THEN** the walk stops at the ceiling
- **AND** the depth recorded is the date of the oldest message stored

#### Scenario: A completed walk is not repeated

- **GIVEN** a seed whose walk is complete to a cutoff later than the configured one
- **WHEN** the loop runs
- **THEN** no request is made to walk it

#### Scenario: Only what is in scope is walked

- **GIVEN** a rejected channel, a candidate, a discussion chat, and a seed whose walk failed permanently, none of them walked
- **WHEN** the loop runs
- **THEN** none of them is walked

#### Scenario: A walk interrupted by a restart resumes

- **GIVEN** a seed whose walk the loop had taken part of the way when it stopped
- **WHEN** the loop starts again
- **THEN** the walk continues from the oldest message already retrieved
- **AND** no message already stored is asked for again

#### Scenario: A seed that stops being one is not walked further

- **GIVEN** a seed part of the way through its walk
- **WHEN** it is rejected
- **THEN** the loop asks for no further page of it
