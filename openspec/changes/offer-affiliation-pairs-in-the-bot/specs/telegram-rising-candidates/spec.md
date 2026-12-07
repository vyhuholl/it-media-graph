# Spec Delta

## MODIFIED Requirements

### Requirement: The Poll Loop Resolves The Head Of The Ranking

When no channel is due and no walk has a page to take, the poll loop SHALL resolve the highest-ranked rising candidate awaiting an identity, as the resolution pass resolves it — a channel by id, a pending username by name — at most once every `rising_resolve_gap_minutes`. Besides that head it SHALL resolve only a channel of a pair awaiting its card (`affiliation-offers`), and SHALL NOT try again a resolution that failed.

#### Scenario: The head is resolved

- **GIVEN** two rising pending usernames, ranked first and second, and nothing due
- **WHEN** the loop ticks
- **THEN** it resolves the first, and the second waits for the gap

#### Scenario: A name that is a channel

- **GIVEN** the loop resolving a rising pending username that names a channel
- **WHEN** the lookup answers
- **THEN** a channel record is created with status `candidate` and discovery source `mention`, as the resolution pass creates one

#### Scenario: Polls and walks come first

- **GIVEN** a rising candidate awaiting an identity, a channel due a poll and a seed awaiting its walk
- **WHEN** the loop runs
- **THEN** the poll and the walk's page are asked for before any resolution

#### Scenario: Nothing that is not rising

- **GIVEN** pending usernames that are not rising, no rising candidate awaiting an identity and no pair awaiting its card
- **WHEN** the loop ticks for a day
- **THEN** it resolves nothing

#### Scenario: A failed resolution is not tried again

- **GIVEN** a rising channel whose resolution by id failed
- **WHEN** the loop next looks for a candidate to resolve
- **THEN** it passes over that channel

## ADDED Requirements

### Requirement: A Pair's Channel Resolves Ahead Of The Rising Head

When no channel is due and no walk has a page to take, the poll loop SHALL resolve, before the rising head, a channel of a raised affiliation pair that has no identity yet and was never tried, as the resolution pass resolves it. The same gap and the same cap SHALL hold it.

#### Scenario: Ahead of the head

- **GIVEN** a rising candidate awaiting an identity, and a raised pair awaiting the resolution of one of its channels
- **WHEN** the loop ticks
- **THEN** the pair's channel is resolved, and the rising candidate waits for the gap

#### Scenario: The cap holds it

- **GIVEN** `resolution_cap` resolutions in the last 24 hours, by any command
- **WHEN** the loop ticks with a raised pair awaiting the resolution of a channel
- **THEN** it resolves nothing

#### Scenario: Polls and walks still come first

- **GIVEN** a raised pair awaiting the resolution of a channel, a channel due a poll and a seed awaiting its walk
- **WHEN** the loop runs
- **THEN** the poll and the walk's page are asked for before any resolution
