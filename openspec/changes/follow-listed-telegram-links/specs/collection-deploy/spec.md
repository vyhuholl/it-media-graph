# Spec Delta

## ADDED Requirements

### Requirement: The Reader Of Channel Links Runs Daily Where A Key Is Configured

Where a YouTube key is configured, the role SHALL schedule `itgraph yt channel-links --limit N` daily, `N` an input of the role, with no retry and a deadline that ends a stuck run, in a pod that reaches the database and the subtitles' proxy alone and holds no API key. Where none is, it SHALL schedule nothing of the kind.

#### Scenario: A host with a key

- **GIVEN** an environment with a YouTube key
- **WHEN** the role has run
- **THEN** the job `itgraph-yt-channel-links` is scheduled daily, on the role's input
- **AND** its arguments are `yt channel-links --limit` and the role's limit
- **AND** a run missed while the host was off starts when it is back

#### Scenario: A host without a key

- **GIVEN** an environment without a YouTube key
- **WHEN** the role has run
- **THEN** no job runs `itgraph yt channel-links`

#### Scenario: The job reaches what the pass reaches

- **GIVEN** the job `itgraph-yt-channel-links`
- **WHEN** its pod is rendered
- **THEN** it reaches the database and the subtitles' proxy alone
- **AND** it holds neither an API key nor a Telegram credential

#### Scenario: A deploy suspends it with the rest

- **GIVEN** a deploy that suspends the schedules
- **WHEN** it has run
- **THEN** the job `itgraph-yt-channel-links` was suspended and put back as the others were
