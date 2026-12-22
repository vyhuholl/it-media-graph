# Spec Delta

## MODIFIED Requirements

### Requirement: Search Entry Uses Reply Keyboard And Explicit Mode

Private chats SHALL show a persistent reply keyboard with `🔍 Поиск` and `ℹ️ О боте` (plus `🤖 MCP` right after `🔍 Поиск` for active subscribers, and `🛠️ Админка` for `BOT_ADMIN_ID`). `🔍 Поиск` enters single-shot search mode (swapping to `↩️ Отмена`), showing cross-lingual examples and remaining trial count for non-subscribers. `↩️ Отмена` exits without spending a query. Plain text outside search mode MUST NOT search or spend a query; the bot SHALL prompt `🔍 Поиск`.

#### Scenario: User presses search button

- **GIVEN** a private chat with the default reply keyboard
- **WHEN** the user presses `🔍 Поиск`
- **THEN** the bot explains that it searches by meaning — a Russian query finds English videos too — with short cross-lingual examples, shows remaining queries for a non-subscriber, and offers `↩️ Отмена`

#### Scenario: Active subscriber sees MCP button

- **GIVEN** an active, non-expired subscriber (started or unstarted) in a private chat
- **WHEN** the default reply keyboard is shown
- **THEN** it shows `🔍 Поиск`, `🤖 MCP`, and `ℹ️ О боте` (plus `🛠️ Админка` if the user is also `BOT_ADMIN_ID`)

#### Scenario: Non-subscriber does not see MCP button

- **GIVEN** a private chat without an active subscription (including a revoked or expired subscriber)
- **WHEN** the default reply keyboard is shown
- **THEN** it shows `🔍 Поиск` and `ℹ️ О боте` without `🤖 MCP`

#### Scenario: User cancels search

- **GIVEN** a private chat waiting for a search query
- **WHEN** the user presses `↩️ Отмена`
- **THEN** search mode ends, no query is spent, and the default reply keyboard is restored (including `🤖 MCP` for active subscribers and `🛠️ Админка` for `BOT_ADMIN_ID`)

#### Scenario: Non-subscriber sends greeting outside search mode

- **GIVEN** a non-subscriber with 10 trial queries remaining, not in search mode
- **WHEN** the user sends «Привет»
- **THEN** no search runs, still 10 queries remain, and the bot asks the user to press `🔍 Поиск`

#### Scenario: Query sent after entering search mode

- **GIVEN** a private chat in search mode
- **WHEN** the user sends a query text
- **THEN** the bot runs the search, exits search mode, and restores the default reply keyboard
