# Spec Delta

## MODIFIED Requirements

### Requirement: The Bot Reaches Only The Operator

Alerts, digests, day summaries, and weekly lists SHALL go to their configured topics of the alert chat. Manual-review cards, early-access applications, and admin menus SHALL go to `BOT_ADMIN_ID`'s private chat; radar alerts SHALL go to each active, started subscriber's private chat. Any other private chat SHALL receive onboarding, search, and early-access requests alone.

#### Scenario: Alerts go to the configured recipient

- **WHEN** an alert, digest, day summary, or weekly list is delivered
- **THEN** it is sent to the topic configured for its destination in the alert chat and to no other chat

#### Scenario: Manual-review cards and applications go to the admin DM

- **WHEN** a rising offer card, a family card, a candidate review card, or an early-access application is sent
- **THEN** it is sent to `BOT_ADMIN_ID`'s private chat and not to the alert chat

#### Scenario: A message from a stranger is ignored

- **GIVEN** a `/status` from a chat that is not `BOT_ADMIN_ID` (including a non-admin member of the alert chat)
- **WHEN** the bot receives it
- **THEN** no command is executed
- **AND** no information about the inventory is sent in reply

#### Scenario: Any topic of a configured chat

- **GIVEN** `/status` sent by `BOT_ADMIN_ID` in the General topic of the alert chat
- **WHEN** the bot receives it
- **THEN** it is answered in that topic

#### Scenario: A listed private chat is answered

- **GIVEN** a press on `🔎 Похожее` or `👄 Топ комментариев` in an active subscriber's private chat
- **WHEN** the bot receives it
- **THEN** it is answered in that chat

#### Scenario: A stranger's search is answered

- **GIVEN** a stranger in search mode
- **WHEN** they send a query
- **THEN** the results are sent in reply, and nothing else about the inventory

### Requirement: The Bot Writes Only Delivery State And Offer Decisions

The bot's database writes SHALL stay confined to delivery state (alerts, radar alerts, weekly lists, second wind entries, rising and affiliation offers, daily summary markers), rising and affiliation offer decisions, subscriber lifecycle and notification state (`bot_subscribers`), known private-chat ID/username mappings (`bot_known_chats`), and trial-search usage counts/early-access markers (`bot_search_trials`) — never query text or collection tables.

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

#### Scenario: The bot manages subscribers and known chats

- **WHEN** the bot records a private chat in `bot_known_chats`, or creates, updates, expires, revokes, or marks notifications on `bot_subscribers`
- **THEN** the write succeeds

#### Scenario: The bot resets non-subscriber trial counts

- **WHEN** the admin confirms resetting trial queries
- **THEN** the bot updates `bot_search_trials.used` to `0` for non-subscribers without deleting rows or touching `access_requested_at`

#### Scenario: The bot cannot rewrite a verdict

- **WHEN** the bot attempts to change a radar candidate's verdict, likeness or families, or to add a copy of a radar alert
- **THEN** the database refuses it

#### Scenario: The bot records trial search usage and early-access markers

- **WHEN** a non-subscriber completes a non-empty search or requests early access
- **THEN** the bot may update that hashed chat's trial-search count or early-access marker, storing no chat id, no `@username` and no query's text in `bot_search_trials`

#### Scenario: The bot still cannot change inventory or scores

- **WHEN** the bot attempts to insert a rising offer, alter channel status/kind/language, raise alerts, or edit embeddings
- **THEN** the database refuses it

### Requirement: The Bot Reports Its Own State

The system SHALL let the admin (`BOT_ADMIN_ID`) ask, in their private chat or in the alert chat, what the alerting of both platforms is doing, so that quiet and broken are distinguishable without a database client. One answer SHALL cover both platforms and SHALL reply in the chat or topic it was asked in. Non-admin `/status` requests MUST be ignored.

#### Scenario: Quiet is distinguishable from broken

- **WHEN** the admin asks for `/status`
- **THEN** the reply says when Telegram's detection pass last ran, how many alerts it has raised, how many are undelivered, and of those how many are held for the summary
- **AND** when YouTube's last poll pass completed

#### Scenario: Stale evidence is reported

- **WHEN** the admin asks for `/status`
- **THEN** the reply says how recent the derived data the detection reads is

#### Scenario: The YouTube chat

- **WHEN** the admin asks for `/status`
- **THEN** the reply says how many YouTube alerts were raised, folded and excluded, and, per topic, how many are undelivered, held and failing

#### Scenario: Asked in a topic

- **WHEN** the admin asks for `/status` in the Russian topic
- **THEN** the reply is in the Russian topic

#### Scenario: Asked in the admin's private chat

- **WHEN** the admin asks for `/status` in their private chat
- **THEN** the reply is sent in that private chat

#### Scenario: Asked by a non-admin in the alert chat

- **WHEN** a member whose ID is not `BOT_ADMIN_ID` sends `/status` in the alert chat
- **THEN** nothing is sent

### Requirement: The Bot Starts Only With Chats It Can Reach

At start, the bot SHALL ask Telegram about the alert chat and refuse to start, naming the setting, when Telegram does not know the chat or when a chat configured with topics is not a forum. The bot SHALL NOT refuse to start if `BOT_ADMIN_ID` or any subscriber has not started the bot yet.

#### Scenario: A chat that is not a forum

- **GIVEN** the alert chat configured with topics, and a plain group behind its id
- **WHEN** the bot starts
- **THEN** it exits non-zero naming the chat's setting, before delivering anything

#### Scenario: A chat the bot is not in

- **GIVEN** the alert chat, which the bot is not a member of
- **WHEN** the bot starts
- **THEN** it exits non-zero naming that chat's setting

#### Scenario: Admin has not opened the bot yet

- **GIVEN** a reachable alert chat and a valid `BOT_ADMIN_ID` that has never sent `/start`
- **WHEN** the bot starts
- **THEN** the bot starts normally and any send refusal to `BOT_ADMIN_ID` is logged and retried on delivery
