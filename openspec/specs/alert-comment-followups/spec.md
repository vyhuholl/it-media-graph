# alert-comment-followups Specification

## Purpose
The top comments of an alerted post or video in the bot: when the button that brings them is put and under which message, what a press on it sends and where, what that message says, and what neither the button nor a press ever counts as.

## Requirements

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

### Requirement: A Button Is Put Under An Alert Once Its Top Comments Are Stored

When a post or video has a stored top — a reading that stored at least one comment — every alert delivered about it on its own SHALL carry one button, «👄 Топ комментариев», under its message. The button SHALL be put by editing that message, and SHALL NOT send a message. Where the top is already stored when the alert is sent, the button SHALL be put in the pass that sent it. A post or video whose readings stored nothing SHALL carry no button.

#### Scenario: A reading arrives for an alerted post

- **GIVEN** a post an alert was sent about on its own, whose comments have not been read and whose message carries no button
- **WHEN** its first reading stores comments and the bot looks for work
- **THEN** the button is put under the message that carried the alert
- **AND** no message is sent

#### Scenario: A reading that stored nothing

- **GIVEN** a post an alert was sent about on its own, whose first reading stores nothing
- **WHEN** the bot looks for work
- **THEN** no button is put under its message

#### Scenario: A post that was never alerted about

- **GIVEN** a post with a reading that stored comments, and no alert sent about it
- **WHEN** the bot looks for work
- **THEN** no message is edited

#### Scenario: An alert sent after the reading

- **GIVEN** a post whose comments were read before an alert about it was sent on its own
- **WHEN** that alert is delivered
- **THEN** the button is put under its message in the pass that sent it

#### Scenario: The second reading

- **GIVEN** a post whose button is put
- **WHEN** its second reading stores comments and the bot looks for work
- **THEN** its message is not edited again

### Requirement: The Button Goes Under An Alert Sent On Its Own

The button SHALL be put under the message of each alert sent on its own about the post or video. An alert carried by a digest SHALL carry no button.

#### Scenario: An alert carried by a digest

- **GIVEN** a video whose only delivered alert was carried by a digest
- **WHEN** its comments are read and the bot looks for work
- **THEN** no button is put and no message of the digest is edited

#### Scenario: Two alerts sent on their own

- **GIVEN** a post with two alerts sent on their own
- **WHEN** its comments are read
- **THEN** a button is put under each alert's message

#### Scenario: A video's topic

- **GIVEN** a YouTube alert that was sent to the Russian topic
- **WHEN** its video's comments are read
- **THEN** the button is put under that alert's message, in the Russian topic

### Requirement: An Alert Without A Recorded Message Gets No Button

A folded alert, an alert never sent, one no topic takes and one delivered before messages were recorded SHALL NOT carry a button.

#### Scenario: A folded alert

- **GIVEN** a post whose only alert was folded into another
- **WHEN** its comments are read and the bot looks for work
- **THEN** no button is put

#### Scenario: An alert whose message is not recorded

- **GIVEN** a post whose alert was marked delivered before messages were recorded
- **WHEN** its comments are read and the bot looks for work
- **THEN** no button is put

#### Scenario: An alert no topic takes

- **GIVEN** a YouTube alert closed as excluded because no topic takes its language
- **WHEN** its video's comments are read and the bot looks for work
- **THEN** no button is put

### Requirement: A Button Is Put Once

A button SHALL be put under a message at most once, whatever happens to the bot. An edit that fails for any reason but the message being gone SHALL be tried again when the bot next looks for work, and SHALL NOT hold back another alert's. A message the chat no longer holds SHALL NOT be tried again.

#### Scenario: The bot restarts

- **GIVEN** a post whose button is put
- **WHEN** the bot starts again and looks for work
- **THEN** its message is not edited again

#### Scenario: The edit fails

- **GIVEN** two alerts due a button, and an edit of the first that fails
- **WHEN** the bot looks for work
- **THEN** the second alert's button is put in that pass
- **AND** the first's is put on a later pass, once

#### Scenario: The message was deleted

- **GIVEN** a post whose alert's message was deleted from the chat after it was sent
- **WHEN** its comments are read and the bot looks for work
- **THEN** the bot gives that alert up, and does not try again

### Requirement: Putting The Button Sends Nothing

Putting a button SHALL NOT send a message, SHALL NOT count towards a destination's daily cap, SHALL NOT be held for a digest and SHALL NOT appear in a daily summary. It SHALL be done whatever the destination's hour.

#### Scenario: No message is sent

- **WHEN** the button is put under an alert's message
- **THEN** no message is sent to any chat

#### Scenario: Inside quiet hours

- **GIVEN** a destination whose quiet window holds, and a reading of a post its alert was sent about on its own
- **WHEN** the bot looks for work
- **THEN** the button is put then, and no message is sent

#### Scenario: The cap is reached

- **GIVEN** a destination whose daily cap of alerts is reached
- **WHEN** the comments of a post it was alerted about are read
- **THEN** the button is put, and no alert is held because of it

### Requirement: A Press Sends The Top Comments

A press on the button SHALL send one message with the top of the post's or video's thread as it is at that moment, worked out as the top-comments capability says and stored nowhere — as a reply to the message the button is on, into the topic that message is in, whatever the hour. The button SHALL stay, and nothing about a press SHALL be recorded.

#### Scenario: A press

- **GIVEN** an alert's message with the button, about a post whose top is three comments
- **WHEN** the button is pressed
- **THEN** one message with those three comments is sent as a reply to that message, in its topic

#### Scenario: The button stays

- **GIVEN** an alert's message whose button has been pressed once
- **WHEN** it is pressed again
- **THEN** the top comments are sent again, as a reply to the same message

#### Scenario: After the second reading

- **GIVEN** a post whose button has been pressed, whose second reading has since replaced its top
- **WHEN** the button is pressed again
- **THEN** the message carries the newer top

#### Scenario: Inside quiet hours

- **GIVEN** a destination inside its quiet window
- **WHEN** a button in it is pressed
- **THEN** the top comments are sent then

### Requirement: A Press Counts Nowhere

A press SHALL NOT count towards a destination's daily cap, SHALL NOT be held for a digest and SHALL NOT appear in a daily summary. A press in a chat the bot is not configured for SHALL be ignored.

#### Scenario: The cap is reached

- **GIVEN** a destination whose daily cap of alerts is reached
- **WHEN** a button in it is pressed
- **THEN** the top comments are sent, and no alert is held because of it

#### Scenario: Not in the day summary

- **GIVEN** a destination where a button was pressed in a day
- **WHEN** its summary of that day is sent
- **THEN** the top comments are not in it

#### Scenario: A stranger's press

- **GIVEN** a press in a chat the bot is not configured for
- **WHEN** the bot receives it
- **THEN** nothing is sent and nothing is read

### Requirement: A Press With Nothing To Show Sends No Message

Where nothing is left to show — a thread emptied by a later reading, a video gone — a press SHALL be answered by a short notice and SHALL send no message.

#### Scenario: A thread emptied

- **GIVEN** an alert's message with the button, about a post whose newest reading stored nothing
- **WHEN** the button is pressed
- **THEN** a short notice answers the press, and no message is sent

### Requirement: Newest Reading Governs Button Placement And Follow-Ups

For a YouTube alert, deciding whether top comments are stored for placing «👄 Топ комментариев» and handling a button press SHALL read the newest non-null reading by timestamp across `urgent_read_at`, `first_read_at`, and `second_read_at` on `yt_comment_reads`.

#### Scenario: Urgent read arrives before 7-day check

- **GIVEN** a YouTube alert delivered on its own for a young video whose only comment reading is an urgent read with 12 stored threads
- **WHEN** the bot checks for alert buttons and a user presses the button
- **THEN** the button is attached and pressing it sends the top comments from those threads

#### Scenario: Later scheduled reading supersedes an urgent reading

- **GIVEN** a video with an earlier urgent read of 10 threads followed by a newer scheduled 7-day read that stored 0 threads
- **WHEN** a user presses «👄 Топ комментариев»
- **THEN** the newest reading governs, reporting nothing left to show and sending no follow-up message

### Requirement: The Button Under A Radar Alert Sent To A Subscriber

A radar alert sent to a subscriber SHALL carry `🔎 Похожее` from send time and SHALL gain `👄 Топ комментариев` beside it once comments are stored — edited in place at most once, preserving `🔎 Похожее`. Pressing `👄 Топ комментариев` replies with the top comments and records nothing; pressing `🔎 Похожее` is governed by `bot-search`.

#### Scenario: A reading stored after the message

- **GIVEN** a radar message sent with `🔎 Похожее` while its video's comments were unread
- **WHEN** a reading of them stores comments and the bot looks for work
- **THEN** `👄 Топ комментариев` is added to that message's keyboard while `🔎 Похожее` remains
- **AND** no new message is sent

#### Scenario: The reading already there

- **GIVEN** a video whose urgent reading stored comments before the radar passed it
- **WHEN** its radar message is sent
- **THEN** both `👄 Топ комментариев` and `🔎 Похожее` are placed on it in the pass that sent it

#### Scenario: A press

- **GIVEN** a radar message with both buttons, about a video whose top is three comments
- **WHEN** `👄 Топ комментариев` is pressed
- **THEN** one message with those three comments is sent as a reply to it, in the subscriber's chat

#### Scenario: One subscriber's message is gone

- **GIVEN** a radar message sent to two subscribers, the first's deleted by hand
- **WHEN** a reading of the video's comments stores comments and the bot looks for work
- **THEN** the second's message gets `👄 Топ комментариев` alongside `🔎 Похожее`, and the first's is given up

#### Scenario: Nothing stored

- **GIVEN** a radar message whose video's comment reading stored no comments
- **WHEN** the bot looks for work
- **THEN** `🔎 Похожее` remains and `👄 Топ комментариев` is not added
