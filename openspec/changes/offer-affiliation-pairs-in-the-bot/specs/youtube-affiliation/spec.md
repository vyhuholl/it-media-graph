# Spec Delta

## ADDED Requirements

### Requirement: Detection Runs By Hand And Unattended

The report names titles and handles read from the API, so it SHALL stay a command a person runs at a terminal, and no scheduled job SHALL run it. The unattended detection (`affiliation-offers`) SHALL print counts alone. Log records written while detecting SHALL identify channels by id only.

#### Scenario: The report stays a person's

- **WHEN** the report command exists
- **THEN** no scheduled job runs it
- **AND** the unattended detection prints no title, handle, description or link read from the API

#### Scenario: Logs name ids only

- **WHEN** detection runs, by hand or unattended
- **THEN** every log record it writes names channels by id
- **AND** carries no title, handle, description or link read from the API

## REMOVED Requirements

### Requirement: The Report Is An Operator Command

**Reason**: detection runs every fifteen minutes unattended, so that a new pair is offered in the bot at once (`affiliation-offers`). What the requirement protected is kept: the report with titles and handles stays a person's command, the unattended run prints counts alone, and logs still name ids only.

**Migration**: none. `itgraph yt affiliates` keeps its parameters and its report; the unattended detection is the new `itgraph offer-families`.
