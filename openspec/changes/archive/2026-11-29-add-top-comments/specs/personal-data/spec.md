# Spec Delta

## ADDED Requirements

### Requirement: A YouTube Comment's Author Names A Person

In a YouTube comment, a value names a person when it is the author's display name, avatar, channel URL or channel id. Removing it SHALL make each null where it is a field and drop it where it is an item of a list. A comment's text, its like count and its dates SHALL stay, and so SHALL the mark that the video's own channel wrote it.

#### Scenario: An author's fields

- **GIVEN** a comment whose author has a display name, an avatar, a channel URL and a channel id
- **WHEN** what names a person is removed
- **THEN** all four are null, and the text, the like count and the dates are unchanged

#### Scenario: The video's own channel

- **GIVEN** a reply by the video's own channel, marked as such
- **WHEN** what names a person is removed
- **THEN** the mark stays and the channel id of its author is null

#### Scenario: Removing twice

- **WHEN** what names a person is removed from a thread that names nobody
- **THEN** the thread is unchanged

## MODIFIED Requirements

### Requirement: The Collector Stores No Person

Every payload the system stores, of a post, a comment or a channel, on either platform, SHALL have had what names a person removed before it is written, by every command and every loop that stores one. A person's value SHALL NOT appear in a log line or an error either.

#### Scenario: A polled post

- **GIVEN** a channel whose newest post has commenters who are users
- **WHEN** the collection loop stores it
- **THEN** the stored payload names no user

#### Scenario: A history walk

- **WHEN** a history walk stores posts with signatures and paid reactors
- **THEN** no stored payload names a person

#### Scenario: A channel's extended information

- **WHEN** the metadata pass stores a channel's payload listing a user who is not a bot
- **THEN** the stored payload lists the channel's bots alone

#### Scenario: A Telegram comment

- **GIVEN** a comment whose author is a user and which answers a user's comment
- **WHEN** the poll loop stores it
- **THEN** the stored payload names neither user
- **AND** it keeps the id of the comment it answers

#### Scenario: A YouTube thread

- **GIVEN** a thread whose comments name their authors
- **WHEN** the refresh stores it
- **THEN** the stored payload names no author

### Requirement: Nothing Derived Depends On A Person

Everything derived from the raw layer SHALL be the same whether or not what names a person has been removed from it: edges, references, metric readings, links to YouTube, alerts and the top comments of a post or a video.

#### Scenario: Deriving over cleared payloads

- **GIVEN** the same posts, once as received and once with what names a person removed
- **WHEN** each is derived from
- **THEN** the edges, references, readings and links are identical

#### Scenario: The top of a thread

- **GIVEN** the same comments, once as received and once with what names a person removed
- **WHEN** the top is worked out from each
- **THEN** it is the same comments in the same order
