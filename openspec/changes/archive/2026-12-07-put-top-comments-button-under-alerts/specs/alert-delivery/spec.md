# Spec Delta

## MODIFIED Requirements

### Requirement: Alerts Carry No Buttons

An alert's message SHALL carry no button but one: «👄 Топ комментариев», put under an alert sent on its own once the top comments of its post or video are stored, as `alert-comment-followups` says. Feedback was asked of every alert from the first one, pressed once in three months, and is no longer collected. A digest SHALL carry no button.

#### Scenario: New alerts carry no buttons

- **WHEN** an alert of either platform is delivered and the top comments of its post or video are not stored
- **THEN** its message has no buttons, alone or in a summary

#### Scenario: An alert carries the top comments button

- **GIVEN** an alert sent on its own about a post whose top comments are stored
- **WHEN** its button is put
- **THEN** its message carries that one button and no other

#### Scenario: A digest carries no button

- **WHEN** a digest is delivered carrying an alert about a video whose top comments are stored
- **THEN** the digest's message carries no button

### Requirement: The Bot Writes Only Delivery State And Offer Decisions

The system SHALL confine the bot's database writes to delivery state — for alerts (including carrying message id and the moment the top-comments button was put under it), both platforms' weekly lists, second wind entries, rising offers, and daily summary markers — and to recording a rising offer's decision.

#### Scenario: The bot can record what it is for

- **WHEN** the bot marks an alert of either queue delivered, held, failed or excluded, and records the message that carried it and the moment the top-comments button was put under it
- **THEN** the write succeeds

#### Scenario: The bot records a day as summarized

- **WHEN** the bot records that a destination's daily summary of a day has been sent
- **THEN** the write succeeds, and the day and the destination alone are written

#### Scenario: The bot records a list's delivery

- **WHEN** the bot marks a weekly list of either platform, its entries or its second wind entries delivered, or counts a failed attempt on a list
- **THEN** the write succeeds

#### Scenario: The bot records an offer's delivery and its decision

- **WHEN** the bot marks a rising offer of either platform delivered, counts a failed attempt on it, or records its decision, kind, language or reason and when it was decided
- **THEN** the write succeeds
