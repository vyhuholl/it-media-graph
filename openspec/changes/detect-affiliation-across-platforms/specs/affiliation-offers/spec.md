# Spec Delta

## ADDED Requirements

### Requirement: A Cross Pair's Card Goes To Telegram's Topic

The bot SHALL send a pair across the platforms — a Telegram channel and a YouTube one — as one card to Telegram's topic, whatever the language of a YouTube seed on a side. It SHALL go as the other cards do: outside that topic's quiet hours, and under no ceiling on a day.

#### Scenario: A YouTube seed of any language

- **GIVEN** a raised pair of a Telegram channel and a YouTube seed of language `ru`
- **WHEN** the bot sends it
- **THEN** the card goes to Telegram's topic

#### Scenario: A YouTube seed of another language

- **GIVEN** a raised pair of a Telegram channel and a YouTube seed of language `en`
- **WHEN** the bot sends it
- **THEN** the card goes to Telegram's topic

#### Scenario: Quiet hours

- **GIVEN** a cross pair raised at 03:00 Moscow time
- **WHEN** the bot polls
- **THEN** nothing is sent until Telegram's topic's quiet hours end

### Requirement: A Cross Card Says What It Joins

A card for a pair across the platforms SHALL head «🌳 Возможно, семья:», name the Telegram channel by its username and the YouTube channel by its title, linked to its channel, or by its id where it has neither, and say what confirming the pair joins: on each side the channel alone, or its family with how many channels it holds. It SHALL then name every signal that proposed the pair and what it measured, as the other cards do.

#### Scenario: A channel and a channel

- **GIVEN** a pair of a Telegram channel in no family and a YouTube channel in none
- **WHEN** its card is sent
- **THEN** the card says that confirming it joins the two channels

#### Scenario: A family and a channel

- **GIVEN** a pair of a Telegram channel in a family of three channels and a YouTube channel in none
- **WHEN** its card is sent
- **THEN** the card says that confirming it joins a family of three Telegram channels with one YouTube channel

#### Scenario: The signals

- **GIVEN** a pair proposed by its videos and by its handle
- **WHEN** its card is sent
- **THEN** the signals' line names both, each with what it measured
- **AND** carries no score

#### Scenario: Text from a channel

- **GIVEN** a YouTube channel titled with angle brackets and an ampersand
- **WHEN** its card is sent
- **THEN** the title is shown as written, and nothing in it is read as markup

### Requirement: A YouTube Side The Inventory Does Not Hold

A raised pair whose YouTube channel the inventory does not hold SHALL NOT wait for that channel, and no payload SHALL be bought for it. Its card SHALL name the channel by its id, linked to the channel, and go as the other cards go.

#### Scenario: A channel with no record

- **GIVEN** a raised pair whose YouTube channel has no record
- **WHEN** the bot polls outside quiet hours
- **THEN** the card is sent, naming the channel by its id
- **AND** the card is not held

#### Scenario: Nothing is bought for it

- **GIVEN** a pair about to be raised whose YouTube channel has no record, in an environment with a key
- **WHEN** the pair is raised
- **THEN** no request is made for that channel

#### Scenario: A channel with a record and no payload

- **GIVEN** a pair about to be raised whose YouTube channel has a record and no stored payload, in an environment with a key
- **WHEN** the pair is raised
- **THEN** the channel's payload is bought with the raising, in one request
- **AND** the request is booked in the journal under the command that raised the pair

### Requirement: A Confirmed Cross Pair Creates The Missing Record

A pair's decision confirmed on a card, whose YouTube channel the inventory does not hold, SHALL be applied by the detection pass that follows it as `cross-platform-affiliation` states a confirmation: the channel's record created as a `candidate`, then the pair recorded as confirmed — if the pair still awaits review and its offer was not withdrawn. A pair rejected on its card SHALL create no record.

#### Scenario: The record and the family

- **GIVEN** «✅ Да» pressed on a pair whose YouTube channel the inventory does not hold
- **WHEN** the next detection pass runs
- **THEN** the channel has a record with status `candidate`
- **AND** the pair is recorded as confirmed, and its channels belong to one family

#### Scenario: Rejected on the card

- **GIVEN** «❌ Нет» pressed on a pair whose YouTube channel the inventory does not hold
- **WHEN** the next detection pass runs
- **THEN** the pair is recorded as rejected
- **AND** no record of the channel is created

#### Scenario: Reviewed in the meantime

- **GIVEN** «✅ Да» pressed on such a pair, and the pair rejected with a family command before the next detection pass
- **WHEN** that pass runs
- **THEN** the pair stays rejected, no record is created, and the bot's decision is recorded as not applied

### Requirement: A Missing YouTube Channel Is Reviewed On The Pair's Card

When «✅ Да» is pressed on a pair whose YouTube channel the inventory does not hold, the bot SHALL send at once, as a reply to the pair's card, a card for that channel, as it does for a `candidate`. The card SHALL carry YouTube's review buttons and name the channel as the pair's card does. The review SHALL be applied by the detection pass once the pair's decision has created the record; where the pair's decision was not applied, the review SHALL NOT be.

#### Scenario: The card at once

- **GIVEN** a pair whose YouTube channel the inventory does not hold
- **WHEN** «✅ Да» is pressed on its card at 03:00 Moscow time
- **THEN** a card for the YouTube channel is sent at once as a reply to the pair's card, in the topic the pair's card is in

#### Scenario: A seed decided on it

- **GIVEN** a pair confirmed on its card, and the channel marked a seed of kind media on the card under it
- **WHEN** the next detection pass runs
- **THEN** the channel's record exists, as a seed of kind media

#### Scenario: The pair's decision not applied

- **GIVEN** a seed decided on the card under a pair, and the pair rejected with a family command before the next detection pass
- **WHEN** that pass runs
- **THEN** no record is created, and the review is recorded as not applied
