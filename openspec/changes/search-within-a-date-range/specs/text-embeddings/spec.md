# Spec Delta

## ADDED Requirements

### Requirement: A Search Takes The Days To Search Within

`itgraph search` SHALL take the days its texts are published within — the last few, or a first day and a last day, either of them optional — and rank only the texts published within them. Given no days it SHALL rank every text. A text's day SHALL be that of its post or of its video's publication, by whichever of the video's vectors it is found.

#### Scenario: The last few days

- **GIVEN** posts published today, yesterday and the day before, by UTC date
- **WHEN** a query is searched with `--days 1`
- **THEN** today's and yesterday's are ranked and the day before's is not

#### Scenario: Today alone

- **GIVEN** posts published today and yesterday
- **WHEN** a query is searched with `--days 0`
- **THEN** today's are ranked and yesterday's are not

#### Scenario: A first day

- **GIVEN** texts published before a day and from that day on
- **WHEN** a query is searched with `--start` set to that day
- **THEN** the texts published from that day on are ranked and none published before it

#### Scenario: A last day

- **GIVEN** texts published up to a day and after it
- **WHEN** a query is searched with `--end` set to that day
- **THEN** the texts published up to and on that day are ranked and none after it

#### Scenario: A first and a last day

- **GIVEN** texts published before, within and after two consecutive days
- **WHEN** a query is searched with `--start` set to the first of them and `--end` to the last
- **THEN** the texts published within the two are ranked, those of the first and of the last among them, and none outside them

#### Scenario: A video outside the days

- **GIVEN** a video published outside the days, whose title and description, summary and a chunk of its subtitles would each rank above the last place printed
- **WHEN** YouTube is searched within the days
- **THEN** the video is not listed

#### Scenario: Nothing published in the days

- **GIVEN** no embedded text published within the days
- **WHEN** a query is searched within them
- **THEN** the command says which days hold nothing and exits cleanly

### Requirement: A Day Is UTC's

A day SHALL be UTC's, which is the date a result prints. The last few days SHALL count back from today by the UTC date, wherever the command runs.

#### Scenario: Today by the UTC date

- **GIVEN** posts published at 23:30 UTC on one day and at 00:30 UTC on the next
- **WHEN** a query is searched with `--days 0` at 01:00 UTC on the next day
- **THEN** the later is ranked and the earlier is not

#### Scenario: A day's edges

- **GIVEN** texts published in the last second before a day, in its first, in its last and in the first second after it
- **WHEN** a query is searched with that day as both its first and its last
- **THEN** the texts published within the day are ranked and those published outside it are not

### Requirement: A Day Is Given As A Date Or As A Moment

A day SHALL be given as a date or as a moment, ISO 8601, and a moment SHALL be taken as the day it falls in: a first day from its first moment and a last day to its last. A moment that names no zone of its own SHALL be UTC's.

#### Scenario: A moment near midnight in another zone

- **GIVEN** texts published on 2026-11-12 and on 2026-11-13, UTC
- **WHEN** a query is searched with `--end 2026-11-13T01:00:00+03:00`
- **THEN** the texts of 2026-11-12 are ranked and those of 2026-11-13 are not

#### Scenario: A moment naming no zone

- **GIVEN** texts published on 2026-11-12 and on 2026-11-13, UTC
- **WHEN** a query is searched with `--start 2026-11-13T01:00:00`
- **THEN** the texts of 2026-11-13 are ranked and those of 2026-11-12 are not

### Requirement: An Impossible Range Is Refused

Before anything is ranked, `itgraph search` SHALL refuse a range that cannot be searched — the last few days given with a first or a last day, a count of days that is negative, a last day before the first, a day that is neither a date nor a moment — and each refusal SHALL name what is wrong.

#### Scenario: Both forms

- **WHEN** a query is searched with `--days` and with `--start` or `--end`
- **THEN** the command exits with an error naming the options and ranks nothing

#### Scenario: A negative count

- **WHEN** a query is searched with `--days -1`
- **THEN** the command exits with an error naming the option and its value and ranks nothing

#### Scenario: A last day before the first

- **WHEN** a query is searched with `--start 2026-11-05` and `--end 2026-11-01`
- **THEN** the command exits with an error naming both days and ranks nothing

#### Scenario: Neither a date nor a moment

- **WHEN** a query is searched with `--start 13.11.2026`
- **THEN** the command exits with an error naming the option and its value and ranks nothing
