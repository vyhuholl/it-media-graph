# telegram-link-candidates Specification

## Purpose

The Telegram channels that YouTube channels of the inventory link to — in the links their pages list or in their descriptions — followed as far as a candidate: the name parked ahead of the queue of mentioned names, resolved once by the collector, and entered in the inventory under a source of its own for review.

## Requirements

### Requirement: A Link A YouTube Channel Wrote Is Followed

The derivation SHALL park, as a pending username with a link source, every `t.me` link that a YouTube channel of the inventory with status `seed` or `candidate` wrote — among the links its page lists or in its stored description — that names by a username a channel the inventory does not hold. A second run over unchanged data SHALL write nothing.

#### Scenario: A listed link

- **GIVEN** a YouTube channel with status `seed` whose stored reading lists `t.me/fake_nobody`
- **AND** no channel of the Telegram inventory whose username is `fake_nobody`
- **WHEN** the derivation runs
- **THEN** `fake_nobody` is pending, with that YouTube channel as its link source
- **AND** the derivation's line counts one name newly parked

#### Scenario: A link in the description

- **GIVEN** a YouTube channel with status `candidate` whose stored description carries `telegram.me/fake_nobody`
- **WHEN** the derivation runs
- **THEN** `fake_nobody` is pending, with that YouTube channel as its link source

#### Scenario: A link to a channel the inventory holds

- **GIVEN** a link naming, by username or by id, a channel the Telegram inventory holds
- **WHEN** the derivation runs
- **THEN** nothing is parked for it

#### Scenario: A rejected channel's link

- **GIVEN** a link to a username the inventory does not hold, on a YouTube channel with status `rejected`
- **WHEN** the derivation runs
- **THEN** nothing is parked for it

#### Scenario: A link that names no username

- **GIVEN** a reading listing `t.me/+fakeinvite00000000aa`, `t.me/addstickers/fake_pack` and `t.me/c/101`
- **WHEN** the derivation runs
- **THEN** nothing is parked for them

#### Scenario: A second run writes nothing

- **GIVEN** a derivation that has parked a name
- **WHEN** it runs again over the same reading and the same description
- **THEN** the pending row keeps its first-seen time and its attempts
- **AND** the derivation's line counts no name as newly parked

#### Scenario: The reader stores the page alone

- **GIVEN** a reading the reader of channel links has just stored
- **WHEN** the derivation has not run since
- **THEN** no name of the reading is pending

#### Scenario: A rebuild derives them again

- **GIVEN** a derivation run with `--rebuild`
- **WHEN** it has emptied the derived tables
- **THEN** the names the links park are pending again, with their link sources

### Requirement: A Linked Name Goes Ahead Of The Mentioned

`itgraph tg resolve` SHALL take a pending username that has a link source before any that is mentioned alone, the earliest parked first among them, and SHALL count each in its limit.

#### Scenario: Ahead of the queue

- **GIVEN** two pending usernames, each mentioned by one channel, and one with a link source, parked after them
- **WHEN** `itgraph tg resolve --limit 1` runs
- **THEN** the linked name is the one resolved

#### Scenario: A linked name that failed is left alone

- **GIVEN** a linked name whose lookup failed once
- **WHEN** `itgraph tg resolve` runs without `--retry-failed`
- **THEN** the name is not taken

### Requirement: A Resolved Link Makes A Candidate

A pending username with a link source that resolves to a channel or a chat SHALL enter the inventory as a candidate under the discovery source `youtube_link`, its identity stored as a resolution stores it. A name both mentioned and linked SHALL be created under `youtube_link` as well.

#### Scenario: A channel

- **GIVEN** a linked name that resolves to a channel
- **WHEN** it is resolved
- **THEN** a record is created with status `candidate` and discovery source `youtube_link`
- **AND** its username, its title and that it is no chat are stored

#### Scenario: A chat

- **GIVEN** a linked name that resolves to a chat
- **WHEN** it is resolved
- **THEN** a record is created with status `candidate`, discovery source `youtube_link` and that it is a chat

#### Scenario: Mentioned as well as linked

- **GIVEN** a name parked by a link and mentioned in posts
- **WHEN** it resolves to a channel
- **THEN** its record's discovery source is `youtube_link`

#### Scenario: The queue forgets it

- **WHEN** a linked name has become a channel
- **THEN** it is pending no more

### Requirement: A Bot Or A Person Behind The Name Is Not A Channel

Where a linked name resolves to a user or a bot, no record SHALL be created: the name SHALL be marked not a channel, as a resolution marks one, and SHALL NOT be asked for again unless retried by hand. Nothing of the answer SHALL be stored.

#### Scenario: A bot

- **GIVEN** a linked name that resolves to a bot
- **WHEN** it is resolved
- **THEN** no record is created
- **AND** the pending row says not a channel, and holds nothing of the answer

#### Scenario: Asked once

- **GIVEN** a linked name marked not a channel
- **WHEN** the derivation runs again and the poll loop ticks
- **THEN** the name is not asked for again

### Requirement: A Link Costs One Lookup And Nothing Else

Parking a name SHALL ask Telegram for nothing and SHALL run where no Telegram credential is held. Resolving one SHALL cost a single public lookup, as a mentioned name does, and SHALL join nothing and read no message.

#### Scenario: Parked without a credential

- **GIVEN** the detection job, which holds no Telegram credential
- **WHEN** the derivation runs over a reading that lists a link to a username the inventory does not hold
- **THEN** the name is parked

#### Scenario: Nothing joined

- **WHEN** a linked name is resolved
- **THEN** one lookup is made, and no channel or chat is joined and no message is read
