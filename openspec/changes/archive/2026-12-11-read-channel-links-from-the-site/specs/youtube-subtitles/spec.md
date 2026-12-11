# Spec Delta

## MODIFIED Requirements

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

### Requirement: Nothing Is Presented As A Person

The pass SHALL sign in to nothing and use no token of YouTube's. It SHALL ask through the engine as an unnamed client: the engine sets itself the two cookies an unnamed visitor's page sets — consent and language — and nothing of an account's is sent.

#### Scenario: What the pass holds

- **WHEN** the pass makes a request to YouTube's site
- **THEN** it carries no credential and no token of YouTube's
- **AND** no cookie but the two the engine set itself
