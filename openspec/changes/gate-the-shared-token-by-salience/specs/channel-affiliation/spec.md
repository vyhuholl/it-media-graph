# Spec Delta

## REMOVED Requirements

### Requirement: Shared Username Token Signal

**Reason**: the token is read from a channel's title as well as from its username, in one field, and proposes a pair only by how much of the two names it is; the number of channels carrying it remains as the cap that removes a subject and no longer weighs.

**Migration**: "Shared Token Signal", "A Token Is Read In One Field", "A Shared Token Is Evidence By Its Coverage Of The Names", "Title Tokens" and "Username Tokens" below take its place; its scenarios are carried into them.

## MODIFIED Requirements

### Requirement: Thresholds And Weights Are Parameters

Every threshold and weight governing detection SHALL be settable per run, and MUST NOT be fixed in the code. A run SHALL report the values it used.

#### Scenario: Thresholds are settable

- **WHEN** detection runs
- **THEN** the minimum outgoing edges, the concentration threshold, the minimum token length, the maximum number of channels a token may appear on, the minimum coverage a shared token must have of each name, the maximum number of channels a named handle may be carried by, and the minimum edges each way for mutual density are each settable

#### Scenario: Weights are settable

- **WHEN** detection runs
- **THEN** the weight of each signal in the combined score is settable

#### Scenario: Defaults are usable

- **WHEN** detection runs with no parameters given
- **THEN** it runs on documented defaults
- **AND** reports the values it used

#### Scenario: A parameter outside its valid range is refused

- **GIVEN** a concentration threshold or a minimum token coverage outside the range a share can take, or a non-positive minimum
- **WHEN** detection runs
- **THEN** the command fails, naming the parameter
- **AND** nothing is written

### Requirement: Named Handle Token Signal

The system SHALL treat a username token as evidence of a shared author when a channel carrying that token names the same token as a handle in its own stored description. Every pair among the channels carrying such a token SHALL be proposed.

A username token is read here as this signal has always read it: a part that a username's own separators — underscore and hyphen — delimit, lowercased. The boundaries of camel case belong to the shared token signal alone.

#### Scenario: A signed handle proposes the whole group

- **GIVEN** three channels whose usernames share a token
- **AND** one of the three names that token as a handle in its own description
- **WHEN** detection runs
- **THEN** every pair among the three is proposed
- **AND** the evidence records the handle and how many channels carry it

#### Scenario: A handle named by a channel that does not carry it

- **GIVEN** a token carried by several channels
- **AND** named as a handle only in the description of a channel whose username does not carry it
- **WHEN** detection runs
- **THEN** no candidate is formed on this signal

#### Scenario: A short handle is not evidence

- **GIVEN** a named handle shorter than the configured minimum token length
- **WHEN** detection runs
- **THEN** no candidate is formed on this signal

#### Scenario: No description to read

- **GIVEN** several channels sharing a token, none of which has a stored description
- **WHEN** detection runs
- **THEN** this signal forms no candidate among them
- **AND** they remain eligible for every other signal

#### Scenario: A camel-case boundary is not read here

- **GIVEN** a channel whose username is `FakeNotesHub` and whose description names the handle `@notes`
- **AND** a channel whose username is `fake_notes`
- **WHEN** detection runs
- **THEN** this signal forms no candidate from `notes`

### Requirement: A Named Handle Is Not Weighed By Its Rarity

The evidence is the signature, not its rarity: the strength of the named-handle signal MUST NOT decrease as more channels carry the token. The number of channels a named handle may be carried by SHALL be bounded by its own configurable maximum, which exists to bound the number of pairs one token can produce and MUST NOT be shared with the shared token signal.

#### Scenario: A larger group is not weaker evidence

- **GIVEN** one named-handle group of two channels and one of five
- **WHEN** detection runs
- **THEN** the contribution of this signal to a pair from the larger group is no smaller than its contribution to a pair from the smaller group

#### Scenario: A handle on too many channels

- **GIVEN** a token carried by more channels than this signal's configured maximum
- **WHEN** detection runs
- **THEN** no candidate is formed on this signal

## ADDED Requirements

### Requirement: Shared Token Signal

The system SHALL treat a token that two channels' usernames share, or that two channels' titles share, as evidence of a shared author. A token carried by more channels than the configured maximum is a subject, not an author, and MUST NOT be read. A token read for a pair by the named handle signal MUST NOT be read again for it by this signal.

#### Scenario: A distinctive token proposes the pair

- **GIVEN** two channels whose titles share a token no other channel carries
- **AND** that is most of each of the two titles
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence records the token and that it sat in the titles

#### Scenario: A common token is not evidence

- **GIVEN** a token carried by more channels than the configured maximum
- **WHEN** detection runs
- **THEN** it produces no candidate on its own

#### Scenario: A common token that is also a named handle

- **GIVEN** a token carried by more channels than this signal's configured maximum
- **AND** named as a handle by a channel carrying it
- **WHEN** detection runs
- **THEN** this signal still produces no candidate for it
- **AND** the candidate another signal forms from it carries that signal's evidence, not this one's

#### Scenario: A token the named handle signal read is not read twice

- **GIVEN** a token shared by two channels' usernames and named as a handle in the description of a channel carrying it
- **WHEN** detection runs
- **THEN** the pair carries the named handle signal's evidence
- **AND** is not also scored as a shared token

#### Scenario: A short token is not evidence

- **GIVEN** two names sharing a token shorter than the configured minimum length
- **WHEN** detection runs
- **THEN** it produces no candidate on its own

#### Scenario: A channel without a username is read by its title

- **GIVEN** a channel whose username is unknown
- **AND** whose title shares a token with another channel's title, most of both
- **WHEN** detection runs
- **THEN** the pair is proposed on the titles

#### Scenario: A channel with neither a username nor a title

- **GIVEN** a channel with neither a username nor a title
- **WHEN** detection runs
- **THEN** it produces and receives no candidate on this signal
- **AND** it remains eligible for every other signal

### Requirement: A Token Is Read In One Field

A token SHALL propose a pair only between two usernames or between two titles. A token that stands in one channel's username and in the other channel's title MUST NOT propose the pair on this signal.

#### Scenario: A username against a title

- **GIVEN** two channels, one carrying a token in its username alone and the other in its title alone
- **AND** the token most of each of the two names
- **WHEN** detection runs
- **THEN** no candidate is formed on this signal

#### Scenario: The token in both fields of both channels

- **GIVEN** two channels that each carry a token in the username and in the title
- **WHEN** detection runs
- **THEN** the pair is proposed once
- **AND** its evidence names one field

### Requirement: A Shared Token Is Evidence By Its Coverage Of The Names

The system SHALL propose a pair on this signal only when its two names share two or more tokens, or when one shared token covers at least the configured minimum of each name. A token's coverage of a name is its length over the name's count of letters, digits and combining marks. Strength SHALL be 1 for two or more shared tokens and otherwise the smaller coverage; how many channels carry the token SHALL NOT weigh.

#### Scenario: Two shared tokens

- **GIVEN** two channels whose usernames share two tokens
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence records that two tokens are shared

#### Scenario: One token most of both names

- **GIVEN** two channels, one titled with a token alone and the other with that token and one short word
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** its strength is the token's coverage of the longer title

#### Scenario: One token inside longer names

- **GIVEN** two channels sharing one token that is a third of each of their names
- **WHEN** detection runs
- **THEN** no candidate is formed on this signal

#### Scenario: A lower minimum admits the pair

- **GIVEN** two channels sharing one token that is a third of each of their names
- **AND** the minimum coverage set to a third
- **WHEN** detection runs
- **THEN** the pair is proposed

#### Scenario: Rarity does not weigh

- **GIVEN** two pairs, each sharing one token that is most of both names
- **AND** one token carried by two channels and the other by three
- **WHEN** detection runs
- **THEN** the two pairs have the same strength

#### Scenario: A word too short to be a token still counts in its name

- **GIVEN** a channel titled `Fakey AI` and another titled `Fakey`
- **WHEN** detection runs
- **THEN** the token's coverage of the first title is five sevenths

### Requirement: Title Tokens

Tokens SHALL be read from a title as follows: lowercased; split on whitespace; from each word's edges every character removed that is not a letter, a digit or a combining mark, and then a trailing `'s` or `’s`; a word left shorter than the configured minimum token length dropped. Nothing inside a word SHALL split it.

#### Scenario: Punctuation at a word's edges is not part of it

- **GIVEN** one channel titled `Fakey!` and another titled `Fakey`
- **WHEN** detection runs
- **THEN** the pair is proposed on the token `fakey`

#### Scenario: Punctuation inside a word keeps it whole

- **GIVEN** one channel titled `Fake-Notes` and another titled `Fake Notes`
- **WHEN** detection runs
- **THEN** the two share no token

#### Scenario: A possessive is its word

- **GIVEN** one channel titled `Fakey's` and another titled `Fakey`
- **WHEN** detection runs
- **THEN** the pair is proposed on the token `fakey`

#### Scenario: A word with an inner capital is one token

- **GIVEN** one channel titled `FakeNotes` and another titled `Fake Notes`
- **WHEN** detection runs
- **THEN** the two share no token

#### Scenario: A word that is only punctuation is no token

- **GIVEN** a channel whose title is an emoji alone
- **WHEN** detection runs
- **THEN** it receives no candidate on this signal

### Requirement: Username Tokens

Tokens SHALL be read from a username as the platform stores it: split on underscore, hyphen and dot, before a capital letter that follows a lowercase letter or a digit, and before the last capital of a run of capitals that a lowercase letter follows. Parts SHALL be lowercased and those shorter than the configured minimum token length dropped. A username with none of these boundaries is one token.

#### Scenario: Separators

- **GIVEN** one channel whose username is `fake_notes_hub` and another whose username is `fake_notes`
- **WHEN** detection runs
- **THEN** the pair is proposed on the two tokens they share

#### Scenario: Camel case

- **GIVEN** one channel whose username is `FakeNotesHub` and another whose username is `fake_notes`
- **WHEN** detection runs
- **THEN** the pair is proposed on the two tokens they share

#### Scenario: An acronym

- **GIVEN** one channel whose username is `FAKENetworkHub` and another whose username is `fake_network`
- **WHEN** detection runs
- **THEN** the pair is proposed on the two tokens they share

#### Scenario: A digit stays with what precedes it

- **GIVEN** one channel whose username is `Fake4NotesHub` and another whose username is `fake_notes`
- **WHEN** detection runs
- **THEN** the two share one token only, `notes`
- **AND** no pair is proposed on them

#### Scenario: A fused username is one token

- **GIVEN** one channel whose username is `fake_notes` and another whose username is `FakeNotes`
- **WHEN** detection runs
- **THEN** the two share no token

### Requirement: A Discussion Chat Carries No Token

A channel recorded as another channel's discussion chat SHALL NOT be counted among a token's carriers and SHALL NOT be paired by this signal. It remains eligible for every other signal.

#### Scenario: Its own chat does not make a token common

- **GIVEN** a token carried by three channels and by the discussion chat of one of them
- **AND** a maximum of three channels per token
- **WHEN** detection runs
- **THEN** the pairs among the three channels are proposed

#### Scenario: A chat is paired by no token

- **GIVEN** two discussion chats whose titles share a token that is most of both
- **WHEN** detection runs
- **THEN** no candidate is formed on this signal

#### Scenario: A chat is still proposed by its description

- **GIVEN** a discussion chat whose stored description names another channel in the inventory
- **WHEN** detection runs
- **THEN** the pair is proposed by the description reference signal

### Requirement: A Hidden Pair No Longer Proposed Is Removed

A run SHALL remove a candidate that awaits review, is hidden because neither of its channels is in scope, and was proposed by no signal of that run. A decided candidate SHALL NOT be removed, and a shown one SHALL be left to the operator.

#### Scenario: A hidden question nobody asks any more

- **GIVEN** a stored pair awaiting review, neither of whose channels is in scope
- **AND** no signal of the run proposing it
- **WHEN** the run ends
- **THEN** the pair is no longer stored

#### Scenario: A decided pair is kept

- **GIVEN** a confirmed or rejected pair that no signal of the run proposes
- **WHEN** the run ends
- **THEN** the pair stays stored with its decision

#### Scenario: A shown pair is left to the operator

- **GIVEN** a pair awaiting review with a channel in scope that no signal of the run proposes
- **WHEN** the run ends
- **THEN** the pair stays on the review list

#### Scenario: A hidden pair still proposed is kept

- **GIVEN** a stored pair awaiting review, neither of whose channels is in scope
- **AND** a signal of the run proposing it
- **WHEN** the run ends
- **THEN** the pair stays stored
