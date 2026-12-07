# Spec Delta

## ADDED Requirements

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

## REMOVED Requirements

### Requirement: An Alert Is Answered Once With Its Top Comments

**Reason**: The message that answered an alert on its own is noise by the operator's reading; the top is had by a press on a button under the alert instead.

**Migration**: "A Button Is Put Under An Alert Once Its Top Comments Are Stored" and "A Press Sends The Top Comments" in this delta.

### Requirement: The Follow-Up Answers The Message That Carried The Alert

**Reason**: No message follows an alert unasked, and one carried by a digest gets no button at all.

**Migration**: "The Button Goes Under An Alert Sent On Its Own" and "A Press Sends The Top Comments" in this delta.

### Requirement: An Alert Without A Message Is Answered By Nothing

**Reason**: Answered by nothing becomes given no button; the case of an alert no topic takes is named.

**Migration**: "An Alert Without A Recorded Message Gets No Button" in this delta.

### Requirement: A Post Is Answered Once

**Reason**: Nothing is sent to be once; what is at most once is the edit that puts a button, and a message the chat no longer holds is given up instead of answered without the reply.

**Migration**: "A Button Is Put Once" in this delta.

### Requirement: A Follow-Up Is Not An Alert

**Reason**: There is no follow-up; what counts nowhere is the edit that puts the button and the press.

**Migration**: "Putting The Button Sends Nothing" and "A Press Counts Nowhere" in this delta.
