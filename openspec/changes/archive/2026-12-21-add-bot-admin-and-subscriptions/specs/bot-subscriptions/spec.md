# Spec Delta

## REMOVED Requirements

### Requirement: A Subscriber Is Listed And Has Started

**Reason**: Membership moves from the static `BOT_SUBSCRIBER_IDS` list into PostgreSQL (`bot_subscribers`) with stored `chat_id`, optional `@username`, optional `expires_at`, and `revoked_at`, so the old invariant that the database stores no chat ID no longer holds.
**Migration**: Replaced by `An Active Subscriber Is Stored In PostgreSQL` and `Existing Subscribers Are Bootstrapped Without Overwriting Admin Changes`.

### Requirement: Access Is Opened From The Application

**Reason**: Approval no longer depends on adding an ID to `BOT_SUBSCRIBER_IDS` and pressing `✉️ Доступ открыт` in the alert group topic; the admin now approves directly from their DM with one tap (`✅ Выдать доступ`).
**Migration**: Replaced by `Access Is Granted From The Application`.

## MODIFIED Requirements

### Requirement: A Stranger Is Answered With Onboarding And Search Alone

A private chat without an active, non-expired row in `bot_subscribers` MUST NOT receive radar alerts or trigger `🔎 Похожее` / `👄 Топ комментариев`. Unless its ID matches `BOT_ADMIN_ID`, it MUST NOT open `🛠️ Админка` or touch operator/admin callbacks. In its own private chat, it SHALL be answered only for `/start` (without `🙋 Хочу ранний доступ`), `ℹ️ О боте`, `🔍 Поиск` / `↩️ Отмена` and its own search callbacks, `🙋 Хочу ранний доступ`, and plain text prompting `🔍 Поиск`.

#### Scenario: A stranger's start

- **GIVEN** a private chat without an active subscription and not matching `BOT_ADMIN_ID`
- **WHEN** the bot receives `/start` in it
- **THEN** no subscription is created
- **AND** the bot replies with non-subscriber onboarding (10 free searches, brief radar mention, no `🙋 Хочу ранний доступ`) and shows `🔍 Поиск` and `ℹ️ О боте`

#### Scenario: A stranger's press

- **GIVEN** a press on an operator review, alert-comment, radar, early-access approval, or admin button from a user whose ID is not `BOT_ADMIN_ID` and who has no active subscription
- **WHEN** the bot receives it
- **THEN** nothing is sent and nothing changes

#### Scenario: A stranger never receives radar alerts

- **GIVEN** a non-subscriber who sent `/start` and ran searches, and a radar video passed
- **WHEN** the radar job creates copies and the bot delivers radar alerts
- **THEN** nothing is sent to that non-subscriber

### Requirement: A Non-Subscriber Can Request Early Access

`🙋 Хочу ранний доступ` SHALL appear for non-subscribers inside `ℹ️ О боте` and at 0/10, never in `/start`. Pressing it SHALL ask nothing more — an `@username` is not needed — and SHALL send to the **admin's private chat** (`BOT_ADMIN_ID`), once per account at most: the applicant's name as a mention opening their profile, their `@username` where set, and their chat ID, with the button `✅ Выдать доступ` under it. None of those fields are written to `bot_search_trials`.

#### Scenario: User with username requests early access

- **GIVEN** a non-subscriber with `@username` who has not requested early access before
- **WHEN** they press `🙋 Хочу ранний доступ`
- **THEN** the bot sends one message to `BOT_ADMIN_ID`'s private chat carrying the applicant's name as a mention, `@username`, chat ID, no link but the mention, and `✅ Выдать доступ`
- **AND** replies to the user confirming the request was sent
- **AND** writes only `access_requested_at` in `bot_search_trials`

#### Scenario: Repeated press does not spam the operator

- **GIVEN** a non-subscriber who already requested early access
- **WHEN** they press `🙋 Хочу ранний доступ` again
- **THEN** nothing new is sent to the admin, and the user is told their request was already sent

#### Scenario: User without username

- **GIVEN** a non-subscriber with no `@username` set in Telegram
- **WHEN** they press `🙋 Хочу ранний доступ`
- **THEN** the application is sent to the admin's private chat with the name as a mention and the chat ID and no `@username`
- **AND** the user is told the request was sent

#### Scenario: No free text is accepted as part of the request

- **WHEN** a user presses `🙋 Хочу ранний доступ`
- **THEN** the bot does not prompt for links, channel names, or any free-text message

## ADDED Requirements

### Requirement: An Active Subscriber Is Stored In PostgreSQL

An active subscriber SHALL be a private chat with a non-revoked, non-expired row in `bot_subscribers`, storing its unkeyed `blake2b` hash, `chat_id`, optional `@username`, `added_at`, nullable `started_at`, `stopped_at`, optional `expires_at`, and `revoked_at`. `/start` sets `started_at`, clears `stopped_at`, and replies in Russian (`ты`) confirming radar alerts, quiet hours, and unlimited search. An unstarted active subscriber gets unlimited search without radar alerts.

#### Scenario: An active unstarted subscriber starts

- **GIVEN** a private chat with an active, non-expired row in `bot_subscribers` whose `started_at` is null
- **WHEN** the bot receives `/start` in that chat
- **THEN** `started_at` is set, radar alerts become enabled for that chat, and the bot replies confirming radar alerts and unlimited `🔍 Поиск` / `🔎 Похожее`

#### Scenario: Started twice

- **GIVEN** a started active subscriber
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
