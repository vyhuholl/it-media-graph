# Spec Delta

## ADDED Requirements

### Requirement: A Linked Name Resolves Ahead Of The Rising Head

When no channel is due and no walk has a page to take, the poll loop SHALL resolve, before the rising head and after a pair's channel, a pending username that has a link source, was never tried and names no channel the inventory holds, as the resolution pass resolves it. The same gap and the same cap SHALL hold it.

#### Scenario: Ahead of the head

- **GIVEN** a rising candidate awaiting an identity, and a linked name never tried
- **WHEN** the loop ticks
- **THEN** the linked name is resolved, and the rising candidate waits for the gap

#### Scenario: After a pair's channel

- **GIVEN** a raised pair awaiting the resolution of one of its channels, and a linked name never tried
- **WHEN** the loop ticks
- **THEN** the pair's channel is resolved, and the linked name waits for the gap

#### Scenario: The gap holds it

- **GIVEN** a linked name never tried
- **AND** a resolution made less than the gap ago
- **WHEN** the loop ticks
- **THEN** it resolves nothing

#### Scenario: The cap holds it

- **GIVEN** `resolution_cap` resolutions in the last 24 hours, by any command
- **WHEN** the loop ticks with a linked name never tried
- **THEN** it resolves nothing

#### Scenario: A name the inventory now holds

- **GIVEN** a linked name whose channel is in the inventory
- **WHEN** the loop ticks
- **THEN** the name is not taken

#### Scenario: The log names nothing

- **GIVEN** a linked name resolved by the loop
- **WHEN** the loop's log and the journal are read
- **THEN** neither carries the username

#### Scenario: Polls and walks still come first

- **GIVEN** a linked name never tried, a channel due a poll and a seed awaiting its walk
- **WHEN** the loop runs
- **THEN** it polls and walks, and resolves nothing
