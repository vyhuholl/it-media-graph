# bot-subscriptions Specification

## Purpose

Who may receive the bot's messages in a private chat, and what any other private chat is answered there: how a subscription starts and stops, how a message reaches each subscriber on its own, and how a stranger asks for early access.

## Requirements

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

### Requirement: An Application Does Not Hold Back An Alert

Applications SHALL be sent on their own: one that Telegram refuses for the rate it allows a group SHALL wait as long as Telegram says and go again, and no alert of that chat SHALL wait for an application. Nothing of an application SHALL reach Telegram with the collection account.

#### Scenario: A flood of applications

- **GIVEN** thirty applications within a minute, and an alert raised for a topic of the same chat in that minute
- **WHEN** the bot sends
- **THEN** the applications go out at the rate Telegram allows, each refused one waiting its own turn, and the alert is sent without waiting for them

#### Scenario: Nothing of the collection account

- **WHEN** an application is sent
- **THEN** only the Bot API is asked, and the collection account's session is left untouched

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

### Requirement: Access Is Granted From The Application

Pressing `✅ Выдать доступ` under an early-access application (restricted to `BOT_ADMIN_ID`) SHALL immediately create or re-activate an unlimited subscription for that applicant's chat ID in `bot_subscribers`, remove the button from the application card, and send the access-opened message in the applicant's private chat (outside quiet hours). If pressed during quiet hours or if the user blocked the bot, the subscription SHALL still activate and the admin SHALL be informed.

#### Scenario: Admin grants access outside quiet hours

- **GIVEN** an early-access application in the admin's DM during daytime hours for a chat without an active subscription
- **WHEN** the admin presses `✅ Выдать доступ`
- **THEN** an active unlimited row is created or re-activated in `bot_subscribers`
- **AND** the applicant receives the access-opened message asking for `/start`
- **AND** the button is removed from the application card

#### Scenario: Admin grants access during quiet hours

- **GIVEN** an early-access application pressed at 03:00 Moscow time
- **WHEN** the admin presses `✅ Выдать доступ`
- **THEN** the subscription is activated immediately in `bot_subscribers`
- **AND** no welcome DM is sent during quiet hours, and the admin is told access was granted without sending the message

#### Scenario: Already active subscriber

- **GIVEN** an applicant who already has an active subscription
- **WHEN** the admin presses `✅ Выдать доступ`
- **THEN** the existing subscription's term is unchanged, the button is removed, and the admin is told the user is already subscribed

### Requirement: Known Private Chats Enable Username Lookup

On every private-chat update, the bot SHALL upsert the sender's numeric `chat_id`, lowercased `@username` (or null if unset), and `seen_at` in `bot_known_chats`, and refresh `bot_subscribers.username` if a row exists for that chat. `bot_known_chats` SHALL NOT store query text, message bodies, or any reference to `bot_search_trials`.

#### Scenario: User interacts before being added

- **GIVEN** a private chat with username `@DevUser` sends `/start`
- **WHEN** the bot handles the update
- **THEN** `bot_known_chats` records that `chat_id`, `devuser`, and the current timestamp

#### Scenario: User changes username

- **GIVEN** a known user previously recorded as `oldname` sends a message with username `@NewName`
- **WHEN** the bot handles the update
- **THEN** their `bot_known_chats` entry (and `bot_subscribers.username` if subscribed) updates to `newname`

#### Scenario: No query text stored in known chats

- **WHEN** a user runs a semantic search in a private chat
- **THEN** `bot_known_chats` holds only `chat_id`, `username`, and `seen_at`, never the query text

### Requirement: Existing Subscribers Are Bootstrapped Without Overwriting Admin Changes

On startup, if `BOT_SUBSCRIBER_IDS` is non-empty, the bot SHALL backfill each listed `chat_id` into `bot_subscribers` with `expires_at = NULL`: populating `chat_id` on an existing hash-only row (`chat_id IS NULL`) while preserving `started_at`/`stopped_at`, or inserting a new unstarted active row (`started_at = NULL`) if missing. Rows that already have `chat_id` populated MUST NOT be modified or re-activated on restart.

#### Scenario: Hash-only row gains its chat ID

- **GIVEN** a pre-migration row in `bot_subscribers` whose hash matches an ID in `BOT_SUBSCRIBER_IDS` and whose `chat_id` is null
- **WHEN** the bot starts
- **THEN** `chat_id` is filled in, `started_at` and `stopped_at` are preserved, and `expires_at` remains null

#### Scenario: Unstarted ID from settings is seeded

- **GIVEN** an ID in `BOT_SUBSCRIBER_IDS` with no row yet in `bot_subscribers`
- **WHEN** the bot starts
- **THEN** a row is inserted with `chat_id`, `started_at = NULL`, `revoked_at = NULL`, and `expires_at = NULL`

#### Scenario: Revoked or expired subscriber is not resurrected

- **GIVEN** a subscriber row with `chat_id` populated and `revoked_at` set by the admin, whose ID is still in `BOT_SUBSCRIBER_IDS`
- **WHEN** the bot restarts
- **THEN** `revoked_at` stays set and the subscription remains inactive

### Requirement: Subscriptions Support Optional Expiration And Auto-Cancel

A subscription SHALL have an optional `expires_at` timestamp (null by default, meaning unlimited). Once `now >= expires_at`, the subscription SHALL automatically stop granting unlimited search, `yt_radar` MUST NOT create new radar copies for it, and the bot SHALL close any undelivered radar copies for it unsent.

#### Scenario: Radar skips expired subscriber

- **GIVEN** a started subscriber whose `expires_at` is in the past
- **WHEN** the radar job processes a passed video
- **THEN** no `yt_radar_deliveries` row is created for that subscriber

#### Scenario: Bot expires a subscription and closes queued copies

- **GIVEN** an active subscriber with `expires_at <= now` and one undelivered radar copy
- **WHEN** the bot's delivery pass runs
- **THEN** the subscription stops being active, the undelivered copy is closed unsent, and subsequent searches fall back to the chat's remaining trial count

### Requirement: Subscribers Receive Last-Day And Expiry Notices

For a dated subscription (`expires_at` not null), the bot SHALL send one Russian (`ты`) reminder with `❗️` starting at 10:00 Moscow on its last active day, and one expiry notice with `🙁` once `now >= expires_at` (waiting until quiet hours end if woken between 02:00 and 07:00 MSK). Each notice SHALL be sent at most once and tolerate a blocked bot.

#### Scenario: Last-day reminder at 10:00 Moscow

- **GIVEN** an active subscriber whose `expires_at` is 2026-12-29 00:00 MSK (last active day 2026-12-28)
- **WHEN** the bot delivers at 10:00 MSK on 2026-12-28
- **THEN** the subscriber receives the last-day reminder once and `last_day_notified_at` is recorded

#### Scenario: Expiry notice at 00:00 Moscow

- **GIVEN** an active subscriber whose `expires_at` is 2026-12-29 00:00 MSK
- **WHEN** the bot delivers at 00:00 MSK on 2026-12-29
- **THEN** the subscription expires, undelivered copies close, and the subscriber receives the expiry notice once

#### Scenario: Bot wakes up during quiet hours after expiry

- **GIVEN** a subscription that expired at 00:00 MSK while the bot was down, and the bot wakes at 03:00 MSK
- **WHEN** the delivery pass runs
- **THEN** the subscription expires and undelivered copies close immediately
- **AND** the expiry DM waits until 07:00 MSK before being sent

#### Scenario: Blocked user does not fail the loop

- **GIVEN** an expiring subscriber who blocked the bot
- **WHEN** the bot attempts the expiry notice
- **THEN** the send refusal is handled cleanly, `expired_notified_at` is recorded, and delivery continues for everyone else

### Requirement: Subscription Includes MCP Access

An active, non-expired row in `bot_subscribers` SHALL entitle the chat to MCP access and `🤖 MCP` token management with no separate plan or flag. Revoking or expiring the subscription SHALL immediately cut off MCP access on the next request without waiting for a restart or token revocation.

#### Scenario: Revoked subscriber loses MCP immediately

- **GIVEN** a subscriber with a valid MCP token whose subscription is revoked via admin action
- **WHEN** their AI client calls `/mcp`
- **THEN** the MCP server refuses the request with HTTP 403

#### Scenario: Expired subscriber loses MCP and button

- **GIVEN** a subscriber whose `expires_at` has passed
- **WHEN** they interact with the bot or their AI client calls `/mcp`
- **THEN** the bot's reply keyboard omits `🤖 MCP` and `/mcp` refuses requests with HTTP 403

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
