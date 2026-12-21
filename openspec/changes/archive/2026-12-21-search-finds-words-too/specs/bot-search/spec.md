# Spec Delta

## ADDED Requirements

### Requirement: A Search Finds Words Too

Bot search SHALL rank each list by meaning and by words together. The query's words SHALL be made into lexemes by PostgreSQL's text search, a word held by more than one row in fifty of its kind left out, and a row ranked by the words it holds — the more, and the rarer, first; each list SHALL be fused by rank with its ranking by meaning. Where no word is left, the ranking SHALL be by meaning alone.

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

- **GIVEN** a query whose every word is held by more than one row in fifty of its kind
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

## MODIFIED Requirements

### Requirement: Search Entry Uses Reply Keyboard And Explicit Mode

Private chats SHALL show a persistent compact reply keyboard with `🔍 Поиск` and `ℹ️ О боте`. Pressing `🔍 Поиск` enters single-shot search mode (swapping the keyboard to `↩️ Отмена`) and sends cross-lingual usage examples plus remaining trial count for non-subscribers. `↩️ Отмена` exits search mode without spending a query. Plain text outside search mode MUST NOT run search or spend a query; the bot SHALL ask the user to press `🔍 Поиск`.

#### Scenario: User presses search button

- **GIVEN** a private chat with the default reply keyboard
- **WHEN** the user presses `🔍 Поиск`
- **THEN** the bot explains that it searches by meaning and by words — a tool's or a technology's name in a query is found by it too — with short cross-lingual examples, shows remaining queries for a non-subscriber, and offers `↩️ Отмена`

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
