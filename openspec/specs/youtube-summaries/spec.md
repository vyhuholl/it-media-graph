# youtube-summaries Specification

## Purpose
A summary of every video that has a stored subtitle track — a few sentences in the track's language, written by a model reached over an API, and where the track is English the same in Russian beside it — so that a search finds a video by what it is about as a whole and a reader who writes in Russian is shown the summary in Russian, and the rules that keep that asking slow, small and stoppable.

## Requirements

### Requirement: A Video Is Summarized From One Track

The system SHALL summarize a video from its English track where one is stored, otherwise from its Russian one. A video with no stored track SHALL NOT be summarized.

#### Scenario: A video with both tracks

- **GIVEN** a video with an English track and a Russian one stored
- **WHEN** its subtitles are summarized
- **THEN** the summary is made from the English track alone

#### Scenario: A video with Russian alone

- **GIVEN** a video with a Russian track and no English one
- **WHEN** its subtitles are summarized
- **THEN** the summary is made from the Russian track

#### Scenario: A video with no track

- **GIVEN** a video with a title and a description and no stored track
- **WHEN** a run finds videos due
- **THEN** the video is not among them

### Requirement: A Summary Is Prose In The Track's Language

A stored summary SHALL be the model's answer as it was given, trimmed of the whitespace around it: connected prose of a few sentences, in the language of the track it was made from. The request SHALL name that language and ask for at most `youtube_summaries_max_words` words, 120 by default, and for no list, no heading and no preamble. The model may run past it and is stored as it came; an answer that is empty, cut off by its length, or longer than three times the limit SHALL NOT be stored.

#### Scenario: What the request asks

- **WHEN** a video's English track is sent
- **THEN** the request asks for a summary in English of at most 120 words, in connected sentences

#### Scenario: A Russian track

- **WHEN** a video's Russian track is sent
- **THEN** the request asks for the summary in Russian

#### Scenario: An answer far past the limit

- **GIVEN** an answer of 400 words
- **WHEN** it arrives
- **THEN** it is not stored, and the video is refused with the answer's length as the reason

#### Scenario: An answer cut off

- **GIVEN** an answer the model stopped writing at its limit of tokens
- **WHEN** it arrives
- **THEN** it is not stored, and the video is refused

### Requirement: What Is Sent Of A Video

The request SHALL carry the video's title, its description and its track's lines joined in order without their timings, and nothing else of the database: no note, no review and nothing of the operator's.

#### Scenario: What a request holds

- **GIVEN** a video with a title, a description and a track of 600 lines
- **WHEN** the track is summarized
- **THEN** the request holds the title, the description and the 600 lines' texts in order, and no start and no duration

#### Scenario: Nothing of the operator's

- **WHEN** a track is summarized
- **THEN** nothing a person wrote into the database is sent: no review, no note and no reason

### Requirement: The Provider Is Configuration

The pass SHALL ask the model `youtube_summaries_model` at `youtube_summaries_base_url` with the key `youtube_summaries_api_key`, through an OpenAI-compatible chat completion. Whatever `youtube_summaries_request_extra` holds SHALL be added to the request's body, for a provider's own switches.

#### Scenario: Another provider

- **GIVEN** another provider's address, key and model set as inputs
- **WHEN** a run asks for a summary
- **THEN** the request goes to that address with that key and that model, and no code changes

#### Scenario: A provider's own switch

- **GIVEN** `youtube_summaries_request_extra` holding a switch of the provider
- **WHEN** a request is made
- **THEN** the switch is in its body beside the model and the messages

### Requirement: The Pass Refuses Without Its Key

With no key configured, the command SHALL exit non-zero naming what is missing, before any request and before any run is recorded.

#### Scenario: A run by hand without a key

- **GIVEN** no summaries key configured
- **WHEN** `itgraph yt summarize` is run
- **THEN** it exits non-zero, naming the missing key
- **AND** no request is made and no run is recorded

### Requirement: No Log Or Record Holds The Key

The key SHALL appear in no run's error and in no log line. A provider's message that echoes it SHALL be recorded with it replaced.

#### Scenario: A message that echoes the key

- **GIVEN** a provider answering an error whose message holds the key it was given
- **WHEN** the run records the error
- **THEN** the stored error holds a mark where the key was

### Requirement: A Video Is Summarized Once, Again When Its Track Changes

A video's summary SHALL name the track it was made from — its language and the time it was read — and the model that wrote it. A track replaced by a better one, the arrival of the video's English track, or another configured model SHALL summarize the video again, whole. While its track and the model stay, a video MUST NOT be summarized again. A track removed SHALL take the summary made from it.

#### Scenario: A better track replaces the stored one

- **GIVEN** a video summarized from a generated track, and a reading that stores a track written by hand in its place
- **WHEN** the pass runs
- **THEN** the video is summarized again from the track written by hand

#### Scenario: The English track arrives

- **GIVEN** a video summarized from its Russian track, and a later reading that stores its English track
- **WHEN** the pass runs
- **THEN** it is summarized again from the English track

#### Scenario: An unchanged track is left alone

- **GIVEN** a video whose track was not replaced by its second reading
- **WHEN** the pass runs
- **THEN** the video is not summarized again

#### Scenario: Another model is configured

- **GIVEN** summaries written by one model, and inputs naming another
- **WHEN** the pass runs
- **THEN** the videos are summarized again under the new model's name

#### Scenario: The track a summary was made from is removed

- **GIVEN** a video whose summarized track is removed, its other track still stored
- **WHEN** the pass runs
- **THEN** the old summary is gone, and the video is summarized from the track that remains

### Requirement: The Stock Is Off Until Switched On

While the backfill is off, scheduled selection SHALL pick a video only while the poll loop still tracks it, unless the video is in the urgent queue. Switched on, a video of any age with a stored track SHALL be due. The switch SHALL be an input of the role, off by default.

#### Scenario: Off

- **GIVEN** the backfill off, and a video 60 days old with a stored track that was never summarized and is not urgently queued
- **WHEN** a run finds videos due
- **THEN** the video is not asked for

#### Scenario: Off, and a video the loop still tracks

- **GIVEN** the backfill off, and a video 10 days old with a stored track that was never summarized
- **WHEN** a run finds videos due
- **THEN** its subtitles are summarized

#### Scenario: Off, and an urgent video past the horizon

- **GIVEN** the backfill off, and a video 60 days old in `yt_urgent_videos` with a stored searchable track
- **WHEN** a scheduled run finds videos due
- **THEN** the queued urgent video is summarized

#### Scenario: On

- **GIVEN** the backfill on, and a video 60 days old with a stored track that was never summarized
- **WHEN** a run finds videos due
- **THEN** its subtitles are summarized

### Requirement: Videos Inside The Horizon Are Summarized Before The Stock's

Except for queued urgent videos (which come first FIFO by `queued_at`), while the backfill is on, a video the poll loop still tracks SHALL be summarized before any video past its horizon, whatever their lengths. Within each group the order SHALL be as the other requirements say.

#### Scenario: Urgent queued video beats inside-horizon and stock videos

- **GIVEN** the backfill on, a due inside-horizon video, a stock video, and an urgent video queued in `yt_urgent_videos`
- **WHEN** a run summarizes
- **THEN** the urgent queued video is summarized first

#### Scenario: A new video and an old long one

- **GIVEN** the backfill on, a ten-minute video ten days old that was never summarized and a five-hour video two years old that was never summarized
- **WHEN** a run summarizes
- **THEN** the ten-minute video is summarized first

### Requirement: Due Videos Are Summarized Longest First

The videos due SHALL be summarized with those that have never failed on the route before any that has, longest first in each group, and among those of one length the newest first.

#### Scenario: Three lengths

- **GIVEN** three videos due, of 50, 5 and 20 minutes
- **WHEN** a run summarizes them
- **THEN** they are summarized in the order 50, 20, 5 minutes

#### Scenario: One length

- **GIVEN** two videos due of one length, one a day old and the other a week
- **WHEN** a run summarizes them
- **THEN** the day-old one is first

#### Scenario: One that failed

- **GIVEN** three videos due, of 50, 5 and 20 minutes, the one of 50 having failed once
- **WHEN** a run summarizes them
- **THEN** they are summarized in the order 20, 5, 50 minutes

### Requirement: Nothing Paces The Pass But Itself

The pass SHALL ask for one video at a time, never two requests at once, and SHALL wait `youtube_summaries_gap_seconds`, 1 by default, between the end of one request and the start of the next. Of a video it SHALL make one request, and more only after an overload or an answer of 5xx.

#### Scenario: Two videos due

- **GIVEN** two videos due
- **WHEN** a run summarizes them
- **THEN** the second request begins no earlier than the gap that follows the end of the first

#### Scenario: What a video costs

- **WHEN** a video is summarized
- **THEN** one request is made, and the tokens the answer names are counted

#### Scenario: A video asked again

- **GIVEN** a video whose first request is answered 429 with the code `1305`, and whose second is answered 200
- **WHEN** the second answer arrives
- **THEN** the video is summarized, and the run reads on
- **AND** two requests were made for it, twenty seconds apart

#### Scenario: A video asked again after a 5xx

- **GIVEN** a video whose first request is answered 500, and whose second is answered 200
- **WHEN** the second answer arrives
- **THEN** the video is summarized, and the run reads on
- **AND** two requests were made for it, twenty seconds apart

### Requirement: A Daily Ceiling Of Videos

A run SHALL summarize at most `youtube_summaries_run_videos` videos, 150 by default — an input of the role, as the daily ceiling is. Once the videos asked in the last 24 hours reach `youtube_summaries_daily_videos` — an input of the role, 0 by default — the pass SHALL ask for none. A video counts as asked when a request was made for it, whatever came of it, and once. What a ceiling leaves SHALL stay due.

#### Scenario: The default

- **GIVEN** the daily ceiling at 0 and videos due
- **WHEN** a run finds them
- **THEN** no request is made
- **AND** the run is recorded as complete

#### Scenario: The ceiling reached

- **GIVEN** the daily ceiling at 1,000 and 1,000 videos asked for in the last 24 hours
- **WHEN** a run finds 200 more due
- **THEN** it asks for none
- **AND** once enough of those are more than 24 hours old, they are summarized

#### Scenario: A run's own bound

- **GIVEN** 700 videos due, the daily ceiling above that and the run's bound at 150
- **WHEN** a run summarizes
- **THEN** it asks for 150
- **AND** the next run asks for the next 150

#### Scenario: What the day has left

- **GIVEN** the daily ceiling at 5, one video asked for in the last 24 hours and ten videos due
- **WHEN** a run summarizes
- **THEN** it asks for four
- **AND** the next run asks for none, saying the day's ceiling is spent

### Requirement: A Monthly Budget Of Tokens

The pass SHALL count the input and the output tokens every answer names, and SHALL ask for no video once the tokens of the last 30 days reach `youtube_summaries_monthly_tokens` — an input of the role, 0 by default.

#### Scenario: The default

- **GIVEN** the monthly budget at 0 and a video due
- **WHEN** a run finds it
- **THEN** no request is made, and the run is recorded as complete

#### Scenario: The budget reached

- **GIVEN** the tokens of the last 30 days at the budget
- **WHEN** a run finds videos due
- **THEN** it asks for none
- **AND** once enough of those tokens are more than 30 days old, it asks again

### Requirement: A 429 Ends The Run And Is Waited Out

A 429 that carries none of the halting codes SHALL end the run: at once, or on the third overload in a row. It SHALL be recorded as rate-limited, with the moment until which no run makes a request: `youtube_summaries_retry_minutes`, 30 by default, after the run ended, or the moment a `Retry-After` names where it is later. No video SHALL be marked by it beyond the count of the day's ceiling. No other 429 SHALL be retried in that run, and no other key, model or address tried in its place.

#### Scenario: The third video of a run

- **GIVEN** two videos summarized in a run
- **AND** a third whose request is answered 429 with a code that names a limit
- **WHEN** the answer arrives
- **THEN** the run ends, and is recorded as rate-limited
- **AND** the first two keep their summaries, and the third is still due

#### Scenario: A later run while the wait lasts

- **GIVEN** a run rate-limited a quarter of an hour ago
- **WHEN** the schedule starts another
- **THEN** it makes no request, and is recorded as rate-limited, waiting until the same moment

#### Scenario: A Retry-After longer than the wait

- **GIVEN** a 429 whose answer carries a `Retry-After` of two hours
- **WHEN** the run ends
- **THEN** no run makes a request for two hours

#### Scenario: After the wait

- **GIVEN** a run rate-limited 31 minutes ago, and a video due
- **WHEN** a run starts
- **THEN** it asks for the video

### Requirement: A Refused Key Or A Flagged Account Halts Until Resumed

A 401, a 403, or a 429 whose error code is among `youtube_summaries_halting_codes` SHALL end the run at once. It SHALL be recorded, and no later run SHALL make any request until `itgraph yt summarize --resume` is run. Nothing SHALL be retried, and no other key, model or address tried in its place. By default the codes are `1113`, `1309`, `1311`, `1313`, `1314` and `1315`: no balance, a plan or a package expired, a plan without the model, an account flagged, a key for enterprise coding alone.

#### Scenario: The key is refused

- **GIVEN** a key the provider no longer accepts
- **WHEN** a request is answered 401
- **THEN** the run ends, and is recorded as halted

#### Scenario: The account is flagged

- **GIVEN** `youtube_summaries_halting_codes` holding `1313`
- **WHEN** a request is answered 429 with the error code `1313`
- **THEN** the run ends, and is recorded as halted

#### Scenario: A plan without the model

- **GIVEN** the default `youtube_summaries_halting_codes`
- **WHEN** a request is answered 429 with the error code `1311`
- **THEN** the run ends, and is recorded as halted

#### Scenario: A later run while halted

- **GIVEN** a run halted and not resumed
- **WHEN** the schedule starts another
- **THEN** it makes no request, and is recorded as halted

#### Scenario: Resumed

- **GIVEN** a run halted
- **WHEN** `itgraph yt summarize --resume` is run
- **THEN** the resume is recorded
- **AND** the next run asks

### Requirement: A Failure Ends The Run And Leaves The Video Due

An answer of 5xx SHALL first be asked again, up to `youtube_summaries_failure_retries` times, 2 by default, `youtube_summaries_overload_seconds` apart. A timeout, a connection that fails, and a 5xx once its asking-again is spent SHALL end the run as failed, leave the video due and count the failure against it. Nothing SHALL be marked by it beyond that count. Whatever ends a run on a video, its error SHALL name the video.

#### Scenario: A timeout

- **GIVEN** two videos summarized in a run
- **AND** a third whose request times out
- **WHEN** the run ends
- **THEN** the first two keep their summaries, the third is still due with one failure, and the error names the third
- **AND** the third was asked for once

#### Scenario: A provider's 500

- **GIVEN** a request answered 500 at every asking
- **WHEN** the asking-again is spent
- **THEN** the run ends as failed, and the video is due still
- **AND** its record counts three requests

#### Scenario: A 500 that clears

- **GIVEN** a video whose request is answered 500, and its second, twenty seconds later, 200
- **WHEN** the second answer arrives
- **THEN** the video is summarized, and the run reads on
- **AND** no failure is counted against it

### Requirement: From The Second Failure The Run Reads On

The second time the route fails on one video, under one track and one model, the video SHALL be refused — recorded with the reason, asked for no more while that track and that model stay — and the run SHALL read on.

#### Scenario: The first failure

- **GIVEN** a video the route has never failed on
- **WHEN** its request fails
- **THEN** the run ends as failed

#### Scenario: The second

- **GIVEN** the same video, failed once and never summarized since
- **WHEN** its request fails again
- **THEN** the video is recorded as refused, and the run reads on to the next video

#### Scenario: A success clears the count

- **GIVEN** a video that failed once and was then summarized
- **WHEN** its track changes and the route fails on the new track
- **THEN** it is a first failure, and the run ends as failed

### Requirement: A Video That Is Refused Is Recorded, Not Retried

A request the provider answers 400, an answer that cannot be stored, and a track longer than `youtube_summaries_max_chars`, which is never asked for, SHALL be recorded as refused, with the reason, and the video SHALL NOT be asked for again while its track and its model stay. The run SHALL carry on. Refusals in a row SHALL end the run as failed once there are three: what is refused whatever the video is a request or an answer the pass has wrong.

#### Scenario: A track too long

- **GIVEN** a video whose track is longer than `youtube_summaries_max_chars`
- **WHEN** a run reaches it
- **THEN** no request is made for it, it is recorded as refused with that reason, and the run reads on

#### Scenario: A request the provider will not take

- **GIVEN** a video whose request is answered 400
- **WHEN** the answer arrives
- **THEN** the video is recorded as refused with the provider's message, and the run reads on

#### Scenario: Two, then a good one

- **GIVEN** a run that has refused two videos in a row
- **WHEN** a third is summarized
- **THEN** the run carries on

#### Scenario: Three in a row

- **GIVEN** a run that has refused two videos in a row
- **WHEN** a third is refused
- **THEN** the run ends as failed, naming the three

### Requirement: A Track With Nothing To Say Is Refused

A stored track with no line that carries text SHALL be recorded as refused, with that reason, and asked for no more while it stays as it is.

#### Scenario: Only sound tags

- **GIVEN** a video whose track holds lines and none with a text
- **WHEN** a run reaches it
- **THEN** no request is made for it, it is recorded as refused with that reason, and the run reads on

### Requirement: A Refused Video Is Asked Again By Hand

`itgraph yt summarize --retry <video>` SHALL clear the video's refusal and its failures, so that it is due again. For a video that is not stored it SHALL change nothing and exit non-zero.

#### Scenario: Retried

- **GIVEN** a video recorded as refused
- **WHEN** `itgraph yt summarize --retry` is run with its link or id
- **THEN** the refusal is gone, and the next run finds the video due

#### Scenario: No such video

- **WHEN** `itgraph yt summarize --retry` is run for a video that is not stored
- **THEN** the command exits non-zero and changes nothing

### Requirement: Each Run Is Recorded

Every run SHALL be recorded once, at its end: when it started and ended, how it ended — complete, rate-limited, halted or failed — how many videos were due, summarized and refused, the requests it made, the tokens it spent, its error, the moment it waits until and when it was resumed. A process killed part way SHALL leave no row.

#### Scenario: A completed run

- **WHEN** a run summarizes twelve videos and ends with nothing due
- **THEN** one row says so: complete, twelve summarized, the requests it made and the tokens it spent

#### Scenario: A run that is killed

- **GIVEN** a run killed before its end
- **WHEN** its rows are read
- **THEN** there is none of it, and the videos it summarized keep their summaries

### Requirement: A Run By Hand Is Bounded And Reports

`itgraph yt summarize --limit N` SHALL ask for at most N videos whatever the day's ceiling, the month's budget and the run's minutes; what it asks for SHALL count towards both ceilings. The command SHALL print one line of what the run did and say how it ended.

#### Scenario: Under both ceilings at zero

- **GIVEN** the daily ceiling and the monthly budget at 0, videos due and `--limit 3`
- **WHEN** the command is run
- **THEN** at most three videos are asked for
- **AND** the line says how many were summarized and how the run ended

#### Scenario: A run by hand that halts

- **GIVEN** a run by hand that ends halted
- **WHEN** the command ends
- **THEN** it says that nothing more is asked until `--resume`

#### Scenario: Past the minutes

- **GIVEN** the run's minutes at 40, three videos due and `--limit 3`
- **AND** the fortieth minute of the run passed before the third is asked for
- **WHEN** the third would be asked for
- **THEN** it is asked for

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

### Requirement: An Overload Is Asked Again Inside The Run

A 429 whose error code is in `youtube_summaries_overload_codes`, `1305` by default, is an overload: a moment, which waiting mends, where a cap is not. The pass SHALL wait `youtube_summaries_overload_seconds`, 20 by default, and ask again, up to `youtube_summaries_overload_retries` times, 9 by default. Each request SHALL count in the run's record, the video once against the day's ceiling, and the run's error SHALL name the code.

#### Scenario: An overload that clears

- **GIVEN** a video whose first request is answered 429 with the code `1305`
- **AND** its second, twenty seconds later, answered 200
- **WHEN** the second answer arrives
- **THEN** the video is summarized, and the run reads on

#### Scenario: An overload that stays

- **GIVEN** a video whose every request is answered 429 with the code `1305`, and a second video due
- **WHEN** the ninth asking-again is answered so
- **THEN** the pass waits the pause and the gap, and asks for the second video
- **AND** ten requests were made for the first, which is still due with neither a failure nor a refusal, one against the day's ceiling

#### Scenario: A Retry-After inside the retries

- **GIVEN** an overload whose answer carries a `Retry-After` of forty seconds
- **WHEN** the pass asks again
- **THEN** it waits forty seconds, and asks again no more than nine times

#### Scenario: A Retry-After beyond the retries

- **GIVEN** an overload whose answer carries a `Retry-After` of five minutes
- **WHEN** the answer arrives
- **THEN** the run ends at once, rate-limited, and no run asks before that moment

### Requirement: An Outlasted Overload Leaves Its Video Due

An overload that is outlasted, with no `Retry-After` named, SHALL leave its video due — with nothing marked beyond the moment it was asked for — and the run SHALL read on to the next video, after the pause and the gap. A stored summary SHALL end the row of such videos; three in a row SHALL end the run as rate-limited, with the wait, the error naming the three and the code.

#### Scenario: Two that stay, then a summary

- **GIVEN** two videos in a row whose overloads outlasted the retries
- **WHEN** a third is summarized
- **THEN** the run carries on

#### Scenario: Three in a row that stay

- **GIVEN** two videos in a row whose overloads outlasted the retries
- **WHEN** a third's does
- **THEN** the run ends, and is recorded as rate-limited with the half-hour's wait
- **AND** its error names the three and the code `1305`, and its record counts thirty requests
- **AND** the three are still due, and three against the day's ceiling

#### Scenario: A Retry-After on the last try

- **GIVEN** nine askings-again answered 429 with the code `1305`, and a `Retry-After` of forty seconds on the last of them
- **WHEN** that answer arrives
- **THEN** no video more is asked for in that run, and the run is recorded as rate-limited

### Requirement: A Scheduled Run Ends By Its Minutes

A run started without a `--limit` SHALL ask for no video once `youtube_summaries_run_minutes` — an input of the role, 40 by default — have passed since it started, whatever its count of videos leaves. It SHALL then be recorded as complete, saying that the minutes are spent, and the video asked for as they passed SHALL be finished as any other. The summaries Job's deadline SHALL be the minutes and fifteen more.

#### Scenario: The minutes spent

- **GIVEN** the run's minutes at 40, more videos due than one run asks for, and a run at its fortieth minute with two videos summarized
- **WHEN** a third video would be asked for
- **THEN** no request is made for it
- **AND** the run is recorded as complete, and its line says that the minutes are spent
- **AND** the videos left are still due

#### Scenario: A list that ends first

- **GIVEN** the run's minutes at 40 and two videos due
- **WHEN** a run summarizes both in five minutes
- **THEN** it is recorded as complete, and its line says nothing of the minutes

#### Scenario: The video in hand is finished

- **GIVEN** a video asked for at the run's thirty-ninth minute, and answered at its forty-first
- **WHEN** the answer arrives
- **THEN** the video is summarized
- **AND** the run is then recorded as complete, saying that the minutes are spent

#### Scenario: The deadline follows the input

- **GIVEN** `itgraph_yt_summaries_run_minutes` at 30
- **WHEN** the role renders the summaries Job
- **THEN** the Job's deadline is 45 minutes, and its pod reads the setting as 30

### Requirement: A Video Is Summarized Out Of Turn With Fetch

`itgraph yt summarize --fetch <url|id>` SHALL summarize that single stored video from its searchable track, bypassing `run_videos`, `daily_videos`, `monthly_tokens`, `run_minutes`, and `backfill_enabled`, while honoring the API key check, an open halt, existing current-track summaries or refusals, and active `waiting_until` cooldowns, and recording its run row. `--fetch` SHALL be mutually exclusive with `<ref>`, `--limit`, `--resume`, and `--retry`.

#### Scenario: Fetch bypasses daily and monthly ceilings

- **GIVEN** `youtube_summaries_daily_videos` at `0`, `youtube_summaries_monthly_tokens` at `0`, and a stored video with a searchable track
- **WHEN** `itgraph yt summarize --fetch <url|id>` runs
- **THEN** the video is summarized, a run row with spent tokens is recorded, and the summary is printed

#### Scenario: Missing searchable track rejected

- **GIVEN** a stored video in `yt_raw_videos` with no stored subtitle track
- **WHEN** `itgraph yt summarize --fetch <id>` runs
- **THEN** no provider request is made and the command exits non-zero saying no searchable track is stored

#### Scenario: Already summarized or refused under current track and model

- **GIVEN** a video already summarized or refused under its current searchable track and configured model
- **WHEN** `itgraph yt summarize --fetch <id>` runs
- **THEN** no provider request is made and the existing summary or refusal status is reported

#### Scenario: Mutually exclusive options rejected

- **WHEN** `itgraph yt summarize --fetch <id> --limit 1` runs
- **THEN** the command exits non-zero before reaching the database or provider

### Requirement: A Russian Text Is Asked For Beside An English Summary

Where a video is summarized from its English track, the same request SHALL also ask for a text in Russian that says the same: connected sentences of at most `youtube_summaries_max_words` words, written after the English summary and separated from it by a line holding a divider alone. A summary made from a Russian track SHALL be asked for as before and SHALL have no Russian text beside it.

#### Scenario: What the request asks of an English track

- **WHEN** a video's English track is sent
- **THEN** the request asks for the summary in English and, after a line holding the divider alone, a text in Russian that says the same, each of at most 120 words

#### Scenario: A Russian track

- **WHEN** a video's Russian track is sent
- **THEN** the request asks for the summary in Russian alone, and for no second text

### Requirement: An Answer Is Split And Its Russian Part Cannot Refuse The Video

An answer SHALL be split at its divider lines: its first part is the English summary, read as every answer was before, and its second the Russian text, stored beside it. With no divider, it SHALL be split at the first blank line that parts Latin letters from Cyrillic, and is the English summary alone where none does. A Russian text longer than three times the word limit SHALL NOT be stored and SHALL NOT refuse the video. A summary made again SHALL be replaced whole, its Russian text with it.

#### Scenario: Two texts

- **GIVEN** an answer holding an English summary, a line with the divider alone and a text in Russian
- **WHEN** it arrives
- **THEN** the English summary is stored with the Russian text beside it

#### Scenario: No divider, two texts

- **GIVEN** an answer holding an English summary, a blank line and a text in Russian, and no divider
- **WHEN** it arrives
- **THEN** the English summary is stored with the Russian text beside it

#### Scenario: No divider, English alone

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
