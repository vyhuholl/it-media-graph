# Spec Delta

## MODIFIED Requirements

### Requirement: The Radar's Settings

The window, the most families, the two thresholds, the maximum age and the replay's days SHALL be settings of the radar's own, given by the deploy role: 14 days, 1 family, 0.6, 0.63, 48 hours and 30 days by default. Settings naming a fallback threshold below the threshold SHALL be refused when they load.

#### Scenario: The defaults

- **WHEN** the radar's settings are not given
- **THEN** a candidate is judged over fourteen days, passing with one family, close from 0.6 and from 0.63 by a title alone, after at most 48 hours of waiting

#### Scenario: A fallback threshold below the threshold

- **GIVEN** a fallback threshold of 0.84 and a threshold of 0.85
- **WHEN** settings load
- **THEN** loading fails, naming both settings
