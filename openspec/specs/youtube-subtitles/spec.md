# youtube-subtitles Specification

## Purpose
The subtitles layer: for every video of a seed channel, the English caption track where YouTube has one and the Russian original of a Russian video, read from YouTube's site through an exit of its own and kept as their lines with their timings, and the rules that keep that reading slow, small and stoppable.

## Requirements

### Requirement: A New Video Is Read At Its First Age

In scheduled collection, a video SHALL be read the first time by the first run after it is `youtube_subtitles_first_age_hours` old, 48 by default. An urgent fetch or urgent queue entry MAY read a younger video earlier; unless that early attempt recorded the video as unplayable, its scheduled reading after the first age SHALL still run.

#### Scenario: Too young

- **GIVEN** a video 47 hours old and not urgently queued
- **WHEN** a run finds videos due
- **THEN** it is not asked for

#### Scenario: Past the first age

- **GIVEN** a video 49 hours old
- **WHEN** a run finds videos due
- **THEN** its subtitles are read

#### Scenario: Urgent fetch before the first age keeps the 48-hour check

- **GIVEN** a 10-hour-old video fetched urgently whose result was stored or empty (`none`)
- **WHEN** a scheduled run runs once the video passes 48 hours of age
- **THEN** the video is due for its scheduled first reading

#### Scenario: Urgent fetch finding an unplayable video stops future checks

- **GIVEN** a 10-hour-old video fetched urgently that YouTube refuses as unplayable
- **WHEN** a scheduled run runs after 48 hours
- **THEN** the video stays unplayable and is not asked for again

### Requirement: The Backfill Is Off Until Switched On

While the backfill is off, a video SHALL be read only while the poll loop still tracks it, from the first age to the end of its horizon. Switched on, a video of any age past the first SHALL be read. The switch SHALL be an input of the role, off by default.

#### Scenario: Off

- **GIVEN** the backfill off, and a video 60 days old that was never read
- **WHEN** a run finds videos due
- **THEN** the video is not asked for

#### Scenario: Off, and a video the loop still tracks

- **GIVEN** the backfill off, and a video 10 days old that was never read
- **WHEN** a run finds videos due
- **THEN** its subtitles are read

#### Scenario: On

- **GIVEN** the backfill on, and a video 60 days old that was never read
- **WHEN** a run finds videos due
- **THEN** its subtitles are read

### Requirement: Due Videos Are Read Longest First

The videos due SHALL be read longest first, and among those of one length the newest first.

#### Scenario: Three lengths

- **GIVEN** three videos due, of 50, 5 and 20 minutes
- **WHEN** a run reads them
- **THEN** they are read in the order 50, 20, 5 minutes

#### Scenario: One length

- **GIVEN** two videos due of the same length, one a week old and one a day
- **WHEN** a run reads them
- **THEN** the day-old one is read first

### Requirement: A Video Is Skipped By Hand

`itgraph yt subtitles --skip` given a YouTube link or a video id SHALL record the video as unplayable, with the reason that the operator skipped it, and SHALL make no request.

#### Scenario: A video that keeps failing

- **GIVEN** a video that has ended two runs by a failure that is not YouTube's answer
- **WHEN** `itgraph yt subtitles --skip` is given its id
- **THEN** the video is recorded as unplayable, saying the operator skipped it
- **AND** no later run asks for it

### Requirement: A Broadcast That Has Not Ended Is Not Due

A video whose broadcast has not ended — a premiere yet to start, a stream still live — SHALL NOT be read. A broadcast's ages SHALL count from when it ended.

#### Scenario: A stream still live

- **GIVEN** a stream that started three hours ago and is still live
- **WHEN** a run finds videos due
- **THEN** it is not asked for

#### Scenario: A premiere yet to start

- **GIVEN** a premiere scheduled for tomorrow
- **WHEN** a run finds videos due
- **THEN** it is not asked for

#### Scenario: A broadcast that has ended

- **GIVEN** a stream that ended three days ago
- **WHEN** a run finds videos due
- **THEN** its subtitles are read
- **AND** a stream that ended twenty hours ago is not

### Requirement: Nothing Paces The Pass But Itself

The pass SHALL read one video at a time, and SHALL wait `youtube_subtitles_gap_seconds`, 3 by default, between any two requests. Of a video it SHALL ask for nothing a subtitle needs: no player script, no manifest, no format and no track but the English one and, where the video is Russian, the Russian one.

#### Scenario: Two videos due

- **GIVEN** two videos due
- **WHEN** a run reads them
- **THEN** no request for the second begins before the gap that follows the last request for the first

#### Scenario: What a video costs

- **WHEN** a video is read
- **THEN** nothing is asked of YouTube but the page and the player answers that name its tracks, and the tracks kept — one, or two where the video is Russian and dubbed into English

#### Scenario: An answer that cannot be read

- **GIVEN** a video whose answer cannot be parsed
- **WHEN** it fails
- **THEN** it is not asked for again in that run

### Requirement: A Daily Ceiling Of Videos

A run SHALL read at most `youtube_subtitles_run_videos` videos, 150 by default — an input of the role, as the daily ceiling is. Once the videos read in the last 24 hours reach `youtube_subtitles_daily_videos` — an input of the role, 0 by default — the pass SHALL read none. A video counts as read when YouTube was asked for it, whatever came of it, and once. What a ceiling leaves SHALL stay due.

#### Scenario: The default

- **GIVEN** the daily ceiling at 0 and videos due
- **WHEN** a run finds them
- **THEN** no video is read and no request is made
- **AND** the run is recorded as complete

#### Scenario: The ceiling reached

- **GIVEN** the daily ceiling at 3,000 and 3,000 videos asked for in the last 24 hours
- **WHEN** a run finds 200 more due
- **THEN** it reads none
- **AND** once enough of those are more than 24 hours old, they are read

#### Scenario: A run's own bound

- **GIVEN** 700 videos due and a daily ceiling above that
- **WHEN** a run reads them
- **THEN** it reads 150
- **AND** the next run reads the next 150

#### Scenario: What the day has left

- **GIVEN** the daily ceiling at 5, one video asked for in the last 24 hours and ten videos due
- **WHEN** a run reads
- **THEN** it reads four
- **AND** the next run reads none, saying the day's ceiling is spent

### Requirement: A Monthly Budget Of Traffic

The pass SHALL count the bytes every request of it transfers, and SHALL read no video once the bytes of the last 30 days reach `youtube_subtitles_monthly_gigabytes`, an input of the role, 250 by default. The readings of channel links SHALL be in that count, on the same setting.

#### Scenario: What is counted

- **WHEN** a video is read
- **THEN** the run's count of bytes grows by all that the requests for it transferred, the page, the answers and the track alike

#### Scenario: The budget reached

- **GIVEN** the bytes of the last 30 days at the budget
- **WHEN** a run finds videos due
- **THEN** it reads none
- **AND** once enough of those runs are more than 30 days old, it reads again

#### Scenario: The reader's readings

- **GIVEN** readings of channel links stored in the last 30 days
- **WHEN** a run of the pass counts the month
- **THEN** their bytes are in it

### Requirement: One Bot Check Ends Collection Until A Person Resumes It

The first answer that says the caller is a bot, or a 429, or a 403, SHALL end the run at once. It SHALL be recorded, and no later run SHALL make any request until `itgraph yt subtitles --resume` is run. Nothing SHALL be retried, and no other client, track or address tried in its place. The reader of channel links shares the exit: a halt it meets is recorded as such a run, and the open halt keeps it from the site as it keeps the pass.

#### Scenario: The third video of a run

- **GIVEN** two videos read in a run
- **AND** a third that YouTube answers by asking the caller to sign in to confirm it is not a bot
- **WHEN** the answer arrives
- **THEN** the run ends, and is recorded as halted
- **AND** the first two keep what they got, and the third is still due

#### Scenario: A later run while collection is halted

- **GIVEN** a run halted and not resumed
- **WHEN** the schedule starts another
- **THEN** it makes no request, and is recorded as halted

#### Scenario: A track refused

- **GIVEN** a video whose track is answered with 403
- **WHEN** the answer arrives
- **THEN** the run ends, and is recorded as halted

#### Scenario: Resumed

- **GIVEN** a run halted
- **WHEN** `itgraph yt subtitles --resume` is run
- **THEN** the resume is recorded
- **AND** the next run reads

#### Scenario: A halt met by the reader of channel links

- **GIVEN** a bot check met by the reader of channel links
- **WHEN** the schedule starts a run of the pass
- **THEN** it makes no request, and is recorded as halted
- **AND** the newest record of a run says the reader's halt, and when it was

### Requirement: A Video That Failed Is Read After The Others

Of the videos due, those that have never failed SHALL be read before any that has, longest first in each group, and the newest first among one length.

#### Scenario: One that failed

- **GIVEN** three videos due, of 50, 5 and 20 minutes, the one of 50 having failed once
- **WHEN** a run reads them
- **THEN** they are read in the order 20, 5, 50 minutes

### Requirement: Refusals Are Recorded, Not Retried

A video YouTube will not serve to a caller that is not signed in — private, removed, age-restricted, blocked for the exit's country, members-only — SHALL be recorded as unplayable, with YouTube's reason, and never asked for again. Refusals in a row SHALL end the run and halt collection only once three channels are among them: what YouTube refuses whatever the channel is a route or a page that has changed. Every video refused SHALL stay recorded.

#### Scenario: A private video

- **GIVEN** a video YouTube says is private
- **WHEN** its subtitles are asked for
- **THEN** it is recorded as unplayable with that reason
- **AND** it is not asked for again, at the second age or ever

#### Scenario: Three in a row

- **GIVEN** a run that has read two videos as unplayable in a row, each of another channel
- **WHEN** a third, of a third channel, is refused the same way
- **THEN** the run ends halted, naming the three
- **AND** the three stay recorded with YouTube's reason
- **AND** no later run makes a request until `itgraph yt subtitles --resume` is run

#### Scenario: Three of one channel

- **GIVEN** three videos of one channel in a row, members-only
- **WHEN** they are read
- **THEN** each is recorded unplayable with YouTube's reason
- **AND** the run carries on

#### Scenario: Two, then a good one

- **GIVEN** a run that has read two videos as unplayable in a row, of two channels
- **WHEN** a third answers with a track
- **THEN** the run carries on
- **AND** the two stay recorded

### Requirement: Nothing Is Presented As A Person

The pass SHALL sign in to nothing and use no token of YouTube's. It SHALL ask through the engine as an unnamed client: the engine sets itself the two cookies an unnamed visitor's page sets — consent and language — and nothing of an account's is sent.

#### Scenario: What the pass holds

- **WHEN** the pass makes a request to YouTube's site
- **THEN** it carries no credential and no token of YouTube's
- **AND** no cookie but the two the engine set itself

### Requirement: The Pass Needs No Key And Spends No Unit

Reading subtitles SHALL need no API key and SHALL book no unit in the quota ledger.

#### Scenario: Neither pool moves

- **WHEN** the pass reads a video
- **THEN** no unit is booked, and neither pool's spending for the day changes

### Requirement: The Pass Refuses Without Its Route

When the settings of the subtitles' proxy are absent, `itgraph yt subtitles` SHALL exit non-zero before any request, naming what is missing. The pass SHALL never reach YouTube's site from the host's own address.

#### Scenario: No proxy configured

- **GIVEN** no proxy configured for the subtitles
- **WHEN** `itgraph yt subtitles` runs
- **THEN** it exits non-zero, naming the setting, having made no request

#### Scenario: The proxy unreachable

- **GIVEN** a proxy configured that refuses connections
- **WHEN** `itgraph yt subtitles` runs
- **THEN** it exits non-zero
- **AND** nothing reaches YouTube's site from the host's own address

### Requirement: Each Run Is Recorded

Every run SHALL record when it started and ended, how it ended — complete, halted or failed — how many videos were due and read, how many requests it made and how many bytes it transferred. A halted run SHALL record when it was resumed. A run that dies before its end leaves no record.

#### Scenario: A complete run

- **WHEN** a run does everything its ceilings allow
- **THEN** a record of it is stored as complete, with its counts

#### Scenario: A run halted and resumed

- **GIVEN** a run recorded as halted
- **WHEN** it is resumed
- **THEN** its record says when

#### Scenario: A run that dies

- **GIVEN** a run killed before it ends
- **THEN** no record of it is stored

### Requirement: A Stored Track Is Read Back By Link

`itgraph yt subtitles` given a YouTube link or a video id SHALL print what is stored of that video — for each track, which it is, its language, how it came to be, when it was read, and each line with its start — and SHALL make no request to YouTube. Where nothing is stored it SHALL say why, reading the newest available scheduled or urgent outcome.

#### Scenario: By link

- **GIVEN** a video whose track was read
- **WHEN** `itgraph yt subtitles` is given its link
- **THEN** it prints which track it is, the language, the kind of track, the time of the reading, then each line with its start
- **AND** YouTube is not asked for anything

#### Scenario: A video with two tracks

- **GIVEN** a Russian video with its Russian track and its English dub's captions stored
- **WHEN** `itgraph yt subtitles` is given its id
- **THEN** it prints the English track first and the Russian one after, each with its kind

#### Scenario: Nothing read yet

- **GIVEN** a video that was never read
- **WHEN** `itgraph yt subtitles` is given its id
- **THEN** it says that no subtitles have been read

#### Scenario: None, and unplayable

- **GIVEN** one video recorded as having no track and one as unplayable
- **WHEN** `itgraph yt subtitles` is given each id
- **THEN** it says so for each, and for the second the reason YouTube gave

#### Scenario: Urgent none before scheduled reading

- **GIVEN** a young video whose only subtitle attempt was an urgent fetch finding no captions (`none`)
- **WHEN** `itgraph yt subtitles` is given its id
- **THEN** it reports that no captions were found and when the urgent check ran

### Requirement: A Run By Hand Is Bounded And Reports

`itgraph yt subtitles --limit N` SHALL read at most N videos and then stop, whatever the daily ceiling, and SHALL print how many videos were due and read, how many requests it made and how many bytes it transferred. Its reading SHALL count towards the ceiling and the budget like any run's.

#### Scenario: Three videos by hand

- **GIVEN** the daily ceiling at 0 and 40 videos due
- **WHEN** `itgraph yt subtitles --limit 3` is run
- **THEN** at most three are read
- **AND** the counts of the run are printed, and the three count towards the ceiling

### Requirement: The Channel's Language Decides Where Nothing Else Does

Where a video has generated tracks in more than one language and neither its audio tracks nor YouTube's mark names the video's, the first track in the channel's language SHALL be taken, by hand or generated, where that language is English or Russian. Where it is not, or no track is in it, the first run to meet the video SHALL end as failed, naming the video and the languages it found; the video SHALL stay due and unmarked.

#### Scenario: An English channel

- **GIVEN** a video of an English channel with a track written by hand in German and generated tracks in Arabic and English, neither mark naming the original
- **WHEN** its subtitles are read
- **THEN** the English track is kept

#### Scenario: Nothing in the channel's language

- **GIVEN** a video of an English channel with generated tracks in Arabic and Bengali, neither mark naming the original
- **WHEN** the first run meets it
- **THEN** the run ends as failed, naming the video and Arabic and Bengali
- **AND** the video is still due and nothing is marked by it

#### Scenario: A channel in another language

- **GIVEN** a video of a channel whose language is neither English nor Russian, with generated tracks in Arabic and German, neither mark naming the original
- **WHEN** the first run meets it
- **THEN** the run ends as failed, naming the video

### Requirement: The Chat Replay Of A Stream Is Not A Track

The engine lists the chat replay of a stream, live or past, among a video's tracks. It is the page's own address and not a caption track: it SHALL NOT be kept, asked for or counted as one.

#### Scenario: A former stream without captions

- **GIVEN** a video that was a live stream and has no caption track, the engine listing its chat replay
- **WHEN** its subtitles are read
- **THEN** it is recorded as having none
- **AND** the replay is not asked for

#### Scenario: A former stream with captions

- **GIVEN** a former live stream with a generated track in English and a chat replay
- **WHEN** its subtitles are read
- **THEN** the English track is kept

### Requirement: Videos Inside The Horizon Are Read Before The Backfill's

Except for queued urgent videos (which come first FIFO by `queued_at`), while the backfill is on, a video the poll loop still tracks — from the first age to the end of its horizon — SHALL be read before any video past the horizon, whatever their lengths. A shelved video is the one exception, and comes last. Within each group the order SHALL be as the other requirements say.

#### Scenario: Urgent queued video beats inside-horizon and backfill videos

- **GIVEN** the backfill on, a due video inside the horizon, a long backfill video, and a video in `yt_urgent_videos`
- **WHEN** a run reads
- **THEN** the queued urgent video is read first

#### Scenario: A new video and an old long one

- **GIVEN** the backfill on, a ten-minute video ten days old that was never read and a five-hour video two years old that was never read
- **WHEN** a run reads
- **THEN** the ten-minute video is read first

#### Scenario: Inside the horizon, one that failed still first

- **GIVEN** the backfill on, a video inside the horizon that has failed once and one past the horizon that has not
- **WHEN** a run reads
- **THEN** the one inside the horizon is read first

#### Scenario: Inside the horizon, one that is shelved comes last

- **GIVEN** the backfill on, a video inside the horizon that is shelved and due again, and one past the horizon that has never been read
- **WHEN** a run reads
- **THEN** the backfill's is read first, and the shelved one after every other video due

### Requirement: The Russian Original Beside It, Never A Translation

Where a video is Russian — by the language of its channel or that of its original audio — the system SHALL also keep the video's own Russian track, one written by hand over a generated one. A Russian dub or a translation into Russian SHALL NOT be kept: a video that speaks English keeps no Russian track, whatever its channel's language.

#### Scenario: A Russian video

- **GIVEN** a video of a Russian channel whose original audio is Russian, with a generated track in Russian and an English dub
- **WHEN** its subtitles are read
- **THEN** the Russian track is kept beside the English dub's captions

#### Scenario: A track by hand in Russian

- **GIVEN** a Russian video with a generated track in Russian and one written by hand in Russian
- **WHEN** its subtitles are read
- **THEN** the one written by hand is kept

#### Scenario: A Russian video on a channel of another language

- **GIVEN** a video whose channel's language is English and whose original audio is Russian
- **WHEN** its subtitles are read
- **THEN** the Russian track is kept beside the English one

#### Scenario: Russian by the channel's language

- **GIVEN** a video of a Russian channel with generated tracks in Russian and English, neither mark naming the original
- **WHEN** its subtitles are read
- **THEN** the track in the channel's language is taken as the original
- **AND** the Russian track is kept beside the English one

#### Scenario: An English video on a Russian channel

- **GIVEN** a video of a Russian channel whose original audio is English, with a generated track in English and a Russian dub
- **WHEN** its subtitles are read
- **THEN** the video's own English track is kept, and no Russian track is asked for

### Requirement: Nothing In Another Language Is Kept

No caption track in another language SHALL be kept or asked for, however it came to be — written by hand, generated or a dub's.

#### Scenario: A video in Hebrew

- **GIVEN** a video with a track written by hand in Hebrew
- **WHEN** its subtitles are read
- **THEN** nothing is kept, and the Hebrew track is not

#### Scenario: A video in Spanish with a dub

- **GIVEN** a video whose original audio is Spanish, with a generated track in Spanish and an English dub
- **WHEN** its subtitles are read
- **THEN** the English dub's captions are kept, and the Spanish track is not

### Requirement: An English Track Where YouTube Has One

The system SHALL keep, for a video of a seed channel, one English caption track where YouTube has one: the video's own where it speaks English, and where YouTube has dubbed it into English, the dub's own captions. Where neither, no English track SHALL be kept and no translation SHALL be asked for. Of the video's own, a track written by hand SHALL win over a generated one.

#### Scenario: A track by hand and a generated one

- **GIVEN** a video that speaks English, with a generated track in English and one written by hand in English
- **WHEN** its subtitles are read
- **THEN** the one written by hand is kept

#### Scenario: A video dubbed into other languages

- **GIVEN** a video with generated tracks in Arabic, Bengali and English, and audio tracks whose original is English
- **WHEN** its subtitles are read
- **THEN** its own English track is kept, and neither dub is asked for

#### Scenario: The original's address listed after translations

- **GIVEN** a video that speaks English, whose English entries begin with translations made from its Arabic track and end with the English track's own address
- **WHEN** its subtitles are read
- **THEN** the video's own English track is kept, and not dropped as a translation

#### Scenario: No audio track says which is the original

- **GIVEN** a video with generated tracks in Arabic and English, its audio tracks naming no original, the Arabic track carrying a dub's mark and the English one the original's
- **WHEN** its subtitles are read
- **THEN** the English track is kept

#### Scenario: A Russian video dubbed into English

- **GIVEN** a video whose original audio is Russian, with generated tracks in Russian and English
- **WHEN** its subtitles are read
- **THEN** the English dub's captions are kept

#### Scenario: A Russian video with no dub

- **GIVEN** a video whose original audio is Russian, with a generated track in Russian and no dub
- **WHEN** its subtitles are read
- **THEN** no English track is kept, and no translation is asked for

#### Scenario: A track in English written by hand

- **GIVEN** a video whose original audio is Russian, with a generated track in Russian and a track written by hand in English
- **WHEN** its subtitles are read
- **THEN** the track written by hand in English is kept

#### Scenario: No generated track

- **GIVEN** a video with a track written by hand in Hebrew and none generated
- **WHEN** its subtitles are read
- **THEN** nothing is kept, and no translation is asked for

#### Scenario: A track that needs a token

- **GIVEN** a video whose only track's address marks a token as required
- **WHEN** its subtitles are read
- **THEN** that track is not asked for
- **AND** the video is recorded as having none

#### Scenario: A dub that needs a token

- **GIVEN** a video whose English dub's address marks a token as required and whose Russian track's does not
- **WHEN** its subtitles are read
- **THEN** the dub is not asked for, and no English track is kept

### Requirement: A Track Is Kept As Its Lines, And Nothing Else Of The Answer

Each line of a stored track SHALL hold its text, its start and its duration. The row SHALL hold which track it is — the English one or the Russian one —, the track's language as YouTube named it, how it came to be — written by hand, generated or an English dub's captions — and when it was read, and nothing else of what YouTube answered.

#### Scenario: A generated track is stored

- **GIVEN** an answer holding twelve lines
- **WHEN** the track is stored
- **THEN** the row holds twelve lines, each with its text, its start and its duration
- **AND** the row says the language, that the track was generated, and the time of the reading

#### Scenario: Nothing of the answer beside the lines

- **WHEN** a track is stored
- **THEN** the row holds no address of the track, and nothing of the video's channel or counts

### Requirement: A Video's Second Reading

A video SHALL be read a second time by the first run after it is `youtube_subtitles_second_age_days` old, 28 by default, and never again. That reading SHALL fill a track the rule asks for and the video lacks, and SHALL replace a stored track only with one of a better kind — written by hand over any other, the original's generated over an English dub's captions; otherwise the stored track and its time SHALL stay as they were. A reading taken at or past the second age SHALL count for both.

#### Scenario: A track by hand appears

- **GIVEN** a video whose first reading kept a generated track
- **AND** a second reading 28 days after publication that finds one written by hand in the same language
- **WHEN** the second reading is stored
- **THEN** the row holds the track written by hand, and its time is that of the second reading

#### Scenario: The same track again

- **GIVEN** a video that kept a generated track at its first reading
- **AND** a second reading that finds the same generated track and none written by hand
- **WHEN** the second reading is stored
- **THEN** the stored track and its time are as the first reading left them

#### Scenario: The missing track appears

- **GIVEN** a Russian video whose first reading kept its Russian track and found no English
- **AND** a second reading that finds the English dub's captions
- **WHEN** the second reading is stored
- **THEN** the row of the English track is added
- **AND** the Russian row and its time are as the first reading left them

#### Scenario: A worse track is not taken

- **GIVEN** a Russian video whose first reading kept the English dub's captions
- **AND** a second reading that finds no dub
- **WHEN** the second reading is stored
- **THEN** the stored English track and its time are as the first reading left them

#### Scenario: Nothing, then a track

- **GIVEN** a video recorded as having none at its first reading
- **AND** a second reading that finds a generated track
- **WHEN** the second reading is stored
- **THEN** the row holds that track

#### Scenario: Nothing both times

- **GIVEN** a video recorded as having none at both readings
- **WHEN** the second is recorded
- **THEN** the video is not asked for again

#### Scenario: A video read late

- **GIVEN** a video 40 days old that was never read
- **WHEN** its subtitles are read
- **THEN** the reading counts for both
- **AND** the video is not asked for again

### Requirement: A Failure Ends The Run And Leaves The Video Due

A connection that cannot be made, a timeout, a proxy that does not answer, or an answer that cannot be read SHALL end the run as failed and leave the video due. It SHALL NOT be recorded as unplayable, and a run SHALL NOT ask for a second video after such a failure.

#### Scenario: The proxy is down

- **GIVEN** a proxy that refuses connections
- **WHEN** a run starts
- **THEN** it ends as failed, no reading recorded
- **AND** the next run tries again

#### Scenario: An answer that cannot be read

- **GIVEN** a video whose answer the pass cannot parse
- **WHEN** it fails
- **THEN** the run ends as failed, and the video is still due

#### Scenario: Nothing is marked by a failure

- **GIVEN** a video that has ended ten runs by a failure that is not YouTube's answer
- **WHEN** the route is mended
- **THEN** the video is read like any other

### Requirement: From The Second Verdict The Run Reads On

The second time a run meets a video the pass cannot choose a track for, and every time after, the run SHALL NOT end on it: the failure SHALL be counted, the video named in the run's line, and the run SHALL read on and be recorded as complete. Such a video is shelved. A failure of any other kind SHALL shelve nothing.

#### Scenario: The second time

- **GIVEN** the backfill on, a video inside the horizon that one run has ended on because the pass could not choose its track, and videos past the horizon never read
- **WHEN** the next run meets it and YouTube names the same tracks
- **THEN** the run reads on to the backfill's, and is recorded as complete
- **AND** its line names the video
- **AND** the video is still due and nothing is marked by it

#### Scenario: Another failure shelves nothing

- **GIVEN** a video that has ended two runs by a connection that cannot be made
- **WHEN** a third run meets it and the connection fails again
- **THEN** the run ends as failed, its error naming the video
- **AND** the video is not shelved: the next run asks for it again after those that have not failed

#### Scenario: The route fails on a shelved video

- **GIVEN** a shelved video asked for again at the second age
- **WHEN** the route fails on it
- **THEN** the run ends as failed, its error naming the video
- **AND** the video waits another second age from that attempt

### Requirement: A Shelved Video Is Asked Again At The Second Age

A shelved video SHALL be asked again only by the first run after `youtube_subtitles_second_age_days`, 28 by default, from its last attempt, whatever came of it. It SHALL stay due and unmarked, and `itgraph yt subtitles --skip` SHALL take it like any other video.

#### Scenario: Not before the second age

- **GIVEN** a shelved video whose last attempt was 27 days ago
- **WHEN** a run finds the videos due
- **THEN** the video is not asked for

#### Scenario: A month later

- **GIVEN** a shelved video whose last attempt was 29 days ago
- **WHEN** a run finds the videos due
- **THEN** it is asked for

#### Scenario: It reads at last

- **GIVEN** a shelved video that, asked again at the second age, has a track in its channel's language
- **WHEN** it is read
- **THEN** the track is kept and the reading recorded, as for any other video

#### Scenario: Skipped by hand

- **GIVEN** a shelved video
- **WHEN** `itgraph yt subtitles --skip` is given its id
- **THEN** the video is recorded as unplayable, saying the operator skipped it
- **AND** no later run asks for it

### Requirement: A Shelved Video Comes After Everything Else Due

In the due order a shelved video SHALL come after every other video due — inside the horizon or past it, never read or read once, failed or not.

#### Scenario: After one that failed once

- **GIVEN** a shelved video due again and a video that has failed once by the route, both inside the horizon and both due
- **WHEN** a run reads
- **THEN** the one that failed once is read first, whatever their lengths

### Requirement: A Run's Error Names The Video It Stopped On

Where a run ends on a video — failed, or halted on YouTube's bot check of its page or of its track — its error SHALL begin with the video's id.

#### Scenario: A track refused

- **GIVEN** a video whose track is answered with 403
- **WHEN** the answer arrives
- **THEN** the run ends, and is recorded as halted with an error naming the video

#### Scenario: A track that cannot be read

- **GIVEN** a video whose track's answer cannot be parsed
- **WHEN** it fails
- **THEN** the run ends as failed, and its error names the video

### Requirement: A Video Is Read Out Of Turn With Fetch

`itgraph yt subtitles --fetch <url|id>` SHALL fetch subtitles for that single stored video, bypassing the first-age gate, `backfill_enabled`, `run_videos`, and `daily_videos`, while honoring an open halt, the 30-day byte budget, and the subtitles proxy route. `--fetch` SHALL be mutually exclusive with `<ref>`, `--limit`, `--resume`, and `--skip`.

#### Scenario: Fetch a young video under zero daily ceiling

- **GIVEN** `youtube_subtitles_daily_videos` at `0` and a stored 6-hour-old video
- **WHEN** `itgraph yt subtitles --fetch <url|id>` runs
- **THEN** its subtitles are fetched through the isolated proxy and a run row is recorded

#### Scenario: Mutually exclusive flags rejected

- **WHEN** `itgraph yt subtitles --fetch <id> --limit 1` runs
- **THEN** the command exits non-zero before accessing the database or proxy

#### Scenario: Urgent fetch meets bot check

- **WHEN** `itgraph yt subtitles --fetch <id>` receives a bot check, 429, or 403
- **THEN** it records a `halted` run and future runs remain halted until `itgraph yt subtitles --resume`
