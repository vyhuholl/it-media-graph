# youtube-alerts Specification

## Purpose
The YouTube alert queue: what a YouTube alert names and how long it lives, where it is sent according to its channel's language, and what its message says.

## Requirements

### Requirement: YouTube Alerts Have A Queue Of Their Own

The system SHALL keep YouTube alerts apart from Telegram's. A YouTube alert SHALL name a tracked video, the reading it was scored on, its kind — views, likes or comments — the band it crossed and the score that crossed it. At most one alert SHALL exist per kind, video and band, enforced by the schema.

#### Scenario: A video crossing a band raises one alert

- **GIVEN** a tracked video with a reading that crossed a band on views
- **WHEN** an alert is raised for it
- **THEN** one YouTube alert names that video, that reading, the kind views, the band and the score

#### Scenario: Raising again writes nothing

- **GIVEN** a YouTube alert for a video, a kind and a band
- **WHEN** the same alert is raised again
- **THEN** no second alert is recorded and the first is unchanged

#### Scenario: An alert names a reading that exists

- **WHEN** a YouTube alert is raised naming a reading that is not stored
- **THEN** the database refuses it

#### Scenario: Telegram's queue is untouched

- **WHEN** a YouTube alert is raised
- **THEN** nothing is written to Telegram's alerts

### Requirement: An Alert Goes With Its Video's Data

A YouTube alert SHALL be removed when the reading it was scored on is removed, and so whenever its video's data is removed, when YouTube stops returning the video. An alert folded into another SHALL be removed with its head. No other clock SHALL keep or remove an alert.

#### Scenario: The video is gone from YouTube

- **GIVEN** a YouTube alert about a tracked video
- **WHEN** a request for the video is answered without it
- **THEN** the video's data and the alert are removed together

#### Scenario: A head takes its folds

- **GIVEN** a YouTube alert with two alerts folded into it
- **WHEN** the head is removed with its video
- **THEN** the two folded alerts are removed as well

### Requirement: Alerts Are Routed By The Channel's Language When Sent

The system SHALL send a YouTube alert to the topic of its channel's language as labelled at the moment of sending, English or Russian, and SHALL record which. An alert in a summary SHALL be routed when the summary is sent. An alert whose channel is no longer in scope SHALL still be delivered.

#### Scenario: English

- **GIVEN** an alert about a video of a channel labelled `en`
- **WHEN** it is sent
- **THEN** it goes to the YouTube chat's English topic, and the alert records `en`

#### Scenario: Russian

- **GIVEN** an alert about a video of a channel labelled `ru`
- **WHEN** it is sent
- **THEN** it goes to the YouTube chat's Russian topic, and the alert records `ru`

#### Scenario: Relabelled while waiting

- **GIVEN** an alert raised while its channel was labelled `en`, held for a summary
- **WHEN** the channel is relabelled `ru` and the Russian topic's summary is sent
- **THEN** the alert is in the Russian topic's summary and not in the English one's

#### Scenario: A channel out of scope since

- **GIVEN** an alert about a video of a channel rejected after the alert was raised
- **WHEN** the bot looks for work
- **THEN** the alert is delivered to the topic of the channel's language

### Requirement: Channels In Other Languages Get No Alert

An alert whose channel is labelled `other` at the moment of sending, or has no language to route by, SHALL NOT be sent. It SHALL be closed as excluded, and counted apart from alerts delivered and alerts undelivered.

#### Scenario: Relabelled to another language

- **GIVEN** an undelivered alert about a video of a channel relabelled `other`
- **WHEN** the bot looks for work
- **THEN** no message is sent about it
- **AND** it is recorded as excluded and is no longer outstanding

#### Scenario: A video whose channel is not in the inventory

- **GIVEN** an undelivered alert about a video YouTube now attributes to a channel with no record
- **WHEN** the bot looks for work
- **THEN** no message is sent about it, and it is recorded as excluded

#### Scenario: Excluded is reported

- **GIVEN** an alert closed as excluded
- **WHEN** the operator asks for status in the YouTube chat
- **THEN** the reply counts it as excluded, not as delivered or undelivered

### Requirement: A Topic That Cannot Be Reached Fails The Send

A send that Telegram refuses for a YouTube topic SHALL count as a failed attempt on the alert and be tried again, and the alert SHALL NOT be sent to any other chat or topic.

#### Scenario: A deleted topic

- **GIVEN** the English topic deleted in Telegram
- **WHEN** an alert routed to it is sent
- **THEN** the send fails and is recorded against the alert
- **AND** no message about it reaches the Russian topic, the Telegram topic or General

#### Scenario: Reported once it keeps failing

- **GIVEN** an alert whose send has failed as often as the failure report counts
- **WHEN** the shared monitoring scrapes
- **THEN** the failing alerts of the YouTube platform are counted

### Requirement: Each Topic Closes Its Day In A Summary

Each topic SHALL receive, once per day as its quiet window begins, a summary of the alerts sent directly to that topic's route in the day just ended (from the quiet window's end to the next start), silent if none was sent, counting towards no cap and recorded in the database as sent.

#### Scenario: Only the topic's own route

- **GIVEN** a day in which English received three alerts directly and Russian one
- **WHEN** the topics' summaries are sent
- **THEN** the English topic's summary holds three entries and the Russian topic's one

### Requirement: A Topic's Daily Summary Lists Videos By Publication Time

Each entry of a topic's daily summary SHALL be one alert ordered by the video's publication time, carrying the alert's headline, the video and its channel with the video's clock time, and the link to the video. The message SHALL name the day it covers, show no link preview, and go in parts within the message limit.

#### Scenario: An entry names the video and its channel

- **GIVEN** a views alert of a video published at 14:33, scored z 4.2, delivered directly
- **WHEN** the topic's summary is sent
- **THEN** its entry is the signal with its magnitude and score, the video's title with its channel and 14:33, and the link to the video — and no counts, no age, no folding note

#### Scenario: A comment entry

- **GIVEN** a comment alert of 41 comments where the channel's videos usually have about 5, delivered directly
- **WHEN** the topic's summary is sent
- **THEN** its entry states the count and the usual, beside the score

#### Scenario: No preview

- **WHEN** a topic's daily summary is sent
- **THEN** the message shows no preview of the videos it links

### Requirement: YouTube Delivery Needs The Chat And Its Topics

YouTube alerts SHALL be sent only when the one alert chat and its English, Russian and Telegram topics are all configured, and settings naming only some of them SHALL be refused when they load. With none configured, no YouTube alert SHALL be sent; one raised then SHALL stay undelivered and be reported as such.

#### Scenario: A topic missing beside the chat

- **GIVEN** the alert chat configured, and its Russian topic not
- **WHEN** settings load
- **THEN** loading fails naming the missing setting

#### Scenario: Nothing configured

- **GIVEN** no alert chat or topic configured, and an undelivered YouTube alert
- **WHEN** the bot looks for work
- **THEN** nothing is sent about it, and it is counted as undelivered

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

Where the video has a summary stored at the moment an alert is sent, alone or as an entry of a digest, the message SHALL quote it between the video and the link: after «📝», in italics, whole where it is short and cut with «…» where it is long, in the Russian topic its Russian text where one is stored. Where none is stored the message SHALL be the alert alone when it is sent. No summary SHALL be sent after an alert, and no entry of a daily summary SHALL carry one.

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

- **GIVEN** an alert about a video of a channel labelled `ru`, whose stored summary was made from an English track and has no Russian text beside it
- **WHEN** it is sent to the Russian topic
- **THEN** the message carries that summary

#### Scenario: A Russian text beside the summary

- **GIVEN** an alert about a video whose stored summary has a Russian text beside it
- **WHEN** it is sent to the Russian topic
- **THEN** the message carries the Russian text in italics after «📝», and not the English summary

#### Scenario: The same summary to the English topic

- **GIVEN** an alert about a video whose stored summary has a Russian text beside it
- **WHEN** it is sent to the English topic
- **THEN** the message carries the English summary

#### Scenario: An entry of a daily summary

- **GIVEN** an alert about a video with a stored summary, delivered directly
- **WHEN** the topic's daily summary is sent
- **THEN** its entry carries the signal, the video with its channel and the link, and no summary

### Requirement: A Summary Stored Later Is Written Into An Alert Sent On Its Own

Where a summary of the video is stored after an alert about it was sent on its own without one, the alert's message SHALL be edited to carry it: between the video and the link, as an alert sent with a summary carries it. It SHALL be done whatever the hour and whatever the age of the message, for an alert sent before this change as for a later one. The edit SHALL send no message and SHALL count towards no cap and in no daily summary.

#### Scenario: A summary arrives after the alert

- **GIVEN** an alert sent on its own while its video had no summary
- **WHEN** a summary of the video is stored and the bot looks for work
- **THEN** the alert's message carries «📝» and the summary in italics between the video and the link
- **AND** no message is sent

#### Scenario: Only the summary is added

- **GIVEN** an alert sent two days ago whose message says the video was published four hours earlier, and no alert about another video of its channel folded into it since
- **WHEN** a summary of the video is stored and the bot looks for work
- **THEN** beside the summary's lines the message reads as it was sent: the video still four hours old, the link unchanged

#### Scenario: A fold recorded after the alert was sent

- **GIVEN** an alert sent on its own, and an alert about another video of its channel folded into it after it went
- **WHEN** a summary of its video is written into its message
- **THEN** the message also states the fold, as an alert sent then would have

#### Scenario: The button and the preview stay

- **GIVEN** an alert whose message carries the top-comments button and shows the preview of its link
- **WHEN** a summary of its video is written into the message
- **THEN** the message still carries that button and still shows that preview

#### Scenario: An alert sent before this change

- **GIVEN** an alert sent on its own before any summary of its video was stored, and delivered before the first pass that writes summaries in
- **WHEN** a summary of the video is stored and the bot looks for work
- **THEN** its message is edited as a later alert's is

#### Scenario: Two alerts sent on their own

- **GIVEN** a video with two alerts sent on their own, neither carrying a summary
- **WHEN** a summary of the video is stored and the bot looks for work
- **THEN** each alert's message is edited

#### Scenario: Inside quiet hours

- **GIVEN** a destination whose quiet window holds
- **WHEN** a summary is stored of the video of an alert it was sent on its own, and the bot looks for work
- **THEN** the message is edited then, and no message is sent

#### Scenario: Not in the daily summary

- **GIVEN** a day in which an alert's message was edited for a summary
- **WHEN** the topic's daily summary is sent
- **THEN** its entry carries the signal, the video with its channel and the link, and no summary

#### Scenario: A Russian text, in the Russian topic

- **GIVEN** an alert the Russian topic was sent on its own while its video had no summary
- **WHEN** a summary with a Russian text beside it is stored and the bot looks for work
- **THEN** the message is made to carry the Russian text, and not the English summary

### Requirement: An Alert Is Edited For A Summary Once

An alert's message SHALL be edited for a summary at most once, and a summary made again afterwards SHALL NOT be written in. An edit that fails for any reason but the message being gone SHALL be tried again when the bot next looks for work and SHALL NOT hold back another alert's. A message the chat no longer holds SHALL NOT be tried again.

#### Scenario: The summary is made again

- **GIVEN** an alert whose message was edited for its video's summary
- **WHEN** the video is summarized again — its track replaced, its English track arrived or another model configured — and the bot looks for work
- **THEN** its message is not edited again

#### Scenario: The bot restarts

- **GIVEN** an alert whose message was edited for a summary
- **WHEN** the bot starts again and looks for work
- **THEN** its message is not edited again

#### Scenario: The edit fails

- **GIVEN** two alerts due an edit, and an edit of the first that fails
- **WHEN** the bot looks for work
- **THEN** the second alert's message is edited in that pass
- **AND** the first's on a later pass, once

#### Scenario: The message was deleted

- **GIVEN** an alert whose message was deleted from the chat after it was sent
- **WHEN** a summary of its video is stored and the bot looks for work
- **THEN** the bot gives that alert up, and does not try again

### Requirement: A Digest And An Alert Without A Recorded Message Are Not Edited

An alert carried by a digest SHALL NOT have its message edited for a summary. Neither SHALL a folded alert, an alert never sent, one no topic takes and one delivered before messages were recorded.

#### Scenario: An alert carried by a digest

- **GIVEN** a video whose only delivered alert was carried by a digest, its entry sent without a summary
- **WHEN** a summary of the video is stored and the bot looks for work
- **THEN** no message of the digest is edited, and no message is sent

#### Scenario: A folded alert

- **GIVEN** a video whose only alert was folded into another
- **WHEN** a summary of the video is stored and the bot looks for work
- **THEN** no message is edited

#### Scenario: An alert whose message is not recorded

- **GIVEN** a video whose alert was marked delivered before messages were recorded
- **WHEN** a summary of the video is stored and the bot looks for work
- **THEN** no message is edited

#### Scenario: An alert no topic takes

- **GIVEN** an alert closed as excluded because no topic takes its language
- **WHEN** a summary of its video is stored and the bot looks for work
- **THEN** no message is edited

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
