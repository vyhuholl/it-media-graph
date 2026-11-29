# Spec Delta

## ADDED Requirements

### Requirement: Subtitles Leave Through An Exit Of Their Own

Where a YouTube key is configured, the namespace SHALL hold a second proxy for the subtitles beside the collector's: one outbound and no fallback, and a config of its own, so that the subtitles' route is changed, blanked or dropped without touching the collector's. Only the subtitles job SHALL reach it. When its exit cannot be reached, the pass SHALL fail rather than leave from the host's own address.

#### Scenario: With a key and without one

- **GIVEN** an environment with a YouTube key
- **WHEN** the role has run
- **THEN** the second proxy is there with the collector's beside it
- **AND** in an environment without a key there is no second proxy

#### Scenario: The subtitles job through its own proxy

- **WHEN** a pod with the subtitles job's labels connects to the second proxy
- **THEN** the connection is accepted

#### Scenario: The subtitles job anywhere else

- **WHEN** a pod with the subtitles job's labels opens a connection to the collector's proxy, or to an address on the internet
- **THEN** the connection does not leave the namespace

#### Scenario: The collector at the subtitles' proxy

- **WHEN** a pod with the collector's labels connects to the second proxy
- **THEN** the connection does not leave the namespace

#### Scenario: The second exit is down

- **GIVEN** a second proxy whose exit cannot be reached
- **WHEN** the pass asks YouTube for a video
- **THEN** it fails, and nothing reaches YouTube's site from the host's own address

#### Scenario: Each proxy has one way out

- **WHEN** either proxy's configuration is rendered
- **THEN** it names exactly one outbound and no routing, and has no outbound that leaves from the host's own address

### Requirement: Subtitles Run Hourly Where A Key Is Configured

Where a YouTube key is configured, the role SHALL schedule `itgraph yt subtitles` hourly, with no retry and a deadline that ends a stuck run. Where none is, it SHALL schedule nothing of the kind, and no pod SHALL hold the second proxy's password.

#### Scenario: A host with a key

- **GIVEN** an environment with a YouTube key
- **WHEN** the role has run
- **THEN** the subtitles job is scheduled hourly
- **AND** a run missed while the host was off starts when it is back

#### Scenario: A host without a key

- **GIVEN** an environment without a YouTube key
- **WHEN** the role has run
- **THEN** no subtitles job exists, and no pod holds the second proxy's password

### Requirement: A Console Variant Reaches The Subtitles' Exit

`scripts/on-host.sh --subtitles` SHALL run a command in a Job that reaches the database and the second proxy alone, holding the second proxy's settings and no Telegram credential.

#### Scenario: The first run by hand

- **GIVEN** an environment with a YouTube key
- **WHEN** `scripts/on-host.sh --subtitles yt subtitles --limit 3` is run
- **THEN** the command runs in a pod that can reach the second proxy and the database
- **AND** the pod holds neither a Telegram API credential nor the collector's proxy password

#### Scenario: A command that needs no Telegram credentials

- **GIVEN** the console's subtitles variant, which holds none
- **WHEN** `itgraph yt subtitles` starts in it
- **THEN** its settings load

## MODIFIED Requirements

### Requirement: Telegram Leaves Through The Shared Exit

Where an environment collects, every MTProto connection SHALL go through a proxy in the namespace whose only way out is the operator's VPN exit. When that exit cannot be reached, a connection SHALL fail rather than leave from the host's own address. The network policy SHALL hold this even if the proxy's settings are lost.

#### Scenario: The collector is proxied

- **WHEN** the collector connects to Telegram
- **THEN** it logs a proxied route naming the namespace's proxy

#### Scenario: The VPN exit is down

- **GIVEN** a VPN server that cannot be reached
- **WHEN** a Telegram command connects
- **THEN** the connection fails and the command exits non-zero
- **AND** nothing reaches Telegram from the host's own address

#### Scenario: Other traffic stays direct

- **WHEN** the bot calls the Bot API, or a YouTube command calls the Data API
- **THEN** it does not go through the proxy

### Requirement: The Deploy Verifies The Exit

Before reporting success, a deploy in an environment that collects SHALL check that the collector logged a proxied route since its last start, or, for a collector this run did not change and whose log no longer holds the line, that its environment names the proxy; and that the address the internet sees through the proxy differs from the one it sees directly. Where a YouTube key is configured, it SHALL check the same of the second proxy, the one the subtitles leave by. In an environment that does not collect, it SHALL check that a connection through the proxy fails. Any check failing SHALL fail the deploy.

#### Scenario: The collector connected directly

- **GIVEN** a collector whose configuration lost the proxy settings
- **WHEN** the deploy verifies
- **THEN** it fails, saying the collector connected directly

#### Scenario: A proxy that goes out directly

- **GIVEN** a proxy that accepts connections but sends them out from the host's own address
- **WHEN** the deploy verifies
- **THEN** it fails, saying the address seen through the proxy is the host's own

#### Scenario: The second proxy that goes out directly

- **GIVEN** an environment with a YouTube key
- **AND** a second proxy that accepts connections but sends them out from the host's own address
- **WHEN** the deploy verifies
- **THEN** it fails, saying the address seen through the subtitles' proxy is the host's own

#### Scenario: The second proxy is not asked where there is none

- **GIVEN** an environment without a YouTube key
- **WHEN** the deploy verifies
- **THEN** it checks the collector's proxy alone

#### Scenario: The collector has not connected

- **GIVEN** a collector that logged no route since its last start
- **WHEN** the deploy verifies and the wait for that line runs out
- **THEN** it fails, saying the collector is not getting as far as connecting

#### Scenario: A collector whose log has rotated

- **GIVEN** a collector this run did not change, whose log no longer holds the route line
- **WHEN** the deploy verifies
- **THEN** it reads the route from the collector's environment, and passes only if that names the proxy

#### Scenario: Polls advance

- **GIVEN** an environment that collects, outside quiet hours, from which they do not begin before the wait for a poll would end
- **WHEN** the deploy verifies
- **THEN** it waits a bounded time for a poll newer than the collector's start, and fails if none comes

#### Scenario: Quiet hours that would begin during the wait for a poll

- **GIVEN** an environment that collects, outside quiet hours, from which they would begin before the wait for a poll ends
- **WHEN** the deploy verifies
- **THEN** it does not wait for a poll, and does not fail for the lack of one

#### Scenario: A closed exit in a test environment

- **GIVEN** an environment that does not collect
- **WHEN** a connection through the proxy is tried
- **THEN** it fails, and the deploy passes this check

### Requirement: Each Workload Holds Only Its Own Secrets

Each workload's pods SHALL receive only the configuration that workload reads. A changed value SHALL restart only the long-running workloads that read it.

#### Scenario: The bot's pod

- **WHEN** the bot's pod is rendered
- **THEN** it holds its own database role's URL, the bot's token, the alert chat's id and the ids of its three topics — Telegram's, English and Russian
- **AND** no superuser URL, Telegram API credential, proxy password, B2 key or YouTube key

#### Scenario: The analysis jobs

- **WHEN** the detection and baseline jobs, and the YouTube scoring and baseline jobs, are rendered
- **THEN** they hold the database's URL and no other secret

#### Scenario: The collector

- **WHEN** the collector's pod is rendered
- **THEN** it holds the database's URL, the Telegram API credentials and the proxy's settings
- **AND** no bot token, B2 key, YouTube key or alert chat id

#### Scenario: The subtitles job

- **WHEN** the subtitles job's pod is rendered
- **THEN** it holds the database's URL and the second proxy's settings
- **AND** no Telegram API credential, no YouTube key, no bot token, no alert chat id and no password of the collector's proxy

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

Every pod's outbound traffic SHALL be denied except what its workload needs. The collector SHALL reach DNS, the database and the proxy, and nothing else. The subtitles job SHALL reach DNS, the database and the second proxy, and nothing else; the second proxy, like the first, SHALL reach the internet. Passes that make no request outside the cluster SHALL reach DNS and the database alone. Of the workloads, only the proxy, the bot, the YouTube collection jobs, the backup and — where a YouTube key is configured — YouTube's rising selection SHALL reach the internet; the YouTube scoring and baseline jobs SHALL NOT, and neither SHALL the selection where no key is.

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

#### Scenario: An analysis job

- **WHEN** a detection or baseline pod, or a YouTube scoring or baseline pod, opens a connection to an address on the internet
- **THEN** the connection does not leave the namespace

#### Scenario: Short-lived pods that may leave

- **WHEN** an operator's console Job that asked for neither the session nor the backups, or the role's pod reading the address seen directly, connects to a public address
- **THEN** the connection is accepted, for as long as that pod lasts

#### Scenario: The database

- **WHEN** the database's pod opens a connection anywhere
- **THEN** the connection does not leave the pod

### Requirement: An Environment Says Whether It Collects

Whether an environment runs the collector SHALL be an input with no default. Where it does not, the collector SHALL stay at zero replicas, the proxy's only outbound SHALL close every connection, and the role SHALL refuse any other outbound for either proxy, a YouTube key and an off-site store. Where it does, the role SHALL refuse a closing outbound for either proxy. No task of the role SHALL write a session.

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

- **WHEN** the role is given a YouTube key or an off-site store where collection is off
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
