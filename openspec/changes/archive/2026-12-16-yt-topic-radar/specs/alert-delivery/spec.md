# Spec Delta

## MODIFIED Requirements

### Requirement: The Bot Reaches Only The Operator

The system SHALL send each alert to the destination configured for it: a topic of the one alert chat, Telegram's or one of YouTube's two; and a radar alert to the private chat of each subscriber the settings list. It MUST NOT send to any other chat or topic, and MUST NOT act on a message from a chat it is not configured for — the alert chat, and a listed subscriber's private chat.

#### Scenario: Alerts go to the configured recipient

- **WHEN** an alert is delivered
- **THEN** it is sent to the topic configured for its destination and to no other, and to no chat but the one alert chat

#### Scenario: A message from a stranger is ignored

- **GIVEN** a message from a chat that is not the configured one and not listed
- **WHEN** the bot receives it
- **THEN** no command is executed
- **AND** no information about the inventory is sent in reply

#### Scenario: Any topic of a configured chat

- **GIVEN** a command sent in the General topic of the alert chat
- **WHEN** the bot receives it
- **THEN** it is answered, in that topic

#### Scenario: A listed private chat is answered

- **GIVEN** a press on a button in a listed subscriber's private chat
- **WHEN** the bot receives it
- **THEN** it is answered, in that chat

### Requirement: The Bot Writes Only Delivery State And Offer Decisions

The system SHALL confine the bot's database writes to delivery state — for alerts and radar alerts (including carrying message id, the moment the top-comments button was put under it and, for a YouTube alert, the moment its summary was written in), both platforms' weekly lists, second wind entries, rising offers, affiliation offers, and daily summary markers — to a subscriber's start and stop, and to recording a rising offer's decision and the decisions on an affiliation offer.

#### Scenario: The bot can record what it is for

- **WHEN** the bot marks an alert of either queue delivered, held, failed or excluded, records the message that carried it and the moment the top-comments button was put under it, and, for a YouTube alert, the moment its summary was written in
- **THEN** the write succeeds

#### Scenario: The bot records a day as summarized

- **WHEN** the bot records that a destination's daily summary of a day has been sent
- **THEN** the write succeeds, and the day and the destination alone are written

#### Scenario: The bot records a list's delivery

- **WHEN** the bot marks a weekly list of either platform, its entries or its second wind entries delivered, or counts a failed attempt on a list
- **THEN** the write succeeds

#### Scenario: The bot records an offer's delivery and its decision

- **WHEN** the bot marks a rising offer of either platform delivered, counts a failed attempt on it, or records its decision, kind, language or reason and when it was decided
- **THEN** the write succeeds

#### Scenario: The bot records an affiliation card's delivery and its decisions

- **WHEN** the bot marks a pair's card or a candidate's card of either platform sent, counts a failed attempt, records a card as having lost its question, or records the decision taken on either
- **THEN** the write succeeds

#### Scenario: The bot records a start and a radar alert's delivery

- **WHEN** the bot records a subscriber's start or stop, counts a failed attempt on a radar alert's copy, and marks that copy delivered or closed with the message that carried it and the moment its button was put
- **THEN** the write succeeds

#### Scenario: The bot cannot rewrite a verdict

- **WHEN** the bot attempts to change a radar candidate's verdict, likeness or families, or to add a copy of a radar alert
- **THEN** the database refuses it
