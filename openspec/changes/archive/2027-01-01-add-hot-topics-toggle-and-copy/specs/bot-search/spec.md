# Spec Delta

## MODIFIED Requirements

### Requirement: Search Entry Uses Reply Keyboard And Explicit Mode

Default reply keyboards SHALL show `🔍 Поиск` and `ℹ️ О боте` for non-subscribers, and for active subscribers two rows: `🔍 Поиск` and `🤖 MCP`, then the hot-topics toggle and `ℹ️ О боте`; `BOT_ADMIN_ID` adds `🛠️ Админка` on the next row. `🔍 Поиск` enters single-shot search mode (`↩️ Отмена`) with examples and remaining trial count for non-subscribers. `↩️ Отмена` exits without spending a query. Plain text outside search mode MUST NOT search or spend a query and prompts `🔍 Поиск`.

#### Scenario: User presses search button

- **GIVEN** a private chat with the default reply keyboard
- **WHEN** the user presses `🔍 Поиск`
- **THEN** the bot explains that it searches by meaning — a Russian query finds English videos too — with short cross-lingual examples, shows remaining queries for a non-subscriber, and offers `↩️ Отмена`

#### Scenario: Active subscriber sees MCP button

- **GIVEN** an active, non-expired subscriber (started or unstarted) in a private chat
- **WHEN** the default reply keyboard is shown
- **THEN** row 1 shows `🔍 Поиск` and `🤖 MCP`, row 2 shows `🔥 Темы: вкл` (or `🔕 Темы: выкл` when opted out) and `ℹ️ О боте`, and row 3 shows `🛠️ Админка` if the user is also `BOT_ADMIN_ID`

#### Scenario: Non-subscriber does not see MCP button

- **GIVEN** a private chat without an active subscription (including a revoked or expired subscriber)
- **WHEN** the default reply keyboard is shown
- **THEN** it shows `🔍 Поиск` and `ℹ️ О боте` without `🤖 MCP` or the hot-topics toggle

#### Scenario: User cancels search

- **GIVEN** a private chat waiting for a search query
- **WHEN** the user presses `↩️ Отмена`
- **THEN** search mode ends, no query is spent, and the default reply keyboard is restored (including `🤖 MCP` and the subscriber's current hot-topics toggle for active subscribers, and `🛠️ Админка` for `BOT_ADMIN_ID`)

#### Scenario: Non-subscriber sends greeting outside search mode

- **GIVEN** a non-subscriber with 10 trial queries remaining, not in search mode
- **WHEN** the user sends «Привет»
- **THEN** no search runs, still 10 queries remain, and the bot asks the user to press `🔍 Поиск`

#### Scenario: Query sent after entering search mode

- **GIVEN** a private chat in search mode
- **WHEN** the user sends a query text
- **THEN** the bot runs the search, exits search mode, and restores the default reply keyboard

### Requirement: Non-Subscribers Get Ten Lifetime Queries, Subscribers Are Unlimited

A non-subscriber SHALL get 10 trial queries unless reset via `bot-admin`; an active subscriber in `bot_subscribers` SHALL be unlimited, started or not, with no counter. Only a new query of 2+ words with at least one hit spends 1 query; edits, 0 hits, errors, and too-short queries spend nothing. At 0/10, search shows `🙋 Хочу подписку`.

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
- **THEN** no search runs and the bot states that the 10 free queries have ended, explains that unlimited search is available by subscription (while in early access granted manually), and shows the inline button `🙋 Хочу подписку`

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

### Requirement: External-Facing Bot Copy Follows Style Rules

All external-facing bot copy (About, Description, `/start`, `ℹ️ О боте`, toggle replies, prompts, results, empty/error/limit, subscription notices, and request replies) SHALL follow `AGENTS.md` `### Bot texts` — Russian, informal `ты`, no internal jargon or promo fluff, clear next step on limits/errors, buttons 1–3 words with leading emoji and no trailing punctuation. Target texts for the updated copy live in `add-hot-topics-toggle-and-copy`'s `proposal.md` (`Target Bot Copy`).

#### Scenario: No jargon or formal address leaks into bot messages

- **WHEN** any user views About, Description, `/start`, `ℹ️ О боте`, toggle replies, search prompts, result messages, or empty/error/quota/subscription messages
- **THEN** the text addresses the reader as `ты`, names a clear next step on limits and errors, and contains no formal address — `вы`, `вас`, `вам`, `ваш` and their forms as whole words — and no cosine score, `UTC`, `embeddings`, `vectors`, `z-score`, or `chunks`
