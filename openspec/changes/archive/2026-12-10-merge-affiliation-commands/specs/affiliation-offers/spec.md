# Spec Delta

## MODIFIED Requirements

### Requirement: Detection Runs Unattended Every Fifteen Minutes

The system SHALL run affiliation detection of both platforms every fifteen minutes on their documented defaults, as `itgraph affiliates --source tg` and `itgraph affiliates --source yt` run it with no parameters. That run SHALL print counts alone — no username, handle, title or description — SHALL take no Telegram session, and SHALL make no request to YouTube where no key is configured. The hand command SHALL keep its parameters and its report.

#### Scenario: A run says counts alone

- **WHEN** the unattended detection runs
- **THEN** its output states how many pairs each platform proposed and how many it raised
- **AND** names no channel

#### Scenario: The same candidates as a hand run

- **GIVEN** an inventory
- **WHEN** the unattended detection runs
- **THEN** each platform's candidates are scored and stored as its hand command stores them with no parameters

#### Scenario: No session is taken

- **WHEN** the unattended detection runs
- **THEN** it makes no request to Telegram and takes no session lease

#### Scenario: No YouTube key

- **GIVEN** an environment with no YouTube key configured
- **WHEN** the unattended detection runs
- **THEN** it completes, raising what the stored payloads support
- **AND** makes no request to YouTube
