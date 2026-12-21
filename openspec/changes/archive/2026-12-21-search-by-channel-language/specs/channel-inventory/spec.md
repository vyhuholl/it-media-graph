# Spec Delta

## ADDED Requirements

### Requirement: A Channel's Language

A Telegram channel record SHALL carry its language, `en` or `ru`, worked out from its stored post texts alone and from nothing else: `ru` where at least half of its stored texts that have text hold a Cyrillic letter, `en` where fewer do, and none where it has none. The language SHALL be written by that rule alone: no import, resolution or review SHALL set it.

#### Scenario: Writing in Cyrillic

- **GIVEN** a channel nine of whose ten stored texts hold a Cyrillic letter
- **WHEN** its language is worked out
- **THEN** it is `ru`

#### Scenario: Writing in Latin letters

- **GIVEN** a channel one of whose ten stored texts hold a Cyrillic letter
- **WHEN** its language is worked out
- **THEN** it is `en`

#### Scenario: At the line

- **GIVEN** a channel half of whose stored texts hold a Cyrillic letter
- **WHEN** its language is worked out
- **THEN** it is `ru`

#### Scenario: Only the texts are read

- **GIVEN** a channel whose title is written in Cyrillic and whose ten stored texts are written in Latin letters
- **WHEN** its language is worked out
- **THEN** it is `en`

#### Scenario: A text with no words

- **GIVEN** a channel with five stored texts that hold Cyrillic, five that do not, and five that have no text at all
- **WHEN** its language is worked out
- **THEN** it is `ru`: the half is counted over the ten that have text

#### Scenario: No text to judge by

- **GIVEN** a channel with no stored text, and one whose stored texts none has text
- **WHEN** their language is worked out
- **THEN** neither has one

#### Scenario: Worked out again

- **GIVEN** a channel labelled `en` whose stored texts have since become nine tenths Cyrillic, and one labelled `ru` whose texts are still so
- **WHEN** every channel's language is worked out again
- **THEN** the first is `ru`, and the second is `ru` still

#### Scenario: A review leaves it

- **GIVEN** a channel labelled `ru`
- **WHEN** it is reviewed, resolved or refreshed
- **THEN** its language is `ru` still

## MODIFIED Requirements

### Requirement: Inventory Listing

The system SHALL provide `itgraph tg channels`, showing the inventory so review progress is visible. Every row SHALL show the channel's language, `-` where none is worked out.

#### Scenario: Listing by status

- **WHEN** the command runs with a status filter
- **THEN** only channels with that status are listed
- **AND** each row shows id, username, title, status, kind and language

#### Scenario: The language is the last column

- **GIVEN** a channel labelled `ru` and one with no language
- **WHEN** the inventory is listed
- **THEN** the first channel's row ends with `ru`, and the second's with `-`

#### Scenario: Progress summary

- **WHEN** the command runs without a filter
- **THEN** a count per status is reported

#### Scenario: Listing one family

- **GIVEN** any channel of a family
- **WHEN** the command runs filtered to that channel's family
- **THEN** every channel belonging to it is listed
- **AND** the same set is listed whichever member of the family was named

#### Scenario: Families are visible in the summary

- **WHEN** the command runs without a filter
- **THEN** it reports how many families are recorded
- **AND** how many channels belong to one
- **AND** a family of one unaffiliated channel is counted in neither
