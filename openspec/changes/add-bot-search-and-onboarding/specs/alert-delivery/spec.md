# Spec Delta

## MODIFIED Requirements

### Requirement: The Bot Writes Only Delivery State And Offer Decisions

The bot's database writes SHALL stay confined to delivery state (alerts, radar alerts, weekly lists, second wind entries, rising and affiliation offers, daily summary markers), subscriber start and stop, rising and affiliation offer decisions, and per-chat trial-search usage counts and one-time early-access markers keyed by a keyed hash of the chat id — never the id itself, an `@username` or a query's text.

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

#### Scenario: The bot records trial search usage and early-access markers

- **WHEN** a non-subscriber completes a non-empty search or requests early access
- **THEN** the bot may update that hashed chat's trial-search count or early-access marker, storing no chat id, no `@username` and no query's text

#### Scenario: The bot still cannot change inventory or scores

- **WHEN** the bot attempts to insert a rising offer, alter channel status/kind/language, or edit embeddings
- **THEN** the database refuses it

### Requirement: The Bot Reaches Only The Operator

The system SHALL send each alert to the destination configured for it: a topic of the one alert chat, Telegram's or one of YouTube's two; and a radar alert to the private chat of each subscriber the settings list. It MUST NOT send to any other chat or topic. Beyond these, it MUST NOT act on a message from any chat but as `bot-subscriptions` says: a listed chat's, and a stranger's private chat for onboarding, search and a request for early access alone.

#### Scenario: Alerts go to the configured recipient

- **WHEN** an alert is delivered
- **THEN** it is sent to the topic configured for its destination and to no other, and to no chat but the one alert chat

#### Scenario: A message from a stranger is ignored

- **GIVEN** a `/status` from a chat that is not the configured one and not listed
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

#### Scenario: A stranger's search is answered

- **GIVEN** a stranger in search mode
- **WHEN** they send a query
- **THEN** the results are sent in reply, and nothing else about the inventory

### Requirement: Alerts Carry No Buttons

An operator topic alert's message SHALL carry no button except `👄 Топ комментариев` once top comments are stored, and digests SHALL carry no buttons. A radar alert sent to a subscriber MAY additionally carry `🔎 Похожее` as `youtube-radar` and `alert-comment-followups` say.

#### Scenario: New alerts carry no buttons

- **WHEN** an alert of either platform is delivered to a topic and the top comments of its post or video are not stored
- **THEN** its message has no buttons, alone or in a summary

#### Scenario: An alert carries the top comments button

- **GIVEN** an alert sent on its own to a topic about a post whose top comments are stored
- **WHEN** its button is put
- **THEN** its message carries that one button and no other

#### Scenario: A digest carries no button

- **WHEN** a digest is delivered carrying an alert about a video whose top comments are stored
- **THEN** the digest's message carries no button

#### Scenario: A radar alert carries similar search

- **GIVEN** a radar alert delivered to a subscriber's private chat
- **WHEN** it is sent
- **THEN** it carries `🔎 Похожее`, and gains `👄 Топ комментариев` beside it when top comments are stored
