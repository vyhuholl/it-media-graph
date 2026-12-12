# Spec Delta

## ADDED Requirements

### Requirement: An Alert Carries The Chapter List Of Its Video's Description

Where a video's stored description lists chapters — three or more consecutive lines that open with a timestamp — an alert about it, sent alone or in a digest, SHALL carry the list after its link to the video: under «🕐 Таймкоды», a timestamp and its chapter's title to a line, the timestamp a link to that moment. The list SHALL be carried whatever its first timestamp, and no entry of a daily summary SHALL carry it.

#### Scenario: A video that lists chapters

- **GIVEN** an alert about a video whose stored description lists five chapters, one to a line
- **WHEN** it is sent
- **THEN** after the link the message carries «🕐 Таймкоды» and five lines: each timestamp as its author wrote it, a link to that moment of the video, and its chapter's title

#### Scenario: No list

- **GIVEN** an alert about a video whose description opens two consecutive lines with a timestamp and holds a third inside a line
- **WHEN** it is sent
- **THEN** the message carries no «🕐 Таймкоды» and none of the description's timestamps

#### Scenario: A list and another time elsewhere

- **GIVEN** an alert about a video whose description lists five chapters and, after a paragraph of its own, opens another line with a time
- **WHEN** it is sent
- **THEN** the message carries the five chapters and not the other time

#### Scenario: A list that starts past zero

- **GIVEN** an alert about a video whose description lists chapters from 2:31
- **WHEN** it is sent
- **THEN** the message carries the list from its first timestamp

#### Scenario: The forms a list takes

- **GIVEN** chapter lines written `[0:00] Intro`, `00:00 - A guest`, `1:16:05 A topic` and `00:00:00 — An outro`
- **WHEN** the alert is sent
- **THEN** each timestamp is linked to its moment in the video and shown without its bracket, and each title carries neither the bracket nor the dash

#### Scenario: A chapter without a title

- **GIVEN** a chapter line that is a timestamp alone
- **WHEN** the alert is sent
- **THEN** its line is that timestamp, linked, and nothing else

#### Scenario: Each entry of a digest

- **GIVEN** a digest of two alerts, each about a video whose description lists chapters
- **WHEN** it is sent
- **THEN** each entry carries its own list after its own link
- **AND** every timestamp links the video of the entry it is in

#### Scenario: Chapters and a summary

- **GIVEN** an alert about a video with a stored summary and a chapter list
- **WHEN** it is sent
- **THEN** the message carries the summary between the video and the link, and the list after the link

#### Scenario: Chapters and a fold

- **GIVEN** an alert about a video that lists chapters, with two alerts about other videos of the channel folded into it
- **WHEN** it is sent
- **THEN** the message carries the list after the link, and states the fold after the list

#### Scenario: A title with markup characters

- **GIVEN** a chapter whose title holds `<` and `&`
- **WHEN** the alert is sent
- **THEN** the line shows them as they are written, and its link is whole

#### Scenario: A list added after the message was sent

- **GIVEN** an alert sent on its own while its video's description listed no chapters, its description listing chapters since, and a summary of the video stored since as well
- **WHEN** the summary is written into the message
- **THEN** the message carries the chapters too

#### Scenario: An entry of a daily summary

- **GIVEN** an alert about a video that lists chapters, delivered directly
- **WHEN** the topic's daily summary is sent
- **THEN** its entry carries the signal, the video with its channel and the link, and no chapter

### Requirement: A Chapter List Is Cut At Thirty Lines Or A Thousand Characters

An alert's chapter list SHALL be cut at thirty lines and at a thousand characters, a chapter's title at eighty — a thousand as the reader sees the list, its links' markup not counted. What is cut SHALL be the end of the list, and the list's last line SHALL say how many chapters are left out. Where the rest of the message leaves less room, the list SHALL be cut to that room, the last line counting those chapters too.

#### Scenario: Past the bound of lines

- **GIVEN** an alert about a video whose description lists sixty-one chapters
- **WHEN** it is sent
- **THEN** the message carries the first thirty, and a last line saying that thirty-one more are in the description

#### Scenario: Past the bound of length

- **GIVEN** an alert about a video whose description lists twenty chapters longer together than a thousand characters
- **WHEN** it is sent
- **THEN** the message carries as many as fit within the bound, and a last line saying how many are left out

#### Scenario: A long title

- **GIVEN** a chapter whose title is longer than eighty characters
- **WHEN** the alert is sent
- **THEN** its line carries the beginning of the title, cut with «…»

#### Scenario: A list and a long summary

- **GIVEN** an alert about a video with a stored summary at its bound, a chapter list at thirty lines and a note on folded videos
- **WHEN** it is sent
- **THEN** the message carries as many of the list's lines as the room leaves it, after its link and before the note, its last line counting every chapter left out, and the whole message within one alert's bound
