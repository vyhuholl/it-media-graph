# Spec Delta

## ADDED Requirements

### Requirement: Urgent Comment Fetches Book Under Comments Command In General Pool

YouTube `commentThreads.list` requests made by `itgraph yt comments --fetch` or in-process urgent comment enrichment SHALL book units before sending against the general pool under the `comments` command, honor daily `youtube_comments_daily_units` bypasses while respecting general pool caps and main-bucket exhaustion, and appear under `comments` in `itgraph yt quota`.

#### Scenario: Quota report attributes urgent comment read

- **WHEN** `itgraph yt comments --fetch <id>` makes a `commentThreads.list` request and `itgraph yt quota` runs afterward
- **THEN** one unit is reported under the general pool against command `comments` and method `commentThreads.list`

#### Scenario: General pool spent stops urgent comment fetch

- **GIVEN** the general pool has zero remaining units while the poll loop reserve still has units
- **WHEN** `itgraph yt comments --fetch <id>` runs
- **THEN** no request is sent and the poll loop's reserve is untouched
