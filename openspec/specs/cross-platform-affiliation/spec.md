# cross-platform-affiliation Specification

## Purpose

Which Telegram channel and YouTube channel are one author: signals read from the collected data of both platforms propose ranked pairs, only the operator's decision makes them a family, and a family so made joins the families of both sides.

## Requirements

### Requirement: Detection Reads Only Collected Data

The system SHALL compute the signals of a pair across the platforms from the inventory, the stored payloads, the links derived from them and the lookups in date alone. It MUST NOT make any request to Telegram, MUST NOT take a session lease, MUST NOT make any request to YouTube, and MUST NOT modify the raw layer.

#### Scenario: No request is made

- **WHEN** detection runs
- **THEN** no request is made to Telegram and no session lease is taken
- **AND** no request is made to YouTube and no key is needed

#### Scenario: Stored data is untouched

- **WHEN** detection runs
- **THEN** no payload of either platform is modified or deleted

#### Scenario: A channel with no stored text still participates

- **GIVEN** a channel whose description was never fetched
- **WHEN** detection runs
- **THEN** it is scored on the signals its data supports
- **AND** its absence of a description is not read as absence of affiliation

### Requirement: Description Link Signal

The system SHALL treat a channel's description carrying a link to a channel of the other platform as evidence that the two share an author — and, on YouTube, a link the channel's page lists, read as a description's is. On YouTube only a `t.me` link SHALL be read: a bare `@name` there is a YouTube handle. One direction SHALL be evidence on its own, and both directions SHALL count stronger than one.

#### Scenario: A Telegram description names a YouTube channel

- **GIVEN** a Telegram channel's stored description carrying a link to a YouTube channel in the inventory
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence says which channel's description named which

#### Scenario: A YouTube description names a Telegram channel

- **GIVEN** a YouTube channel's stored description containing `t.me/fake_notes`
- **AND** a Telegram channel in the inventory whose username is `fake_notes`
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence says which channel's description named which

#### Scenario: A bare name in YouTube text

- **GIVEN** a YouTube channel's stored description containing `@fake_notes`
- **AND** a Telegram channel in the inventory whose username is `fake_notes`
- **WHEN** detection runs
- **THEN** no candidate is formed from it on this signal

#### Scenario: A reference in both directions weighs more

- **GIVEN** two channels whose descriptions each link the other
- **WHEN** detection runs
- **THEN** the pair scores above an otherwise identical pair linked in one direction only

#### Scenario: An e-mail address is no link

- **GIVEN** descriptions carrying a contact e-mail, on either platform
- **WHEN** detection runs
- **THEN** it names no channel

#### Scenario: A link naming a channel nothing holds

- **GIVEN** a Telegram channel's description linking a YouTube channel that neither the inventory, a stored payload nor a lookup in date names
- **WHEN** detection runs
- **THEN** no candidate is formed for it

#### Scenario: A listed link names a Telegram channel

- **GIVEN** a YouTube channel whose stored reading lists `t.me/fake_notes`
- **AND** a Telegram channel in the inventory whose username is `fake_notes`
- **AND** the channel's stored description carrying no such link
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence says the YouTube channel's link was listed

#### Scenario: A listed link and a description's link

- **GIVEN** a YouTube channel whose stored reading and stored description both carry `t.me/fake_notes`
- **AND** a Telegram channel in the inventory whose username is `fake_notes`
- **WHEN** detection runs
- **THEN** the pair is proposed once
- **AND** the evidence says the link was in both places

#### Scenario: A listed link weighs as a description's

- **GIVEN** two pairs alike in every signal but this, one linked by a description and one by a listed link
- **WHEN** detection runs
- **THEN** the two score alike

#### Scenario: A listed link that names no channel

- **GIVEN** a reading listing `t.me/+fakeinvite00000000aa`
- **AND** a reading listing `t.me/fake_nobody`, a username the inventory does not hold
- **WHEN** detection runs
- **THEN** no candidate is formed from either on this signal

### Requirement: Same Handle Signal

The system SHALL treat a Telegram channel's username and a YouTube channel's handle that are the same name, compared case-insensitively, as evidence that the two share an author. A discussion chat SHALL NOT be paired by it.

#### Scenario: The same name

- **GIVEN** a Telegram channel whose username is `fake_notes`
- **AND** a YouTube channel whose stored handle is `@fake_notes`
- **WHEN** detection runs
- **THEN** the pair is proposed

#### Scenario: A chat is not paired by it

- **GIVEN** a discussion chat whose username equals a YouTube channel's handle
- **WHEN** detection runs
- **THEN** no candidate is formed from it on this signal

#### Scenario: A channel with no username

- **GIVEN** a Telegram channel with no stored username, or a YouTube channel with no stored payload
- **WHEN** detection runs
- **THEN** it produces and receives no candidate on this signal

### Requirement: Same Title Signal

The system SHALL treat a Telegram channel's title and a YouTube channel's title that are the same words in the same order as evidence that the two share an author. A title is read lowercased, split on whitespace, and each word stripped at its edges of what is not a letter, a digit or a combining mark. A discussion chat SHALL NOT be paired by it.

#### Scenario: The same words

- **GIVEN** a Telegram channel titled `Fake Notes!` and a YouTube channel titled `fake notes`
- **WHEN** detection runs
- **THEN** the pair is proposed

#### Scenario: Another order or another word

- **GIVEN** a Telegram channel titled `Fake Notes` and a YouTube channel titled `Fake Notes Hub`
- **WHEN** detection runs
- **THEN** no candidate is formed from it on this signal

#### Scenario: A chat is not paired by it

- **GIVEN** a discussion chat whose title equals a YouTube channel's title
- **WHEN** detection runs
- **THEN** no candidate is formed from it on this signal

### Requirement: Shared Token Signal

The system SHALL treat a token that a Telegram channel's username shares with a YouTube channel's handle, or that the two channels' titles share, as evidence of a shared author, by the rule each platform's shared token signal states: two shared tokens, or one covering at least the configured minimum of each name. A token carried by more channels than the configured maximum on either platform SHALL NOT be read, a token SHALL be read in one field, and a discussion chat carries none.

#### Scenario: One token most of both titles

- **GIVEN** a Telegram channel titled `Fakey` and a YouTube channel titled `Fakey AI`
- **AND** a minimum coverage of three fifths
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence records the token, that it sat in the titles, and how much of each title it is

#### Scenario: Two shared tokens in a username and a handle

- **GIVEN** a Telegram channel whose username is `fake_notes_hub` and a YouTube channel whose handle is `@fake_notes`
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence records that two tokens are shared

#### Scenario: A username against a title

- **GIVEN** two channels, one carrying a token in its username alone and the other in its title alone
- **WHEN** detection runs
- **THEN** no candidate is formed on this signal

#### Scenario: A common token on either platform

- **GIVEN** a token most of a Telegram channel's username and of a YouTube channel's handle
- **AND** carried by four Telegram channels, with a maximum of three
- **WHEN** detection runs
- **THEN** no candidate is formed on this signal

#### Scenario: A chat carries no token

- **GIVEN** a discussion chat whose title shares a token with a YouTube channel's title, most of both
- **WHEN** detection runs
- **THEN** no candidate is formed on this signal

### Requirement: A Family's Posts Link The Channel

The system SHALL treat a Telegram family's own posts linking one YouTube channel as evidence when they are at least the configured number of posts, on at least the configured number of distinct days, and at least the configured share of the family's named YouTube links. Only the family's seeds' own posts SHALL be read, a discussion chat's and a forwarded post's never. One pair SHALL be formed per family and channel, its Telegram side the member with the most links.

#### Scenario: Often enough

- **GIVEN** a Telegram family of two seeds whose own posts link one YouTube channel in 12 posts on 11 distinct days, and link no other channel
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence records the posts, the days and the share

#### Scenario: Too few days

- **GIVEN** a family whose own posts link one YouTube channel in 12 posts on 4 distinct days
- **WHEN** detection runs
- **THEN** no candidate is formed on this signal

#### Scenario: Below the share

- **GIVEN** a family whose own posts link one YouTube channel in 12 posts and other YouTube channels in 10 posts
- **AND** a minimum share of 0.7
- **WHEN** detection runs
- **THEN** no candidate is formed for the first channel on this signal

#### Scenario: One pair for a family

- **GIVEN** two members of one family linking the same YouTube channel, one of them in 9 posts and the other in 3
- **WHEN** detection runs
- **THEN** one pair is proposed
- **AND** it names the member with the 9 links

#### Scenario: A chat's post and a forwarded post are not read

- **GIVEN** a family whose seeds' own posts link a YouTube channel in 4 posts
- **AND** its discussion chat's posts and posts forwarded from elsewhere linking it in 20 more
- **WHEN** detection runs
- **THEN** the evidence counts 4 posts

#### Scenario: A link that names no channel is not counted

- **GIVEN** a family whose own posts link YouTube in 30 posts, of which 20 name no channel
- **WHEN** detection runs
- **THEN** the share is taken over the 10 that name one

### Requirement: A Channel's Videos Link The Telegram Channel

The system SHALL treat a YouTube channel's stored videos carrying a `t.me` link to one Telegram channel as evidence when they are at least the configured number of videos. A link to a channel's discussion chat SHALL count for the channel, and a bare `@name` in a video SHALL NOT be read.

#### Scenario: Five videos

- **GIVEN** a YouTube channel with six stored videos whose descriptions carry `t.me/fake_notes`
- **AND** a Telegram channel in the inventory whose username is `fake_notes`
- **WHEN** detection runs with a minimum of five videos
- **THEN** the pair is proposed
- **AND** the evidence records the videos

#### Scenario: Fewer than the minimum

- **GIVEN** a YouTube channel with four stored videos linking one Telegram channel
- **WHEN** detection runs with a minimum of five videos
- **THEN** no candidate is formed on this signal

#### Scenario: Through the discussion chat

- **GIVEN** a Telegram channel whose discussion chat is `fake_notes_chat`
- **AND** a YouTube channel with five stored videos carrying `t.me/fake_notes_chat`
- **WHEN** detection runs
- **THEN** the pair is proposed with the channel, and the evidence records how many videos came through its chat

#### Scenario: A link naming a channel the inventory does not hold

- **GIVEN** five stored videos carrying `t.me/fake_nobody`, which the inventory does not hold
- **WHEN** detection runs
- **THEN** no candidate is formed

#### Scenario: A bare name in a video is not read

- **GIVEN** five stored videos whose descriptions mention `@fake_notes`
- **AND** a Telegram channel in the inventory whose username is `fake_notes`
- **WHEN** detection runs
- **THEN** no candidate is formed from them on this signal

### Requirement: Candidates Are Ranked By Combined Evidence

The system SHALL propose a pair when any signal fires, and rank the proposals by their combined weighted score, strongest first. A pair SHALL be proposed once, whichever side's signal found it. A pair already decided, or whose channels are already in one family, SHALL NOT be shown for review; one with a seed on neither side SHALL be stored and not shown.

#### Scenario: One signal is enough to propose

- **GIVEN** a pair on which exactly one signal fires
- **WHEN** detection runs
- **THEN** the pair appears in the candidate list

#### Scenario: Corroborated pairs rank higher

- **GIVEN** one pair on which several signals fire and one on which a single signal fires
- **WHEN** detection runs
- **THEN** the corroborated pair ranks above the other

#### Scenario: A pair is proposed once

- **GIVEN** a pair found by its handle and by its family's posts
- **WHEN** detection runs
- **THEN** it appears once, its evidence naming both signals

#### Scenario: A settled pair is not proposed again

- **GIVEN** a pair already confirmed or rejected by the operator
- **WHEN** detection runs
- **THEN** it is not shown among the candidates awaiting review
- **AND** the decision remains inspectable

#### Scenario: Two channels already in one family

- **GIVEN** two Telegram channels confirmed as one family, and one of them confirmed with a YouTube channel
- **WHEN** detection runs and a signal proposes the other Telegram channel with the same YouTube channel
- **THEN** that pair is not shown for review

#### Scenario: A pair with no seed is not shown

- **GIVEN** a pair in which the Telegram channel is a `candidate` and the YouTube channel is absent from the inventory
- **WHEN** detection runs
- **THEN** the pair is not shown among the candidates awaiting review
- **AND** it is still computed and stored, and can be shown on request

#### Scenario: A channel accepted later needs no recomputation

- **GIVEN** a stored pair that was hidden because no side was a seed
- **WHEN** one of the two becomes a seed and detection runs
- **THEN** the pair is shown among the candidates awaiting review
- **AND** the signals are not recomputed for it to appear

#### Scenario: What is hidden is reported, not silently dropped

- **GIVEN** a run in which some proposals are not shown
- **WHEN** the run reports its result
- **THEN** the number of pairs proposed and the number awaiting review are both stated

#### Scenario: The list can be bounded

- **WHEN** detection runs with a limit
- **THEN** at most that many candidates are shown
- **AND** they are the highest-scoring ones

### Requirement: A Pair May Name A Channel The Inventory Does Not Hold

A pair's YouTube side MAY be a channel the inventory does not hold, named by a lookup in date. Detection SHALL create no record for it, and a rejection SHALL create none.

#### Scenario: Known through a lookup in date

- **GIVEN** a Telegram seed's own posts linking a handle that an in-date lookup names as a channel the inventory does not hold
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** no record of the channel is created

#### Scenario: A lookup gone stale

- **GIVEN** a pair proposed through a lookup
- **WHEN** the lookup grows older than `youtube_answers_fresh_days` and detection runs before the next lookup run
- **THEN** the link no longer names the channel, and the links signal proposes the pair no more

#### Scenario: A rejected pair creates nothing

- **WHEN** a pair naming a channel outside the inventory is rejected
- **THEN** no record of the channel is created

### Requirement: Candidate Evidence Is Stored

The system SHALL store, with every proposed pair, the per-signal evidence that produced it and the score it received, and the thresholds with its run, so that a proposal can be read back and checked without re-running detection. No username, handle, title or description text SHALL be copied into it.

#### Scenario: Evidence outlives the run

- **GIVEN** a completed detection run
- **WHEN** the candidate list is read afterwards
- **THEN** each pair carries which signals fired
- **AND** each carries the values those signals were computed from
- **AND** none of it requires re-reading a payload to display

#### Scenario: Evidence names the parameters it was computed under

- **WHEN** a pair is recorded
- **THEN** the thresholds the run used are recoverable for it
- **AND** a later run under different thresholds is distinguishable from it

#### Scenario: A channel's name is not copied

- **WHEN** a pair naming a channel outside the inventory is stored
- **THEN** its row holds the channel's id, and no title, handle or description

### Requirement: Detection Never Records A Family

The system MUST NOT write a family as a result of computing signals. Recording that a Telegram channel and a YouTube one share an author SHALL require a confirmation naming the pair.

#### Scenario: A run writes no family

- **GIVEN** an inventory in which no channel is in a family
- **WHEN** detection runs, whatever the scores
- **THEN** no two channels belong to one family afterwards
- **AND** the change is limited to candidates and their evidence

#### Scenario: The highest-scoring pair is still only a proposal

- **GIVEN** a pair on which every signal fires
- **WHEN** detection runs
- **THEN** it is presented for review like any other candidate

### Requirement: Signal Coverage Is Reported

The system SHALL report how much of each inventory each signal could speak about, so that a short candidate list is not read as a small problem: how many channels have a stored description, how many links named no channel, and how many references named a channel nothing holds.

#### Scenario: Coverage is stated

- **WHEN** detection runs
- **THEN** it reports how many Telegram channels have a stored description and how many do not
- **AND** how many YouTube channels have a stored payload and a stored description

#### Scenario: What could not be resolved is stated

- **WHEN** detection runs
- **THEN** it reports how many posts linking YouTube named no channel
- **AND** how many links named a channel that nothing holds

#### Scenario: A signal that could not run says so

- **GIVEN** a signal for which no channel holds the data it needs
- **WHEN** detection runs
- **THEN** the run reports that the signal produced nothing for lack of data
- **AND** does not report it as having found nothing

### Requirement: Thresholds And Weights Are Parameters

Every threshold and weight governing detection SHALL be settable per run, and MUST NOT be fixed in the code. A run SHALL report the values it used.

#### Scenario: Thresholds are settable

- **WHEN** detection runs
- **THEN** the minimum token length, the maximum number of channels a token may appear on, the minimum coverage a shared token must have of each name, the posts, the days and the share of the links signal, and the videos of the videos signal are each settable

#### Scenario: Weights are settable

- **WHEN** detection runs
- **THEN** the weight of each of the six signals in the combined score is settable

#### Scenario: Defaults are usable

- **WHEN** detection runs with no parameters given
- **THEN** it runs on documented defaults
- **AND** reports the values it used

#### Scenario: A parameter outside its valid range is refused

- **GIVEN** a share or a minimum coverage outside the range a share can take, or a non-positive minimum
- **WHEN** detection runs
- **THEN** the command fails, naming the parameter
- **AND** nothing is written

### Requirement: A Hidden Pair No Longer Proposed Is Removed

A run SHALL remove a candidate that awaits review, is hidden because no side is a seed, and was proposed by no signal of that run. A decided candidate SHALL NOT be removed, and a shown one SHALL be left to the operator.

#### Scenario: A hidden question nobody asks any more

- **GIVEN** a stored pair awaiting review, with no seed on either side
- **AND** no signal of the run proposing it
- **WHEN** the run ends
- **THEN** the pair is no longer stored

#### Scenario: A decided pair is kept

- **GIVEN** a confirmed or rejected pair that no signal of the run proposes
- **WHEN** the run ends
- **THEN** the pair stays stored with its decision

#### Scenario: A shown pair is left to the operator

- **GIVEN** a pair awaiting review with a seed on a side that no signal of the run proposes
- **WHEN** the run ends
- **THEN** the pair stays on the review list

#### Scenario: A hidden pair still proposed is kept

- **GIVEN** a stored pair awaiting review, with no seed on either side
- **AND** a signal of the run proposing it
- **WHEN** the run ends
- **THEN** the pair stays stored

### Requirement: The Report

The system SHALL provide `itgraph affiliates --source cross`, printing the coverage, the summary line and each pair awaiting review with its evidence and the line that would decide it — on Telegram a channel by its username, on YouTube by its title where one is stored and by its id where none is. It SHALL make no request to either platform.

#### Scenario: A ranked row

- **GIVEN** a pair awaiting review with two signals fired
- **WHEN** the report runs
- **THEN** the row shows the pair's score, both channels, and the two signals with what they measured
- **AND** the line under it would decide the pair

#### Scenario: A channel the inventory does not hold

- **GIVEN** a pair whose YouTube channel the inventory does not hold
- **WHEN** the report runs
- **THEN** the row names that channel by its id

#### Scenario: Hidden pairs on request

- **WHEN** the report runs with `--any-status`
- **THEN** the pairs with no seed on either side are shown too

#### Scenario: No request

- **WHEN** the report runs
- **THEN** no request leaves the process and no session is opened

### Requirement: Logs Name Ids Only

Log records written while a pair across the platforms is detected, raised or reported SHALL identify channels by id only, and MUST NOT carry a username, a handle, a title, a description or a link.

#### Scenario: Detection at debug level

- **GIVEN** logging at debug level
- **WHEN** detection runs over descriptions, usernames, titles and videos
- **THEN** no log record contains a username, a handle, a title, a description or a link

### Requirement: A Confirmation Creates The Missing Record

Confirming a pair whose YouTube channel the inventory does not hold SHALL create that channel's record as a `candidate`, under the discovery source that names a confirmed pair across the platforms, and then record the pair. An existing record SHALL be left exactly as it is.

#### Scenario: A record is created

- **GIVEN** a proposed pair whose YouTube channel the inventory does not hold
- **WHEN** the pair is confirmed
- **THEN** the channel has a record with status `candidate`, under that discovery source
- **AND** the pair is recorded as confirmed, with when it was decided

#### Scenario: An existing record is untouched

- **GIVEN** a pair whose YouTube channel is recorded as `maybe`
- **WHEN** the pair is confirmed
- **THEN** the channel stays `maybe`
- **AND** the pair is recorded as confirmed

#### Scenario: A rejected pair creates nothing

- **WHEN** a pair naming a channel outside the inventory is rejected
- **THEN** no record of the channel is created

### Requirement: A Pair Across Platforms Joins Families

Confirming a pair between a channel of one Telegram family and a channel of one YouTube family SHALL make the two one family, every channel of both belonging to it. Withdrawing that pair SHALL part them again where no other chain of confirmed pairs joins them.

#### Scenario: Two families become one

- **GIVEN** a Telegram family of two channels and a YouTube family of three
- **WHEN** a pair between one channel of each is confirmed
- **THEN** the family of any of the five channels names all five

#### Scenario: The pair withdrawn

- **GIVEN** two families joined by one confirmed pair across the platforms
- **WHEN** that pair is withdrawn
- **THEN** the Telegram channels and the YouTube channels are two families again
- **AND** no other confirmed pair is touched
