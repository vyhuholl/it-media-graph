# youtube-channel-links Specification

## Purpose

The links a YouTube channel lists on its page — its Telegram, its chat, its siblings — which the Data API does not carry: read from YouTube's site, nightly where a key is configured and by hand, through the subtitles' engine and exit, kept as YouTube said them, and measured in counts alone.

## Requirements

### Requirement: The Links Are Read From The Site

The system SHALL read a channel's listed links from its page on YouTube's site, never from the Data API, which does not carry them: one request a channel, for its «about» view.

#### Scenario: One request a channel

- **GIVEN** three channels due
- **WHEN** a run reads them
- **THEN** three requests are made
- **AND** each channel's reading holds the links its page listed

#### Scenario: No key is read

- **WHEN** a run reads channels
- **THEN** no YouTube API key is read

### Requirement: The Reader Reaches The Site By The Subtitles' Route Alone

The reader SHALL reach YouTube's site through the engine and the exit the subtitles pass uses, waiting `youtube_subtitles_gap_seconds` between two requests, and from nowhere else. Without a route it SHALL refuse before any request, naming what is missing.

#### Scenario: No proxy configured

- **GIVEN** no proxy configured for the subtitles
- **WHEN** `itgraph yt channel-links --limit 3` runs
- **THEN** it exits non-zero, naming the setting, having made no request

#### Scenario: The proxy unreachable

- **GIVEN** a proxy configured that refuses connections
- **WHEN** a run reads a channel
- **THEN** the run ends failed
- **AND** nothing reaches YouTube's site from the host's own address

#### Scenario: The gap

- **GIVEN** two channels due
- **WHEN** a run reads them
- **THEN** no request for the second begins before the gap that follows the first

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

### Requirement: A Reading Holds What The Page Listed

The system SHALL store a channel's reading as its page listed the links: each one's title and address, in the page's order. A channel that lists none SHALL be stored with an empty list.

#### Scenario: The page's list

- **GIVEN** a channel whose page lists seven links
- **WHEN** it is read
- **THEN** its reading holds seven links, each with the title and the address the page gave, in the page's order

#### Scenario: No links

- **GIVEN** a channel whose page lists none
- **WHEN** it is read
- **THEN** its reading holds an empty list

### Requirement: The Reader's Traffic Is In The Month's Budget

The bytes a reading transfers SHALL be stored with it and counted in the budget the subtitles pass keeps of thirty days, on the same setting. A run SHALL stop before the request that would pass it.

#### Scenario: The budget spent

- **GIVEN** the budget of thirty days all but spent, by the pass and by earlier readings alike
- **WHEN** a run finds channels due
- **THEN** it makes no request
- **AND** its line says the month's budget is spent

#### Scenario: What the pass sees

- **GIVEN** readings stored in the last thirty days
- **WHEN** the subtitles pass next runs
- **THEN** their bytes are in the month it counts

### Requirement: Refusals Are Recorded, Not Retried

A page YouTube will not serve — a channel removed, one gone — SHALL be recorded with YouTube's reason in place of links, and SHALL NOT be asked for again while it is stored. Refusals in a row SHALL NOT end the run until three are among them: what YouTube refuses whatever the channel is a route or a page that has changed.

#### Scenario: A channel that is gone

- **GIVEN** a channel that is gone, whose page YouTube answers with an error alert and no channel
- **WHEN** it is read
- **THEN** its reading holds no links and the alert's text as YouTube's reason
- **AND** it is not due again

#### Scenario: A page refused by its status

- **GIVEN** a channel whose page YouTube answers with 404
- **WHEN** it is read
- **THEN** its reading holds no links and YouTube's reason

#### Scenario: Three in a row

- **GIVEN** a run that has read two channels refused in a row
- **WHEN** a third is refused the same way
- **THEN** the run ends halted, naming the three
- **AND** the three stay recorded with YouTube's reason
- **AND** no later run of the reader or of the pass makes a request until `itgraph yt subtitles --resume` is run

#### Scenario: Two, then a good one

- **GIVEN** a run that has read two channels refused in a row
- **WHEN** a third's page is served
- **THEN** the run carries on
- **AND** the two stay recorded

### Requirement: A Bot Check Ends Collection On The Exit

The first answer that says the caller is a bot, or a 429, or a 403, SHALL end the run at once and be recorded as a halted run of the subtitles pass, since the verdict is on the exit's address. Nothing SHALL be retried. While a halt is open, a run of the reader SHALL make no request.

#### Scenario: The third channel of a run

- **GIVEN** two channels read in a run
- **AND** a third whose page YouTube answers by asking the caller to sign in to confirm it is not a bot
- **WHEN** the answer arrives
- **THEN** the run ends, saying it is halted and how to resume
- **AND** the first two keep their readings, and the third is still due

#### Scenario: A status refused

- **GIVEN** a channel whose page YouTube answers with 429
- **WHEN** the answer arrives
- **THEN** the run ends halted

#### Scenario: A run while collection is halted

- **GIVEN** a halt the subtitles pass met, not resumed
- **WHEN** `itgraph yt channel-links --limit 3` runs
- **THEN** it makes no request, and says collection is halted

#### Scenario: The subtitles pass after the reader's halt

- **GIVEN** a bot check met by the reader
- **WHEN** the subtitles pass next runs
- **THEN** it makes no request until `itgraph yt subtitles --resume` is run

#### Scenario: Resumed

- **GIVEN** a halt met by the reader
- **WHEN** `itgraph yt subtitles --resume` is run
- **THEN** the next run of the reader reads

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

### Requirement: A Channel's Links Are Printed By Id

Given a channel's id, `itgraph yt channel-links <id>` SHALL print what is stored of the channel — each link's title and address — or YouTube's reason where it was refused, or that nothing is stored, and SHALL reach nothing beyond the database.

#### Scenario: Stored

- **GIVEN** a channel with a stored reading of two links
- **WHEN** `itgraph yt channel-links <id>` runs
- **THEN** it prints both, each with its title and its address

#### Scenario: Refused

- **GIVEN** a channel stored with YouTube's reason
- **WHEN** `itgraph yt channel-links <id>` runs
- **THEN** it says the page was not served, with the reason

#### Scenario: Nothing stored

- **GIVEN** a channel with no stored reading
- **WHEN** `itgraph yt channel-links <id>` runs
- **THEN** it says so

### Requirement: The Reader Needs No Key And Spends No Unit

Reading channel links SHALL need no API key and SHALL book no unit in the quota ledger.

#### Scenario: Neither pool moves

- **WHEN** a run reads channels
- **THEN** no unit is booked, and neither pool's spending for the day changes

### Requirement: Nothing Is Presented As A Person

The reader SHALL sign in to nothing and SHALL use no token of YouTube's. It SHALL ask through the engine as an unnamed client: the engine sets itself the two cookies an unnamed visitor's page sets — consent and language — and nothing of an account's is sent.

#### Scenario: What the reader holds

- **WHEN** the reader makes a request to YouTube's site
- **THEN** it carries no credential and no token of YouTube's
- **AND** no cookie but the two the engine set itself

### Requirement: Logs Name Ids Only

Log records the reader writes SHALL identify a channel by its id and carry counts, and MUST NOT carry a title, a link or the proxy's password.

#### Scenario: At debug level

- **GIVEN** logging at debug level
- **WHEN** a run reads pages of channels
- **THEN** no log record contains a title, a link or the proxy's password
