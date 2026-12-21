# Spec Delta

## MODIFIED Requirements

### Requirement: Search Entry Uses Reply Keyboard And Explicit Mode

Private chats SHALL show a persistent compact reply keyboard with `🔍 Поиск` and `ℹ️ О боте` (plus `🛠️ Админка` solely for `BOT_ADMIN_ID`). Pressing `🔍 Поиск` enters single-shot search mode (swapping the keyboard to `↩️ Отмена`) and sends cross-lingual usage examples plus remaining trial count for non-subscribers. `↩️ Отмена` exits search mode without spending a query. Plain text outside search mode MUST NOT run search or spend a query; the bot SHALL ask the user to press `🔍 Поиск`.

#### Scenario: User presses search button

- **GIVEN** a private chat with the default reply keyboard
- **WHEN** the user presses `🔍 Поиск`
- **THEN** the bot explains that it searches by meaning and by words — a tool's or a technology's name in a query is found by it too — with short cross-lingual examples, shows remaining queries for a non-subscriber, and offers `↩️ Отмена`

#### Scenario: User cancels search

- **GIVEN** a private chat waiting for a search query
- **WHEN** the user presses `↩️ Отмена`
- **THEN** search mode ends, no query is spent, and the default reply keyboard is restored (including `🛠️ Админка` for `BOT_ADMIN_ID`)

#### Scenario: Non-subscriber sends greeting outside search mode

- **GIVEN** a non-subscriber with 10 trial queries remaining, not in search mode
- **WHEN** the user sends «Привет»
- **THEN** no search runs, still 10 queries remain, and the bot asks the user to press `🔍 Поиск`

#### Scenario: Query sent after entering search mode

- **GIVEN** a private chat in search mode
- **WHEN** the user sends a query text
- **THEN** the bot runs the search, exits search mode, and restores the default reply keyboard

### Requirement: Non-Subscribers Get Ten Lifetime Queries, Subscribers Are Unlimited

A non-subscriber SHALL get 10 trial queries unless reset via `bot-admin`; an active subscriber in `bot_subscribers` SHALL be unlimited, started or not, with no counter. Only a new query of 2+ words with at least one hit spends 1 query; edits, 0 hits, errors, and too-short queries spend nothing. At 0/10, search shows `🙋 Хочу ранний доступ`.

#### Scenario: Non-subscriber runs a query with matches

- **GIVEN** a non-subscriber with 10 queries remaining
- **WHEN** they submit a query that returns results
- **THEN** results are shown with «Осталось запросов: 9 из 10» and 1 query is spent

#### Scenario: Switching filters and pages spends nothing

- **GIVEN** a non-subscriber with 9 queries remaining viewing results
- **WHEN** they switch source, language, period, and move to page 2
- **THEN** still 9 queries remain

#### Scenario: Empty result spends nothing

- **GIVEN** a non-subscriber with 9 queries remaining
- **WHEN** they submit a query (or change a filter) yielding 0 results
- **THEN** the bot says nothing matched, suggests rephrasing the topic or changing the period, source or language, keeps the filter buttons, notes that the query was not spent, and still 9 queries remain

#### Scenario: Technical error spends nothing

- **GIVEN** a non-subscriber with 9 queries remaining
- **WHEN** a search fails unexpectedly
- **THEN** the bot asks to retry `🔍 Поиск` later, notes that the query was not spent, and still 9 queries remain

#### Scenario: Quota exhausted

- **GIVEN** a non-subscriber with 0 queries remaining
- **WHEN** they press `🔍 Поиск` (or `🔍 Новый поиск`)
- **THEN** no search runs and the bot states that the 10 free queries have ended, explains that unlimited search comes with the radar subscription, and shows the inline button `🙋 Хочу ранний доступ`

#### Scenario: Listed subscriber sees no quota

- **GIVEN** an active subscriber who has run more than 10 searches
- **WHEN** they run another search
- **THEN** the search succeeds and no remaining-query counter is shown

#### Scenario: A listed chat that has not started

- **GIVEN** an active subscriber in `bot_subscribers` that never sent `/start`, with 7 queries spent before subscribing
- **WHEN** it searches
- **THEN** the search succeeds with no counter, and no count is written for it

#### Scenario: A chat taken off the list

- **GIVEN** a subscriber whose subscription was revoked or expired, with 7 queries spent prior to subscribing
- **WHEN** it searches three times with results, and then once more
- **THEN** the fourth is refused at 0/10

#### Scenario: Admin resets non-subscriber queries

- **GIVEN** a non-subscriber at 0/10
- **WHEN** the admin confirms `🔄 Сбросить поисковые запросы`
- **THEN** the non-subscriber can search again and sees 10 of 10 remaining
