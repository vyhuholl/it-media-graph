# Spec Delta

## MODIFIED Requirements

### Requirement: One Report Command With A Source

The system SHALL provide `itgraph affiliates --source <tg|yt|cross|all>`, `all` by default, in place of `itgraph tg affiliates` and `itgraph yt affiliates`, which SHALL be gone. `tg` SHALL print Telegram's report, `yt` YouTube's, `cross` the report of the pairs across the platforms, and `all` every one, Telegram first. The two old commands' parameters SHALL keep their names, and `--limit` SHALL bound each source's list.

#### Scenario: One platform's report

- **WHEN** the report runs with `--source yt`
- **THEN** it prints YouTube's coverage, summary line and review list
- **AND** nothing of Telegram's

#### Scenario: Both platforms

- **WHEN** the report runs with no source
- **THEN** it prints Telegram's report and then YouTube's

#### Scenario: A parameter by its name

- **GIVEN** a parameter the Telegram report takes
- **WHEN** the report runs with `--source tg` and that parameter
- **THEN** the report is computed under it, as `itgraph tg affiliates` computed it

#### Scenario: A bound on the list

- **GIVEN** more than five pairs awaiting review on each source
- **WHEN** the report runs with `--limit 5`
- **THEN** at most five pairs of each source are shown, the highest-scoring ones

#### Scenario: The old names

- **WHEN** `itgraph tg affiliates` or `itgraph yt affiliates` is run
- **THEN** the command line refuses it as a command it does not have

#### Scenario: The pairs across the platforms alone

- **WHEN** the report runs with `--source cross`
- **THEN** it prints the coverage, the summary line and the review list of the pairs across the platforms
- **AND** nothing of the platforms' own pairs

#### Scenario: Every source

- **WHEN** the report runs with `--source all`
- **THEN** it prints Telegram's report, YouTube's and the report of the pairs across the platforms

### Requirement: A Shared Parameter Reaches Both Sources

A parameter both reports read SHALL be taken by both when given, and by neither when not given, each source then keeping its own documented default. A parameter only one report reads SHALL be refused under a source that does not read it, the command naming it.

#### Scenario: Given, to both

- **GIVEN** `--min-token-coverage 0.7`, which both reports read
- **WHEN** the report runs with no source
- **THEN** Telegram's report and YouTube's are both computed under it

#### Scenario: Not given

- **WHEN** the report runs with no parameter
- **THEN** each report states the values its own platform's defaults gave, as before

#### Scenario: A parameter no asked source reads

- **WHEN** the report runs with `--source yt` and `--max-share`, which the Telegram report alone reads
- **THEN** the command fails, naming `--max-share`
- **AND** nothing is written

#### Scenario: One platform's parameter under all

- **WHEN** the report runs with no source and `--max-corroborated-channels`, which the YouTube report alone reads
- **THEN** the command runs, and YouTube's report is computed under it

#### Scenario: A parameter of the pairs across the platforms

- **WHEN** the report runs with `--source tg` and `--min-videos`, which the report of the pairs across the platforms alone reads
- **THEN** the command fails, naming `--min-videos`
- **AND** nothing is written

### Requirement: Channels Of Both Platforms In One Statement

A statement of `itgraph family` MAY name channels of both platforms. Every pair among the channels named SHALL be recorded: two channels of one platform in that platform's pairs, as its own command recorded them, and a Telegram channel with a YouTube one as `cross-platform-affiliation` states it.

#### Scenario: One channel of each platform

- **GIVEN** a YouTube channel the inventory holds
- **WHEN** `itgraph family tg:@fake_notes yt:@fake_podcast` runs
- **THEN** the pair across the platforms is recorded as confirmed, with when it was decided
- **AND** the two channels belong to one family

#### Scenario: Both platforms at once

- **WHEN** `itgraph family --reject-all` runs and is confirmed
- **THEN** it is a statement about every pair the review list shows: Telegram's, YouTube's and the pairs across the platforms alike

#### Scenario: A group of both platforms

- **WHEN** `itgraph family tg:@fake_notes tg:@fake_blog yt:@fake_podcast` runs
- **THEN** the two Telegram channels are recorded as one confirmed pair in Telegram's pairs
- **AND** each of them is recorded as a confirmed pair with the YouTube channel, across the platforms
- **AND** all three channels belong to one family

#### Scenario: A YouTube channel the inventory does not hold

- **WHEN** `itgraph family tg:@fake_notes yt:UCfakeChannel0000000000b` runs, and the inventory does not hold the YouTube channel
- **THEN** the command fails as for an unknown channel
- **AND** nothing is written

### Requirement: Bulk Rejection Covers Every Platform

`itgraph family --reject-all` SHALL, after one typed confirmation stating how many pairs each list awaits, reject every pending pair the review list shows on each list — on Telegram a pair with a channel in scope, on YouTube and among the pairs across the platforms a pair with a seed on a side — and leave every hidden pair and every decided pair exactly as it was.

#### Scenario: Both platforms

- **GIVEN** shown pending pairs on Telegram and on YouTube, and hidden ones on each
- **WHEN** `itgraph family --reject-all` runs and is confirmed
- **THEN** every shown pending pair on each platform is recorded as rejected, with when it was decided
- **AND** every hidden pair stays pending

#### Scenario: The confirmation names each platform

- **WHEN** the bulk rejection asks to proceed
- **THEN** it states how many pairs Telegram awaits, how many YouTube does, and how many the pairs across the platforms do
- **AND** that undoing a rejection is one pair at a time
- **AND** only the word `yes` proceeds; any other answer writes nothing on any list

#### Scenario: Nothing to reject

- **GIVEN** no shown pending pair on any list
- **WHEN** `itgraph family --reject-all` runs
- **THEN** it writes nothing and asks nothing

#### Scenario: The pairs across the platforms

- **GIVEN** a cross pair awaiting review with a seed on a side, and one with none
- **WHEN** `itgraph family --reject-all` runs and is confirmed
- **THEN** the first is recorded as rejected
- **AND** the second stays pending
