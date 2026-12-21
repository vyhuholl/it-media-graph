# bot-subscriptions Specification

## Purpose

Who may receive the bot's messages in a private chat, and what any other private chat is answered there: how a subscription starts and stops, how a message reaches each subscriber on its own, and how a stranger asks for early access.

## Requirements

### Requirement: A Subscriber Is Listed And Has Started

A subscriber SHALL be a private chat whose id the settings list, given by the deploy role's inputs; the database SHALL hold a hash of each id and never the id itself. A subscription SHALL start when the bot receives `/start` in that chat and SHALL have no end. The bot MUST NOT write to a listed chat that has not started.

#### Scenario: A listed user starts

- **GIVEN** a chat whose id is listed
- **WHEN** the bot receives `/start` in it
- **THEN** that chat is a started subscriber, and the bot answers with one line confirming it

#### Scenario: Started twice

- **GIVEN** a started subscriber
- **WHEN** the bot receives `/start` in that chat again
- **THEN** it is answered the same way, and the subscriber is still one

#### Scenario: A listed chat that never started

- **GIVEN** a listed chat that never sent `/start`, and a radar alert passed
- **WHEN** the bot looks for work
- **THEN** nothing is sent to that chat

#### Scenario: The database holds no id

- **WHEN** a subscriber is started
- **THEN** what is stored of the subscriber is a hash of the chat's id and the moment it started

#### Scenario: The alert chat

- **GIVEN** the alert chat
- **WHEN** the bot receives `/start` in it
- **THEN** nothing is written and no subscription starts

### Requirement: A Stranger Is Still Ignored

The bot MUST NOT act on a message or a press from a chat that is neither the alert chat nor a listed chat, and MUST NOT answer a `/start` from one.

#### Scenario: A stranger's start

- **GIVEN** a private chat whose id is not listed
- **WHEN** the bot receives `/start` in it
- **THEN** nothing is written and nothing is sent in reply

#### Scenario: A stranger's press

- **GIVEN** a press on a button in a chat that is not listed and is not the alert chat
- **WHEN** the bot receives it
- **THEN** nothing is sent and nothing is read

### Requirement: A Radar Alert Reaches Each Subscriber On Its Own

Each started subscriber's copy of a passed video SHALL keep a delivery state of its own and be sent on its own: claimed before it is sent, marked with the message that carried it after. A failed send SHALL count an attempt and be sent again on a later pass, without holding back another copy. A copy sent SHALL NOT be sent again whatever the bot does.

#### Scenario: Two subscribers and one refusal

- **GIVEN** a passed video and two started subscribers
- **WHEN** the send to the first fails and the bot looks for work
- **THEN** the second's copy is sent in that pass
- **AND** the first's is sent on a later pass, once

#### Scenario: The bot restarts after a send

- **GIVEN** a copy sent and marked, and the bot started again
- **WHEN** the bot looks for work
- **THEN** that copy is not sent again

#### Scenario: The bot dies between a send and its mark

- **GIVEN** a copy sent and the bot stopped before marking it
- **WHEN** the bot starts again and looks for work
- **THEN** the copy is sent again rather than dropped

#### Scenario: A subscriber who started later

- **GIVEN** a passed video sent to one subscriber, and a second subscriber started since
- **WHEN** the bot looks for work
- **THEN** nothing about that video is sent to the second

### Requirement: A Subscriber's Messages Wait For The Quiet Hours

A radar alert SHALL be sent to a subscriber directly, whatever their number in a day, and never as a digest or in a daily summary. Inside the quiet hours — 02:00 to 07:00 Moscow by default — nothing SHALL be sent to a subscriber, and what waited SHALL go out, one message each, once they end. A message SHALL read as at the moment it is sent.

#### Scenario: Inside the quiet hours

- **GIVEN** a passed video at 03:00 Moscow time
- **WHEN** the bot looks for work
- **THEN** nothing is sent to a subscriber
- **AND** at 07:00 each started subscriber is sent it, as one message

#### Scenario: Three in an hour

- **GIVEN** three videos passed within an hour, outside the quiet hours
- **WHEN** the bot looks for work
- **THEN** each started subscriber is sent three messages

#### Scenario: In no summary

- **GIVEN** a radar alert held overnight for a subscriber, and the English topic's daily summary due
- **WHEN** the summary is sent
- **THEN** it does not mention the radar alert

#### Scenario: The age of the video

- **GIVEN** a passed video three hours old when the quiet hours began
- **WHEN** its message is sent at 07:00
- **THEN** it states the video's age at 07:00

### Requirement: A Subscriber Who Blocked The Bot Is Stopped

Where Telegram refuses a send because the subscriber blocked the bot, the subscription SHALL stop: the subscriber's undelivered copies SHALL be closed unsent and nothing sent to that chat until it starts again. Any other refusal SHALL count as a failed attempt.

#### Scenario: Blocked

- **GIVEN** a started subscriber who blocked the bot, and two undelivered copies for them
- **WHEN** the bot looks for work
- **THEN** the subscription is stopped, both copies are closed unsent, and neither counts as failing

#### Scenario: Started again

- **GIVEN** a stopped subscriber who sends `/start` again
- **WHEN** a video is passed afterwards
- **THEN** it is sent to them, and the copies closed earlier are not sent

#### Scenario: Another refusal

- **GIVEN** a send refused for a reason other than a block
- **WHEN** the bot looks for work next
- **THEN** the copy is sent again, and the subscriber is not stopped

### Requirement: What The Bot Asks Of Telegram At Start

The bot SHALL ask Telegram about the alert chat before delivering anything, as it does, and SHALL NOT ask about a subscriber's chat at start: whether a subscriber can be reached is learned at the first send.

#### Scenario: A subscriber who cannot be reached

- **GIVEN** a listed chat the bot cannot write to
- **WHEN** the bot starts
- **THEN** it starts as it would without subscribers, and the refusal is met when a message is sent there
