# Spec Delta

## MODIFIED Requirements

### Requirement: A Card Names The Pair And Says Why

A card SHALL head «🌳 Возможно, семья:» with both channels — on Telegram each by its username, on YouTube each by its title, linked to its channel, or by its id where it has neither — and follow with one line in words naming every signal that proposed the pair and what it measured. Where a YouTube channel's link was — in its description, among the links its page lists, or both — SHALL be said. Text from a channel SHALL be escaped. The line SHALL carry no score.

#### Scenario: One signal

- **GIVEN** a pair proposed because one channel's description names the other
- **WHEN** its card is sent
- **THEN** the line says that, and which channel's description names which

#### Scenario: Several signals

- **GIVEN** a pair proposed by three signals
- **WHEN** its card is sent
- **THEN** the line names all three, each with what it measured

#### Scenario: A channel with no handle

- **GIVEN** a YouTube channel with a stored payload that carries no handle
- **WHEN** a card naming it is sent
- **THEN** it is linked by its id

#### Scenario: A title that looks like markup

- **GIVEN** a channel titled with angle brackets and an ampersand
- **WHEN** its card is sent
- **THEN** the title is shown as written, and nothing in it is read as markup

#### Scenario: A listed link

- **GIVEN** a pair proposed by a listed link alone
- **WHEN** its card is sent
- **THEN** the line says that the YouTube channel's links name the Telegram channel
- **AND** it does not say the description does

#### Scenario: A listed link and a description's link

- **GIVEN** a pair whose YouTube channel names the Telegram one in its description and among its listed links
- **WHEN** its card is sent
- **THEN** the line says the link is in both places
