# Spec Delta

## MODIFIED Requirements

### Requirement: A Run Is Bounded By Its Limit

`itgraph yt channel-links` SHALL read at most `--limit` channels in a run. A run by hand SHALL state its limit or refuse before any request; a scheduled run's limit is the role's input. The channels due SHALL be those of the inventory with no stored reading and not shelved, seeds before the rest and by id among each.

#### Scenario: Bounded

- **GIVEN** five channels due and a limit of three
- **WHEN** the run ends
- **THEN** three are read and two stay due

#### Scenario: No limit

- **WHEN** `itgraph yt channel-links` runs with neither a channel nor a limit
- **THEN** it exits non-zero, saying so
- **AND** it makes no request

#### Scenario: Seeds first

- **GIVEN** two seeds and three other channels due, their ids mixed
- **WHEN** a run reads with a limit of two
- **THEN** it reads the two seeds, the lower id first

#### Scenario: A channel read is not read again

- **GIVEN** a channel with a stored reading
- **WHEN** a run looks for the channels due
- **THEN** that channel is not among them

#### Scenario: A shelved channel is not due

- **GIVEN** a channel whose page ended three runs failed
- **WHEN** a run looks for the channels due
- **THEN** that channel is not among them

#### Scenario: A scheduled run reads under the role's limit

- **GIVEN** the job of the reader, with the role's limit
- **WHEN** it runs
- **THEN** it reads at most that many channels

### Requirement: A Failure Ends The Run And Leaves The Channel Due

An answer that is neither YouTube's refusal nor the channel's page — a connection that cannot be made, YouTube's consent interstitial, a page that cannot be read as that channel's — SHALL end the run failed, naming the channel, and store nothing of it. The channel SHALL stay due, and after the third such end SHALL be shelved: no longer due, and counted in every run's line. A page past 16 MiB SHALL not be read as a channel's page.

#### Scenario: A page that is not the channel's

- **GIVEN** a channel whose answer carries no page of that channel
- **WHEN** it is read
- **THEN** the run ends failed, naming the channel
- **AND** nothing is stored of it, and it is due again

#### Scenario: The consent interstitial

- **GIVEN** an address YouTube answers with its consent interstitial instead of a channel's page
- **WHEN** a run reads a channel through it
- **THEN** the run ends failed, naming the channel
- **AND** nothing is stored of it

#### Scenario: A page past the ceiling

- **GIVEN** a channel whose page is past 16 MiB
- **WHEN** it is read
- **THEN** the run ends failed, naming the channel
- **AND** nothing is stored of it

#### Scenario: The third failure shelves the channel

- **GIVEN** two runs ended failed on one channel's page
- **WHEN** a third ends failed on it
- **THEN** the channel is shelved: no run asks for it again
- **AND** nothing is stored of it in the readings

#### Scenario: A failure counted for its channel alone

- **GIVEN** a run ended failed on one channel's page
- **WHEN** the next run looks for the channels due
- **THEN** that channel and every other one are due

#### Scenario: A shelved channel printed by id

- **GIVEN** a shelved channel
- **WHEN** `itgraph yt channel-links <id>` runs for it
- **THEN** it says the channel is shelved, after how many failed runs, and the error

#### Scenario: A refusal is not a failure

- **GIVEN** a channel whose page YouTube answered with an error alert
- **WHEN** it is read
- **THEN** its refusal is recorded and counts for no shelving

### Requirement: A Run Reports Counts And Names No Channel

A run SHALL print one line and nothing that names a channel: how many channels were due and read; of those read, how many list links, list a link to Telegram, name by one a channel the inventory holds, name one the channel's own stored description does not, name by one a username the inventory does not hold, and list an invite link; how many channels are shelved; and its requests, its bytes and how it ended.

#### Scenario: The line

- **GIVEN** a run that read three channels
- **WHEN** it ends
- **THEN** its line states each count, and `complete`, `halted` or `failed`
- **AND** names no channel, no title and no link

#### Scenario: A link the description names already

- **GIVEN** a channel whose stored description carries `t.me/fake_notes`, and whose page lists the same link
- **AND** a Telegram channel in the inventory whose username is `fake_notes`
- **WHEN** a run reads it
- **THEN** it is counted as naming a Telegram channel, and not as one the description does not name

#### Scenario: A link only the page lists

- **GIVEN** a channel whose stored description carries no Telegram link, and whose page lists `t.me/fake_notes`
- **AND** a Telegram channel in the inventory whose username is `fake_notes`
- **WHEN** a run reads it
- **THEN** it is counted as naming a Telegram channel the description does not name

#### Scenario: An invite link

- **GIVEN** a channel whose page lists a `t.me/+…` link
- **WHEN** it is read
- **THEN** it is counted as a link to Telegram and as an invite link
- **AND** it names no channel

#### Scenario: A link naming a channel the inventory does not hold

- **GIVEN** a channel whose page lists `t.me/fake_nobody`, a username the inventory does not hold
- **WHEN** it is read
- **THEN** it is counted as a link to Telegram and as one naming a username the inventory does not hold
- **AND** it names no channel

#### Scenario: A shelved channel is counted

- **GIVEN** two channels shelved
- **WHEN** a run ends, having read none of them
- **THEN** its line says two are shelved

## REMOVED Requirements

### Requirement: Not Scheduled

**Reason**: the operator's decision of 2026-12-11 — the reader runs daily where a key is configured, beside the command by hand. The schedule is the deploy's to state: `collection-deploy`, "The Reader Of Channel Links Runs Daily Where A Key Is Configured".

**Migration**: none. Where no key is configured nothing schedules the reader, as before.
