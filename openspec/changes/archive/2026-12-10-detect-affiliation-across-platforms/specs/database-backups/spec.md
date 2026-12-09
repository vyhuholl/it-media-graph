# Spec Delta

## MODIFIED Requirements

### Requirement: A Restored Copy Clears Alert Message Ids And Open Decisions

Before the bot starts after a restore, every recorded id of a message that carried an alert or an affiliation card SHALL be cleared so no button is put under a message of another chat, no summary is written into one and no card of another chat is edited, and every rising offer decision and every affiliation offer decision — of either platform or across them — not yet applied SHALL be closed unapplied. The restore's read-back SHALL fail if any remains.

#### Scenario: A recorded message id in the dump

- **GIVEN** a dump holding alerts with the ids of the messages that carried them
- **WHEN** the restore finishes and the bot starts
- **THEN** no top-comments button is put under a message for them, and no summary is written into one
- **AND** the read-back fails while such an id remains

#### Scenario: A decision not yet applied in the dump

- **GIVEN** a dump holding a seed decided on a card and not yet applied
- **WHEN** the restore finishes and the detection pass runs on the copy
- **THEN** the channel's review in the copy is unchanged, and the decision is closed as not applied
- **AND** the read-back fails while one remains unapplied

#### Scenario: The message id of an affiliation card in the dump

- **GIVEN** a dump holding affiliation cards with the ids of the messages that carried them
- **WHEN** the restore finishes and the bot starts
- **THEN** no card of another chat is edited for them
- **AND** the read-back fails while such an id remains

#### Scenario: A pair's decision not yet applied in the dump

- **GIVEN** a dump holding a pair confirmed on a card and not yet applied, and a candidate's review decided and not yet applied
- **WHEN** the restore finishes and the detection pass runs on the copy
- **THEN** no family is recorded in the copy, the channel's review in it is unchanged, and both decisions are closed as not applied
- **AND** the read-back fails while one remains unapplied

#### Scenario: A pair across the platforms in the dump

- **GIVEN** a dump holding a pair across the platforms confirmed on a card and not yet applied, its YouTube channel outside the inventory, and that channel's review decided and not yet applied
- **WHEN** the restore finishes and the detection pass runs on the copy
- **THEN** no record is created and no family is recorded in the copy, and both decisions are closed as not applied
- **AND** the read-back fails while one remains unapplied
