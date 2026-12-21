# Spec Delta

## ADDED Requirements

### Requirement: Search Entry Uses Reply Keyboard And Explicit Mode

Private chats SHALL show a persistent compact reply keyboard with `🔍 Поиск` and `ℹ️ О боте`. Pressing `🔍 Поиск` enters single-shot search mode (swapping the keyboard to `↩️ Отмена`) and sends cross-lingual usage examples plus remaining trial count for non-subscribers. `↩️ Отмена` exits search mode without spending a query. Plain text outside search mode MUST NOT run search or spend a query; the bot SHALL ask the user to press `🔍 Поиск`.

#### Scenario: User presses search button

- **GIVEN** a private chat with the default reply keyboard
- **WHEN** the user presses `🔍 Поиск`
- **THEN** the bot explains cross-lingual search by meaning with short examples, shows remaining queries for a non-subscriber, and offers `↩️ Отмена`

#### Scenario: User cancels search

- **GIVEN** a private chat waiting for a search query
- **WHEN** the user presses `↩️ Отмена`
- **THEN** search mode ends, no query is spent, and the default reply keyboard is restored

#### Scenario: Non-subscriber sends greeting outside search mode

- **GIVEN** a non-subscriber with 10 trial queries remaining, not in search mode
- **WHEN** the user sends «Привет»
- **THEN** no search runs, still 10 queries remain, and the bot asks the user to press `🔍 Поиск`

#### Scenario: Query sent after entering search mode

- **GIVEN** a private chat in search mode
- **WHEN** the user sends a query text
- **THEN** the bot runs the search, exits search mode, and restores the default reply keyboard

### Requirement: Results Come First With Inline Filters And Pagination

Bot search SHALL run immediately on query receipt (`All`, `All languages`, `All time`), returning 5 hits per page (max 20) with link previews disabled and no custom date bounds. Inline rows SHALL edit in place: source (`✅ Всё` · `✈️ Telegram` · `▶️ YouTube`), language (`✅ Все языки` · `🇷🇺 Русский` · `🇺🇸 Английский`), period (`🕒 7 дней` · `🗓 30 дней` · `✅ Всё время`), pagination if >5 hits (`⬅️ Назад` · `📄 X/Y` · `➡️ Дальше`), and `🔍 Новый поиск`.

#### Scenario: Default search runs with no wizard

- **GIVEN** a user in search mode
- **WHEN** they submit a query
- **THEN** the bot searches all sources, all languages, and all time, returning up to 5 results on page 1 without asking filter questions first

#### Scenario: Switching source updates results in place

- **GIVEN** a search result message showing all sources
- **WHEN** the user presses `▶️ YouTube`
- **THEN** the message is edited in place to show only YouTube results for the same query, language, and period, reset to page 1, with `✅ YouTube` marked active

#### Scenario: Switching language updates results in place

- **GIVEN** a search result message showing all languages
- **WHEN** the user presses `🇷🇺 Русский`
- **THEN** the message is edited in place to show only results from channels labelled `ru` for the same query, source, and period, reset to page 1, with `✅ Русский` marked active

#### Scenario: Switching period updates results in place

- **GIVEN** a search result message showing all time
- **WHEN** the user presses `🕒 7 дней`
- **THEN** the message is edited in place to show only results published within the last 7 days, reset to page 1, with `✅ 7 дней` marked active

#### Scenario: Pagination shows five results per page

- **GIVEN** a query with 14 matching results
- **WHEN** page 1 is shown and the user presses `➡️ Дальше`
- **THEN** page 1 displays items 1–5 with `📄 1/3`, and pressing `➡️ Дальше` edits the message to items 6–10 with `📄 2/3`

#### Scenario: Few results hide pagination

- **GIVEN** a query with 4 matching results
- **WHEN** the results are shown
- **THEN** no pagination row is shown

### Requirement: Result Presentation Hides Internals And Identifies Subtitle Hits

Each result SHALL show platform icon (`▶️` or `✈️`), channel, human Russian date (`18 дек`, with year for prior years), and link, with no raw similarity score or `UTC`. Subtitle-chunk hits MUST show the video title, timestamp (`⏱ 12:34`), a short fragment quote, and a timestamped link.

#### Scenario: Subtitle chunk match

- **GIVEN** a YouTube video whose best match is a subtitle chunk starting at 12:34
- **WHEN** the result is rendered in the bot
- **THEN** the item displays the video title, channel, Russian date, `⏱ 12:34`, a short excerpt of that subtitle fragment, and a link opening the video at 12:34
- **AND** no cosine score or `UTC` appears in the message

#### Scenario: Telegram post match

- **GIVEN** a Telegram post match published on 16 December 2026
- **WHEN** the result is rendered in the bot
- **THEN** the item displays `✈️`, channel, `16 дек`, a short excerpt of the post, and a link to the post

### Requirement: Bot Search Excludes Vacancy Channels

User-facing bot search — both `🔍 Поиск` and `🔎 Похожее` — SHALL exclude Telegram channels whose `kind` is `vacancies`. Other Telegram channel kinds and YouTube channels remain searchable.

#### Scenario: Vacancy channel would rank first

- **GIVEN** a Telegram channel with `kind = 'vacancies'` whose post is the closest vector to a query, and a non-vacancy post slightly below it
- **WHEN** the user searches in the bot
- **THEN** the vacancy post is not returned and the non-vacancy post is

#### Scenario: Same exclusion applies to similar-search

- **GIVEN** a vacancy post close to a radar alert video
- **WHEN** a subscriber presses `🔎 Похожее` under that alert
- **THEN** the vacancy post is not returned

### Requirement: Non-Subscribers Get Ten Lifetime Queries, Subscribers Are Unlimited

Non-subscribers SHALL get 10 lifetime queries (never reset); subscribers SHALL be unlimited with no counter. Only a new query yielding at least one hit SHALL spend 1 query: filter/page edits, 0 hits, and errors MUST NOT spend one. At 0/10, search SHALL be refused with `🙋 Хочу ранний доступ`.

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
- **THEN** the bot says nothing matched, suggests widening the period or changing source/language/phrasing, keeps the filter buttons, notes that the query was not spent, and still 9 queries remain

#### Scenario: Technical error spends nothing

- **GIVEN** a non-subscriber with 9 queries remaining
- **WHEN** a search fails unexpectedly
- **THEN** the bot asks to retry `🔍 Поиск` later, notes that the query was not spent, and still 9 queries remain

#### Scenario: Quota exhausted

- **GIVEN** a non-subscriber with 0 queries remaining
- **WHEN** they press `🔍 Поиск` (or `🔍 Новый поиск`)
- **THEN** no search runs and the bot states that the 10 free queries have ended, explains that unlimited search comes with the radar subscription, and shows the inline button `🙋 Хочу ранний доступ`

#### Scenario: Listed subscriber sees no quota

- **GIVEN** a listed subscriber who has run more than 10 searches
- **WHEN** they run another search
- **THEN** the search succeeds and no remaining-query counter is shown

### Requirement: Radar Alerts Offer One-Tap Similar Search

Pressing `🔎 Похожее` under a radar alert SHALL search semantically by that video's stored summary/subtitle representation (falling back to title and description), across `All` sources, `All languages`, and `All time`, excluding `vacancies` and the alert video itself, replying with the top 5 results (link previews disabled) while keeping `🔎 Похожее` on the alert.

#### Scenario: Radar video has summary or subtitles

- **GIVEN** a radar alert for a video with stored summary/subtitle vectors
- **WHEN** the subscriber presses `🔎 Похожее`
- **THEN** the bot searches using the video's summary/subtitle meaning representation (not title alone) across all sources, all languages, and all time, excludes the alert video itself and vacancy channels, and replies with up to 5 matching posts/videos

#### Scenario: Radar video lacks summary and subtitles

- **GIVEN** a radar alert for a video whose summary and subtitle tracks were unavailable
- **WHEN** the subscriber presses `🔎 Похожее`
- **THEN** the bot falls back to the video's title and description representation and returns up to 5 matches excluding the alert video itself and vacancy channels

#### Scenario: No similar items found

- **GIVEN** a radar alert with no other matching items
- **WHEN** the subscriber presses `🔎 Похожее`
- **THEN** the bot sends a short Russian message saying nothing similar was found right now and keeps the alert intact

### Requirement: External-Facing Bot Copy Follows Style Rules

All external-facing bot copy (About, Description, `/start`, `ℹ️ О боте`, prompts, results, empty/error/limit, and early-access replies) SHALL follow `AGENTS.md` `### Bot texts` — Russian, informal `ты`, no internal jargon or promo fluff, clear next step on limits/errors, buttons 1–3 words with leading emoji and no trailing punctuation. Target texts live in `proposal.md` (`Target Bot Copy`).

#### Scenario: No jargon or formal address leaks into bot messages

- **WHEN** any user views About, Description, `/start`, `ℹ️ О боте`, search prompts, result messages, or empty/error/quota messages
- **THEN** the text uses `ты`, names a clear next step on limits and errors, and contains no `вы`/`ваш`, cosine score, `UTC`, `embeddings`, `vectors`, `z-score`, or `chunks`
