# Spec Delta

## REMOVED Requirements

### Requirement: Families Across Both Platforms

**Reason**: its scenario "A family across platforms is two families" says the opposite of what holds once a pair is confirmed across the platforms — the two are one family — and a scenario cannot be reversed under its name.

**Migration**: "One Family Across Both Platforms" below takes its place; its two scenarios that still hold are carried into it unchanged.

## ADDED Requirements

### Requirement: One Family Across Both Platforms

The system SHALL count evidence by distinct families: a Telegram seed's family for evidence from Telegram posts, and a YouTube seed's for evidence from videos, references and featured readings — on either side the family the confirmed pairs give it across both platforms, or the channel itself when it is in none. A family SHALL count once whatever its members did, on either platform.

#### Scenario: One family, many links

- **GIVEN** two YouTube seeds confirmed as one family, one linking a channel in a video's description and the other featuring it
- **WHEN** the link ranking is worked out
- **THEN** the channel is referred to by one family

#### Scenario: A family across platforms is one family

- **GIVEN** a Telegram seed and a YouTube seed confirmed as one family by a pair across the platforms
- **AND** each of them linking the same channel
- **WHEN** the link ranking is worked out
- **THEN** the channel is referred to by one family

#### Scenario: Two families with no confirmed pair

- **GIVEN** a Telegram seed and a YouTube seed with no confirmed affiliation, each linking the same channel
- **WHEN** the link ranking is worked out
- **THEN** the channel is referred to by two families

#### Scenario: A family's repeated references count once

- **GIVEN** one Telegram family linking the same channel in five posts, by handle and by video
- **WHEN** the link ranking is worked out
- **THEN** that family counts once
