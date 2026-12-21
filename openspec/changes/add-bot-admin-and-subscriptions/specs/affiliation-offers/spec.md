# Spec Delta

## RENAMED Requirements

- FROM: `### Requirement: A Cross Pair's Card Goes To Telegram's Topic`
- TO: `### Requirement: A Cross Pair's Card Goes To The Admin`

## MODIFIED Requirements

### Requirement: A Card Per Pair Outside Quiet Hours

The bot SHALL send each raised pair (Telegram or YouTube, either language) as one message to `BOT_ADMIN_ID`'s private chat, outside its quiet hours, strongest first, uncapped, and never held for a digest. Each SHALL be marked sent once sent; one that failed SHALL be tried again and not sent twice. Presses SHALL be accepted only from `BOT_ADMIN_ID`.

#### Scenario: Whatever the cap

- **GIVEN** forty raised pairs and an alert cap already reached in the alert chat
- **WHEN** the bot next polls outside quiet hours
- **THEN** forty cards are sent to `BOT_ADMIN_ID`'s private chat in order of score, and the alert cap is unchanged

#### Scenario: Quiet hours

- **GIVEN** a raised pair at 03:00 Moscow time
- **WHEN** the bot polls
- **THEN** nothing is sent until the admin destination's quiet hours end

#### Scenario: A failed send

- **GIVEN** a card Telegram refused to send
- **WHEN** the bot next polls
- **THEN** it is tried again, and the cards sent before it are not sent again

#### Scenario: A YouTube pair of a Russian seed

- **GIVEN** a YouTube pair with a seed of language `ru` on a side
- **WHEN** the bot sends it
- **THEN** the card goes to `BOT_ADMIN_ID`'s private chat and not to the alert chat

#### Scenario: A YouTube pair of any other seed

- **GIVEN** a YouTube pair with no seed of language `ru` on a side
- **WHEN** the bot sends it
- **THEN** the card goes to `BOT_ADMIN_ID`'s private chat and not to the alert chat

#### Scenario: Non-admin press ignored

- **GIVEN** a sent pair card in the alert group (from before this change)
- **WHEN** a user whose ID is not `BOT_ADMIN_ID` presses `✅ Да` or `❌ Нет`
- **THEN** nothing is recorded and the card stays unchanged

### Requirement: A Candidate Of A Confirmed Pair Is Reviewed At Once

When `BOT_ADMIN_ID` presses `✅ Да` on a pair in which a channel is still a `candidate`, the bot SHALL send at once, as a reply to the pair's card in the same chat, a card for that channel — whatever the hour. For any other status it SHALL send none. The card SHALL be marked sent once sent, and one that failed SHALL be tried again.

#### Scenario: A candidate

- **GIVEN** a pair of a seed and a `candidate` sent to `BOT_ADMIN_ID`'s private chat
- **WHEN** `BOT_ADMIN_ID` presses `✅ Да` at 03:00 Moscow time
- **THEN** a card for the candidate is sent at once as a reply to the pair's card in `BOT_ADMIN_ID`'s private chat

#### Scenario: No candidate

- **GIVEN** a pair of two seeds, or of a seed and a `maybe` or a rejected channel
- **WHEN** `BOT_ADMIN_ID` presses `✅ Да`
- **THEN** no second card is sent

#### Scenario: A failed send

- **GIVEN** a candidate's card Telegram refused to send
- **WHEN** the bot next polls
- **THEN** it is tried again, and not sent twice once marked

### Requirement: A Cross Pair's Card Goes To The Admin

The bot SHALL send a pair across the platforms — a Telegram channel and a YouTube one — as one card to `BOT_ADMIN_ID`'s private chat, whatever the language of a YouTube seed on a side. It SHALL go outside that destination's quiet hours and under no ceiling on a day.

#### Scenario: A YouTube seed of any language

- **GIVEN** a raised pair of a Telegram channel and a YouTube seed of language `ru`
- **WHEN** the bot sends it
- **THEN** the card goes to `BOT_ADMIN_ID`'s private chat and not to the alert chat

#### Scenario: A YouTube seed of another language

- **GIVEN** a raised pair of a Telegram channel and a YouTube seed of language `en`
- **WHEN** the bot sends it
- **THEN** the card goes to `BOT_ADMIN_ID`'s private chat and not to the alert chat

#### Scenario: Quiet hours

- **GIVEN** a cross pair raised at 03:00 Moscow time
- **WHEN** the bot polls
- **THEN** nothing is sent until the admin destination's quiet hours end

### Requirement: A Missing YouTube Channel Is Reviewed On The Pair's Card

When `BOT_ADMIN_ID` presses `✅ Да` on a pair whose YouTube channel the inventory does not hold, the bot SHALL send at once, as a reply to the pair's card in the same chat, a card for that channel with YouTube's review buttons. The review SHALL be applied by the detection pass once the pair's decision creates the record; otherwise it SHALL NOT be applied.

#### Scenario: The card at once

- **GIVEN** a pair whose YouTube channel the inventory does not hold
- **WHEN** `BOT_ADMIN_ID` presses `✅ Да` at 03:00 Moscow time
- **THEN** a card for the YouTube channel is sent at once as a reply to the pair's card in that chat

#### Scenario: A seed decided on it

- **GIVEN** a pair confirmed on its card, and the channel marked a seed of kind media on the card under it
- **WHEN** the next detection pass runs
- **THEN** the channel's record exists, as a seed of kind media

#### Scenario: The pair's decision not applied

- **GIVEN** a seed decided on the card under a pair, and the pair rejected with a family command before the next detection pass
- **WHEN** that pass runs
- **THEN** no record is created, and the review is recorded as not applied
