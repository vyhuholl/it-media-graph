# Spec Delta

## MODIFIED Requirements

### Requirement: Family Shape

A family SHALL be a set of channels, of any size, with no member privileged over another. It is the transitive closure of the confirmed pairs among its channels: two channels belong to the same family exactly when a chain of confirmed pairs connects them, a pair confirmed across the platforms counting in the chain. A channel with no confirmed pair is a family of one.

#### Scenario: A family is derivable from the confirmed pairs alone

- **GIVEN** the recorded confirmations and rejections
- **WHEN** family membership is computed from them
- **THEN** it agrees with what the system reports
- **AND** no separately maintained record can disagree with the pairs

#### Scenario: An unaffiliated channel is its own family

- **GIVEN** a channel with no confirmed pair
- **WHEN** its family is asked for
- **THEN** the answer is the channel itself

#### Scenario: Confirming the same channels in a different order gives the same family

- **GIVEN** a set of pairs among several channels
- **WHEN** they are confirmed in any order
- **THEN** the resulting families are the same

#### Scenario: A chain across the platforms

- **GIVEN** two channels with no confirmed pair between them, each confirmed with the same channel of the other platform
- **WHEN** the family of either is asked for
- **THEN** both belong to one family
