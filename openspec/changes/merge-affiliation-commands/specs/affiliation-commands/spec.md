# Spec Delta

## Purpose

The two commands through which the operator reviews affiliation — the report with its source and the family command — and how a channel is named to them, so that a pair on one platform or on both is asked about one way.

## ADDED Requirements

### Requirement: One Report Command With A Source

The system SHALL provide `itgraph affiliates --source <tg|yt|all>`, `all` by default, in place of `itgraph tg affiliates` and `itgraph yt affiliates`, which SHALL be gone. `tg` SHALL print Telegram's report, `yt` YouTube's and `all` both, Telegram first, each as its own command printed it. The two old commands' parameters SHALL keep their names, and `--limit` SHALL bound each source's list.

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

- **GIVEN** more than five pairs awaiting review on each platform
- **WHEN** the report runs with `--limit 5`
- **THEN** at most five pairs of each platform are shown, the highest-scoring ones

#### Scenario: The old names

- **WHEN** `itgraph tg affiliates` or `itgraph yt affiliates` is run
- **THEN** the command line refuses it as a command it does not have

### Requirement: A Shared Parameter Reaches Both Sources

A parameter both reports read SHALL be taken by both when given, and by neither when not given, each source then keeping its own documented default. A parameter only one platform's report reads SHALL be refused under a source that does not read it, the command naming it.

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

### Requirement: One Family Command

The system SHALL provide `itgraph family` in place of `itgraph tg family` and `itgraph yt family`, which SHALL be gone, with their options: no option records a confirmation, `--reject` and `--withdraw` take exactly two channels, `--reject-token` rejects the pending pairs a corroborated token proposed on YouTube, and `--reject-all` names no channel. Each decision SHALL be recorded as the platform's own command recorded it.

#### Scenario: Confirming a pair

- **WHEN** `itgraph family tg:@fake_notes tg:@fake_podcast` runs
- **THEN** the pair is recorded as confirmed, with when it was decided
- **AND** the two channels belong to one family

#### Scenario: Rejecting a pair

- **WHEN** `itgraph family --reject yt:@fake_main yt:@fake_blog` runs
- **THEN** the pair is recorded as rejected, and neither channel's family changes

#### Scenario: A rejection takes two

- **WHEN** `--reject` is given three channels
- **THEN** the command fails, and nothing is written

#### Scenario: Two statements at once

- **WHEN** `--reject` and `--withdraw` are given together
- **THEN** the command fails, and nothing is written

#### Scenario: A token

- **GIVEN** pending pairs that a corroborated token proposed on YouTube
- **WHEN** `itgraph family --reject-token fake_token` runs
- **THEN** each of them is recorded as rejected

#### Scenario: The old names

- **WHEN** `itgraph tg family` or `itgraph yt family` is run
- **THEN** the command line refuses it as a command it does not have

### Requirement: A Channel Is Named With Its Platform

A channel SHALL be named `tg:@name` or `yt:@name`, the `@` optional, or by its id, a Telegram id or a YouTube one. A bare name SHALL be taken as the one channel of the two inventories that carries it; where a channel on each platform carries it, the command SHALL fail asking for the prefixed spelling. A prefixed name its platform's inventory does not hold SHALL fail as an unknown channel does, whatever the other platform holds.

#### Scenario: A bare name on one platform

- **GIVEN** a name that one Telegram channel carries and no YouTube channel does
- **WHEN** the command is given `@fake_notes`
- **THEN** it acts on the Telegram channel

#### Scenario: A bare name on both platforms

- **GIVEN** a name that a Telegram channel and a YouTube channel each carry
- **WHEN** the command is given `@fake_notes`
- **THEN** it fails, asking for `tg:@fake_notes` or `yt:@fake_notes`
- **AND** nothing is written

#### Scenario: The prefixed name, though one platform carries it

- **GIVEN** a name that one Telegram channel carries and no YouTube channel does
- **WHEN** the command is given `tg:@fake_notes`
- **THEN** it acts on the Telegram channel

#### Scenario: A prefixed name its platform does not hold

- **GIVEN** a name that a Telegram channel carries and no YouTube channel does
- **WHEN** the command is given `yt:@fake_notes`
- **THEN** the command fails, naming YouTube
- **AND** nothing is written, and the Telegram channel is not acted on

#### Scenario: By id

- **WHEN** the command is given a Telegram id and a YouTube id
- **THEN** it acts on the Telegram channel of the one and the YouTube channel of the other

#### Scenario: An unknown bare name

- **GIVEN** a name that neither inventory holds
- **WHEN** the command is given `@fake_nobody`
- **THEN** the command fails, and nothing is written

### Requirement: Channels Of Both Platforms In One Statement

A statement of `itgraph family` SHALL name channels of one platform: one naming a Telegram channel and a YouTube one SHALL fail, and nothing SHALL be written. `--reject-all` alone is a statement about both platforms.

#### Scenario: One channel of each platform

- **WHEN** `itgraph family tg:@fake_notes yt:@fake_podcast` runs
- **THEN** the command fails, naming the two platforms
- **AND** nothing is written

#### Scenario: Both platforms at once

- **WHEN** `itgraph family --reject-all` runs and is confirmed
- **THEN** it is a statement about every pair the review list shows, on Telegram and on YouTube alike

### Requirement: Bulk Rejection Covers Every Platform

`itgraph family --reject-all` SHALL, after one typed confirmation stating how many pairs each platform awaits, reject every pending pair the review list shows on each platform — on Telegram a pair with a channel in scope, on YouTube a pair with a seed on a side — and leave every hidden pair and every decided pair exactly as it was.

#### Scenario: Both platforms

- **GIVEN** shown pending pairs on Telegram and on YouTube, and hidden ones on each
- **WHEN** `itgraph family --reject-all` runs and is confirmed
- **THEN** every shown pending pair on each platform is recorded as rejected, with when it was decided
- **AND** every hidden pair stays pending

#### Scenario: The confirmation names each platform

- **WHEN** the bulk rejection asks to proceed
- **THEN** it states how many pairs Telegram awaits and how many YouTube does
- **AND** that undoing a rejection is one pair at a time
- **AND** only the word `yes` proceeds; any other answer writes nothing on either platform

#### Scenario: Nothing to reject

- **GIVEN** no shown pending pair on either platform
- **WHEN** `itgraph family --reject-all` runs
- **THEN** it writes nothing and asks nothing

### Requirement: The Printed Confirmation Names Each Channel's Platform

The ready-to-run line the review list prints SHALL name every channel with its platform — `itgraph family tg:@fake_notes tg:@fake_podcast` — so that the line runs as printed whatever else its names name.

#### Scenario: A Telegram pair

- **GIVEN** a Telegram pair awaiting review
- **WHEN** `itgraph affiliates --source tg` prints it
- **THEN** the line under it reads `itgraph family tg:@fake_notes tg:@fake_podcast`
- **AND** run as printed, it confirms that pair

#### Scenario: A YouTube group

- **GIVEN** a corroborated group on YouTube awaiting review
- **WHEN** `itgraph affiliates --source yt` prints it
- **THEN** the line under it names each of its channels with the `yt:` prefix
- **AND** run as printed, it confirms every pair among them

#### Scenario: A name both inventories hold

- **GIVEN** a Telegram pair one of whose channels has a username that a YouTube channel carries too
- **WHEN** the report prints the pair's line, and it is run as printed
- **THEN** the Telegram pair is confirmed
- **AND** the YouTube channel is not touched
