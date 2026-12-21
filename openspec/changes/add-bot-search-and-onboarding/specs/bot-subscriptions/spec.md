# Spec Delta

## MODIFIED Requirements

### Requirement: A Subscriber Is Listed And Has Started

A subscriber SHALL be a private chat listed in settings; the database SHALL hold only a hash of its id. `/start` starts the subscription with no end and replies in Russian (`ты`) confirming radar alerts, quiet hours, and unlimited `🔍 Поиск` / `🔎 Похожее`, without any early-access button. The bot MUST NOT send radar alerts to an unstarted chat.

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

### Requirement: A Stranger Is Still Ignored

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

## ADDED Requirements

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

`🙋 Хочу ранний доступ` SHALL appear for non-subscribers inside `ℹ️ О боте` and when trial quota reaches 0/10, and SHALL NOT appear in `/start`. Pressing it SHALL accept no free-text input and forward only `@username` (no links or extra profile data) to the Telegram topic of the private alert group, at most once per account. The database SHALL NOT store `@username`.

#### Scenario: User with username requests early access

- **GIVEN** a non-subscriber with `@username` who has not requested early access before
- **WHEN** they press `🙋 Хочу ранний доступ`
- **THEN** the bot sends one message containing only `@username` (and a brief static label, no links) to the Telegram topic of the private alert group
- **AND** replies to the user confirming the request was sent

#### Scenario: Repeated press does not spam the operator

- **GIVEN** a non-subscriber who already requested early access
- **WHEN** they press `🙋 Хочу ранний доступ` again
- **THEN** nothing new is sent to the Telegram topic, and the user is told their request was already sent

#### Scenario: User without username

- **GIVEN** a non-subscriber with no `@username` set in Telegram
- **WHEN** they press `🙋 Хочу ранний доступ`
- **THEN** nothing is sent to the Telegram topic and no raw chat id or link is leaked
- **AND** the user is told to set a `@username` in Telegram settings and try again *(proposed default — unconfirmed in proposal.md)*

#### Scenario: No free text is accepted as part of the request

- **WHEN** a user presses `🙋 Хочу ранний доступ`
- **THEN** the bot does not prompt for links, channel names, or any free-text message
