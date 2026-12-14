# Spec Delta

## ADDED Requirements

### Requirement: The Radar Alert Series

The exporter SHALL serve two series of the radar's deliveries, worked out from their rows as the alert series are: how long the oldest radar alert not delivered to a subscriber has waited since it passed, and how many are past the failure-report attempts. Copies closed unsent SHALL count in neither.

#### Scenario: A copy not delivered

- **GIVEN** a radar alert that passed an hour ago, whose copy to a subscriber is not delivered
- **WHEN** a client scrapes
- **THEN** `itgraph_radar_alerts_oldest_undelivered_seconds` is about 3600 and `itgraph_radar_alerts_failing` is 0

#### Scenario: A copy past the attempts

- **GIVEN** a copy whose send has failed as often as the failure report counts
- **WHEN** a client scrapes
- **THEN** `itgraph_radar_alerts_failing` is 1

#### Scenario: Nothing waiting

- **GIVEN** every copy delivered or closed unsent
- **WHEN** a client scrapes
- **THEN** both series are 0

#### Scenario: What the exporter reads

- **WHEN** the exporter's grants are rendered
- **THEN** they let it read the radar deliveries' attempts, moments and outcomes, and no likeness, verdict or text
