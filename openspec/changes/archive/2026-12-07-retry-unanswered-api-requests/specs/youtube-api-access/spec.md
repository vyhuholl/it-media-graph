# Spec Delta

## MODIFIED Requirements

### Requirement: Transient Failures

The system SHALL retry a request answered with a server error or a rate-limit response, and a request that gets no answer — a timeout or a broken connection — a bounded number of times, waiting longer before each attempt, and SHALL book units for every attempt. When the attempts are used up the command SHALL stop, keeping and reporting what it completed.

#### Scenario: A server error is retried

- **WHEN** a request is answered with a 5xx status and the next attempt succeeds
- **THEN** the command continues
- **AND** both attempts are counted against the quota

#### Scenario: A request that gets no answer is asked again

- **WHEN** a request gets no answer — it times out or the connection breaks — and the next attempt is answered
- **THEN** the command continues
- **AND** both attempts are counted against the quota
- **AND** the journal shows the first with its units and an unknown outcome, and the next with its own

#### Scenario: Persistent failure stops the command

- **WHEN** every attempt at a request fails with a 5xx status
- **THEN** the command exits with a non-zero status
- **AND** what it completed before is kept

#### Scenario: A request that is never answered stops the command

- **WHEN** every attempt at a request gets no answer
- **THEN** the command exits with a non-zero status
- **AND** what it completed before is kept
- **AND** the journal shows each attempt with its units and an unknown outcome

#### Scenario: A client error is not retried

- **WHEN** a request is answered with a 4xx status other than not-found or a rate limit
- **THEN** it is not retried
- **AND** the command exits with a non-zero status, reporting the status and the reason YouTube gave
