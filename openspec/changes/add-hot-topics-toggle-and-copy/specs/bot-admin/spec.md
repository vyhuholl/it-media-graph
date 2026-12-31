# Spec Delta

## ADDED Requirements

### Requirement: Admin Backfills Missing Subscriber Usernames Lazily

When opening a subscriber list page or card, for any started subscriber shown without a `username`, the bot SHALL call Telegram Bot API `getChat` by numeric `chat_id`. It SHALL store any returned lowercased username in `bot_subscribers.username` without modifying `bot_known_chats`, and tolerate refusals or missing usernames without failing.

#### Scenario: Missing username is saved without modifying known chats

- **GIVEN** an active started subscriber with null `username` who is absent from `bot_known_chats`
- **WHEN** the admin opens `📋 Управление подписками` or that subscriber's card
- **THEN** the bot calls `getChat`, saves any returned lowercased username to `bot_subscribers.username` only, and keeps `ID <chat_id>` displayed if the lookup fails or returns no username

## MODIFIED Requirements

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
