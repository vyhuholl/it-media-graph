# Spec Delta

## ADDED Requirements

### Requirement: A Russian Text Is Asked For Beside An English Summary

Where a video is summarized from its English track, the same request SHALL also ask for a text in Russian that says the same: connected sentences of at most `youtube_summaries_max_words` words, written after the English summary and separated from it by a line holding a divider alone. A summary made from a Russian track SHALL be asked for as before and SHALL have no Russian text beside it.

#### Scenario: What the request asks of an English track

- **WHEN** a video's English track is sent
- **THEN** the request asks for the summary in English and, after a line holding the divider alone, a text in Russian that says the same, each of at most 120 words

#### Scenario: A Russian track

- **WHEN** a video's Russian track is sent
- **THEN** the request asks for the summary in Russian alone, and for no second text

### Requirement: An Answer Is Split And Its Russian Part Cannot Refuse The Video

An answer SHALL be split at its divider lines: its first part is the English summary, read as every answer was before, and its second the Russian text, stored beside it. An answer with no divider SHALL be stored as the English summary alone. A Russian text longer than three times the word limit SHALL NOT be stored and SHALL NOT refuse the video. A summary made again SHALL be replaced whole, its Russian text with it.

#### Scenario: Two texts

- **GIVEN** an answer holding an English summary, a line with the divider alone and a text in Russian
- **WHEN** it arrives
- **THEN** the English summary is stored with the Russian text beside it

#### Scenario: No divider

- **GIVEN** an answer holding an English summary and no divider
- **WHEN** it arrives
- **THEN** it is stored as the summary, with no Russian text beside it, and the video is not refused

#### Scenario: A Russian text too long

- **GIVEN** an answer whose Russian text is 400 words, and the limit 120
- **WHEN** it arrives
- **THEN** the English summary is stored, no Russian text is beside it, and the video is not refused

#### Scenario: An English summary too long

- **GIVEN** an answer whose English summary is 400 words beside a text in Russian, and the limit 120
- **WHEN** it arrives
- **THEN** nothing is stored, and the video is refused with the answer's length as the reason

#### Scenario: Made again

- **GIVEN** a video whose stored summary has a Russian text beside it, and its track replaced
- **WHEN** it is summarized again from an answer with no divider
- **THEN** no Russian text remains beside the new summary

### Requirement: A Run Says How Many Videos It Stored In English Alone

A run SHALL count the videos it summarized from an English track by an answer that gave no Russian text, and its line SHALL say how many where there are any. A summary made from a Russian track is not one of them.

#### Scenario: The run's line

- **GIVEN** a run that stored three videos from English tracks, one of them by an answer with no divider
- **WHEN** it ends
- **THEN** its line says that one video was stored in English alone

#### Scenario: None

- **GIVEN** a run that stored no video in English alone
- **WHEN** it ends
- **THEN** its line says nothing of it

#### Scenario: A Russian track

- **GIVEN** a run that stored a video by its Russian track and nothing else
- **WHEN** it ends
- **THEN** its line says nothing of it

## MODIFIED Requirements

### Requirement: A Video's Summary Is Read Back By Link

Given a YouTube link or a video id, `itgraph yt summarize` SHALL print what is stored of that video — its summary, the Russian text stored beside it where there is one, the track it was made from and when that was read, the model that wrote it, its tokens and when — or say that none is stored, or that the video was refused and why. It SHALL reach nothing beyond the database.

#### Scenario: A summarized video

- **GIVEN** a video with a stored summary
- **WHEN** `itgraph yt summarize <id>` is run
- **THEN** the summary is printed with its track, the model and the moment

#### Scenario: A Russian text beside it

- **GIVEN** a video with a stored summary and a Russian text beside it
- **WHEN** `itgraph yt summarize <id>` is run
- **THEN** the Russian text is printed after the summary

#### Scenario: One refused

- **GIVEN** a video recorded as refused
- **WHEN** `itgraph yt summarize <id>` is run
- **THEN** it says the video was refused, and the reason

#### Scenario: Never summarized

- **GIVEN** a video with a stored track that was never summarized
- **WHEN** `itgraph yt summarize <id>` is run
- **THEN** it says that no summary is stored
