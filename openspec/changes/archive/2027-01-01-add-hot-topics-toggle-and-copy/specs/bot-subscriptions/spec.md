# Spec Delta

## ADDED Requirements

### Requirement: Subscribers Can Toggle Hot-Topic Alerts

Hot-topic alerts SHALL default to on for every active subscriber, started or not. Any active subscriber SHALL be able to toggle them from the reply keyboard: `🔥 Темы: вкл` turns them off and sends the off confirmation with `🔕 Темы: выкл`; `🔕 Темы: выкл` turns them on and sends the on confirmation with `🔥 Темы: вкл`. Exact copy lives in `proposal.md` (`Target Bot Copy`). Non-subscribers SHALL NOT be able to trigger the toggle.

#### Scenario: Active subscriber turns hot topics off

- **GIVEN** a started active subscriber with hot-topic alerts enabled
- **WHEN** they press `🔥 Темы: вкл`
- **THEN** hot-topic alerts are turned off for that subscriber
- **AND** the bot replies confirming that hot-topic messages are off while search and MCP keep working, with the reply keyboard updated to `🔕 Темы: выкл`

#### Scenario: Active subscriber turns hot topics back on

- **GIVEN** an active subscriber who previously turned hot-topic alerts off
- **WHEN** they press `🔕 Темы: выкл`
- **THEN** hot-topic alerts are turned on for that subscriber
- **AND** the bot replies confirming that hot-topic messages will be delivered again, with the reply keyboard updated to `🔥 Темы: вкл`

#### Scenario: Unstarted subscriber turns hot topics off

- **GIVEN** an active subscriber whose `started_at` is null and who has not opted out
- **WHEN** they press `🔥 Темы: вкл`
- **THEN** hot-topic alerts are turned off for that subscriber and the bot replies with the off confirmation and `🔕 Темы: выкл`
- **AND** a later `/start` leaves them off

#### Scenario: Non-subscriber sends a toggle label

- **GIVEN** a private chat without an active subscription (including a revoked or expired subscriber)
- **WHEN** it sends `🔥 Темы: вкл` or `🔕 Темы: выкл`
- **THEN** no subscription or alert preference changes

### Requirement: Hot-Topics Opt-Out Is Distinct From Bot Block

Opting out of hot-topic alerts MUST be stored separately from the Telegram bot-block state. Opting out SHALL close any undelivered queued copies for that subscriber without marking the bot as blocked, SHALL NOT suppress last-day or expiry subscription notices, and SHALL persist across repeated `/start` commands. Re-enabling SHALL deliver only videos that pass afterwards; previously closed copies remain closed.

#### Scenario: Queued copy closes when a subscriber opts out

- **GIVEN** a started active subscriber with an undelivered hot-topic copy waiting for quiet hours to end
- **WHEN** they press `🔥 Темы: вкл` to turn hot topics off before quiet hours end
- **THEN** the queued copy is closed unsent and is not delivered when quiet hours end
- **AND** the subscriber is not marked as having blocked the bot

#### Scenario: Re-enabling delivers only new videos

- **GIVEN** a subscriber who opted out while a copy was closed unsent and then pressed `🔕 Темы: выкл`
- **WHEN** a new video passes after re-enabling
- **THEN** the new video is delivered and the previously closed copy is not resent

#### Scenario: Opted-out subscriber still receives expiry reminders

- **GIVEN** an active dated subscriber who turned hot-topic alerts off and has not blocked the bot
- **WHEN** the last-day reminder at 10:00 Moscow or the expiry moment arrives
- **THEN** the subscriber receives the corresponding notice

#### Scenario: Repeated start preserves opt-out

- **GIVEN** a started active subscriber who turned hot-topic alerts off
- **WHEN** they send `/start` again
- **THEN** hot-topic alerts remain off and the reply keyboard continues to show `🔕 Темы: выкл`
- **AND** the bot replies with the start text for a subscriber who opted out, which says the alerts are off and how to turn them on (`proposal.md`, `Target Bot Copy`)

### Requirement: A Hot-Topics Opt-Out Outlives The Subscription

A hot-topics opt-out SHALL be kept when a subscription is granted again after revocation or expiry, as `started_at` and `stopped_at` are kept: the renewed subscription starts with hot-topic alerts off until the subscriber turns them on with the toggle.

#### Scenario: A renewed subscription keeps the opt-out

- **GIVEN** a revoked subscriber who had turned hot-topic alerts off
- **WHEN** the admin grants them a subscription again and they send `/start`
- **THEN** hot-topic alerts remain off and the reply keyboard shows `🔕 Темы: выкл`

## MODIFIED Requirements

### Requirement: A Stranger Is Answered With Onboarding And Search Alone

Without an active `bot_subscribers` row, a private chat MUST NOT receive hot-topic alerts or use `🔎 Похожее`, `👄 Топ комментариев`, `🤖 MCP`, MCP token callbacks, or the hot-topics toggle; unless its ID is `BOT_ADMIN_ID`, it MUST NOT open `🛠️ Админка` or operator/admin callbacks. It SHALL answer only `/start` (no `🙋 Хочу подписку`), `ℹ️ О боте`, `🔍 Поиск` / `↩️ Отмена` and its callbacks, `🙋 Хочу подписку`, and plain text prompting `🔍 Поиск`.

#### Scenario: A stranger's start

- **GIVEN** a private chat without an active subscription and not matching `BOT_ADMIN_ID`
- **WHEN** the bot receives `/start` in it
- **THEN** no subscription is created
- **AND** the bot replies with non-subscriber onboarding (`1500+` channels, `🔍 Поиск`, trial query limit, unlimited search, optional hot-topic alerts, `ITGraph MCP`, informal `ты`, no `🙋 Хочу подписку`) as in `proposal.md` (`Target Bot Copy`) and shows `🔍 Поиск` and `ℹ️ О боте`

#### Scenario: A stranger's press

- **GIVEN** a press on an operator review, alert-comment, radar, early-access approval, admin, or MCP token button from a user whose ID is not `BOT_ADMIN_ID` and who has no active subscription
- **WHEN** the bot receives it
- **THEN** nothing is sent and nothing changes

#### Scenario: A stranger never receives radar alerts

- **GIVEN** a non-subscriber who sent `/start` and ran searches, and a radar video passed
- **WHEN** the radar job creates copies and the bot delivers radar alerts
- **THEN** nothing is sent to that non-subscriber

### Requirement: About Button Summarizes The Bot And Status

Pressing `ℹ️ О боте` in any private chat SHALL reply with the HTML summary from `proposal.md` (`Target Bot Copy`) covering `🔍 Поиск` (`1500+` channels), `🔥 Горячие темы`, and `🤖 MCP`, `?lang=ru` links to Terms of Use and Privacy Policy, and the user's `<b>Статус:</b>` line: remaining trial queries plus `🙋 Хочу подписку` for non-subscribers, or active unlimited status reflecting hot-topic state (`горячие темы вкл`, `горячие темы выкл`, or pending `/start`) without that button for subscribers.

#### Scenario: Non-subscriber opens about

- **GIVEN** a non-subscriber with 6 trial queries remaining
- **WHEN** they press `ℹ️ О боте`
- **THEN** the bot replies with the non-subscriber overview (marking `🔥 Горячие темы` and `🤖 MCP` as `(по подписке)`), `<b>Статус:</b> ⏳ осталось <b>6 из 10</b> запросов`, `?lang=ru` Terms and Privacy links, and the inline button `🙋 Хочу подписку`

#### Scenario: Subscriber opens about

- **GIVEN** a started active subscriber with hot-topic alerts enabled
- **WHEN** they press `ℹ️ О боте`
- **THEN** the bot replies with the subscriber overview, `<b>Статус:</b> ✅ подписка активна · поиск без лимита · горячие темы вкл`, `?lang=ru` Terms and Privacy links, and no subscription-request button

#### Scenario: Subscriber with hot topics off opens about

- **GIVEN** an active subscriber who turned hot-topic alerts off
- **WHEN** they press `ℹ️ О боте`
- **THEN** the bot replies with the subscriber overview, `<b>Статус:</b> ✅ подписка активна · поиск без лимита · горячие темы выкл`, `?lang=ru` Terms and Privacy links, and no subscription-request button

#### Scenario: Unstarted subscriber opens about

- **GIVEN** an active subscriber whose `started_at` is null and who has not opted out
- **WHEN** they press `ℹ️ О боте`
- **THEN** the bot replies with the subscriber overview, `<b>Статус:</b> ✅ подписка активна · поиск без лимита · сообщения о горячих темах начнутся после /start`, `?lang=ru` Terms and Privacy links, and no subscription-request button

### Requirement: A Non-Subscriber Can Request Early Access

`🙋 Хочу подписку` SHALL appear for non-subscribers inside `ℹ️ О боте` and at 0/10, never in `/start`. Pressing it SHALL ask nothing more — an `@username` is not needed — and SHALL send to the **admin's private chat** (`BOT_ADMIN_ID`), once per account at most: the applicant's name as a mention opening their profile, their `@username` where set, and their chat ID, with the button `✅ Выдать доступ` under it. None of those fields are written to `bot_search_trials`.

#### Scenario: User with username requests early access

- **GIVEN** a non-subscriber with `@username` who has not requested early access before
- **WHEN** they press `🙋 Хочу подписку`
- **THEN** the bot sends one message to `BOT_ADMIN_ID`'s private chat carrying the applicant's name as a mention, `@username`, chat ID, no link but the mention, and `✅ Выдать доступ`
- **AND** replies to the user confirming the request was sent
- **AND** writes only `access_requested_at` in `bot_search_trials`

#### Scenario: Repeated press does not spam the operator

- **GIVEN** a non-subscriber who already requested early access
- **WHEN** they press `🙋 Хочу подписку` again
- **THEN** nothing new is sent to the admin, and the user is told their request was already sent

#### Scenario: User without username

- **GIVEN** a non-subscriber with no `@username` set in Telegram
- **WHEN** they press `🙋 Хочу подписку`
- **THEN** the application is sent to the admin's private chat with the name as a mention and the chat ID and no `@username`
- **AND** the user is told the request was sent

#### Scenario: No free text is accepted as part of the request

- **WHEN** a user presses `🙋 Хочу подписку`
- **THEN** the bot does not prompt for links, channel names, or any free-text message

### Requirement: An Active Subscriber Is Stored In PostgreSQL

An active subscriber SHALL be a non-revoked, non-expired row in `bot_subscribers` (unkeyed `blake2b` hash, `chat_id`, optional `@username`, `added_at`, nullable `started_at`, `stopped_at`, optional `expires_at`, `revoked_at`). `/start` sets `started_at`, clears `stopped_at`, keeps a hot-topics opt-out, and replies in Russian (`ты`) confirming unlimited `🔍 Поиск` and `🤖 MCP` and, unless opted out, hot-topic alerts. An unstarted subscriber gets unlimited search, no alerts.

#### Scenario: An active unstarted subscriber starts

- **GIVEN** a private chat with an active, non-expired row in `bot_subscribers` whose `started_at` is null and whose hot-topic alerts are not opted out
- **WHEN** the bot receives `/start` in that chat
- **THEN** `started_at` is set, hot-topic alerts become enabled for that chat, and the bot replies confirming hot-topic alerts (with a hint to turn them off via the bottom button), unlimited `🔍 Поиск`, and `🤖 MCP`

#### Scenario: Started twice

- **GIVEN** a started active subscriber with hot-topic alerts enabled
- **WHEN** the bot receives `/start` in that chat again
- **THEN** it is answered the same way, and the subscriber remains active with the same `expires_at`

#### Scenario: An active chat that never started

- **GIVEN** an active subscriber that never sent `/start`, and a radar alert passed
- **WHEN** the radar job creates copies and the bot looks for work
- **THEN** no copy is created and nothing is sent to that chat

#### Scenario: The alert chat

- **GIVEN** the alert chat
- **WHEN** the bot receives `/start` in it
- **THEN** nothing is written and no subscription starts

### Requirement: Launch Copy And Legal Updates Ship With The MCP Release

External-facing texts — `ℹ️ О боте`, BotFather `Description` and `About`, and the public Terms of Use and Privacy Policy — SHALL state that the subscription includes MCP access. Terms and Privacy Policy SHALL describe hashed MCP tokens and daily usage counters with no query text stored; `ℹ️ О боте` omits that sentence while linking to both. These ship with the MCP release (operator's decision of 2026-12-26).

#### Scenario: A subscriber reads that the access is theirs

- **WHEN** an active subscriber opens `ℹ️ О боте`
- **THEN** it names `🤖 <b>MCP</b>` and the token the bot issues, invites pressing the bottom button, links to `?lang=ru` Terms and Privacy Policy, and does not claim the access requires a separate subscription

#### Scenario: A stranger reads that the access comes with the subscription

- **GIVEN** a chat without an active subscription
- **WHEN** it opens `ℹ️ О боте`
- **THEN** the MCP line says the access comes by subscription and invites no press on `🤖 MCP`

#### Scenario: Terms and Privacy Policy describe what MCP keeps

- **WHEN** the Terms of Use or the Privacy Policy are read in either language
- **THEN** they say the access is a subscriber's, the token is stored as a SHA-256 hash and never as itself, and only daily counters are kept, with no query text
