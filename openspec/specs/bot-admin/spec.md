# bot-admin Specification

## Purpose

Defines the single-admin private chat interface for the Telegram bot: who holds admin access, what reply keyboard and management sections are shown, how subscriptions are listed, added, timed, and revoked, how trial query counters are reset with confirmation, and how operator commands and manual-review callbacks are gated.

## Requirements

### Requirement: A Single Bot Admin Is Configured By Chat ID

The bot SHALL recognize exactly one admin account from `BOT_ADMIN_ID`, a positive integer supplied through the deploy role. A private chat matching that ID SHALL receive admin messages and controls; if that ID is also an active subscriber, the same private chat SHALL receive subscriber radar alerts and unlimited search as well.

#### Scenario: Admin who is also a subscriber

- **GIVEN** `BOT_ADMIN_ID` is set to a chat ID that also has an active, started subscription
- **WHEN** a review card is due and a radar alert passes
- **THEN** both the review card and the radar alert are delivered to that private chat
- **AND** the admin sees `🛠️ Админка` alongside `🔍 Поиск` and `ℹ️ О боте`

#### Scenario: Admin who is not a subscriber

- **GIVEN** `BOT_ADMIN_ID` is set to a chat ID without an active subscription
- **WHEN** the admin opens the bot in a private chat
- **THEN** the admin sees `🛠️ Админка` alongside `🔍 Поиск` and `ℹ️ О боте`
- **AND** receives no radar alerts and stays subject to the non-subscriber search quota

#### Scenario: Non-admin user tries admin entry

- **GIVEN** a private chat whose ID does not match `BOT_ADMIN_ID`
- **WHEN** the user sends `🛠️ Админка`, `📋 Управление подписками`, `🔄 Сбросить поисковые запросы`, or presses any admin callback
- **THEN** no admin menu opens and no state changes

### Requirement: Operator Commands And Review Callbacks Require Admin

`/status` and every manual-review, family, candidate-review, and early-access callback (`rv:`, `yv:`, `tf:`, `yf:`, `cf:`, `tr:`, `yr:`, `ct:`, `cy:`, `ea:`) SHALL execute only when the sending user's ID equals `BOT_ADMIN_ID`. Presses by any other member — including on cards previously sent to the alert group — SHALL change nothing.

#### Scenario: Non-admin member presses an old review card in the alert group

- **GIVEN** an undecided rising offer card previously sent to the alert group
- **WHEN** a group member whose ID is not `BOT_ADMIN_ID` presses `🌱 В сиды` or `🚫 Отклонить`
- **THEN** no decision is recorded and the card stays unchanged

#### Scenario: Admin presses an old review card in the alert group

- **GIVEN** an undecided rising offer card previously sent to the alert group
- **WHEN** the user whose ID equals `BOT_ADMIN_ID` presses a deciding button on it
- **THEN** the decision is recorded as usual

#### Scenario: Non-admin sends /status in the alert group

- **GIVEN** a group member whose ID is not `BOT_ADMIN_ID`
- **WHEN** they send `/status` in the alert group
- **THEN** no status report is sent

#### Scenario: Admin sends /status in private chat or alert group

- **GIVEN** the user whose ID equals `BOT_ADMIN_ID`
- **WHEN** they send `/status` in their private chat or in the alert group
- **THEN** the bot replies with the cross-platform alerting status in that chat

### Requirement: Admin Reply Keyboard And Menu Navigation

In the admin's private chat, the default reply keyboard SHALL show `🔍 Поиск`, `ℹ️ О боте`, and `🛠️ Админка` — or, when the admin is also an active subscriber, the two-row subscriber keyboard above `🛠️ Админка`. Pressing `🛠️ Админка` SHALL open the admin menu (`📋 Управление подписками`, `🔄 Сбросить поисковые запросы`, `↩️ Назад`). Pressing `↩️ Назад` SHALL cancel any pending admin input prompt and restore the default reply keyboard.

#### Scenario: Admin opens and exits the menu

- **GIVEN** the admin's private chat with the non-subscriber default reply keyboard
- **WHEN** the admin presses `🛠️ Админка` and then `↩️ Назад`
- **THEN** `🛠️ Админка` displays `📋 Управление подписками`, `🔄 Сбросить поисковые запросы`, and `↩️ Назад`
- **AND** `↩️ Назад` restores `🔍 Поиск`, `ℹ️ О боте`, and `🛠️ Админка`

#### Scenario: Admin who is also a subscriber exits the menu

- **GIVEN** the admin's private chat holding an active subscription
- **WHEN** the admin presses `🛠️ Админка` and then `↩️ Назад`
- **THEN** `↩️ Назад` restores row 1 (`🔍 Поиск`, `🤖 MCP`), row 2 (`🔥 Темы: вкл` or `🔕 Темы: выкл`, `ℹ️ О боте`), and row 3 (`🛠️ Админка`)

#### Scenario: Non-admin never sees the admin button

- **GIVEN** a private chat whose ID does not match `BOT_ADMIN_ID`
- **WHEN** the bot sends the default reply keyboard on `/start` or after cancelling search
- **THEN** `🛠️ Админка` is not shown

### Requirement: Admin Lists Active Subscribers

Inside `📋 Управление подписками`, the bot SHALL display every active (non-revoked, non-expired) subscriber with `@username` when known, numeric `chat_id`, radar state (started, opted out of hot topics — distinct from `бот заблокирован`, awaiting `/start`, or blocked), and term (`бессрочно` or last active Moscow date). Existing labels (`радар включён`, `ждёт /start`, `бот заблокирован`) remain unchanged.

#### Scenario: Active subscribers with mixed terms and states

- **GIVEN** one started unlimited subscriber with a known `@username`, one unstarted 7-day subscriber without a username, and one revoked subscriber
- **WHEN** the admin presses `📋 Управление подписками`
- **THEN** only the two active subscribers are listed with their radar states and terms
- **AND** the revoked subscriber is omitted

#### Scenario: Subscriber who turned hot topics off is not shown as blocked

- **GIVEN** an active subscriber who turned hot-topic alerts off and has not blocked the bot
- **WHEN** the admin opens `📋 Управление подписками` or that subscriber's card
- **THEN** the displayed state distinguishes the opt-out from `бот заблокирован` and from `радар включён`

#### Scenario: Started subscriber without cached username is backfilled lazily

- **GIVEN** an active started subscriber whose `username` is null and who is absent from `bot_known_chats`, and an unstarted subscriber whose `username` is null
- **WHEN** the admin opens `📋 Управление подписками` or that started subscriber's card
- **THEN** the bot calls `getChat` for the started subscriber alone, stores the returned lowercased username in `bot_subscribers.username`, and renders it immediately
- **AND** `bot_known_chats` is not modified
- **AND** a `getChat` error or empty username leaves `ID <chat_id>` displayed without failing

#### Scenario: No active subscribers

- **GIVEN** zero active subscribers
- **WHEN** the admin presses `📋 Управление подписками`
- **THEN** the bot says there are no subscribers yet and shows `➕ Добавить`

### Requirement: Admin Adds A Subscriber By Username Or Chat ID

From `📋 Управление подписками`, pressing `➕ Добавить` SHALL let the admin enter `@username` or a positive numeric `chat_id`, optionally followed by a positive integer duration in days (defaulting to unlimited). `@username` SHALL be resolved case-insensitively from previously seen private chats; an unseen `@username` SHALL be refused with guidance to ask the user for `/start` or enter a numeric ID.

#### Scenario: Add by known username with duration

- **GIVEN** user `@Alice` previously interacted with the bot in a private chat
- **WHEN** the admin presses `➕ Добавить` and sends `@alice 30`
- **THEN** that user receives an active subscription lasting 30 full days plus the remainder of today (Moscow time)
- **AND** the bot confirms the granted term and radar state

#### Scenario: Add by unknown username

- **GIVEN** no private chat with username `ghost` has ever interacted with the bot
- **WHEN** the admin sends `@ghost`
- **THEN** no subscription is created
- **AND** the bot explains that Telegram Bot API cannot resolve an unseen `@username` and asks for `/start` or a numeric ID

#### Scenario: Add by numeric ID without duration

- **GIVEN** a positive chat ID that has not sent `/start` yet
- **WHEN** the admin sends that numeric ID
- **THEN** an unlimited subscription is created with radar awaiting `/start`
- **AND** search becomes unlimited for that chat immediately

#### Scenario: Ambiguous cached username

- **GIVEN** two different private chats both have the same cached lowercased username in `bot_known_chats`
- **WHEN** the admin sends that `@username`
- **THEN** no subscription is created automatically
- **AND** the bot lists the matching numeric IDs with their last-seen dates so the admin can add by ID

#### Scenario: Invalid input format

- **GIVEN** the admin is in the add-subscriber prompt
- **WHEN** they send invalid text such as a negative ID or zero days
- **THEN** no subscription is created and the bot asks for a valid `@username` or positive ID with optional positive days

### Requirement: Adding By Chat ID Backfills Unknown Username

When adding a subscriber by numeric `chat_id` and no username is known yet, the bot SHALL try Bot API `getChat` by `chat_id` and save any returned username in `bot_subscribers.username` without modifying `bot_known_chats`.

#### Scenario: Username returned by getChat is saved without modifying bot_known_chats

- **GIVEN** a positive numeric `chat_id` with no known username
- **WHEN** the admin adds that `chat_id` and `getChat` returns a username
- **THEN** the returned lowercased username is saved in `bot_subscribers.username` and shown in the confirmation
- **AND** `bot_known_chats` is not modified

#### Scenario: Missing or refused getChat still grants by ID

- **GIVEN** a positive numeric `chat_id` with no known username
- **WHEN** the admin adds that `chat_id` and `getChat` fails or returns no username
- **THEN** the subscription is still created with `username` left null and `ID <chat_id>` shown

### Requirement: Admin Adjusts Subscription Duration

From a subscriber's entry in `📋 Управление подписками`, the admin SHALL be able to set the subscription to unlimited (`♾ Бессрочно`), extend it by quick presets (`➕ 7 дней`, `➕ 30 дней`), or enter a positive integer number of days. Extending a dated active subscription SHALL add days after its current last active Moscow day; setting days on an unlimited subscription SHALL count from today (Moscow time).

#### Scenario: Extend an existing dated subscription

- **GIVEN** an active subscriber whose last active day is 2026-12-28 MSK
- **WHEN** the admin presses `➕ 7 дней`
- **THEN** the subscription's last active day becomes 2027-01-04 MSK

#### Scenario: Make a dated subscription unlimited

- **GIVEN** an active subscriber with an expiry date
- **WHEN** the admin presses `♾ Бессрочно`
- **THEN** the subscription has no expiry date and no expiration warning will be sent

#### Scenario: Enter custom days on an unlimited subscription

- **GIVEN** an active unlimited subscriber on 2026-12-21 MSK
- **WHEN** the admin opens `⏳ Срок` and enters `10`
- **THEN** the subscription expires at 00:00 MSK after 10 full days plus the remainder of 2026-12-21 (last active day 2026-12-31 MSK)

### Requirement: Admin Removes A Subscriber With Confirmation

From a subscriber's entry in `📋 Управление подписками`, pressing `🗑 Удалить` SHALL ask for confirmation (`✅ Да` / `❌ Нет`). Confirming SHALL immediately revoke the subscription, close any undelivered radar copies for that subscriber, restore non-subscriber trial limits (keeping their prior `used` count), and send the cancellation notice in DM (tolerating a blocked bot).

#### Scenario: Confirmed removal

- **GIVEN** an active subscriber with one undelivered radar copy and 4 prior trial queries used
- **WHEN** the admin presses `🗑 Удалить` and confirms with `✅ Да`
- **THEN** the subscription is revoked and the undelivered radar copy is closed unsent
- **AND** the user is sent a cancellation DM (unless they blocked the bot)
- **AND** subsequent searches by that user see 6 of 10 trial queries remaining

#### Scenario: Cancelled removal

- **GIVEN** the delete confirmation prompt is shown
- **WHEN** the admin presses `❌ Нет`
- **THEN** the subscription remains active and no notification is sent

### Requirement: Admin Resets Non-Subscribers' Trial Queries After Exact Confirmation

Pressing `🔄 Сбросить поисковые запросы` SHALL ask «Вы уверены?» and require the admin to type the exact phrase `Сбросить поисковые запросы`. Only on an exact trimmed match SHALL the bot set `used = 0` for non-subscribers in `bot_search_trials`, leaving `access_requested_at` markers and active subscribers' trial rows untouched.

#### Scenario: Confirmed reset preserves early-access markers and active subscribers

- **GIVEN** one non-subscriber with `used = 10` and `access_requested_at` set, and one active subscriber with `used = 7`
- **WHEN** the admin presses `🔄 Сбросить поисковые запросы` and sends `Сбросить поисковые запросы`
- **THEN** the non-subscriber's `used` becomes `0` while `access_requested_at` remains set
- **AND** the active subscriber's `used` remains `7`
- **AND** the bot reports how many non-subscribers were reset

#### Scenario: Wrong confirmation phrase

- **GIVEN** the reset confirmation prompt is shown
- **WHEN** the admin sends `да` or any text other than `Сбросить поисковые запросы`
- **THEN** no trial counts change and the reset is cancelled

#### Scenario: Cancelled reset

- **GIVEN** the reset confirmation prompt is shown
- **WHEN** the admin presses `↩️ Отмена` or `↩️ Назад`
- **THEN** no trial counts change and the admin menu is restored
