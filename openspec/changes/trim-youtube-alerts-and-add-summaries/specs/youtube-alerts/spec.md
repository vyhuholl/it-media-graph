# Spec Delta

## ADDED Requirements

### Requirement: An Alert Copies Nothing Of What It Shows

A YouTube alert SHALL hold no title, channel name, description, count or summary of its video. What its message shows SHALL be read at the moment of sending — from the stored data of the video and its channel, and from the video's stored summary — whatever their age.

#### Scenario: The alert's row

- **WHEN** a YouTube alert is stored
- **THEN** it holds ids, moments, its kind, band, score and delivery state, and no title, name, description, count or summary

#### Scenario: An old channel payload still names the channel

- **GIVEN** an alert whose channel's stored data was fetched 31 days ago
- **WHEN** it is sent
- **THEN** the message names the channel

#### Scenario: A channel with no stored payload

- **GIVEN** an alert whose channel has no stored data
- **WHEN** it is sent
- **THEN** the message names no channel, and is otherwise complete

#### Scenario: An old video payload is shown

- **GIVEN** an alert whose video's stored data was fetched 31 days ago
- **WHEN** the bot looks for work
- **THEN** the message about it is sent, with the video's title

### Requirement: A YouTube Alert Says What Went Unusual And Links The Video

Every YouTube alert, sent alone or as an entry of a digest, SHALL open with its signal and how far past the usual the video went — for comments, the count of the reading it was scored on and about what the channel's videos usually have at that age. It SHALL then name the video by its title and channel with its age, and link to the video on YouTube. It SHALL show no other count and no time of a reading or of a score.

#### Scenario: An alert sent alone

- **WHEN** a YouTube views alert is sent
- **THEN** the message is three lines: «👁 Просмотры» and how far past the usual with its z, the video's title and channel with how long ago the video was published, and the link to it on YouTube
- **AND** it carries no count, no time and no header

#### Scenario: Each entry of a digest

- **GIVEN** a digest of three YouTube alerts
- **WHEN** it is sent
- **THEN** each of the three entries carries the link to its own video
- **AND** none relies on a line given once for the whole digest

#### Scenario: A broadcast's age

- **GIVEN** a video of a broadcast that started two hours after it was published
- **WHEN** its alert is sent
- **THEN** its age is counted from the broadcast's start

#### Scenario: A comment alert states the count

- **GIVEN** a YouTube alert raised on comments
- **WHEN** it is sent
- **THEN** the message opens with comments, the count of the reading it was scored on, and about how many the channel's videos usually have at that age

#### Scenario: Views and likes name the signal alone

- **GIVEN** alerts raised on views and on likes
- **WHEN** they are sent
- **THEN** each opens with its signal and how far past the usual, in the words a Telegram alert uses

#### Scenario: The head of folded alerts

- **GIVEN** a YouTube alert with two alerts about other videos of the same channel folded into it
- **WHEN** it is sent
- **THEN** after its link the message states that two more videos of the channel were elevated with it

### Requirement: An Alert Carries The Video's Summary Where One Is Stored

Where the video has a summary stored at the moment an alert is sent, alone or as an entry of a digest, the message SHALL quote it between the video and the link: after «📝», in italics, whole where it is short and cut with «…» where it is long. Where none is stored the message SHALL be the alert alone. No summary SHALL be sent after an alert, and no entry of a daily summary SHALL carry one.

#### Scenario: A video with a summary

- **GIVEN** an alert about a video with a stored summary
- **WHEN** it is sent
- **THEN** between the video and the link the message carries «📝» and the summary's text in italics

#### Scenario: A summary made while the alert waited

- **GIVEN** an alert raised while its video had no summary, and a summary of the video stored before the alert is sent
- **WHEN** it is sent
- **THEN** the message carries that summary

#### Scenario: No summary yet

- **GIVEN** an alert about a video with no stored summary
- **WHEN** it is sent
- **THEN** the message is the signal, the video and the link, and no line of a summary

#### Scenario: Nothing follows later

- **GIVEN** an alert sent while its video had no summary
- **WHEN** a summary of the video is stored afterwards
- **THEN** no message about it is sent

#### Scenario: One past the bound

- **GIVEN** an alert about a video whose stored summary is longer than the bound
- **WHEN** it is sent
- **THEN** the message quotes the beginning of the summary, cut with «…», and carries the link

#### Scenario: A summary with markup characters

- **GIVEN** an alert about a video whose stored summary holds `<` and `&`
- **WHEN** it is sent
- **THEN** the message shows them as they are written, and its italics are closed

#### Scenario: A Russian video summarized in English

- **GIVEN** an alert about a video of a channel labelled `ru`, whose stored summary was made from an English track
- **WHEN** it is sent to the Russian topic
- **THEN** the message carries that summary

#### Scenario: An entry of a daily summary

- **GIVEN** an alert about a video with a stored summary, delivered directly
- **WHEN** the topic's daily summary is sent
- **THEN** its entry carries the signal, the video with its channel and the link, and no summary

## REMOVED Requirements

### Requirement: An Alert Copies Nothing YouTube Said

**Reason**: Its scenario "Counts are the newest stored" described counts an alert showed with their time, and an alert shows no counts now. What else it said stands under `An Alert Copies Nothing Of What It Shows`.

**Migration**: `An Alert Copies Nothing Of What It Shows` above.

### Requirement: A YouTube Alert Names Its Source And Dates What It Shows

**Reason**: An alert no longer shows YouTube's counts with the time they were read, nor the time of its score, and names YouTube by its link alone. The block is replaced whole because a MODIFIED one may not drop the scenarios that promised the counts.

**Migration**: `A YouTube Alert Says What Went Unusual And Links The Video` above, which keeps the scenarios that still hold.
