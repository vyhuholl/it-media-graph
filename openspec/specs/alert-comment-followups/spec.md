# alert-comment-followups Specification

## Purpose
The message that answers an alert with the top comments of the post or video it is about: when it is sent, which message it answers and where, what it says, and what it never counts as.

## Requirements

### Requirement: An Alert Is Answered Once With Its Top Comments

When the first comments reading of a post or video that an alert was delivered about stores at least one comment, the system SHALL send one message with the top of its thread, worked out as the top-comments capability says and stored nowhere. The second reading SHALL send nothing, and a reading that stored nothing SHALL send nothing. There SHALL be no minimum of comments.

#### Scenario: A reading arrives for an alerted post

- **GIVEN** a post an alert was delivered about, whose comments have not been read
- **WHEN** its first reading stores comments
- **THEN** one message with the top of its thread is sent
- **AND** none is sent for its second reading

#### Scenario: A reading that stored nothing

- **GIVEN** a post an alert was delivered about, whose first reading stores nothing
- **WHEN** the bot looks for work
- **THEN** no message is sent for it

#### Scenario: A post that was never alerted about

- **GIVEN** a post with a first reading that stored comments, and no alert delivered about it
- **WHEN** the bot looks for work
- **THEN** no message is sent for it

#### Scenario: A post with one comment

- **GIVEN** a post an alert was delivered about, whose first reading stores one comment
- **WHEN** the bot looks for work
- **THEN** the message carries that one comment

#### Scenario: An alert delivered after the reading

- **GIVEN** a post whose comments were read before an alert about it was delivered
- **WHEN** that alert is delivered and the bot next looks for work
- **THEN** one message with the top of its thread is sent, answering that alert

### Requirement: The Follow-Up Answers The Message That Carried The Alert

The message SHALL be sent as a reply to the message that carried an alert about the post or video, into the topic that alert was sent to. Where the post or video has an alert sent on its own, the newest of them SHALL be answered; otherwise the newest alert carried by a digest. An alert the operator has deleted since SHALL still be answered, by a message without the reply.

#### Scenario: An alert sent on its own

- **GIVEN** a post with one alert, which was sent on its own
- **WHEN** its top comments are sent
- **THEN** the message replies to that alert's message, in the topic it was sent to

#### Scenario: An alert carried by a digest

- **GIVEN** a post whose only delivered alert was carried by a digest
- **WHEN** its top comments are sent
- **THEN** the message replies to the digest's part that carried the alert

#### Scenario: Two alerts sent on their own

- **GIVEN** a post with two alerts sent on their own, one after the other
- **WHEN** its top comments are sent
- **THEN** one message is sent, and it replies to the later alert

#### Scenario: An alert of its own and one in a digest

- **GIVEN** a post with an alert sent on its own and a later alert carried by a digest
- **WHEN** its top comments are sent
- **THEN** the message replies to the alert sent on its own

#### Scenario: A video's topic

- **GIVEN** a YouTube alert that was sent to the Russian topic
- **WHEN** the top comments of its video are sent
- **THEN** the message is sent to the Russian topic

#### Scenario: The alert was deleted

- **GIVEN** a post whose alert was delivered and whose message was since deleted from the chat
- **WHEN** its top comments are sent
- **THEN** the message is sent without a reply, and is not sent again

### Requirement: An Alert Without A Message Is Answered By Nothing

A folded alert, an alert never sent and an alert whose message is not recorded SHALL NOT be answered. A post or video with no other alert SHALL get no message.

#### Scenario: A folded alert

- **GIVEN** a post whose only alert was folded into another
- **WHEN** a reading of its comments stores comments and the bot looks for work
- **THEN** no message is sent for it

#### Scenario: An alert whose message is not recorded

- **GIVEN** a post whose alert was marked delivered before messages were recorded
- **WHEN** a reading of its comments stores comments and the bot looks for work
- **THEN** no message is sent for it

### Requirement: A Post Is Answered Once

The top comments of a post or video SHALL be sent at most once, whatever happens to the bot. A send that fails SHALL be tried again when the bot next looks for work, and SHALL NOT hold back another post's.

#### Scenario: The bot restarts

- **GIVEN** a post whose top comments were sent
- **WHEN** the bot starts again and looks for work
- **THEN** they are not sent again

#### Scenario: The send fails

- **GIVEN** two posts whose top comments are due, and a send of the first that fails
- **WHEN** the bot looks for work
- **THEN** the second post's top comments are sent in that pass
- **AND** the first post's are sent on a later pass, once

#### Scenario: A later alert about the same post

- **GIVEN** a post whose top comments were sent
- **WHEN** another alert about it is delivered
- **THEN** no second message with its top comments is sent

### Requirement: A Follow-Up Is Not An Alert

The message SHALL NOT count towards a destination's daily cap, SHALL NOT be held for a digest and SHALL NOT appear in a daily summary. It SHALL be sent only outside its destination's quiet window.

#### Scenario: The cap is reached

- **GIVEN** a destination whose daily cap of alerts is reached
- **WHEN** the reading of a post it was alerted about arrives
- **THEN** the top comments are sent, and no alert is held because of it

#### Scenario: A reading inside quiet hours

- **GIVEN** a destination whose quiet window holds, and a reading of a post it was alerted about
- **WHEN** the window ends and the bot looks for work
- **THEN** the top comments are sent then, and in no digest

#### Scenario: Not in the day summary

- **GIVEN** a destination that was sent a post's top comments in a day
- **WHEN** its summary of that day is sent
- **THEN** the top comments are not in it

### Requirement: The Message Names The Post And Links To It

The message SHALL open with «Топ комментариев» and the channel of the post, or with the title and channel of the video, and then carry the link to the post or video. A post of a channel without a username SHALL carry no link.

#### Scenario: A Telegram post

- **GIVEN** a post of a channel with a username, whose top is three comments carrying 11, 5 and 1 reactions
- **WHEN** its top comments are sent
- **THEN** the message opens with «Топ комментариев», the channel's title and the link to the post
- **AND** the three comments follow, most reactions first

#### Scenario: A YouTube video

- **GIVEN** a video whose stored threads are, in YouTube's order, one with 30 likes and one with 3
- **WHEN** its top comments are sent
- **THEN** the message opens with «Топ комментариев», the video's title, its channel and the link to the video
- **AND** the two comments follow in YouTube's order, with their likes

#### Scenario: A channel without a username

- **GIVEN** a post of a channel without a username
- **WHEN** its top comments are sent
- **THEN** the message names the channel and carries no link

### Requirement: Each Comment Is Shown With Its Count And Its Text

Each comment of the top SHALL follow in the top's order, with its reaction count — its likes on YouTube — and its text in italics. A count of zero SHALL show no count. A comment without text SHALL be a link to the comment, not in italics. On YouTube a thread's replies and the mark of the video's author SHALL NOT be shown.

#### Scenario: A comment without reactions

- **GIVEN** a top comment that carries no reactions
- **WHEN** it is shown
- **THEN** no count is shown before its text

#### Scenario: A comment without text

- **GIVEN** a top comment that carries a picture and no text
- **WHEN** it is shown
- **THEN** its place is its count and a link to that comment, not in italics

#### Scenario: A comment with markup in its text

- **GIVEN** a top comment whose text holds `<` and `&`
- **WHEN** the message is sent
- **THEN** the comment reads as it was written, and the send is not refused

#### Scenario: A thread with replies

- **GIVEN** a YouTube thread whose top-level comment is the video's author's and which carries two replies
- **WHEN** its top comments are sent
- **THEN** the top-level comment is shown as any other, with no mark
- **AND** neither reply is in the message

### Requirement: The Message Shows No Link Preview

No link in the message, the post's or the video's included, SHALL show a preview.

#### Scenario: The post's link

- **WHEN** the top comments of a post are sent
- **THEN** the message shows no preview of the link to the post, nor of any link in a comment

### Requirement: A Top Too Long For One Message Goes As One

The message SHALL NOT exceed the message limit. When the whole top does not fit, comments SHALL be shown whole and in order as many as fit, and the last line SHALL say how many of the top were left out. A comment that alone is longer than the room left SHALL be cut at its end.

#### Scenario: Fifty comments

- **GIVEN** a post whose top is 50 comments, longer together than one message
- **WHEN** its top comments are sent
- **THEN** one message is sent, of at most 4,096 characters, holding the first comments of the top, whole and in order
- **AND** its last line says how many of the top were left out

#### Scenario: One comment longer than a message

- **GIVEN** a post whose top begins with a comment longer than a message by itself
- **WHEN** its top comments are sent
- **THEN** that comment is shown cut at its end, and the message is within the limit
