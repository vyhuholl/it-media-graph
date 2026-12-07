# Spec Delta

## MODIFIED Requirements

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

### Requirement: A 429 Ends The Run And Is Waited Out

A 429 that carries none of the halting codes SHALL end the run: at once, or once an overload is outlasted. It SHALL be recorded as rate-limited, with the moment until which no run makes a request: `youtube_summaries_retry_minutes`, 30 by default, after the run ended, or the moment a `Retry-After` names where it is later. No video SHALL be marked by it beyond the count of the day's ceiling. No other 429 SHALL be retried in that run, and no other key, model or address tried in its place.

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

## ADDED Requirements

### Requirement: An Overload Is Asked Again Inside The Run

A 429 whose error code is in `youtube_summaries_overload_codes`, `1305` by default, is an overload: a moment, which waiting mends, where a cap is not. The pass SHALL wait `youtube_summaries_overload_seconds`, 20 by default, and ask again, up to `youtube_summaries_overload_retries` times, 9 by default. Each request SHALL count in the run's record, the video once against the day's ceiling, and the run's error SHALL name the code.

#### Scenario: An overload that clears

- **GIVEN** a video whose first request is answered 429 with the code `1305`
- **AND** its second, twenty seconds later, answered 200
- **WHEN** the second answer arrives
- **THEN** the video is summarized, and the run reads on

#### Scenario: An overload that stays

- **GIVEN** a video whose every request is answered 429 with the code `1305`
- **WHEN** the ninth asking-again is answered so
- **THEN** the run ends, and is recorded as rate-limited with the half-hour's wait
- **AND** its error names the code `1305`, and its record counts ten requests
- **AND** the video is still due, and one against the day's ceiling

#### Scenario: A Retry-After inside the retries

- **GIVEN** an overload whose answer carries a `Retry-After` of forty seconds
- **WHEN** the pass asks again
- **THEN** it waits forty seconds, and asks again no more than nine times

#### Scenario: A Retry-After beyond the retries

- **GIVEN** an overload whose answer carries a `Retry-After` of five minutes
- **WHEN** the answer arrives
- **THEN** the run ends at once, rate-limited, and no run asks before that moment
