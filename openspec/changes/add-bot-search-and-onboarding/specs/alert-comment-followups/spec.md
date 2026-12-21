# Spec Delta

## MODIFIED Requirements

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
