# Spec Delta

## MODIFIED Requirements

### Requirement: A Restored Copy Clears Alert Message Ids And Open Decisions

Before the bot starts after a restore, every recorded id of a message that carried an alert SHALL be cleared so no button is put under a message of another chat and no summary is written into one, and every rising offer decision of either platform not yet applied SHALL be closed unapplied. The restore's read-back SHALL fail if any remains.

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
