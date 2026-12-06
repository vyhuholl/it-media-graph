# Spec Delta

## MODIFIED Requirements

### Requirement: Each Workload Holds Only Its Own Secrets

Each workload's pods SHALL receive only the configuration that workload reads. A changed value SHALL restart only the long-running workloads that read it.

#### Scenario: The bot's pod

- **WHEN** the bot's pod is rendered
- **THEN** it holds its own database role's URL, the bot's token, the alert chat's id and the ids of its three topics — Telegram's, English and Russian
- **AND** no superuser URL, Telegram API credential, proxy password, B2 key, YouTube key or summaries key

#### Scenario: The analysis jobs

- **WHEN** the detection and baseline jobs, and the YouTube scoring and baseline jobs, are rendered
- **THEN** they hold the database's URL and no other secret

#### Scenario: The collector

- **WHEN** the collector's pod is rendered
- **THEN** it holds the database's URL, the Telegram API credentials and the proxy's settings
- **AND** no bot token, B2 key, YouTube key, summaries key or alert chat id

#### Scenario: The subtitles job

- **WHEN** the subtitles job's pod is rendered
- **THEN** it holds the database's URL and the second proxy's settings
- **AND** no Telegram API credential, no YouTube key, no summaries key, no bot token, no alert chat id and no password of the collector's proxy

#### Scenario: The summaries job

- **WHEN** the summaries job's pod is rendered
- **THEN** it holds the database's URL, the summaries' key and the provider's settings
- **AND** no Telegram API credential, no password of either proxy, no YouTube key, no bot token and no alert chat id

#### Scenario: A new bot token

- **WHEN** the bot's token changes and the role runs
- **THEN** the bot restarts and the collector does not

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

### Requirement: Egress Is Denied Unless Named

Every pod's outbound traffic SHALL be denied except what its workload needs. Passes making no external request — including scoring, baselines, and YouTube's rising selection without a key — SHALL reach DNS and the database alone. The collector and the subtitles job SHALL reach only DNS, the database, and their own proxy. The summaries job SHALL reach DNS, the database and the internet, and neither proxy.

#### Scenario: The collector going direct

- **GIVEN** a pod with the collector's labels and no proxy settings
- **WHEN** it opens a connection to an address on the internet
- **THEN** the connection does not leave the namespace

#### Scenario: The collector through the proxy

- **WHEN** a pod with the collector's labels connects to the proxy
- **THEN** the connection is accepted

#### Scenario: The subtitles job going direct

- **GIVEN** a pod with the subtitles job's labels
- **WHEN** it opens a connection to an address on the internet
- **THEN** the connection does not leave the namespace

#### Scenario: The subtitles job at the collector's proxy

- **WHEN** a pod with the subtitles job's labels connects to the collector's proxy
- **THEN** the connection does not leave the namespace

#### Scenario: The summaries job going direct

- **WHEN** a pod with the summaries job's labels opens a connection to an address on the internet
- **THEN** the connection is accepted

#### Scenario: The summaries job at either proxy

- **WHEN** a pod with the summaries job's labels connects to either proxy
- **THEN** the connection does not leave the namespace

#### Scenario: An analysis job

- **WHEN** a detection or baseline pod, or a YouTube scoring or baseline pod, opens a connection to an address on the internet
- **THEN** the connection does not leave the namespace

#### Scenario: The database

- **WHEN** the database's pod opens a connection anywhere
- **THEN** the connection does not leave the pod

### Requirement: Only Named Workloads Reach The Internet

Only the proxies, the bot, the YouTube collection jobs, the backup, the summaries job where a summaries key is configured, and — where a YouTube key is configured — YouTube's rising selection SHALL reach the internet, along with short-lived operator pods that need external access.

#### Scenario: External workloads

- **WHEN** either proxy, the bot, a YouTube collection job, the backup, YouTube's rising selection with a key or the summaries job with a key opens a connection to the internet
- **THEN** the connection is accepted

#### Scenario: Short-lived pods that may leave

- **WHEN** an operator's console Job that asked for neither the session nor the backups, or the role's pod reading the address seen directly, connects to a public address
- **THEN** the connection is accepted, for as long as that pod lasts

### Requirement: An Environment Says Whether It Collects

Whether an environment runs the collector SHALL be an input with no default. Where it does not, the collector SHALL stay at zero replicas, the proxy's only outbound SHALL close every connection, and the role SHALL refuse any other outbound for either proxy, a YouTube key, a summaries key and an off-site store. Where it does, the role SHALL refuse a closing outbound for either proxy. No task of the role SHALL write a session.

#### Scenario: A test environment

- **GIVEN** an environment that does not collect
- **WHEN** the role has run
- **THEN** the collector's Deployment exists at zero replicas
- **AND** nothing in the namespace has reached Telegram

#### Scenario: The wrong outbound for the environment

- **WHEN** the role is given a real outbound where collection is off, or the closing outbound where it is on
- **THEN** it fails before changing anything

#### Scenario: The wrong second outbound for the environment

- **WHEN** the role is given a real second outbound where collection is off, or a closing second outbound where it is on
- **THEN** it fails before changing anything

#### Scenario: A key or a store where collection is off

- **WHEN** the role is given a YouTube key, a summaries key or an off-site store where collection is off
- **THEN** it fails before changing anything, naming the inputs and printing neither value

#### Scenario: The collector's spec is tried without an account

- **GIVEN** an environment that does not collect
- **WHEN** the role starts one short-lived pod with the collector's spec and the empty session volume
- **THEN** the pod takes the lease, logs a proxied route naming the namespace's proxy, and exits non-zero
- **AND** the role fails unless all three happened
- **AND** nothing reaches Telegram

#### Scenario: A hand-run command in such an environment

- **GIVEN** an environment that does not collect
- **WHEN** an operator runs a command that opens a Telegram connection
- **THEN** it fails, and nothing reaches Telegram

## ADDED Requirements

### Requirement: Summaries Run Hourly Where A Key Is Configured

Where a summaries key is configured, the role SHALL schedule `itgraph yt summarize` hourly, with no retry and a deadline that ends a stuck run. Where none is, it SHALL schedule nothing of the kind, and no pod SHALL hold the key.

#### Scenario: A host with a key

- **GIVEN** an environment with a summaries key
- **WHEN** the role has run
- **THEN** the summaries job is scheduled hourly
- **AND** a run missed while the host was off starts when it is back

#### Scenario: A host without a key

- **GIVEN** an environment without a summaries key
- **WHEN** the role has run
- **THEN** no summaries job exists, and no pod holds the key

### Requirement: A Console Variant Holds The Summaries' Key

`scripts/on-host.sh --summaries` SHALL run a command in a Job that reaches the database and the internet, holding the summaries' key and the provider's settings and no Telegram credential. The variant SHALL exist only where a summaries key is configured.

#### Scenario: The first run by hand

- **GIVEN** an environment with a summaries key
- **WHEN** `scripts/on-host.sh --summaries yt summarize --limit 3` is run
- **THEN** the command runs in a pod that can reach the database and the internet
- **AND** the pod holds neither a Telegram API credential nor the password of either proxy

#### Scenario: A command that needs no Telegram credentials

- **GIVEN** the console's summaries variant, which holds none
- **WHEN** `itgraph yt summarize` starts in it
- **THEN** its settings load
