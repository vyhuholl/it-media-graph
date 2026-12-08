# Spec Delta

## MODIFIED Requirements

### Requirement: The Bot Writes Only Delivery State And Offer Decisions

The system SHALL confine the bot's database writes to delivery state — for alerts (including carrying message id, the moment the top-comments button was put under it and, for a YouTube alert, the moment its summary was written in), both platforms' weekly lists, second wind entries, rising offers, affiliation offers, and daily summary markers — and to recording a rising offer's decision and the decisions on an affiliation offer.

#### Scenario: The bot can record what it is for

- **WHEN** the bot marks an alert of either queue delivered, held, failed or excluded, records the message that carried it and the moment the top-comments button was put under it, and, for a YouTube alert, the moment its summary was written in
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

#### Scenario: The bot records an affiliation card's delivery and its decisions

- **WHEN** the bot marks a pair's card or a candidate's card of either platform sent, counts a failed attempt, records a card as having lost its question, or records the decision taken on either
- **THEN** the write succeeds
