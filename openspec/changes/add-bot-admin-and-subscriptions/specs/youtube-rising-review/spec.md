# Spec Delta

## RENAMED Requirements

- FROM: `### Requirement: An Offer Is A Card In The Topic Of Its Language`
- TO: `### Requirement: An Offer Is A Card For The Admin`

## REMOVED Requirements

### Requirement: Offers Are Delivered Outside Quiet Hours, Uncapped

**Reason**: YouTube rising offers are no longer routed to per-language alert-chat topics (so the deleted-topic scenario no longer applies); they go to `BOT_ADMIN_ID`'s private chat.
**Migration**: Replaced by `Offers Are Delivered To The Admin Outside Quiet Hours, Uncapped`.

## MODIFIED Requirements

### Requirement: An Offer Is A Card For The Admin

The bot SHALL send each YouTube rising offer — regardless of whether its payload's `defaultLanguage` is `en`, `ru`, or unknown — as one message to `BOT_ADMIN_ID`'s private chat. Where the language is neither `en` nor `ru` (or unknown), the card SHALL note that.

#### Scenario: An offer of a known language

- **GIVEN** an offer whose payload's `defaultLanguage` is `ru` or `en`
- **WHEN** the bot sends it
- **THEN** the card goes to `BOT_ADMIN_ID`'s private chat, links the channel, and shows its title and evidence

#### Scenario: An offer of an unknown language

- **GIVEN** an offer with no stored payload
- **WHEN** the bot sends it
- **THEN** the card goes to `BOT_ADMIN_ID`'s private chat, links the channel by its id, shows no title, and marks the language unknown

## ADDED Requirements

### Requirement: Offers Are Delivered To The Admin Outside Quiet Hours, Uncapped

The bot SHALL send YouTube rising offers of both routes in rank order to `BOT_ADMIN_ID`'s private chat, outside its quiet hours, neither counted against any alert cap nor held for a digest. Each offer SHALL be marked delivered once sent; one that failed SHALL be tried again, and SHALL NOT be sent twice once marked. Presses SHALL be accepted only from `BOT_ADMIN_ID`.

#### Scenario: The day's selection

- **GIVEN** six offers computed at 11:00 and alert caps already reached in the alert chat
- **WHEN** the bot next polls
- **THEN** the cards are sent to `BOT_ADMIN_ID`'s private chat in rank order, and no alert cap is changed

#### Scenario: Quiet hours

- **GIVEN** an offer not yet delivered at 03:00 Moscow time
- **WHEN** the bot polls
- **THEN** nothing is sent until the admin destination's quiet hours end

#### Scenario: A failed send

- **GIVEN** a card Telegram refused to send
- **WHEN** the bot next polls
- **THEN** it is tried again, and the cards sent before it are not sent again

#### Scenario: Non-admin press ignored

- **GIVEN** an undecided offer card
- **WHEN** a user whose ID is not `BOT_ADMIN_ID` presses a button on it
- **THEN** nothing is recorded and the card stays unchanged
