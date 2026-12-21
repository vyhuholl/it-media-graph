# Spec Delta

## MODIFIED Requirements

### Requirement: Each Workload Holds Only Its Own Secrets

Each workload's pods SHALL receive only the configuration that workload reads. A changed value SHALL restart only the long-running workloads that read it.

#### Scenario: The bot's pod

- **WHEN** the bot's pod is rendered
- **THEN** it holds its own database role's URL, the bot's token, the alert chat's id, the ids of its three topics — Telegram's, English and Russian — `BOT_ADMIN_ID`, the legacy bootstrap list `BOT_SUBSCRIBER_IDS`, `BOT_SEARCH_HASH_KEY`, and, when webhook routing is configured, `TELEGRAM_WEBHOOK_SECRET`
- **AND** no superuser URL, Telegram API credential, proxy password, B2 key, YouTube key or summaries key

#### Scenario: The analysis jobs

- **WHEN** the detection and baseline jobs, and the YouTube scoring and baseline jobs, are rendered
- **THEN** they hold the database's URL and no other secret

#### Scenario: The collector

- **WHEN** the collector's pod is rendered
- **THEN** it holds the database's URL, the Telegram API credentials and the proxy's settings
- **AND** no bot token, webhook secret, B2 key, YouTube key, summaries key, alert chat id or bot admin id

#### Scenario: The subtitles job

- **WHEN** the subtitles job's pod is rendered
- **THEN** it holds the database's URL and the second proxy's settings
- **AND** no Telegram API credential, no YouTube key, no summaries key, no bot token, no webhook secret, no alert chat id, no bot admin id and no password of the collector's proxy

#### Scenario: The summaries job

- **WHEN** the summaries job's pod is rendered
- **THEN** it holds the database's URL, the summaries' key and the provider's settings
- **AND** no Telegram API credential, no password of either proxy, no YouTube key, no bot token, no webhook secret, no alert chat id and no bot admin id

#### Scenario: A new bot token

- **WHEN** the bot's token changes and the role runs
- **THEN** the bot restarts and the collector does not

#### Scenario: A new bot admin id

- **WHEN** `itgraph_bot_admin` changes and the role runs
- **THEN** the bot restarts and no other workload does
- **AND** no workload or Secret other than `itgraph-bot` holds `BOT_ADMIN_ID`

#### Scenario: A new webhook secret

- **WHEN** `itgraph_webhook_secret` is added or changed and the role runs
- **THEN** `itgraph-bot` restarts and `itgraph-watch`, `itgraph-metrics` and the proxies do not
- **AND** no workload or Secret other than `itgraph-bot` holds `TELEGRAM_WEBHOOK_SECRET`

#### Scenario: A new YouTube topic

- **WHEN** a YouTube alert topic's id changes and the role runs
- **THEN** the bot restarts and no other workload does

#### Scenario: A new password for the bot's own role

- **WHEN** the password of the bot's database role changes and the role runs
- **THEN** the bot restarts and the collector does not

#### Scenario: A new config for the subtitles' exit

- **WHEN** the second proxy's outbound or password changes and the role runs
- **THEN** the second proxy restarts, and neither the collector nor its proxy does

#### Scenario: A new key for the summaries

- **WHEN** the summaries' key or the provider's settings change and the role runs
- **THEN** no long-running workload restarts

#### Scenario: The reader's password

- **WHEN** any pod, Job or Secret's data is rendered
- **THEN** none holds the reader's password

#### Scenario: A new password for the reader

- **WHEN** the reader's password is set, changed or taken away and the role runs
- **THEN** no workload restarts, and the run reports none restarted

#### Scenario: A process that needs no Telegram credentials

- **GIVEN** a process with no Telegram API credentials configured
- **WHEN** it starts and never builds a Telegram client
- **THEN** its settings load

#### Scenario: A Telegram command without them

- **GIVEN** no Telegram API credentials configured
- **WHEN** a command builds a Telegram client
- **THEN** it exits non-zero naming what is missing, before any connection

#### Scenario: A new list of subscribers

- **WHEN** the list of the bot's subscribers changes and the role runs
- **THEN** the bot restarts, no other workload does, and no pod but the bot's holds an id

#### Scenario: A new radar threshold

- **WHEN** the radar's window, families, thresholds or maximum age change and the role runs
- **THEN** no workload restarts: the radar's job reads them at each run
