# Spec Delta

## MODIFIED Requirements

### Requirement: Outbound Route

The system SHALL connect to the YouTube Data API directly. The MTProto proxy configured for Telegram MUST NOT be used for Data API requests, and its absence or failure MUST NOT affect them. The proxy configured for subtitles MUST NOT be used by a Data API request either, and its absence or failure MUST NOT affect a Data API command.

#### Scenario: The MTProto proxy is not used

- **GIVEN** a configured MTProto proxy
- **WHEN** a YouTube command calls the Data API
- **THEN** the request does not go through that proxy

#### Scenario: The subtitles' proxy is not used

- **GIVEN** a proxy configured for the subtitles
- **WHEN** a YouTube command calls the Data API
- **THEN** the request does not go through that proxy, and leaves from the host's own address

#### Scenario: The subtitles' proxy is down

- **GIVEN** a proxy configured for the subtitles whose exit cannot be reached
- **WHEN** a YouTube command calls the Data API
- **THEN** the command runs as it would with no such proxy configured
