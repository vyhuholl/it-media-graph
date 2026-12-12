# Spec Delta

## ADDED Requirements

### Requirement: No Message Carries More Than Sixty Entities

No message the bot sends SHALL carry more than sixty entities — links and styled spans, as Telegram counts them. An alert's own bounds SHALL keep a message sent alone within it, and a message of several entries SHALL be sent in parts such that each part is, each entry whole.

#### Scenario: Two long lists in one digest

- **GIVEN** a digest of two alerts, each carrying thirty timestamps
- **WHEN** it is sent
- **THEN** it arrives as two messages, each carrying one entry whole

#### Scenario: A digest that fits

- **GIVEN** a digest of three alerts, one carrying five timestamps, whose text fits in one message
- **WHEN** it is sent
- **THEN** it arrives as one message
