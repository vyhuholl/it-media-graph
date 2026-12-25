# youtube-radar Specification

## Purpose

Tells a subscriber which English YouTube video that took off has no counterpart in Russian Telegram yet: what becomes a candidate, when and by what it is judged, what it is judged against, and what is read and sent for it.

## Requirements

### Requirement: A Long English Video That Alerts Is A Radar Candidate

The system SHALL make a candidate of every long-form video — past the short-form limit the scoring uses — of a channel labelled `en`, from the alert raised about it, and SHALL put the video in the urgent enrichment queue in the same transaction. A video SHALL be a candidate once, naming whichever of its alerts came first.

#### Scenario: A views alert on a long video

- **GIVEN** a long-form video of a channel labelled `en`, never alerted
- **WHEN** the scoring pass raises a views alert about it
- **THEN** one candidate names that video and that alert
- **AND** the video is in the urgent enrichment queue

#### Scenario: A second alert on the same video

- **GIVEN** a candidate video
- **WHEN** a comments alert about it is raised a day later
- **THEN** no second candidate is recorded, and the first still names the views alert

#### Scenario: A short, a Russian and an unlabelled video

- **GIVEN** a short-form video, a long-form video of a channel labelled `ru`, and one of a channel labelled `other`
- **WHEN** alerts are raised about each
- **THEN** no candidate is recorded and nothing is queued

#### Scenario: A folded alert

- **GIVEN** a channel labelled `en` whose head was raised an hour ago
- **WHEN** another of its long-form videos crosses and is folded into that head
- **THEN** that video is a candidate, naming the folded alert

#### Scenario: A replay

- **WHEN** the scoring pass runs as a replay
- **THEN** no candidate is recorded and nothing is queued

#### Scenario: A pass that stops before it commits

- **GIVEN** a scoring pass that raised an alert and its candidate and stopped before committing
- **WHEN** it fails
- **THEN** neither the alert nor the candidate is stored, and nothing is queued

### Requirement: A Candidate Is Judged Once Its Video Can Be

The radar pass SHALL judge a candidate once, and never revise the verdict: where a summary of its video is stored, by the summary; where its video has left the urgent enrichment queue without a summary, or has waited `max_age` hours since its alert, by its title with description alone. A candidate still queued and younger than that SHALL be left for a later run.

#### Scenario: A summary stored

- **GIVEN** a candidate whose video was queued, and a summary of the video stored since
- **WHEN** the radar pass runs
- **THEN** the candidate is judged by the summary, and its verdict is recorded

#### Scenario: No track to summarize

- **GIVEN** a candidate whose urgent subtitle reading found no track, so its video left the queue
- **WHEN** the radar pass runs
- **THEN** the candidate is judged by its title with description alone

#### Scenario: A summary refused

- **GIVEN** a candidate whose video has a track and a recorded refusal to summarize it
- **WHEN** the radar pass runs
- **THEN** the candidate is judged by its title with description alone

#### Scenario: Still being enriched

- **GIVEN** a candidate two hours old whose video is still in the urgent queue
- **WHEN** the radar pass runs
- **THEN** the candidate is not judged, and nothing is recorded for it

#### Scenario: Past the maximum age while queued

- **GIVEN** a candidate queued two days ago, older than `max_age`, its video still in the queue
- **WHEN** the radar pass runs
- **THEN** the candidate is judged by its title with description alone

#### Scenario: A summary stored after the verdict

- **GIVEN** a candidate judged by its title with description, and a summary of its video stored since
- **WHEN** the radar pass runs
- **THEN** the candidate is not judged again

### Requirement: A Video Is Compared With The Russian Telegram Of The Window

The comparison set SHALL be the Telegram posts published in the `window_days` before the moment of the check, with a stored text and a vector of the configured model, from seed channels that are not vacancy feeds and are labelled `ru` — the language the channel inventory works out from a channel's texts. Before the first comparison of a run, the pass SHALL make the missing vectors of those channels' texts inside the window.

#### Scenario: Inside the window and outside it

- **GIVEN** a close post published ten days ago and one published fifteen days ago
- **WHEN** a candidate is judged with a window of fourteen days
- **THEN** the first is compared and counts, and the second is not

#### Scenario: A vacancy feed is out

- **GIVEN** a seed channel labelled `vacancies` whose post is close
- **WHEN** a candidate is judged
- **THEN** that post is not compared

#### Scenario: A channel writing in another language

- **GIVEN** a seed channel labelled `en` and one labelled `ru`, neither a vacancy feed
- **WHEN** a candidate is judged
- **THEN** only the second channel's posts are compared

#### Scenario: The label decides, and not the texts of the moment

- **GIVEN** a seed channel labelled `en` whose stored texts are nine tenths Cyrillic, and one labelled `ru` whose are a tenth
- **WHEN** a candidate is judged
- **THEN** only the second channel's posts are compared

#### Scenario: A post of the last hours

- **GIVEN** a close post of such a channel, published two hours ago and without a vector
- **WHEN** the radar pass judges a candidate
- **THEN** the post's vector is made first, and the post counts

#### Scenario: Nothing to judge

- **GIVEN** no candidate ready to be judged
- **WHEN** the radar pass runs
- **THEN** no vector is made and nothing changes

### Requirement: How Alike A Video And A Post Are

Where a summary is stored the video SHALL be represented by `0.7` times the vector of its summary plus `0.3` times the vector of its title with description, made unit length; otherwise by the vector of its title with description. A post SHALL be close where its cosine with it is at least `threshold` — at least `fallback_threshold` where the title with description stands alone. Vectors of another model, of the Russian text beside a summary, and subtitle chunks SHALL NOT be compared.

#### Scenario: The blend

- **GIVEN** a candidate with a stored summary, and a post at cosine 0.86 with the blend, 0.9 with the summary alone and 0.7 with the title alone
- **WHEN** the candidate is judged with `threshold` 0.85
- **THEN** the post is close

#### Scenario: The title alone, under its own threshold

- **GIVEN** a candidate judged by its title with description, and a post at cosine 0.855 with it
- **WHEN** the candidate is judged with `threshold` 0.85 and `fallback_threshold` 0.86
- **THEN** the post is not close

#### Scenario: The video's own vectors are made

- **GIVEN** a candidate with a stored summary and no vector of it
- **WHEN** the candidate is judged
- **THEN** the summary's vector and the title's are made first, and no subtitle chunk is embedded

#### Scenario: A vector of another model

- **GIVEN** posts with vectors made by two models
- **WHEN** a candidate is judged
- **THEN** only the configured model's are compared

#### Scenario: The Russian text beside the summary

- **GIVEN** a candidate with a stored summary whose vector is below `threshold` with every post of the window, and a Russian text beside it whose vector is at cosine 0.9 with one of them
- **WHEN** the candidate is judged
- **THEN** no post is close, and the candidate passes

### Requirement: A Video Passes While Few Families Have Covered It

Close posts SHALL be counted by independent family — the channel's family where it has one, the channel itself otherwise. A candidate SHALL pass where at most `max_families` families hold a close post and SHALL be covered otherwise. The pass SHALL record for each candidate its best likeness, its families and its verdict.

#### Scenario: Nothing close

- **GIVEN** a candidate whose best likeness is 0.7
- **WHEN** it is judged with `max_families` 1
- **THEN** it passes, with 0 families

#### Scenario: One family

- **GIVEN** a candidate with close posts from one channel and from another of the same family
- **WHEN** it is judged with `max_families` 1
- **THEN** it passes, with 1 family

#### Scenario: One network, three reposts

- **GIVEN** a candidate with a close post and two close reposts of it by channels of other families
- **WHEN** it is judged with `max_families` 1
- **THEN** it is covered, with 3 families

#### Scenario: The likeness recorded

- **GIVEN** a candidate whose closest post is at 0.91
- **WHEN** it is judged
- **THEN** 0.91, its count of families and its verdict are recorded with the moment of the check

### Requirement: The Radar's Settings

The window, the most families, the two thresholds, the maximum age and the replay's days SHALL be settings of the radar's own, given by the deploy role: 14 days, 1 family, 0.6, 0.63, 48 hours and 30 days by default. Settings naming a fallback threshold below the threshold SHALL be refused when they load.

#### Scenario: The defaults

- **WHEN** the radar's settings are not given
- **THEN** a candidate is judged over fourteen days, passing with one family, close from 0.6 and from 0.63 by a title alone, after at most 48 hours of waiting

#### Scenario: A fallback threshold below the threshold

- **GIVEN** a fallback threshold of 0.84 and a threshold of 0.85
- **WHEN** settings load
- **THEN** loading fails, naming both settings

### Requirement: The Radar Pass

`itgraph yt radar` SHALL judge every candidate ready at the moment it runs, reach nothing beyond the database, and be scheduled every fifteen minutes where a YouTube key is configured. A run with nothing ready SHALL change nothing.

#### Scenario: Nothing ready

- **GIVEN** no candidate ready
- **WHEN** `itgraph yt radar` runs
- **THEN** it ends cleanly, and no candidate, delivery or vector is written

#### Scenario: Two ready in one run

- **GIVEN** two candidates ready
- **WHEN** `itgraph yt radar` runs
- **THEN** both are judged in that run, the older first

#### Scenario: Nothing beyond the database

- **WHEN** the radar job's pod is rendered
- **THEN** it holds the configuration and the database's URL, no other secret, and may reach the database and nothing else

### Requirement: The Radar Sees What Is Collected

The radar SHALL judge over the posts collected by the moment of the check. It SHALL make no request to Telegram and SHALL NOT change when a channel is read; the nightly embedding job SHALL keep its schedule.

#### Scenario: A post not yet collected

- **GIVEN** a close post published ten minutes before the check, on a channel not read since
- **WHEN** a candidate is judged
- **THEN** the post does not count, and no request is made to read its channel

#### Scenario: The nightly job

- **WHEN** the embedding job's schedule is rendered
- **THEN** it is the daily one it was

### Requirement: The Radar Can Be Replayed Without Writing

`itgraph yt radar --replay` SHALL judge the candidates of the last 30 days, or of the days it is given, each against the posts of the window ending at its alert's raising, under the thresholds and windows it is given — several at once, to compare — writing nothing. It SHALL report, per threshold, how many passed and how many were covered, and with `--list` each candidate's basis, best likeness, families, verdict and best-matching post.

#### Scenario: Two thresholds in one replay

- **WHEN** a replay is given thresholds 0.84 and 0.85
- **THEN** it reports each threshold's passed and covered, the posts read once

#### Scenario: The window ends at the alert

- **GIVEN** a candidate alerted ten days ago and a close post published five days ago
- **WHEN** it is replayed with a window of fourteen days
- **THEN** that post is not compared, as it was not there when the alert was raised

#### Scenario: A listing names the best match

- **GIVEN** a replay with `--list`
- **WHEN** a candidate's best likeness is 0.91
- **THEN** its line names its basis, 0.91, its families, its verdict, and the post's channel, date, first words and link

#### Scenario: A video without a vector

- **GIVEN** a replayed candidate whose summary has no stored vector
- **WHEN** it is replayed
- **THEN** it is judged all the same, and no vector is written

#### Scenario: Nothing is written

- **WHEN** a replay runs
- **THEN** no candidate, verdict, delivery, vector or comment reading is written

### Requirement: The Comments Of A Passed Video Are Read Out Of Turn

For every video the radar passed, `itgraph yt radar-comments` SHALL read its top comment threads once, out of turn, as `yt comments --fetch` reads a video, and SHALL be scheduled shortly after each radar run where a YouTube key is configured. A video with a stored reading of its comments SHALL NOT be read again; a reading that failed SHALL be tried on the next run. The command SHALL make no other request.

#### Scenario: A passed video never read

- **GIVEN** a video the radar passed, with no reading of its comments
- **WHEN** `itgraph yt radar-comments` runs
- **THEN** its top comment threads are read once, booked as the urgent read is

#### Scenario: A covered video

- **GIVEN** a video the radar found covered
- **WHEN** `itgraph yt radar-comments` runs
- **THEN** no request is made for it

#### Scenario: Read before it passed

- **GIVEN** a video whose comments were read by hand before the radar passed it
- **WHEN** `itgraph yt radar-comments` runs
- **THEN** no request is made for it

#### Scenario: A day the quota is spent

- **GIVEN** a passed video, and a day YouTube declared over
- **WHEN** `itgraph yt radar-comments` runs
- **THEN** no request is made, and the video is read by a later run

### Requirement: A Subscriber Is Told Of A Passed Video

A passed video SHALL reach every started subscriber as one message — rendered as a YouTube alert under «🔥 **Горячая тема на Западе, о которой ещё молчит RU IT-Telegram**», with its summary in Russian where stored and in English otherwise — carrying the inline button `🔎 Похожее` (distinct from `🔍` on `🔍 Поиск`) alongside `👄 Топ комментариев` when top comments are stored.

#### Scenario: The message

- **GIVEN** a passed candidate whose alert is a views alert z 3.4 about a video with a stored summary and a Russian text beside it
- **WHEN** it is sent
- **THEN** the message opens with the heading in bold, then reads as that alert: the views signal with its z, the video and its channel with its age, the summary in Russian, the link and the chapters of its description
- **AND** it carries `🔎 Похожее`

#### Scenario: No Russian text stored

- **GIVEN** a passed candidate about a video with a stored summary and no Russian text beside it
- **WHEN** it is sent
- **THEN** the message carries the summary in English
- **AND** it carries `🔎 Похожее`

#### Scenario: The topic is unchanged

- **GIVEN** a passed candidate
- **WHEN** its alert is delivered
- **THEN** the English topic receives the alert as it would without the radar, with no radar heading and no `🔎 Похожее` button

### Requirement: The Radar Message Keeps An Alert's Limits

The radar message SHALL be within one message's length and carry at most sixty entities, its chapter list cut to the room the heading and the summary leave.

#### Scenario: A long summary and a long list of chapters

- **GIVEN** a passed candidate about a video with a summary at its bound and sixty-one chapters in its description
- **WHEN** it is sent
- **THEN** the message is within one message's length and sixty entities, its chapter list cut to the room the heading and the summary leave

### Requirement: A Covered Video Is Sent To Nobody

A candidate found covered SHALL be sent to no chat, and a radar message SHALL NOT be edited for a summary of its video stored after it.

#### Scenario: A covered video

- **GIVEN** a candidate found covered
- **WHEN** the bot looks for work
- **THEN** no message about it is sent to any chat

#### Scenario: A summary stored after the message

- **GIVEN** a radar message sent while its video had no summary, and a summary stored since
- **WHEN** the bot looks for work
- **THEN** the message is not edited, and nothing is sent
