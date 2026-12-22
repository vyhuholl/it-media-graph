# Spec Delta

## MODIFIED Requirements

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
