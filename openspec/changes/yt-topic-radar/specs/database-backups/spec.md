# Spec Delta

## ADDED Requirements

### Requirement: A Restored Copy Sends No Radar Alert And Holds No Subscriber

Before the bot starts after a restore, every copy of a radar alert not delivered SHALL be closed unsent, every recorded id of a message that carried one SHALL be cleared, and no subscriber SHALL remain — so that no copy is sent, no button is put under a message of another chat, and no start given in production is a start in the copy. The read-back SHALL fail while any remains.

#### Scenario: An undelivered copy in the dump

- **GIVEN** a dump holding a radar alert passed in production, its copy to a subscriber not delivered
- **WHEN** the restore finishes and the bot starts
- **THEN** no message about it is sent, and the copy is closed unsent
- **AND** the read-back fails while one remains undelivered

#### Scenario: A recorded message id in the dump

- **GIVEN** a dump holding a radar alert's copy with the id of the message that carried it
- **WHEN** the restore finishes and the bot starts
- **THEN** no top-comments button is put under a message for it
- **AND** the read-back fails while such an id remains

#### Scenario: A started subscriber in the dump

- **GIVEN** a dump holding a started subscriber
- **WHEN** the restore finishes and the bot starts
- **THEN** the copy holds no subscriber, and the read-back fails while one remains

#### Scenario: A second restore

- **GIVEN** a dump taken of an already neutralised copy
- **WHEN** it is restored
- **THEN** the restore succeeds and the copy holds the same as the first
