# Spec Delta

## MODIFIED Requirements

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

## ADDED Requirements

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
