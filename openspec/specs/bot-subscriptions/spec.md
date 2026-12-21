# bot-subscriptions Specification

## Purpose

Who may receive the bot's messages in a private chat, and what any other private chat is answered there: how a subscription starts and stops, how a message reaches each subscriber on its own, and how a stranger asks for early access.

## Requirements

### Requirement: A Subscriber Is Listed And Has Started

A subscriber SHALL be a private chat listed in settings; the database SHALL hold only a hash of its id. `/start` starts the subscription with no end and replies in Russian (`ты`) confirming radar alerts, quiet hours, and unlimited `🔍 Поиск` / `🔎 Похожее`, without any early-access button. The bot MUST NOT send radar alerts to an unstarted chat; it answers that chat's search all the same, and so does the one message saying its access is open.

#### Scenario: A listed user starts

- **GIVEN** a chat whose id is listed
- **WHEN** the bot receives `/start` in it
- **THEN** that chat is a started subscriber, and the bot replies confirming radar alerts and introducing unlimited `🔍 Поиск` and `🔎 Похожее` with the default reply keyboard

#### Scenario: Started twice

- **GIVEN** a started subscriber
- **WHEN** the bot receives `/start` in that chat again
- **THEN** it is answered the same way, and the subscriber is still one

#### Scenario: A listed chat that never started

- **GIVEN** a listed chat that never sent `/start`, and a radar alert passed
- **WHEN** the bot looks for work
- **THEN** nothing is sent to that chat

#### Scenario: The database holds no id

- **WHEN** a subscriber is started
- **THEN** what is stored of the subscriber is a hash of the chat's id and the moment it started

#### Scenario: The alert chat

- **GIVEN** the alert chat
- **WHEN** the bot receives `/start` in it
- **THEN** nothing is written and no subscription starts

### Requirement: A Stranger Is Answered With Onboarding And Search Alone

A private chat not listed in `bot_subscriber_ids` MUST NOT receive radar alerts, touch alert-chat review/alert callbacks, or trigger `🔎 Похожее` / `👄 Топ комментариев`. In its own private chat, it SHALL be answered only for `/start` (without `🙋 Хочу ранний доступ`), `ℹ️ О боте`, `🔍 Поиск` / `↩️ Отмена` and its own search callbacks, `🙋 Хочу ранний доступ`, and plain text prompting `🔍 Поиск`.

#### Scenario: A stranger's start

- **GIVEN** a private chat whose id is not listed
- **WHEN** the bot receives `/start` in it
- **THEN** no radar subscription is created
- **AND** the bot replies with non-subscriber onboarding (10 free searches, brief radar mention, no `🙋 Хочу ранний доступ`) and shows the default reply keyboard (`🔍 Поиск`, `ℹ️ О боте`)

#### Scenario: A stranger's press

- **GIVEN** a press on an operator review, alert-comment, or radar button in a chat that is neither the alert chat nor a listed chat
- **WHEN** the bot receives it
- **THEN** nothing is sent and nothing is read

#### Scenario: A stranger never receives radar alerts

- **GIVEN** a non-subscriber who sent `/start` and ran searches, and a radar video passed
- **WHEN** the bot delivers radar alerts
- **THEN** nothing is sent to that non-subscriber

### Requirement: A Radar Alert Reaches Each Subscriber On Its Own

Each started subscriber's copy of a passed video SHALL keep a delivery state of its own and be sent on its own: claimed before it is sent, marked with the message that carried it after. A failed send SHALL count an attempt and be sent again on a later pass, without holding back another copy. A copy sent SHALL NOT be sent again whatever the bot does.

#### Scenario: Two subscribers and one refusal

- **GIVEN** a passed video and two started subscribers
- **WHEN** the send to the first fails and the bot looks for work
- **THEN** the second's copy is sent in that pass
- **AND** the first's is sent on a later pass, once

#### Scenario: The bot restarts after a send

- **GIVEN** a copy sent and marked, and the bot started again
- **WHEN** the bot looks for work
- **THEN** that copy is not sent again

#### Scenario: The bot dies between a send and its mark

- **GIVEN** a copy sent and the bot stopped before marking it
- **WHEN** the bot starts again and looks for work
- **THEN** the copy is sent again rather than dropped

#### Scenario: A subscriber who started later

- **GIVEN** a passed video sent to one subscriber, and a second subscriber started since
- **WHEN** the bot looks for work
- **THEN** nothing about that video is sent to the second

### Requirement: A Subscriber's Messages Wait For The Quiet Hours

A radar alert SHALL be sent to a subscriber directly, whatever their number in a day, and never as a digest or in a daily summary. Inside the quiet hours — 02:00 to 07:00 Moscow by default — nothing SHALL be sent to a subscriber, and what waited SHALL go out, one message each, once they end. A message SHALL read as at the moment it is sent.

#### Scenario: Inside the quiet hours

- **GIVEN** a passed video at 03:00 Moscow time
- **WHEN** the bot looks for work
- **THEN** nothing is sent to a subscriber
- **AND** at 07:00 each started subscriber is sent it, as one message

#### Scenario: Three in an hour

- **GIVEN** three videos passed within an hour, outside the quiet hours
- **WHEN** the bot looks for work
- **THEN** each started subscriber is sent three messages

#### Scenario: In no summary

- **GIVEN** a radar alert held overnight for a subscriber, and the English topic's daily summary due
- **WHEN** the summary is sent
- **THEN** it does not mention the radar alert

#### Scenario: The age of the video

- **GIVEN** a passed video three hours old when the quiet hours began
- **WHEN** its message is sent at 07:00
- **THEN** it states the video's age at 07:00

### Requirement: A Subscriber Who Blocked The Bot Is Stopped

Where Telegram refuses a send because the subscriber blocked the bot, the subscription SHALL stop: the subscriber's undelivered copies SHALL be closed unsent and nothing sent to that chat until it starts again. Any other refusal SHALL count as a failed attempt.

#### Scenario: Blocked

- **GIVEN** a started subscriber who blocked the bot, and two undelivered copies for them
- **WHEN** the bot looks for work
- **THEN** the subscription is stopped, both copies are closed unsent, and neither counts as failing

#### Scenario: Started again

- **GIVEN** a stopped subscriber who sends `/start` again
- **WHEN** a video is passed afterwards
- **THEN** it is sent to them, and the copies closed earlier are not sent

#### Scenario: Another refusal

- **GIVEN** a send refused for a reason other than a block
- **WHEN** the bot looks for work next
- **THEN** the copy is sent again, and the subscriber is not stopped

### Requirement: What The Bot Asks Of Telegram At Start

The bot SHALL ask Telegram about the alert chat before delivering anything, as it does, and SHALL NOT ask about a subscriber's chat at start: whether a subscriber can be reached is learned at the first send.

#### Scenario: A subscriber who cannot be reached

- **GIVEN** a listed chat the bot cannot write to
- **WHEN** the bot starts
- **THEN** it starts as it would without subscribers, and the refusal is met when a message is sent there

### Requirement: About Button Summarizes The Bot And Status

Pressing `ℹ️ О боте` in any private chat SHALL reply with a concise Russian summary of `🔍 Поиск` and the radar, `?lang=ru` links to Terms of Use and Privacy Policy, and the user's status: remaining trial queries plus `🙋 Хочу ранний доступ` for non-subscribers, or active unlimited status without that button for subscribers.

#### Scenario: Non-subscriber opens about

- **GIVEN** a non-subscriber with 6 trial queries remaining
- **WHEN** they press `ℹ️ О боте`
- **THEN** the bot replies with the overview, `осталось 6 из 10 запросов`, `?lang=ru` Terms and Privacy links, and the inline button `🙋 Хочу ранний доступ`

#### Scenario: Subscriber opens about

- **GIVEN** a listed subscriber
- **WHEN** they press `ℹ️ О боте`
- **THEN** the bot replies with the overview, `подписка активна · поиск без лимита`, `?lang=ru` Terms and Privacy links, and no early-access button

### Requirement: A Non-Subscriber Can Request Early Access

`🙋 Хочу ранний доступ` SHALL appear for non-subscribers inside `ℹ️ О боте` and at 0/10, never in `/start`. Pressing it SHALL ask nothing more — an `@username` is not needed — and SHALL send to the Telegram topic of the private alert group, once per account at most: the applicant's name as a mention opening their profile, their `@username` where set, and their chat id. None of it SHALL be stored; the id rides in the message and its button.

#### Scenario: User with username requests early access

- **GIVEN** a non-subscriber with `@username` who has not requested early access before
- **WHEN** they press `🙋 Хочу ранний доступ`
- **THEN** the bot sends to the Telegram topic of the private alert group one message carrying the applicant's name as a mention, `@username`, the chat id, no link but the mention, and the button `✉️ Доступ открыт` under it
- **AND** replies to the user confirming the request was sent
- **AND** writes no more than the marker of the request

#### Scenario: Repeated press does not spam the operator

- **GIVEN** a non-subscriber who already requested early access
- **WHEN** they press `🙋 Хочу ранний доступ` again
- **THEN** nothing new is sent to the Telegram topic, and the user is told their request was already sent

#### Scenario: User without username

- **GIVEN** a non-subscriber with no `@username` set in Telegram
- **WHEN** they press `🙋 Хочу ранний доступ`
- **THEN** the application is sent the same way, with the name as a mention and the chat id and no `@username`
- **AND** the user is told the request was sent, and asked for nothing

#### Scenario: No free text is accepted as part of the request

- **WHEN** a user presses `🙋 Хочу ранний доступ`
- **THEN** the bot does not prompt for links, channel names, or any free-text message

### Requirement: An Application Does Not Hold Back An Alert

Applications SHALL be sent on their own: one that Telegram refuses for the rate it allows a group SHALL wait as long as Telegram says and go again, and no alert of that chat SHALL wait for an application. Nothing of an application SHALL reach Telegram with the collection account.

#### Scenario: A flood of applications

- **GIVEN** thirty applications within a minute, and an alert raised for a topic of the same chat in that minute
- **WHEN** the bot sends
- **THEN** the applications go out at the rate Telegram allows, each refused one waiting its own turn, and the alert is sent without waiting for them

#### Scenario: Nothing of the collection account

- **WHEN** an application is sent
- **THEN** only the Bot API is asked, and the collection account's session is left untouched

### Requirement: Access Is Opened From The Application

Pressing `✉️ Доступ открыт` under an application in the operator's topic SHALL send that applicant, in their private chat, one message saying the access is open and asking for `/start` to turn the radar on — to the chat id the button carries, and only where that chat is listed. The press SHALL record nothing about the applicant.

#### Scenario: The operator opens the access

- **GIVEN** an application in the Telegram topic, and its applicant's chat since added to `bot_subscriber_ids`
- **WHEN** the operator presses `✉️ Доступ открыт` under it
- **THEN** one message arrives in the applicant's private chat saying the access is open and to send `/start`

#### Scenario: Pressed before the chat is listed

- **GIVEN** an application whose applicant's chat is not in `bot_subscriber_ids`
- **WHEN** the operator presses `✉️ Доступ открыт` under it
- **THEN** nothing is sent to the applicant, and the press is answered saying the chat is not listed yet

### Requirement: A Stranger Is Counted Under A Keyed Hash

The trial count and the early-access marker of a private chat SHALL be keyed by a hash of the chat id made with a secret the bot alone holds — a keyed hash, where `bot_subscribers` holds an unkeyed one — and never by the id, an `@username` or a query's text. The secret SHALL NOT be stored in the database; lost, it SHALL cost the counts and the markers alone.

#### Scenario: The count's key

- **WHEN** a non-subscriber's first query is counted
- **THEN** the row is keyed by the keyed hash of the chat's id, and no table the bot may write holds the id

#### Scenario: No secret given

- **WHEN** settings load without the secret
- **THEN** loading fails, naming the setting, before the bot connects to Telegram

#### Scenario: The secret is lost

- **GIVEN** a stranger at 0/10 who has requested early access, and the bot given a new secret
- **WHEN** they press `🔍 Поиск`
- **THEN** they are told 10 of 10 remain
