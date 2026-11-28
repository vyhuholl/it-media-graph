# Spec Delta

## MODIFIED Requirements

### Requirement: A Restored Copy Names Nobody

After a restore, the copy SHALL hold nothing that names a person anywhere in a message's, a comment's or a channel's payload, on either platform (personal-data, "What Names A Person"), no trace of which channels came from the operator's own subscriptions, and no note the operator wrote. The restore SHALL read this back on the real rows, by type and not by path, and fail if any remains.

#### Scenario: Person fields in payloads

- **GIVEN** a dump of the revision before people were cleared, with seeded messages naming people in every way the rule names, paid reactors and commenters among them, and a channel among each
- **WHEN** the restore finishes
- **THEN** no payload names a person
- **AND** the channels among the commenters and the reactors, a forward from a channel, the message's text and its counters are unchanged

#### Scenario: A person in a dump at head

- **GIVEN** a dump of the current revision in which a payload names a person, at a path no earlier rule named
- **WHEN** the restore reads back
- **THEN** it fails, naming what it found, and the database is left empty

#### Scenario: An author in a stored comment

- **GIVEN** a dump of the current revision in which a stored comment, of either platform, names its author
- **WHEN** the restore reads back
- **THEN** it fails, naming the comment table and how many rows it found
- **AND** the database is left empty

#### Scenario: The operator's subscriptions

- **GIVEN** seeded channels from the operator's own subscriptions, a seed and a rejected one among them
- **WHEN** the restore finishes
- **THEN** the seed remains, under another source, and the rejected one is gone
- **AND** no row says `own_subscriptions`

#### Scenario: The operator's notes

- **GIVEN** seeded channels of both platforms with notes, and a decision on a pair of channels with a note
- **WHEN** the restore finishes
- **THEN** no note remains, and every label and decision does

#### Scenario: A table that gains a note

- **WHEN** a column holding a note is added to any table
- **THEN** the test suite fails until the restore clears it and reads it back

#### Scenario: Each statement is needed

- **WHEN** any one neutralising statement is removed in the test suite
- **THEN** the read-back fails

#### Scenario: A failure before neutralising has finished

- **GIVEN** a restore that fails after the data was loaded and before neutralising finished
- **WHEN** it ends
- **THEN** the database is dropped and recreated empty, and the run says so

#### Scenario: Old values off the table's files

- **WHEN** the restore finishes
- **THEN** every table has been rewritten on disk, those a deletion cascaded into included, so their files no longer hold the old rows
