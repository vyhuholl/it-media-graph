# Spec Delta

## ADDED Requirements

### Requirement: The Button Under A Radar Alert Sent To A Subscriber

The message that carried a radar alert to a subscriber SHALL carry «👄 Топ комментариев» and no other button — put by an edit once a reading of the video's comments stored some, in the pass that sent it where the reading is already there, and at most once whatever the hour. A press on it SHALL send the video's top comments as a reply into that private chat, and nothing about a press SHALL be recorded.

#### Scenario: A reading stored after the message

- **GIVEN** a radar message sent while its video's comments were unread
- **WHEN** a reading of them stores comments and the bot looks for work
- **THEN** the button is put under that message in the subscriber's chat
- **AND** no message is sent

#### Scenario: The reading already there

- **GIVEN** a video whose urgent reading stored comments before the radar passed it
- **WHEN** its radar message is sent
- **THEN** the button is put under it in the pass that sent it

#### Scenario: A press

- **GIVEN** a radar message with the button, about a video whose top is three comments
- **WHEN** the button is pressed
- **THEN** one message with those three comments is sent as a reply to it, in the subscriber's chat

#### Scenario: One subscriber's message is gone

- **GIVEN** a radar message sent to two subscribers, the first's deleted by hand
- **WHEN** a reading of the video's comments stores comments and the bot looks for work
- **THEN** the second's message gets the button, and the first's is given up

#### Scenario: Nothing stored

- **GIVEN** a radar message whose video's newest reading stored nothing
- **WHEN** the bot looks for work
- **THEN** no button is put under it
