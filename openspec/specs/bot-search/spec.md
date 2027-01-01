# bot-search Specification

## Purpose

Search for the readers of the Telegram bot: how a query is asked for in a private chat, what it may find and what is left out of it, how filters and pages answer without spending a second query, what a stranger may run and what the bot keeps in mind alone, and the similar posts and videos a radar alert leads to.

## Requirements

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

### Requirement: A Group Is Left Alone

In a group — the alert chat included — the bot SHALL answer none of the search's part: `🔍 Поиск`, `ℹ️ О боте`, `↩️ Отмена` and plain text send nothing, and no search mode is entered. What a group is answered for is `alert-delivery`'s alone.

#### Scenario: A group is left alone

- **GIVEN** the alert chat, or any group the bot is in
- **WHEN** someone sends `🔍 Поиск`, `ℹ️ О боте` or any other plain text there
- **THEN** no search runs, no search mode is entered, and nothing is sent

### Requirement: A Query Is A Topic Phrase

A query of fewer than two words — a word being a stretch of text holding a letter or a digit — SHALL be refused before any search runs: the bot asks for at least two words and shows an example, search mode stays, and nothing is spent.

#### Scenario: A greeting as a query

- **GIVEN** a non-subscriber with 10 queries remaining, in search mode
- **WHEN** they send «привет»
- **THEN** no search runs, the bot asks for at least two words and shows an example, still 10 queries remain, and search mode stays

#### Scenario: One word

- **GIVEN** a subscriber in search mode
- **WHEN** they send «Docker»
- **THEN** no search runs, and the bot asks for at least two words

#### Scenario: Two words

- **GIVEN** a private chat in search mode
- **WHEN** the user sends «Rust вместо C++»
- **THEN** the search runs

### Requirement: Results Come First With Inline Filters And Pagination

Bot search SHALL run at once (`All`, `All languages`, `All time`): 5 hits/page (max 20), no link previews or custom dates. Inline rows SHALL edit in place: source (`✅ Всё` · `✈️ Telegram` · `▶️ YouTube`), lang (`✅ Все языки` · `🇷🇺 Русский` · `🇺🇸 Английский`), period (`🕒 7 дней` · `🗓 30 дней` · `♾ Всё время`), >5 hits (`⬅️ Назад` · `📄 X/Y` · `➡️ Дальше`), and `🔍 Новый поиск`.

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
- **THEN** the message is edited in place to show only results published in the 7 days before the search, reset to page 1, with `✅ 7 дней` marked active

#### Scenario: The active choice alone carries the check mark

- **GIVEN** a search result message whose source is `▶️ YouTube`
- **WHEN** it is shown
- **THEN** `✅ YouTube` alone carries `✅`, and `Всё`, `Все языки` and `Всё время` carry `♾`

#### Scenario: Pagination shows five results per page

- **GIVEN** a query with 14 matching results
- **WHEN** page 1 is shown and the user presses `➡️ Дальше`
- **THEN** page 1 displays items 1–5 with `📄 1/3`, and pressing `➡️ Дальше` edits the message to items 6–10 with `📄 2/3`

#### Scenario: Few results hide pagination

- **GIVEN** a query with 4 matching results
- **WHEN** the results are shown
- **THEN** no pagination row is shown

### Requirement: Result Presentation Hides Internals And Identifies Subtitle Hits

Each result SHALL show platform icon (`▶️` or `✈️`), channel, human Russian date (`18 дек`, with year for prior years) by Moscow time, and link, with no raw similarity score or `UTC`. Subtitle-chunk hits MUST show the video title, timestamp (`⏱ 12:34`), a short fragment quote, and a timestamped link.

#### Scenario: Subtitle chunk match

- **GIVEN** a YouTube video whose best match is a subtitle chunk starting at 12:34
- **WHEN** the result is rendered in the bot
- **THEN** the item displays the video title, channel, Russian date, `⏱ 12:34`, a short excerpt of that subtitle fragment, and a link opening the video at 12:34
- **AND** no cosine score or `UTC` appears in the message

#### Scenario: Telegram post match

- **GIVEN** a Telegram post match published on 16 December 2026, Moscow time
- **WHEN** the result is rendered in the bot
- **THEN** the item displays `✈️`, channel, `16 дек`, a short excerpt of the post, and a link to the post

#### Scenario: A date is Moscow's

- **GIVEN** a post published at 23:30 UTC on 16 December 2026
- **WHEN** the result is rendered in the bot
- **THEN** its date reads `17 дек`, and `UTC` appears nowhere in the message

### Requirement: A Query Is Kept In Memory Alone

The text of a query SHALL NOT be written to the database: it lives in the bot's memory, tied to the message that carries its results. A press under a results message the bot no longer remembers — one sent before it was last started — SHALL be answered with a request to start a new search, and SHALL spend nothing.

#### Scenario: The bot restarts under a results message

- **GIVEN** a results message, and the bot started again since it was sent
- **WHEN** the user presses a filter or a page button under it
- **THEN** the bot asks them to start a new search, and no query is spent

#### Scenario: Nothing of a query reaches the database

- **WHEN** a non-subscriber has searched, changed a filter under the results and moved to a second page
- **THEN** no table the bot may write holds the query's text, while its count is one more

### Requirement: Bot Search Covers Only What A Stranger Can Open

User-facing bot search — both `🔍 Поиск` and `🔎 Похожее` — SHALL rank the Telegram posts of `seed` channels alone, and among them neither a vacancy feed's nor a channel's without a username, whose post links open for its members only. Other Telegram channel kinds and YouTube channels remain searchable.

#### Scenario: Vacancy channel would rank first

- **GIVEN** a `seed` channel with `kind = 'vacancies'` whose post is the closest vector to a query, and another seed's post slightly below it
- **WHEN** the user searches in the bot
- **THEN** the vacancy post is not returned and the other post is

#### Scenario: A rejected channel would rank first

- **GIVEN** a channel with `status = 'rejected'` whose post is the closest vector to a query, and a seed's post slightly below it
- **WHEN** the user searches in the bot
- **THEN** the rejected channel's post is not returned and the seed's is

#### Scenario: A channel without a username

- **GIVEN** the closest post to a query in a `seed` channel that has no username
- **WHEN** the user searches in the bot
- **THEN** that post is not returned

#### Scenario: Same exclusion applies to similar-search

- **GIVEN** a vacancy post and a rejected channel's post, both close to a radar alert video
- **WHEN** a subscriber presses `🔎 Похожее` under that alert
- **THEN** neither post is returned

### Requirement: A Caption Alone Is No Result

A Telegram post whose text, trimmed, is under 10 characters SHALL not be a result of `🔍 Поиск` or `🔎 Похожее`, however close it ranks. The ranking SHALL go on past it to the next post, and a page SHALL be filled as if it were not there.

#### Scenario: A caption would rank first

- **GIVEN** the closest post to a query with the text «.», and another post slightly below it
- **WHEN** the user searches in the bot
- **THEN** «.» is not returned and the other post comes first

#### Scenario: The edge of ten characters

- **GIVEN** two posts close to a query, one of 9 characters and one of 10
- **WHEN** the user searches in the bot
- **THEN** the first is not returned and the second is

#### Scenario: A page is filled without it

- **GIVEN** a query with 6 matching results, the second of them a post of «ок»
- **WHEN** page 1 is shown
- **THEN** it shows the other five

#### Scenario: A caption under a similar search

- **GIVEN** a post of «ок» close to a radar alert video
- **WHEN** a subscriber presses `🔎 Похожее` under that alert
- **THEN** it is not returned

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

### Requirement: Radar Alerts Offer One-Tap Similar Search

Pressing `🔎 Похожее` under a radar alert SHALL rank the corpus against the alert video as `youtube-radar` represents it in a comparison — its stored summary blended with its title and description, the title and description alone where no summary is stored — with no model run, across `All` sources, `All languages`, and `All time`. It SHALL leave the video itself out and reply with the top 5 results, link previews disabled and no filter rows, keeping `🔎 Похожее` on the alert.

#### Scenario: Radar video has a summary

- **GIVEN** a radar alert for a video with a stored summary
- **WHEN** the subscriber presses `🔎 Похожее`
- **THEN** the corpus is ranked against the video's summary blended with its title and description, across all sources, languages and time, the video itself left out
- **AND** up to 5 results are replied in the subscriber's chat with no filter rows

#### Scenario: Radar video lacks a summary

- **GIVEN** a radar alert for a video with no stored summary
- **WHEN** the subscriber presses `🔎 Похожее`
- **THEN** the corpus is ranked against the video's title and description alone, and up to 5 results are replied, the video itself left out

#### Scenario: No similar items found

- **GIVEN** a radar alert with no other matching items
- **WHEN** the subscriber presses `🔎 Похожее`
- **THEN** the bot sends a short Russian message saying nothing similar was found right now and keeps the alert intact

### Requirement: External-Facing Bot Copy Follows Style Rules

All external-facing bot copy (About, Description, `/start`, `ℹ️ О боте`, toggle replies, prompts, results, empty/error/limit, subscription notices, and request replies) SHALL follow `AGENTS.md` `### Bot texts` — Russian, informal `ты`, no internal jargon or promo fluff, clear next step on limits/errors, buttons 1–3 words with leading emoji and no trailing punctuation. Target texts for the updated copy live in `add-hot-topics-toggle-and-copy`'s `proposal.md` (`Target Bot Copy`).

#### Scenario: No jargon or formal address leaks into bot messages

- **WHEN** any user views About, Description, `/start`, `ℹ️ О боте`, toggle replies, search prompts, result messages, or empty/error/quota/subscription messages
- **THEN** the text addresses the reader as `ты`, names a clear next step on limits and errors, and contains no formal address — `вы`, `вас`, `вам`, `ваш` and their forms as whole words — and no cosine score, `UTC`, `embeddings`, `vectors`, `z-score`, or `chunks`

### Requirement: A Search Finds Words Too

Bot search SHALL rank each list by meaning and by words together. The query's words SHALL be made into lexemes by PostgreSQL's text search, a word held by more than one row in five hundred of its kind left out, and a row ranked by the words it holds — the more, and the rarer, first; each list SHALL be fused by rank with its ranking by meaning. Where no word is left, the ranking SHALL be by meaning alone.

#### Scenario: A specific word is not drowned

- **GIVEN** a query of a common topic and one specific word
- **AND** texts holding the word that rank far below the first page by meaning
- **WHEN** the query is searched
- **THEN** a text holding the word is among the results of the first page

#### Scenario: Another form of the word

- **GIVEN** a text holding the query's word in another form — another number or case of the same stem
- **WHEN** the query is searched
- **THEN** the text is found by it

#### Scenario: A query of common words alone

- **GIVEN** a query whose every word is held by more than one row in five hundred of its kind
- **WHEN** the query is searched
- **THEN** the results are those of the ranking by meaning alone

#### Scenario: More words first

- **GIVEN** one text holding both of the query's words and one holding the rarer of them alone
- **WHEN** the query is searched
- **THEN** the text holding both ranks above the other by words

#### Scenario: A filter narrows the words as the meaning

- **GIVEN** a text holding the query's word published outside the chosen period, or by a channel of another language
- **WHEN** the list is shown
- **THEN** the text is not in it

### Requirement: A Search's Words Are The Stored Texts'

The words SHALL be searched in a post's text, in a video's title and description, in its summary with the Russian text beside it, and in its subtitle track as one text — its first million characters where it is longer — among the texts the search may list. `🔎 Похожее` SHALL rank by meaning alone.

#### Scenario: A word said in the subtitles

- **GIVEN** a video whose title and description do not hold the query's word and whose subtitles do
- **WHEN** the query is searched
- **THEN** the video is among the results, with the moment and the fragment its ranking by meaning gives

#### Scenario: The stranger's exclusions hold for words

- **GIVEN** a post holding the query's word in a vacancy feed, in a channel without a username, or under ten characters
- **WHEN** the query is searched
- **THEN** the post is not a result

#### Scenario: A track longer than a million characters

- **GIVEN** a track holding the query's word only after its millionth character
- **WHEN** the query is searched
- **THEN** the video is not found by that word

#### Scenario: Similar search brings no words

- **WHEN** `🔎 Похожее` ranks a radar alert's video
- **THEN** its list is by meaning alone

### Requirement: A Search Balances The Languages By Translation

The bot's search SHALL ask the configured language model to translate a query into the other language, keep the translation in memory alone, and rank each language's channels by the query written in their language. `Все языки` SHALL fuse the two lists by rank; a language filter SHALL rank by that language's phrasing. Where no translation came in time, the list SHALL be the query's own, as without one. The console's search and `🔎 Похожее` SHALL translate nothing.

#### Scenario: A Russian query finds English texts

- **GIVEN** a Russian query and a translation of it
- **AND** English channels' texts on the topic, which the query as written ranks below the first page
- **WHEN** the query is searched with `Все языки`
- **THEN** English texts are among the first page

#### Scenario: Both languages, one list

- **GIVEN** one topic asked in Russian and in English, each with its translation
- **WHEN** both are searched with `Все языки`
- **THEN** the two lists hold the same rows

#### Scenario: The other language's filter

- **GIVEN** a Russian query and its English translation
- **WHEN** `🇺🇸 Английский` is chosen
- **THEN** the list is ranked by the translation

#### Scenario: The query's own language's filter

- **GIVEN** a Russian query and its English translation
- **WHEN** `🇷🇺 Русский` is chosen
- **THEN** the list is ranked by the query as written

#### Scenario: Each language's words are its own

- **GIVEN** a translation holding a specific word that the query does not
- **AND** English texts holding that word
- **WHEN** the Russian query is searched with `🇺🇸 Английский`
- **THEN** those texts are found by it

#### Scenario: No translation in time

- **GIVEN** the model refusing, failing, or answering slower than its wait
- **WHEN** a query is searched
- **THEN** the lists are those of a search without a translation, and the search is answered

#### Scenario: No key, no translation

- **GIVEN** no translation key configured
- **WHEN** a query is searched
- **THEN** nothing is sent to any model, and the lists are those of a search without a translation

#### Scenario: The translation is kept in memory alone

- **WHEN** a query is translated
- **THEN** no table the bot may write holds the query or its translation
- **AND** the same query asked again within the hour is not sent again

#### Scenario: After a failure the model is left alone

- **GIVEN** a translation that failed within the last minute
- **WHEN** another query is searched
- **THEN** nothing is sent, and the list is the query's own
