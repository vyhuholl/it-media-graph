# Spec Delta

## ADDED Requirements

### Requirement: A Search Takes The Channels' Language

`itgraph search` SHALL take the language of the channels to look in — English, Russian or every channel's — and given one rank only the texts of the channels of that language: a post by its channel's language, a video by its channel's, by whichever of the video's vectors it is found. Given `all` or nothing it SHALL rank every text. The language SHALL go with the sources and the days.

#### Scenario: English channels alone

- **GIVEN** posts of Telegram channels labelled `en` and of ones labelled `ru` that would each rank, and videos of YouTube channels labelled `en` and `ru` that would each rank
- **WHEN** a query is searched with `--lang en`
- **THEN** the posts of the `en` channels and the videos of the `en` channels are ranked, and none of the others

#### Scenario: Russian channels alone

- **GIVEN** posts of Telegram channels labelled `en` and of ones labelled `ru` that would each rank, and videos of YouTube channels labelled `en` and `ru` that would each rank
- **WHEN** a query is searched with `--lang ru`
- **THEN** the posts of the `ru` channels and the videos of the `ru` channels are ranked, and none of the others

#### Scenario: A video outside the language

- **GIVEN** a video of a channel labelled `other`, whose title and description, summary, Russian text and a chunk of its subtitles would each rank above the last place printed
- **WHEN** YouTube is searched with `--lang en`
- **THEN** the video is not listed

#### Scenario: A channel of no language

- **GIVEN** a video of a YouTube channel with no label, and a post of a Telegram channel with none, each with a vector that would rank
- **WHEN** a query is searched with `--lang en`, and with `--lang ru`
- **THEN** neither is ranked

#### Scenario: One source

- **GIVEN** posts of Telegram channels labelled `en` and videos of YouTube channels labelled `en` that would each rank
- **WHEN** a query is searched with `--lang en` and Telegram as its source
- **THEN** the posts are ranked, and no video is

#### Scenario: With the days

- **GIVEN** posts of channels labelled `en` published today and eight days ago, and posts of channels labelled `ru` published today
- **WHEN** a query is searched with `--lang en --days 7`
- **THEN** the `en` channels' posts of the eight days are ranked, and neither their older posts nor the `ru` channels' are

#### Scenario: Nothing in the language

- **GIVEN** no embedded text of a channel of a language, beside embedded texts of channels of the other
- **WHEN** a query is searched with the language
- **THEN** the command says that nothing is embedded in it and exits cleanly

#### Scenario: Nothing in the language within the days

- **GIVEN** posts of channels labelled `en` published nine days ago, and none since
- **WHEN** a query is searched with `--lang en --days 7`
- **THEN** the command says that nothing is embedded in English within the days and exits cleanly

#### Scenario: Every channel's

- **GIVEN** texts of channels of every language that would rank
- **WHEN** a query is searched with `--lang all`, and one without `--lang`
- **THEN** every text is ranked, as it was before this change

### Requirement: The Embedding Job Labels The Channels

At the start of each run, before anything is embedded, `itgraph embed` SHALL work out every Telegram channel's language from its stored texts, as the channel inventory says — a run with nothing to embed as much as any other. `embed --fetch` SHALL NOT set a language.

#### Scenario: A channel's texts have arrived

- **GIVEN** a channel with no language whose texts were collected since the last run, beside channels labelled by the last run
- **WHEN** the embedding job runs
- **THEN** the channel has the language its texts give it, and each of the others has what its texts give it now

#### Scenario: Nothing to embed

- **GIVEN** nothing due to be embedded
- **WHEN** the embedding job runs
- **THEN** every channel's language is worked out all the same, and no vector is written

#### Scenario: One video by hand

- **GIVEN** a channel whose stored texts would give it another language than it has
- **WHEN** `embed --fetch` runs
- **THEN** the channel's language is as it was
