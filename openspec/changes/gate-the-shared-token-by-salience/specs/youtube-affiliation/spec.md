# Spec Delta

## REMOVED Requirements

### Requirement: Shared Title Token Signal

**Reason**: the token is read from a channel's handle as well as from its title, in one field, and proposes a pair only by how much of the two names it is; the number of channels carrying it remains as the cap that removes a subject and no longer weighs.

**Migration**: "Shared Token Signal", "A Token Is Read In One Field", "A Shared Token Is Evidence By Its Coverage Of The Names", "Title Tokens" and "Handle Tokens" below take its place; its scenarios are carried into them, and the custom URL is now read.

## MODIFIED Requirements

### Requirement: A Corroborated Token Is Not Weighed By Its Rarity

The evidence is the explicit reference, not the token's frequency: the strength of a corroborated group SHALL NOT decrease as more channels carry the token. The number of carriers SHALL be bounded by its own configurable maximum, which exists to bound the number of pairs one token can produce and MUST NOT be shared with the shared token signal.

#### Scenario: A larger group is not weaker evidence
- **GIVEN** one corroborated group of three channels and one of twenty
- **WHEN** detection runs
- **THEN** the contribution of this signal to a pair from the larger group is no smaller than its contribution to a pair from the smaller group

#### Scenario: One observation counts once
- **GIVEN** a token both corroborated by a reference and readable by the shared token signal
- **WHEN** detection runs
- **THEN** the corroborated group carries this signal's evidence only
- **AND** the pair is not also scored on that token by the shared token signal

### Requirement: Thresholds And Weights Are Parameters

Every threshold and weight governing detection SHALL be settable per run, and MUST NOT be fixed in the code. A run SHALL report the values it used.

#### Scenario: Thresholds are settable
- **WHEN** detection runs
- **THEN** the minimum token length, the maximum number of channels a token may appear on, the minimum coverage a shared token must have of each name, and the maximum number of channels a corroborated token may be carried by are each settable

#### Scenario: Weights are settable
- **WHEN** detection runs
- **THEN** the weight of each signal in the combined score is settable

#### Scenario: Defaults are usable
- **WHEN** detection runs with no parameters given
- **THEN** it runs on documented defaults
- **AND** reports the values it used

#### Scenario: A parameter outside its valid range is refused
- **GIVEN** a non-positive minimum, a maximum below two, or a minimum token coverage outside the range a share can take
- **WHEN** detection runs
- **THEN** the command fails, naming the parameter
- **AND** nothing is written

## ADDED Requirements

### Requirement: Shared Token Signal

The system SHALL treat a token that two channels' titles share, or that two channels' handles share, as evidence of a shared author or organisation. A token carried by more channels than the configured maximum is a subject, not an author, and MUST NOT be read. A token read for a pair by the corroborated-group signal MUST NOT be read again for it by this signal.

#### Scenario: A distinctive token proposes the pair

- **GIVEN** two channels whose titles share a token no other channel carries
- **AND** that is most of each of the two titles
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence records the token and that it sat in the titles

#### Scenario: A common token is not evidence

- **GIVEN** a token carried by more channels than the configured maximum
- **WHEN** detection runs
- **THEN** it produces no candidate on this signal

#### Scenario: A short token is not evidence

- **GIVEN** two titles sharing a token shorter than the configured minimum length
- **WHEN** detection runs
- **THEN** it produces no candidate on this signal

#### Scenario: A token in a non-Latin script counts

- **GIVEN** two channels whose Cyrillic titles share a token rare enough to mean something
- **WHEN** detection runs
- **THEN** the pair is proposed on that token

#### Scenario: A token the corroborated-group signal read is not read twice

- **GIVEN** a token shared by two channels' titles and corroborated by a reference between two of its carriers
- **WHEN** detection runs
- **THEN** the pair carries the corroborated-group signal's evidence
- **AND** is not also scored as a shared token

#### Scenario: A handle is a token source

- **GIVEN** two channels whose handles share a token no other channel carries
- **AND** that is most of each of the two handles
- **WHEN** detection runs
- **THEN** the pair is proposed
- **AND** the evidence records the token and that it sat in the handles

#### Scenario: A channel with no stored payload

- **GIVEN** a channel with no stored payload
- **WHEN** detection runs
- **THEN** it produces and receives no candidate on this signal
- **AND** it can still be paired by a reference that names its channel id

### Requirement: A Token Is Read In One Field

A token SHALL propose a pair only between two titles or between two handles. A token that stands in one channel's title and in the other channel's handle MUST NOT propose the pair on this signal.

#### Scenario: A title against a handle

- **GIVEN** two channels, one carrying a token in its title alone and the other in its handle alone
- **AND** the token most of each of the two names
- **WHEN** detection runs
- **THEN** no candidate is formed on this signal

#### Scenario: The token in both fields of both channels

- **GIVEN** two channels that each carry a token in the title and in the handle
- **WHEN** detection runs
- **THEN** the pair is proposed once
- **AND** its evidence names one field

### Requirement: A Shared Token Is Evidence By Its Coverage Of The Names

The system SHALL propose a pair on this signal only when its two names share two or more tokens, or when one shared token covers at least the configured minimum of each name. A token's coverage of a name is its length over the name's count of letters, digits and combining marks. Strength SHALL be 1 for two or more shared tokens and otherwise the smaller coverage; how many channels carry the token SHALL NOT weigh.

#### Scenario: Two shared tokens

- **GIVEN** two channels whose titles share two tokens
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

Tokens SHALL be read from a title as follows: lowercased; split on whitespace; from each word's edges every character removed that is not a letter, a digit or a combining mark, and then a trailing `'s` or `’s`; a word left shorter than the configured minimum token length dropped. Nothing inside a word SHALL split it. Both signals that read titles — this one and the corroborated-group signal — SHALL read them the same way.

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

### Requirement: Handle Tokens

Tokens SHALL be read from a channel's handle — its custom URL without the leading `@` — as the platform stores it: split on underscore, hyphen and dot, before a capital letter that follows a lowercase letter or a digit, and before the last capital of a run of capitals that a lowercase letter follows. Parts SHALL be lowercased and those shorter than the configured minimum token length dropped. A handle with none of these boundaries is one token.

#### Scenario: Separators

- **GIVEN** one channel whose handle is `fake_notes_hub` and another whose handle is `fake_notes`
- **WHEN** detection runs
- **THEN** the pair is proposed on the two tokens they share

#### Scenario: A fused handle is one token

- **GIVEN** one channel whose handle is `fake_notes` and another whose handle is `FakeNotes`
- **WHEN** detection runs
- **THEN** the two share no token

### Requirement: A Hidden Pair No Longer Proposed Is Removed

A run SHALL remove a candidate that awaits review, is hidden because neither of its channels has status `seed`, and was proposed by no signal of that run. A decided candidate SHALL NOT be removed, and a shown one SHALL be left to the operator.

#### Scenario: A hidden question nobody asks any more

- **GIVEN** a stored pair awaiting review, neither of whose channels is a seed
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

- **GIVEN** a stored pair awaiting review, neither of whose channels is a seed
- **AND** a signal of the run proposing it
- **WHEN** the run ends
- **THEN** the pair stays stored
