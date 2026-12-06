# Spec Delta

## MODIFIED Requirements

### Requirement: An Offer Reviewed Elsewhere Is Not Sent

An offer whose channel is no longer a candidate or a maybe, or no longer has a public username, when the bot comes to send it SHALL NOT be sent, and SHALL be closed as delivered.

#### Scenario: Marked from the command line first

- **GIVEN** an offer computed at 11:00, and its channel marked a seed with `itgraph tg mark` before the bot sent it
- **WHEN** the bot polls
- **THEN** no card for it is sent, and the offer is closed

#### Scenario: A channel that lost its username

- **GIVEN** an offer computed at 11:00, and its channel resolved again without a public username before the bot sent it
- **WHEN** the bot polls
- **THEN** no card for it is sent, and the offer is closed

### Requirement: A Card Is Reviewed As `itgraph tg mark` Reviews

A card SHALL carry three buttons: «🌱 В сиды», «🤔 Может быть», «🚫 Отклонить». Maybe SHALL be decided by one press. Seed SHALL ask for one of the seven kinds, and reject for one of the seven reasons, each with «↩️ Назад» back to the three. A decision SHALL be what `itgraph tg mark` would record with the same choices.

#### Scenario: A seed

- **WHEN** «🌱 В сиды» is pressed, then a kind
- **THEN** the decision is a seed of that kind

#### Scenario: A rejection

- **WHEN** «🚫 Отклонить» is pressed, then a reason
- **THEN** the decision is a rejection for that reason

#### Scenario: Back

- **GIVEN** the kinds shown after «🌱 В сиды»
- **WHEN** «↩️ Назад» is pressed
- **THEN** the three buttons are shown again, and nothing is decided

#### Scenario: Maybe

- **WHEN** «🤔 Может быть» is pressed
- **THEN** the decision is maybe

### Requirement: A Decision Is Final In The Bot

Once decided, the card SHALL show the decision and carry no button. A press on an offer already decided SHALL change nothing and SHALL be answered that it is decided. A decision SHALL be changed only with `itgraph tg mark`.

#### Scenario: The card after a decision

- **WHEN** a seed of kind media is decided on a card
- **THEN** the card says so, and has no buttons left

#### Scenario: Two presses at once

- **GIVEN** a card shown to two people
- **WHEN** one decides a seed and the other a rejection at the same moment
- **THEN** one decision is recorded, and the other press is answered that the card is decided

### Requirement: A Decision Reaches The Inventory Within Fifteen Minutes

A decision SHALL be applied to the channel's review by the detection pass that follows it, as `itgraph tg mark` applies the same choices, if the channel is still a candidate or a maybe. Otherwise it SHALL NOT be applied, and SHALL be recorded as not applied. Either way it SHALL be applied once.

#### Scenario: A seed decided in the bot

- **GIVEN** a seed of kind personal decided on a card
- **WHEN** the next detection pass runs
- **THEN** the channel is a seed of kind personal, reviewed at that moment, and the poll loop walks its history

#### Scenario: Reviewed in the meantime

- **GIVEN** a rejection decided on a card, and the channel marked a seed with `itgraph tg mark` before the next detection pass
- **WHEN** that pass runs
- **THEN** the channel stays a seed, and the decision is recorded as not applied

#### Scenario: Applied once

- **GIVEN** a decision applied by a detection pass
- **WHEN** the next pass runs
- **THEN** the channel's review is not touched again

## RENAMED Requirements

- FROM: `### Requirement: A Card Is Reviewed As `itgraph mark` Reviews`
- TO: `### Requirement: A Card Is Reviewed As `itgraph tg mark` Reviews`
