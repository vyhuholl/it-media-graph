# Spec Delta

## MODIFIED Requirements

### Requirement: Description Link Signal

The system SHALL treat a channel's description carrying a link to a channel of the other platform as evidence that the two share an author — and, on YouTube, a link the channel's page lists, read as a description's is. On YouTube only a `t.me` link SHALL be read: a bare `@name` there is a YouTube handle. One direction SHALL be evidence on its own, and both directions SHALL count stronger than one.

#### Scenario: A Telegram description names a YouTube channel

- **GIVEN** a Telegram channel's stored description carrying a link to a YouTube channel in the inventory
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence says which channel's description named which

#### Scenario: A YouTube description names a Telegram channel

- **GIVEN** a YouTube channel's stored description containing `t.me/fake_notes`
- **AND** a Telegram channel in the inventory whose username is `fake_notes`
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence says which channel's description named which

#### Scenario: A bare name in YouTube text

- **GIVEN** a YouTube channel's stored description containing `@fake_notes`
- **AND** a Telegram channel in the inventory whose username is `fake_notes`
- **WHEN** detection runs
- **THEN** no candidate is formed from it on this signal

#### Scenario: A reference in both directions weighs more

- **GIVEN** two channels whose descriptions each link the other
- **WHEN** detection runs
- **THEN** the pair scores above an otherwise identical pair linked in one direction only

#### Scenario: An e-mail address is no link

- **GIVEN** descriptions carrying a contact e-mail, on either platform
- **WHEN** detection runs
- **THEN** it names no channel

#### Scenario: A link naming a channel nothing holds

- **GIVEN** a Telegram channel's description linking a YouTube channel that neither the inventory, a stored payload nor a lookup in date names
- **WHEN** detection runs
- **THEN** no candidate is formed for it

#### Scenario: A listed link names a Telegram channel

- **GIVEN** a YouTube channel whose stored reading lists `t.me/fake_notes`
- **AND** a Telegram channel in the inventory whose username is `fake_notes`
- **AND** the channel's stored description carrying no such link
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence says the YouTube channel's link was listed

#### Scenario: A listed link and a description's link

- **GIVEN** a YouTube channel whose stored reading and stored description both carry `t.me/fake_notes`
- **AND** a Telegram channel in the inventory whose username is `fake_notes`
- **WHEN** detection runs
- **THEN** the pair is proposed once
- **AND** the evidence says the link was in both places

#### Scenario: A listed link weighs as a description's

- **GIVEN** two pairs alike in every signal but this, one linked by a description and one by a listed link
- **WHEN** detection runs
- **THEN** the two score alike

#### Scenario: A listed link that names no channel

- **GIVEN** a reading listing `t.me/+fakeinvite00000000aa`
- **AND** a reading listing `t.me/fake_nobody`, a username the inventory does not hold
- **WHEN** detection runs
- **THEN** no candidate is formed from either on this signal
