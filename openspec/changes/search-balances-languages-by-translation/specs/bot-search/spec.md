# Spec Delta

## ADDED Requirements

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
