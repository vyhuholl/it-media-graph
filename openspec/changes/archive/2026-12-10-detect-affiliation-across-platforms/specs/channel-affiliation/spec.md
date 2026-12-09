# Spec Delta

## MODIFIED Requirements

### Requirement: Description Reference Signal

The system SHALL treat a channel's description naming another channel as evidence that the two share an author. A reference found in one direction is evidence on its own; a reference found in both directions SHALL count as stronger evidence than a single one. An e-mail address SHALL NOT be read as a mention.

#### Scenario: A description names another channel

- **GIVEN** a stored description containing a `t.me` link or an `@mention` naming another channel in the inventory
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence records which channel's description named which

#### Scenario: A reference in both directions weighs more

- **GIVEN** two channels whose descriptions each name the other
- **WHEN** detection runs
- **THEN** the pair scores above an otherwise identical pair referenced in one direction only

#### Scenario: A missing description is not a missing reference

- **GIVEN** a channel whose description names another channel that has no stored description
- **WHEN** detection runs
- **THEN** the pair is proposed on the one-directional reference
- **AND** the pair is not penalised for the reference that could not be checked

#### Scenario: A named channel outside the inventory

- **GIVEN** a description naming a username the inventory does not hold
- **WHEN** detection runs
- **THEN** no candidate is formed for it
- **AND** it is counted in what the run reports as unresolvable references

#### Scenario: Links that name no channel are ignored

- **GIVEN** a description containing an invite link, a sticker pack link, or a non-Telegram link
- **WHEN** detection runs
- **THEN** none of them produces a candidate

#### Scenario: A description naming its own channel

- **GIVEN** a description containing a link to the channel it belongs to
- **WHEN** detection runs
- **THEN** no candidate is formed

#### Scenario: An e-mail address is no mention

- **GIVEN** a description ending with a contact e-mail at a host whose name a channel of the inventory carries as its username
- **WHEN** detection runs
- **THEN** no pair is formed from it
- **AND** the mention is not counted among the unresolvable references either

### Requirement: Family Shape

A family SHALL be a set of channels, of any size, with no member privileged over another. It is the transitive closure of the confirmed pairs among its channels: two channels belong to the same family exactly when a chain of confirmed pairs connects them, a pair confirmed across the platforms counting in the chain. A channel with no confirmed pair is a family of one.

#### Scenario: A family is a set with no head

- **GIVEN** a family of three channels
- **WHEN** the inventory is queried
- **THEN** all three are reported as belonging to one family
- **AND** none of them is distinguished as the family's main channel

#### Scenario: Any pair among the members establishes the same family

- **GIVEN** four channels confirmed as pairs A–B, A–C and D–B
- **WHEN** the family of any one of them is asked for
- **THEN** the answer names all four
- **AND** it does not depend on which pairs were confirmed, or in what order

#### Scenario: Confirming the same channels in a different order gives the same family

- **GIVEN** a set of pairs among several channels
- **WHEN** they are confirmed in any order
- **THEN** the resulting families are the same

#### Scenario: An unaffiliated channel is its own family

- **GIVEN** a channel with no confirmed pair
- **WHEN** its family is asked for
- **THEN** the answer is the channel itself

#### Scenario: A family is derivable from the confirmed pairs alone

- **GIVEN** the recorded confirmations and rejections
- **WHEN** family membership is computed from them
- **THEN** it agrees with what the inventory reports
- **AND** no separately maintained record can disagree with the pairs

#### Scenario: A chain across the platforms

- **GIVEN** two channels with no confirmed pair between them, each confirmed with the same channel of the other platform
- **WHEN** the family of either is asked for
- **THEN** both belong to one family
