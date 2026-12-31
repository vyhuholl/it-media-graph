# collection-deploy Specification

## Purpose
Deploying to the collection host, whether to a fresh machine or again to one that is already collecting: what a deploy may do to the data already there, the order in which the schema and the services change, and what the operator is told afterwards.

## Requirements

### Requirement: Unknown Database State Stops The Deploy

A deploy SHALL NOT treat a database whose state it could not read as empty. Only a missing channel table SHALL count as an empty database; any other failure to count channels or to check coherence SHALL stop the deploy before a migration or any change to the collector, the bot or a scheduled job.

#### Scenario: The channel count fails

- **GIVEN** a host where counting channels fails for any reason other than the table not existing
- **WHEN** the deploy runs
- **THEN** the deploy fails with the error it received

#### Scenario: The channel table does not exist

- **GIVEN** a host whose database has no channel table
- **WHEN** the deploy runs
- **THEN** the database is treated as empty

#### Scenario: The coherence check fails

- **GIVEN** a host where the coherence check itself fails
- **WHEN** the deploy runs
- **THEN** the deploy fails with the error it received
- **AND** the database is not treated as coherent

### Requirement: Schema At Head Before Services

A deploy SHALL bring the schema to the newest revision of the deployed image before it creates, changes or restarts the collector, the bot or any scheduled job, and SHALL stop if the schema is not at head afterwards. The migration SHALL run from the deployed image, in a pod of its own.

#### Scenario: A full deploy with a pending migration

- **GIVEN** a host whose schema is one revision behind the deployed image
- **WHEN** the deploy runs
- **THEN** the schema is migrated to head before the collector, the bot or any scheduled job is created or given the new image

#### Scenario: Scheduled jobs wait for the schema

- **GIVEN** a deploy whose image carries a migration
- **WHEN** a scheduled job's image is about to change
- **THEN** the schema is already at head, since the schedules were suspended and running jobs had ended before the migration

#### Scenario: The migration fails

- **WHEN** the migration fails during a deploy
- **THEN** the deploy stops
- **AND** the collector, the bot and the scheduled jobs keep the image they had

#### Scenario: Services alone on a schema that is behind

- **GIVEN** a schema that a gate finds behind the deployed image once the migration step has passed
- **WHEN** the deploy reaches the collector, the bot and the scheduled jobs
- **THEN** it fails before touching any of them, saying the schema is not at head

#### Scenario: A schema ahead of the image

- **GIVEN** a schema at a revision the deployed image does not know
- **WHEN** the deploy runs
- **THEN** it fails before changing any workload, naming both revisions

### Requirement: A Migration Dump Only When Migrating

A deploy SHALL run a migration only when the database is behind head. A deploy against a database already at head SHALL run no migration, and so take no pre-migration dump and prune no older one. When a migration runs, the deploy SHALL report the revisions it moved between and where the pre-migration dump was written.

#### Scenario: Already at head

- **GIVEN** a host whose schema is at head
- **WHEN** the full deploy runs
- **THEN** no migration runs
- **AND** no new file appears among the host's pre-migration dumps or its full dumps, and none is pruned

#### Scenario: Behind head

- **GIVEN** a host whose schema is behind head
- **WHEN** the full deploy runs
- **THEN** exactly one pre-migration dump is taken, before the migration, and no full dump
- **AND** the output names the revision before and after, and the path of that dump

#### Scenario: Repeated re-runs

- **GIVEN** a host whose schema is at head
- **AND** no scheduled full dump falls due while the deploys run
- **WHEN** the full deploy is run four times in a row
- **THEN** the host's pre-migration dumps and full dumps are the same files after the fourth run as before the first

### Requirement: The Deploy Touches Nothing Outside Its Namespace

A deploy SHALL create and change objects only inside the collection namespace. It SHALL NOT install packages on the host, change its firewall, swap, power settings or time zone, or create or change anything in another namespace.

#### Scenario: A full deploy on a fresh host

- **WHEN** the full deploy runs on a host for the first time
- **THEN** the host's packages, firewall rules, swap, power settings and time zone are as they were before
- **AND** every object the deploy created is in the collection namespace

#### Scenario: Removing itgraph

- **WHEN** the collection namespace's workloads are deleted
- **THEN** nothing itgraph created remains running on the host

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

Before reporting success in an environment that collects, a deploy SHALL verify that the address seen through the collector's proxy differs from the host's direct address, and SHALL check the same for the subtitles proxy where a YouTube key is configured. In an environment that does not collect, it SHALL verify that connecting through the proxy fails. Any failing check SHALL fail the deploy.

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

#### Scenario: A closed exit in a test environment

- **GIVEN** an environment that does not collect
- **WHEN** a connection through the proxy is tried
- **THEN** it fails, and the deploy passes this check

### Requirement: The Deploy Verifies The Collector's Route

Before reporting success in an environment that collects, a deploy SHALL verify that the collector logged a proxied route since its last start — or, when unchanged and its log has rotated, that its environment names the proxy — and that polls advance outside quiet hours. Any failing check SHALL fail the deploy.

#### Scenario: The collector connected directly

- **GIVEN** a collector whose configuration lost the proxy settings
- **WHEN** the deploy verifies
- **THEN** it fails, saying the collector connected directly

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

### Requirement: Nothing Outside The Namespace Reaches Its Services

Database and proxies SHALL admit only namespace workloads needing them (proxies: Telegram callers only); the node SHALL reach the database for tunnels. When configured, `Ingress` SHALL expose only `<path>/webhook` and `<path>/healthz` (bot) and `<mcp_path>/mcp` and `<mcp_path>/healthz` (MCP) over TLS, each admitting only the ingress controller on TCP `8080`. Otherwise, nothing SHALL leave the cluster.

#### Scenario: A pod in another namespace

- **WHEN** a pod in another namespace connects to the database's or the proxy's address
- **THEN** the connection is refused or dropped

#### Scenario: The bot and the proxy

- **WHEN** the bot's pod connects to the proxy
- **THEN** the connection is refused or dropped

#### Scenario: The proxy and the database

- **WHEN** the proxy's pod connects to the database
- **THEN** the connection is refused or dropped

#### Scenario: With webhook configured, only the ingress controller reaches the bot's HTTP port

- **GIVEN** webhook routing configured on the role
- **WHEN** the bot's ingress policy is rendered
- **THEN** ingress to `itgraph-bot` admits TCP `8080` from pods matching the configured ingress controller namespace and labels alone
- **AND** `Ingress` routes `<path>/webhook` and `<path>/healthz` and nothing else

#### Scenario: With MCP routing configured, only the ingress controller reaches the MCP HTTP port

- **GIVEN** MCP routing configured on the role
- **WHEN** the MCP ingress policy and Ingress are rendered
- **THEN** ingress to `itgraph-mcp` admits TCP `8080` from pods matching the configured ingress controller namespace and labels alone
- **AND** `Ingress/itgraph-mcp` routes `<mcp_path>/mcp` and `<mcp_path>/healthz` and nothing else

#### Scenario: With MCP routing configured at the host's root, the server's own paths are the public ones

- **GIVEN** `itgraph_mcp_public_host` set and `itgraph_mcp_public_path` empty
- **WHEN** the MCP Ingress is rendered
- **THEN** `Ingress/itgraph-mcp` routes `/mcp` and `/healthz` and nothing else, and no `Middleware/mcp-strip-prefix` is rendered or named

#### Scenario: Without webhook configured, nothing is exposed outside the cluster

- **GIVEN** `itgraph_public_host` and `itgraph_webhook_secret` empty
- **WHEN** the role's objects are rendered
- **THEN** every `Service` is `ClusterIP`, no bot `Ingress` is rendered, and no network policy opens ingress to `itgraph-bot`

#### Scenario: Without MCP routing configured, MCP is not exposed outside the cluster

- **GIVEN** `itgraph_mcp_public_host` empty
- **WHEN** the role's objects are rendered
- **THEN** `Service/itgraph-mcp` is `ClusterIP`, no `Ingress/itgraph-mcp` is rendered, and no network policy opens ingress to `itgraph-mcp`

### Requirement: Schedules And Logs Keep Moscow Time

Scheduled jobs SHALL fire at their configured times in Europe/Moscow, and timestamps in itgraph's own logs and messages SHALL be Moscow time, whatever the host's time zone. The deploy SHALL NOT change the host's time zone.

#### Scenario: A daily job on a host in UTC

- **GIVEN** a host whose time zone is UTC
- **WHEN** the baseline refresh is scheduled for 04:30
- **THEN** it fires at 04:30 Moscow time

#### Scenario: A log line

- **WHEN** a workload writes a log line
- **THEN** its timestamp is Moscow time

#### Scenario: A time in a bot message

- **WHEN** the bot states a time in a message
- **THEN** it is Moscow time

### Requirement: The Deploy Fails On A Workload That Keeps Restarting

After a long-running workload is rolled out, the database included, the deploy SHALL watch it for a settling period and fail if it restarted in that time, naming it and how it last exited. A rollout reported as complete SHALL NOT be taken as proof that the workload runs. A Deployment this run gave a new template SHALL be put back to its previous one if it does not come up. The database SHALL NOT be put back by a run: the run SHALL fail, saying where the runbook covers doing it by hand.

#### Scenario: The collector exits at start

- **GIVEN** a collector that exits shortly after it starts
- **WHEN** the deploy rolls it out
- **THEN** the deploy fails, naming the collector and its last exit
- **AND** the collector is put back to its previous template

#### Scenario: A workload this run only stopped and started

- **GIVEN** a collector whose template this run did not change, stopped for the database's sake
- **WHEN** it does not come up again
- **THEN** the deploy fails, naming it, and its template is left as it is

#### Scenario: The database does not come up

- **GIVEN** a database template whose pod does not become ready
- **WHEN** the deploy rolls it out
- **THEN** the deploy fails, pointing at the runbook, and the database is not put back
- **AND** the schedules are as they were before it

#### Scenario: A restart from before the deploy

- **GIVEN** a collector that restarted last week and is running
- **WHEN** a deploy changes nothing about it
- **THEN** the deploy does not fail on that restart

#### Scenario: A long-running workload with no pod to read

- **GIVEN** a long-running workload whose pod the settling read names none of
- **WHEN** the deploy has rolled the workloads out
- **THEN** the deploy fails, naming the workload, since nothing it read says it runs

### Requirement: A Deploy Is A Role Run With Its Inputs

A deploy SHALL be a run of the role in this repository, by an operator, at a release pinned by the repository that owns the host. Everything about where it runs SHALL be an input: the role SHALL name no host and no repository. It SHALL check its inputs before it changes anything.

#### Scenario: A missing or malformed input

- **GIVEN** an input missing, or an image not named as `repo:tag@sha256:…`
- **WHEN** the role runs
- **THEN** it fails naming the input, before any call that changes the cluster

#### Scenario: A YouTube chat without both its topics

- **GIVEN** the alert chat given without any of its three topics — Telegram's, English or Russian
- **WHEN** the role runs
- **THEN** it fails naming the inputs, before any call that changes the cluster

#### Scenario: No YouTube chat

- **GIVEN** none of the alert chat and its topics given
- **WHEN** the role runs
- **THEN** it fails naming the chat, as any other missing input, before any call that changes the cluster

#### Scenario: Nothing deploys by itself

- **WHEN** a commit is pushed to `master` or a tag is pushed
- **THEN** nothing in any cluster changes

#### Scenario: A second run changes nothing

- **GIVEN** a deploy that has just finished
- **WHEN** the role runs again with the same inputs
- **THEN** no workload is restarted, and every apply reports no change

#### Scenario: A check

- **WHEN** the role runs in check mode
- **THEN** it shows the changes it would make and applies none

### Requirement: A Release Publishes The Role And Tags The Image

A version tag on a commit of `master` SHALL publish a release: the role as `itgraph-ansible.tar.gz` holding one directory named `itgraph`, its `SHA256SUMS`, and the image CI built for that commit under the version's tag, by digest, with no rebuild. The tests and the role's checks SHALL pass first, or nothing is published.

#### Scenario: A tag on master

- **GIVEN** a commit on `master` whose image exists
- **WHEN** `vX.Y.Z` is pushed on it
- **THEN** the release holds the archive and its sum
- **AND** the image's new tag has the digest of the commit's image

#### Scenario: A tag off master

- **WHEN** a tag is pushed on a commit that is not on `master`
- **THEN** nothing is tagged or published

#### Scenario: A tag ahead of the image

- **GIVEN** a tag pushed before CI has built the commit's image
- **WHEN** the release runs
- **THEN** it waits a bounded time for the image, and fails without publishing when it does not appear

#### Scenario: Red tests

- **WHEN** the tests or the role's checks fail on a tag
- **THEN** nothing is tagged or published

#### Scenario: The same commit packs the same

- **WHEN** the role is packed twice from one commit
- **THEN** the two archives are byte-identical

#### Scenario: A push to master gates nothing

- **WHEN** a commit is pushed to `master`
- **THEN** its image is built, and no test runs in CI

### Requirement: Two Runs Never Interleave

The role SHALL hold a lock in the namespace for the length of a run, and a restore SHALL take the same one. A second run SHALL wait while the run holding it is still running, and SHALL take the lock over once that run has ended or once the lock is older than any run could last.

#### Scenario: Two runs at once

- **WHEN** two runs start together
- **THEN** one proceeds, and the other waits or fails having changed nothing

#### Scenario: A run that was killed

- **GIVEN** a lock left by a run that was killed, older than the longest run
- **WHEN** a new run starts
- **THEN** it takes the lock over

### Requirement: Pods Are Restricted And Read-Only

The namespace SHALL enforce the `restricted` Pod Security Standard, and every container, init containers included, SHALL run with a read-only root filesystem, as a non-root user. Applying the label SHALL treat any warning about a running pod as a failure.

#### Scenario: Every container

- **WHEN** the role's objects are rendered, with and without collection, with and without a YouTube key
- **THEN** every container sets `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, drops all capabilities and runs as non-root with `RuntimeDefault` seccomp

#### Scenario: A pod that would not be admitted

- **GIVEN** a namespace enforcing `restricted`
- **WHEN** the server is asked to admit each pod template of the role
- **THEN** it admits all of them

#### Scenario: The database on a volume a root-started image wrote

- **GIVEN** a data volume first written by the image starting as root
- **WHEN** the database starts under the role's manifest, as uid 999 with a read-only root
- **THEN** it comes up with its data, and its rows are unchanged

#### Scenario: The database on a fresh volume

- **GIVEN** an empty volume
- **WHEN** the database starts under the role's manifest
- **THEN** it initializes and answers

#### Scenario: A pod in breach when the label is applied

- **GIVEN** a running pod that breaches `restricted`
- **WHEN** the role applies the label
- **THEN** the run fails, naming the warning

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

### Requirement: Egress Is Denied Unless Named

Every pod's outbound traffic SHALL be denied except what its workload needs. Passes making no external request — including scoring, baselines, and YouTube's rising selection without a key — SHALL reach DNS and the database alone. The collector, the subtitles job and the reader of channel links SHALL reach only DNS, the database, and their own proxy. The summaries job SHALL reach DNS, the database and the internet, and neither proxy.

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

#### Scenario: The reader of channel links at the collector's proxy

- **WHEN** a pod with the reader of channel links' labels connects to the collector's proxy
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

Only the proxies, the bot, the YouTube collection jobs, the backup, the summaries job where a summaries key is configured, the radar's comments job and — where a YouTube key is configured — YouTube's rising selection SHALL reach the internet, along with short-lived operator pods that need external access.

#### Scenario: External workloads

- **WHEN** either proxy, the bot, a YouTube collection job, the backup, the radar's comments job, YouTube's rising selection with a key or the summaries job with a key opens a connection to the internet
- **THEN** the connection is accepted

#### Scenario: Short-lived pods that may leave

- **WHEN** an operator's console Job that asked for neither the session nor the backups, or the role's pod reading the address seen directly, connects to a public address
- **THEN** the connection is accepted, for as long as that pod lasts

### Requirement: Operators Reach The Database At A Fixed Address

The database SHALL also be served at a fixed ClusterIP, given as an input, where an operator's SSH tunnel to their own account ends. No database port SHALL be open to the internet.

#### Scenario: A tunnel from an operator's own account

- **GIVEN** an operator's account on the host
- **WHEN** they connect through an SSH tunnel to the fixed address with a database role's password
- **THEN** the connection is accepted

#### Scenario: A tunnel as the reader

- **GIVEN** a deploy given the reader's password
- **WHEN** an operator connects through the tunnel to the fixed address as `itgraph_reader` with that password
- **THEN** the connection is accepted, and the session reads the database and is refused any write

#### Scenario: No credential

- **WHEN** something connects to the fixed address with no valid password
- **THEN** the database refuses it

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

### Requirement: A Deploy Takes Over What Is Already There

Applied to a namespace made by the previous deploy path, the role SHALL keep every object's name, selector and claim, and SHALL leave the session, the database and the backups as they were. It SHALL delete only objects it names, one by one, and SHALL NOT delete a volume claim.

#### Scenario: The first run on a live namespace

- **GIVEN** a namespace with workloads applied by the previous path, a session, a database with channels and dumps
- **WHEN** the role runs
- **THEN** the session file's checksum is unchanged
- **AND** every table's row count is at least what it was, and the dumps are still there
- **AND** every claim is bound to the volume it had

#### Scenario: What is deleted

- **WHEN** the role has run on that namespace
- **THEN** the console's Deployment, the two CronJobs merged into one and the old shared Secret are gone, each by name

#### Scenario: A claim on a class that deletes its volume

- **GIVEN** a storage class whose `reclaimPolicy` is not `Retain`
- **WHEN** the role runs
- **THEN** it fails before making or changing any claim

### Requirement: Writers Stop Before The Database Changes

When a deploy changes the database pod, its owner's password or the schema, it SHALL first suspend scheduled jobs, wait for running jobs to end, and gracefully stop the collector and bot, restoring the schedules afterwards regardless of outcome. If nothing about the database changes, neither the database nor unrelated workloads SHALL stop.

#### Scenario: The database's template changes

- **GIVEN** a run that will restart the database, and a Job running when it suspends the schedules
- **WHEN** the database's pod is replaced
- **THEN** that Job had ended by itself, and no Job of the namespace is running but an operator's console
- **AND** no collector or bot pod exists

#### Scenario: Nothing about the database changes

- **GIVEN** a run whose database template, schema and owner's password are unchanged
- **WHEN** the run finishes
- **THEN** the database was not restarted, and the collector and the bot stopped only if their own templates changed

#### Scenario: A run that fails midway

- **GIVEN** a run that suspended the schedules and then fails
- **WHEN** it ends
- **THEN** the schedules are as they were before it, and the failure names the step

#### Scenario: Stopped by hand

- **GIVEN** the collector scaled to zero by an operator, in an environment that collects
- **WHEN** the role runs
- **THEN** it fails before changing anything, saying so and how to start it

### Requirement: Waiting For Running Jobs Never Kills Them And Respects The Lock

While draining writers, the deploy SHALL wait for each non-console Job until it ends by itself or at its deadline, never killing it. The wait SHALL NOT outlast the first hour of the run's lock; any job still running then or past its deadline SHALL fail the run, naming the Job and how to stop it by hand. An operator's console Job SHALL NOT be waited for.

#### Scenario: A job that outlives the lock's hour

- **GIVEN** a Job still running an hour after the run took its lock, whatever its deadline
- **WHEN** the run has waited that hour
- **THEN** it fails naming the Job and how to stop it by hand

#### Scenario: A job past its deadline

- **GIVEN** a Job still running once its deadline has passed
- **WHEN** the run has waited as long as the deadline lets it
- **THEN** it fails naming the Job and how to stop it by hand

#### Scenario: An operator's console job

- **GIVEN** an operator's console Job running when a deploy changes the database
- **WHEN** the deploy waits for running jobs to end
- **THEN** it does not wait for the console Job and proceeds

### Requirement: A Deploy Never Replaces Data

A deploy SHALL NOT restore or replace data. On a database with no tables it SHALL create the schema and start nothing that needs a session unless one is there. Restoring is the restore entry point's alone.

#### Scenario: A live database

- **GIVEN** a database holding channels
- **WHEN** the role's main entry point runs
- **THEN** nothing is restored, and the report says how many channels are there

#### Scenario: An empty database

- **GIVEN** a database with no tables
- **WHEN** the role's main entry point runs
- **THEN** the schema reaches head, and the database holds no channels

### Requirement: A Broken Database Stops The Deploy

A deploy SHALL stop when the database holds channels but some column references a type that no longer exists. It SHALL stop before any migration and before the collector, the bot or any scheduled job is created, changed or restarted. The message SHALL point at restoring from the host's own backups by hand, as the runbook says.

#### Scenario: A broken live database

- **GIVEN** a host whose database holds channels and has columns referencing a missing type
- **WHEN** the role's main entry point runs
- **THEN** the deploy fails with the number of affected columns
- **AND** nothing is restored and nothing is migrated
- **AND** the collector, the bot and the scheduled jobs are not created, changed or restarted
- **AND** the message points at restoring from the host's own backups

### Requirement: A Deploy Never Writes A Session

A deploy SHALL NOT create, copy, change or replace a Telegram session. Where the environment collects, it SHALL stop before starting the collector when the session volume holds no session, or an empty file, or something that is not a regular file. It SHALL NOT read the session's content.

#### Scenario: A live host

- **GIVEN** a session volume holding a non-empty session file
- **WHEN** the deploy runs
- **THEN** the session's checksum is unchanged, and the deploy continues to the services

#### Scenario: No session

- **GIVEN** an environment that collects, and a session volume with no session file
- **WHEN** the deploy runs
- **THEN** the deploy fails before the collector is started
- **AND** the message says to bring the session from where it was collecting by the runbook, and not to create a new one

#### Scenario: A broken session on the host

- **GIVEN** a session volume whose session path is an empty file, or not a regular file
- **WHEN** the deploy runs
- **THEN** the deploy fails before the collector is started, and the file in the volume is not replaced

#### Scenario: An environment that does not collect

- **GIVEN** an environment that does not collect
- **WHEN** the deploy runs
- **THEN** the session volume is not checked for a session

### Requirement: Workloads Run The Deployed Code

A deploy SHALL leave the collector and the bot running the deployed image and their own configuration once the schema is at head. It SHALL restart either only when its image or the configuration it reads differs from what it is running; a deploy that changed neither SHALL NOT restart it. A restart SHALL stop the old instance before the new one starts.

#### Scenario: New code is deployed

- **GIVEN** a running collector and bot
- **WHEN** a deploy deploys an image they are not running
- **THEN** both are restarted after the schema is at head

#### Scenario: A re-run after a deploy that failed midway

- **GIVEN** an earlier deploy that migrated to a new image and failed before the services
- **WHEN** the deploy runs again with the same image
- **THEN** both are restarted after the schema is at head, because they still run the old image

#### Scenario: Configuration of one workload

- **WHEN** the deploy runs and only the bot's configuration changed
- **THEN** the bot is restarted and the collector is not

#### Scenario: Nothing changed

- **WHEN** the deploy runs and neither the image nor any configuration changed
- **THEN** neither is restarted

#### Scenario: Never two at once

- **WHEN** the collector or the bot is restarted by a deploy
- **THEN** at no moment do two instances of it run

### Requirement: The Run Reports What It Did

At the end of a deploy, the report SHALL state the release and image digests deployed, whether a migration ran and between which revisions, where the pre-migration dump was written, how many channels are there, which workloads were restarted, and, for each check, whether it passed or could not be made.

#### Scenario: A re-run with nothing to migrate

- **WHEN** a deploy on a live host at head finishes
- **THEN** the report names the release and digests, the channel count, that no migration ran, and which workloads were restarted, if any

#### Scenario: Inside quiet hours

- **GIVEN** a deploy that ends inside the collector's quiet hours
- **WHEN** it reports
- **THEN** it says that polls advancing could not be checked, and until when

#### Scenario: Quiet hours that would begin during the wait

- **GIVEN** a deploy whose wait for a poll would reach the collector's quiet hours
- **WHEN** it reports
- **THEN** it says that polls advancing could not be checked, and from when quiet hours hold

### Requirement: The Deployed Code Is The Pinned Image

Every workload that runs itgraph's code SHALL run one image, built by CI from a commit pushed to the repository and referenced by digest, as the release's pin gives it. The image SHALL contain nothing the repository does not track. A deploy SHALL NOT pick a version itself.

#### Scenario: One image everywhere

- **WHEN** a deploy finishes
- **THEN** the collector, the bot, the exporter and every scheduled job reference the same image digest

#### Scenario: A moved tag changes nothing running

- **WHEN** an image tag in the registry is moved to a different image
- **THEN** no running workload or scheduled job changes image

#### Scenario: Nothing ignored is in the image

- **WHEN** the image's files are listed
- **THEN** none of `.env`, a session file, a vault password, an inventory or a dump is among them

#### Scenario: The database's client and server

- **GIVEN** a database image whose major version is not the one the application image's client is built for
- **WHEN** the role runs
- **THEN** it fails before changing anything, naming both

### Requirement: YouTube Scoring Runs In Every Environment

The YouTube baseline refresh, scoring pass and weekly list SHALL be scheduled wherever the role runs, whether or not the environment has a YouTube key: the scoring every fifteen minutes after the poll loop's pass, the refresh daily after the refresh of YouTube data, and the weekly list on Mondays at 10:00. Each SHALL reach the database alone and hold no secret but the database's URL.

#### Scenario: A test environment

- **GIVEN** an environment that does not collect and has no YouTube key
- **WHEN** the role has run
- **THEN** the YouTube scoring, refresh and weekly list CronJobs exist there, and the YouTube collection CronJobs do not

#### Scenario: Production

- **GIVEN** an environment with a YouTube key
- **WHEN** the role has run
- **THEN** the YouTube scoring pass is scheduled at minutes 6, 21, 36 and 51 of every hour, the YouTube baseline refresh at 05:30, and the weekly list on Mondays at 10:00, Moscow time

#### Scenario: A weekly list run missed

- **GIVEN** a host that was down from Sunday to Wednesday
- **WHEN** it is back on Wednesday
- **THEN** the weekly list's missed run starts, and computes the week that ended on Monday

#### Scenario: What the weekly list's pod holds

- **WHEN** the role renders the weekly list's CronJob
- **THEN** its pod has the configuration and the database's URL, no YouTube key, bot token or other secret, and may reach the database and nothing else

### Requirement: Telegram's Weekly List Runs In Every Environment

Telegram's weekly list SHALL be scheduled wherever the role runs, whether or not the environment collects, on Mondays at 10:00 Moscow time. A run missed while the host was down SHALL start when it is back, within six days. Its pod SHALL reach the database alone and hold no secret but the database's URL.

#### Scenario: A test environment

- **GIVEN** an environment that does not collect
- **WHEN** the role has run
- **THEN** Telegram's weekly list CronJob exists there

#### Scenario: Production

- **WHEN** the role has run in an environment that collects
- **THEN** Telegram's weekly list is scheduled on Mondays at 10:00, Moscow time

#### Scenario: A run missed

- **GIVEN** a host that was down from Sunday to Wednesday
- **WHEN** it is back on Wednesday
- **THEN** the missed run starts, and computes the week that ended on Monday

#### Scenario: What the pod holds

- **WHEN** the role renders Telegram's weekly list CronJob
- **THEN** its pod has the configuration and the database's URL, no Telegram session, API hash, bot token, proxy password or other secret, and may reach the database and nothing else

### Requirement: Telegram's Rising Selection Runs In Every Environment

The daily selection of Telegram's rising channels SHALL be scheduled wherever the role runs, whether or not the environment collects, every day at 11:00 Moscow time. A run missed while the host was down SHALL start when it is back, within the day. Its pod SHALL reach the database alone and hold no secret but the database's URL.

#### Scenario: A test environment

- **GIVEN** an environment that does not collect
- **WHEN** the role has run
- **THEN** the selection's CronJob exists there

#### Scenario: Production

- **WHEN** the role has run in an environment that collects
- **THEN** the selection is scheduled daily at 11:00, Moscow time

#### Scenario: A run missed

- **GIVEN** a host that was down from 10:00 to 15:00
- **WHEN** it is back
- **THEN** the missed run starts, and computes that day's selection

#### Scenario: What the pod holds

- **WHEN** the role renders the selection's CronJob
- **THEN** its pod has the configuration and the database's URL, no Telegram session, API hash, bot token, proxy password or other secret, and may reach the database and nothing else

### Requirement: The Detection Job Applies Decisions

Every run of the detection job SHALL apply the decisions taken on the rising offers of both platforms, beside derivation and scoring, so that a failure of either does not hold the other back. It SHALL do so in every environment, with the detection job's own configuration and secrets.

#### Scenario: Derivation fails

- **GIVEN** a decision taken on a card, and a detection run whose derivation fails
- **WHEN** that run ends
- **THEN** the decision is applied, and the job is reported failed

#### Scenario: Decisions of both platforms

- **GIVEN** a Telegram decision and a YouTube decision, both unapplied
- **WHEN** the detection job runs
- **THEN** each is applied to its platform's inventory

#### Scenario: What the pod holds

- **WHEN** the role renders the detection job
- **THEN** the container applying decisions holds the configuration and the database's URL and no other secret, and may reach the database and nothing else

### Requirement: YouTube's Rising Selection Runs In Every Environment

The daily selection of YouTube's rising channels SHALL be scheduled wherever the role runs, whether or not the environment collects, every day at 11:00 Moscow time. A run missed while the host was down SHALL start when it is back, within the day.

#### Scenario: A test environment

- **GIVEN** an environment that does not collect and has no YouTube key
- **WHEN** the role has run
- **THEN** the selection's CronJob exists there

#### Scenario: Production

- **WHEN** the role has run in an environment that collects
- **THEN** the selection is scheduled daily at 11:00, Moscow time

#### Scenario: A run missed

- **GIVEN** a host that was down from 10:00 to 15:00
- **WHEN** it is back
- **THEN** the missed run starts, and computes that day's selection

### Requirement: YouTube's Rising Selection Holds Only What Its Mode Needs

Where no YouTube key is configured, the rising selection pod SHALL reach the database alone and hold only the database's URL. Where a key is configured, it SHALL also hold the key and reach the internet to buy offered channels' payloads, and hold no other secret.

#### Scenario: What the pod holds without a key

- **GIVEN** an environment with no YouTube key
- **WHEN** the role renders the selection's CronJob
- **THEN** its pod has the configuration and the database's URL, no YouTube key, Telegram session, API hash, bot token, proxy password or other secret, and may reach the database and nothing else

#### Scenario: What the pod holds with a key

- **GIVEN** an environment with a YouTube key
- **WHEN** the role renders the selection's CronJob
- **THEN** its pod has the configuration, the database's URL and the YouTube key, no Telegram session, API hash, bot token, proxy password or other secret, and may reach the database and the internet and nothing else

### Requirement: Text Embeddings Run In Every Environment

The text embedding job SHALL be scheduled wherever the role runs, whether or not the environment collects: it needs only the database and the image, which carries the model, so a test environment runs it too. It SHALL run daily at 04:00 Moscow time, on its own schedule input.

#### Scenario: A test environment

- **GIVEN** an environment that does not collect and has no YouTube key
- **WHEN** the role has run
- **THEN** the text embedding CronJob exists there, beside the scoring jobs

#### Scenario: What the job's pod holds

- **WHEN** the role renders the embedding job's CronJob
- **THEN** its pod has the configuration and the database's URL, no other secret, and may reach the database and nothing else

#### Scenario: A missed run catches up

- **GIVEN** a host that was down overnight
- **WHEN** it is back
- **THEN** the missed embedding run starts, and embeds what arrived while it was off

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

### Requirement: The Lock Names Its Run

The lock SHALL name the run holding it, by the playbook's own process on the machine the playbook runs on, and a waiting run SHALL look that process up from the machine it runs on. A lock naming a run the waiting one cannot look up — held from another machine, or left by a release that named none — SHALL be judged by its age alone, and so SHALL one whose holder could not be looked up at all.

#### Scenario: A lock taken by this release

- **WHEN** a run takes the lock
- **THEN** the lock names that run's own process and no other

#### Scenario: A lock from another machine

- **GIVEN** a lock held by a run on another machine, younger than the longest run
- **WHEN** a run starts here
- **THEN** it waits, as it does for any lock whose age has not run out

#### Scenario: A lock left by an older release

- **GIVEN** a lock that names no run, younger than the longest run
- **WHEN** a run starts
- **THEN** it waits, as it does for any lock whose age has not run out

### Requirement: A Lock Whose Run Has Ended Is Taken Over At Once

A waiting run SHALL take the lock over as soon as the run it names has ended, whatever the lock's age. The takeover SHALL be one call carrying the version of the lock that was read: a run that finds the lock changed since SHALL fail having changed nothing, as one does that loses the race for a free lock.

#### Scenario: A run that was interrupted

- **GIVEN** a lock taken a minute ago by a run that was interrupted
- **WHEN** another run starts
- **THEN** it takes the lock over without waiting

#### Scenario: A run that is still going

- **GIVEN** a lock held by a run that is still running
- **WHEN** another run starts
- **THEN** it waits, taking nothing over

#### Scenario: Two runs taking over together

- **GIVEN** a lock whose run has ended
- **WHEN** two runs take it over at the same moment
- **THEN** one holds it, and the other fails having changed nothing

### Requirement: Schedules Left By An Interrupted Run Are Put Back

A run that suspends a schedule SHALL mark it as suspended by a run, and SHALL remove the mark as it puts it back. A run holding the lock that finds a schedule suspended and so marked — left by a run that did not finish — SHALL put it back before it ends, whether or not the run itself stops writers, and its report SHALL say how many it put back.

#### Scenario: Schedules left by an interrupted run

- **GIVEN** schedules suspended and marked by a run that was interrupted
- **WHEN** another run takes the lock and ends
- **THEN** they are no longer suspended and carry no mark, and the report says how many were put back

#### Scenario: A run that stops no writer

- **GIVEN** schedules suspended and marked by a run that was interrupted
- **WHEN** the next run changes nothing about the database
- **THEN** it puts them back all the same

#### Scenario: A schedule suspended by hand

- **GIVEN** a schedule suspended by an operator, carrying no mark
- **WHEN** a run ends, whether or not it stopped writers
- **THEN** that schedule is still suspended

#### Scenario: Interrupted while putting them back

- **GIVEN** a run interrupted after putting back some of the schedules it suspended
- **WHEN** the next run ends
- **THEN** the rest are back as well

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

### Requirement: The Bot Serves HTTP Health Probes And ClusterIP Service

The role SHALL render a `ClusterIP` `Service` (`itgraph-bot`, port `80` targeting `http`) and declare port `http` (`8080`) on `Deployment/itgraph-bot` with `startupProbe`, `readinessProbe` and `livenessProbe` polling `GET /healthz` on `http`, in every environment regardless of whether webhook Ingress is enabled.

#### Scenario: The bot deployment and service carry health probes in every environment

- **WHEN** the role's objects are rendered with webhook omitted
- **THEN** `Service/itgraph-bot` exists as `ClusterIP` targeting port `http` (`8080`)
- **AND** `Deployment/itgraph-bot` declares container port `http` (`8080`) and HTTP `/healthz` probes for startup, readiness and liveness

### Requirement: The Bot's Public Webhook Route Is Optional And Strictly Scoped

The role's route inputs SHALL be optional, defaulting to `/itgraph` and polling, with host and secret set together or both empty. A route SHALL be refused where `itgraph_tg_collection` is false or `itgraph_cluster_issuer` is empty. When configured, the role SHALL render `Ingress` (two `Exact` paths), `StripPrefix` `Middleware`, `Certificate` and ingress `NetworkPolicy` rules; when omitted, none SHALL render and what the route left SHALL be deleted, where the cluster has their kinds.

#### Scenario: Half-configured webhook inputs fail before cluster changes

- **GIVEN** `itgraph_public_host` set without `itgraph_webhook_secret`, or `itgraph_webhook_secret` set without `itgraph_public_host`
- **WHEN** the role runs
- **THEN** input validation fails before any cluster call, naming the missing counterpart and never printing the secret

#### Scenario: Malformed public path or webhook secret fails input validation

- **GIVEN** `itgraph_public_path` without a leading slash or with nested slashes, or `itgraph_webhook_secret` outside `^[A-Za-z0-9_-]{1,256}$`
- **WHEN** the role runs
- **THEN** input validation fails before any cluster call

#### Scenario: Webhook enabled renders two exact Ingress paths and StripPrefix

- **GIVEN** `itgraph_public_host`, `itgraph_public_path` (default `/itgraph`), `itgraph_webhook_secret` and `itgraph_cluster_issuer` configured
- **WHEN** the role renders the bot and foundation manifests
- **THEN** `Ingress/itgraph-bot` carries two `Exact` paths `/itgraph/webhook` and `/itgraph/healthz` pointing to `Service/itgraph-bot:80` and TLS secret `itgraph-bot-tls`
- **AND** `Middleware/strip-prefix` strips `/itgraph`, `Certificate/itgraph-bot-tls` targets that host, and `NetworkPolicy/itgraph-acme-solver` admits port `8089` from the ingress controller

#### Scenario: Cluster without CRDs deploys cleanly when webhook is omitted

- **GIVEN** `itgraph_public_host` and `itgraph_webhook_secret` empty
- **WHEN** the role runs against a cluster without Traefik or cert-manager CRDs
- **THEN** no CRD manifest is applied and no CRD resource type is named in deletions

#### Scenario: A route where Telegram is not collected is refused

- **GIVEN** `itgraph_tg_collection` false and `itgraph_public_host` given with `itgraph_webhook_secret`
- **WHEN** the role runs, by a deploy or by the registration
- **THEN** input validation fails before any cluster call and any request to Telegram, naming `itgraph_tg_collection`

#### Scenario: A route without an issuer is refused

- **GIVEN** `itgraph_public_host` and `itgraph_webhook_secret` set and `itgraph_cluster_issuer` empty
- **WHEN** a deploy runs
- **THEN** input validation fails before any cluster call, naming `itgraph_cluster_issuer`

#### Scenario: Taking a route away leaves nothing of it

- **GIVEN** a route deployed on a cluster that has Traefik's and cert-manager's kinds
- **WHEN** the role runs with the route omitted
- **THEN** `Ingress/itgraph-bot`, `Middleware/strip-prefix`, `Certificate/itgraph-bot-tls`, `Secret/itgraph-bot-tls` and `NetworkPolicy/itgraph-bot-ingress` are deleted

### Requirement: Registering The Webhook On Deploy

After `itgraph-bot` rolls out and settles in a `main` deploy with a webhook route (not check mode), the role SHALL query `getWebhookInfo` (no change reported) and, if `url` or `allowed_updates` differs or the `bot` stream changed, POST `setWebhook` (no `deleteWebhook`, no `drop_pending_updates`) for `https://<host><path>/webhook` with `secret_token` and `allowed_updates: ["message", "callback_query"]`, scrubbing `itgraph_bot_token` and `itgraph_webhook_secret` on failure.

#### Scenario: Deploy with a route ensures the webhook once settled

- **WHEN** the role's `main` entry point runs with webhook configured and applies changes to `bot`, or `getWebhookInfo` reports a missing/mismatched `url` or `allowed_updates`
- **THEN** after `itgraph-bot` rolls out and settles it queries `getWebhookInfo` and POSTs `setWebhook` with `url = https://<host><path>/webhook`, `secret_token` and `allowed_updates = ["message", "callback_query"]`, without calling `deleteWebhook` and without `drop_pending_updates`
- **AND** logs neither `itgraph_bot_token` nor `itgraph_webhook_secret`

#### Scenario: Unchanged deploy with matching webhook makes no write

- **GIVEN** webhook routing configured, no changes applied to the `bot` stream, and `getWebhookInfo` matching `https://<host><path>/webhook` and `["message", "callback_query"]`
- **WHEN** the role's `main` entry point runs
- **THEN** it queries `getWebhookInfo` and sends no `setWebhook`
- **AND** reports zero changed tasks for webhook synchronization

### Requirement: A Deploy Taking The Route Away Deletes The Webhook

A `main` deploy taking an existing webhook route away (not check mode) SHALL call `deleteWebhook` first, before applying the bot's new template, and SHALL call neither `getWebhookInfo` nor `setWebhook`. A `main` deploy in check mode, or with the route omitted and none on the cluster, SHALL make no webhook request to Telegram.

#### Scenario: A deploy that takes the route away tells Telegram first

- **GIVEN** `Ingress/itgraph-bot` on the cluster
- **WHEN** the role's `main` entry point runs with the route omitted, not in check mode
- **THEN** `deleteWebhook` is sent before the bot's new template is applied
- **AND** neither `getWebhookInfo` nor `setWebhook` is sent

#### Scenario: A deploy with no route or in check mode calls Telegram of no webhook

- **WHEN** the role's `main` entry point runs in check mode, or with the route omitted and no `Ingress/itgraph-bot` on the cluster
- **THEN** no request about a webhook is sent to Telegram

### Requirement: Registering The Webhook By Hand

The role SHALL keep the standalone `webhook` entry point (`tasks/webhook.yml`) as a manual fallback without check mode. It SHALL validate inputs, call `deleteWebhook` then `setWebhook`, and support optional `itgraph_webhook_drop_pending`, scrubbing `itgraph_bot_token` and `itgraph_webhook_secret` from any failure message.

#### Scenario: Webhook registration succeeds without leaking secrets

- **GIVEN** non-empty `itgraph_public_host`, `itgraph_public_path`, `itgraph_bot_token` and `itgraph_webhook_secret`
- **WHEN** the role's `webhook` entry point runs
- **THEN** it POSTs `deleteWebhook`, and then `setWebhook` with `url = https://<host><path>/webhook`, `secret_token` and `allowed_updates = ["message", "callback_query"]`
- **AND** logs neither `itgraph_bot_token` nor `itgraph_webhook_secret`

#### Scenario: Telegram refuses the deletion

- **GIVEN** a Bot API that refuses `deleteWebhook`
- **WHEN** the role's `webhook` entry point runs
- **THEN** it fails saying what Telegram said, with the token and the secret cut out of it
- **AND** `setWebhook` is not sent

### Requirement: The Radar Jobs Run Where A YouTube Key Is Configured

Where a YouTube key is configured, the role SHALL schedule `itgraph yt radar` every fifteen minutes and `itgraph yt radar-comments` a few minutes after each of its runs, without retry and with a deadline that ends a stuck run. Where none is, it SHALL schedule neither. The radar's job SHALL reach the database alone; the comments job SHALL reach the database and the internet and hold the YouTube key.

#### Scenario: A host with a key

- **GIVEN** an environment with a YouTube key
- **WHEN** the role has run
- **THEN** both radar jobs are scheduled

#### Scenario: A host without a key

- **GIVEN** an environment with no YouTube key
- **WHEN** the role has run
- **THEN** neither radar job exists

#### Scenario: The radar job's pod

- **WHEN** the radar job's pod is rendered
- **THEN** it holds the configuration and the database's URL, no other secret, and may reach the database and nothing else

#### Scenario: The comments job's pod

- **WHEN** the comments job's pod is rendered
- **THEN** it holds the configuration, the database's URL and the YouTube key, may reach the database and the internet, and neither proxy admits it

#### Scenario: A run missed while the host was off

- **GIVEN** a radar run that never started
- **WHEN** the next one runs
- **THEN** it judges every candidate ready then, and nothing is sent twice

### Requirement: The MCP Service Runs Isolated With Probes And Least Privilege

The role SHALL deploy `Deployment/itgraph-mcp` and `Service/itgraph-mcp` (`ClusterIP`, port `80` -> `http` `8080`) in every environment (including `itgraph_tg_collection: false`) with `restricted` PSS, `readOnlyRootFilesystem: true`, `/healthz` probes, and DNS+database egress only.

#### Scenario: MCP pod holds only its own database role and no external egress

- **WHEN** `Deployment/itgraph-mcp` and `Secret/itgraph-mcp` are rendered
- **THEN** `Secret/itgraph-mcp` holds only `DATABASE_URL` for `itgraph_mcp` (no bot token, webhook secret, Telegram API credentials, proxy passwords, YouTube key, summaries key, B2 key, or `itgraph_reader` password)
- **AND** the pod carries `itgraph/database: "true"` and neither `itgraph/internet`, `itgraph/telegram`, nor `itgraph/youtube`

### Requirement: MCP Secret, Config, And Optional Route Are Scoped

`Secret/itgraph-mcp` SHALL hold only `itgraph_mcp`'s `DATABASE_URL`; MCP limits/concurrency live as non-secret config, and changing `itgraph_mcp_postgres_password` or MCP config SHALL restart `itgraph-mcp` alone. Optional public routing mirrors `itgraph-bot` validation and cleanup; an empty `itgraph_mcp_public_path` SHALL serve the host's root, where no prefix middleware is rendered and one left by an earlier path is deleted.

#### Scenario: Changing MCP password restarts only itgraph-mcp

- **WHEN** `itgraph_mcp_postgres_password` changes and the role runs
- **THEN** `itgraph-mcp` restarts and `itgraph-bot`, `itgraph-watch`, `itgraph-metrics`, and the proxies do not

#### Scenario: MCP public route is refused in a test environment or without issuer

- **GIVEN** `itgraph_mcp_public_host` set while `itgraph_tg_collection` is false or `itgraph_cluster_issuer` is empty
- **WHEN** the role runs
- **THEN** input validation fails before any cluster call

#### Scenario: Removing MCP public route cleans up its resources

- **GIVEN** `Ingress/itgraph-mcp`, `Middleware/mcp-strip-prefix`, `Certificate/itgraph-mcp-tls` (if separate), and `NetworkPolicy/itgraph-mcp-ingress` present on the cluster
- **WHEN** the role runs with `itgraph_mcp_public_host` empty
- **THEN** those route objects are deleted while `Deployment/itgraph-mcp` and `Service/itgraph-mcp` remain running

#### Scenario: Moving the MCP route to the host's root removes the prefix middleware

- **GIVEN** `Middleware/mcp-strip-prefix` on the cluster, `itgraph_mcp_public_host` set and `itgraph_mcp_public_path` empty
- **WHEN** the role runs
- **THEN** the middleware is deleted, while `Ingress/itgraph-mcp` stays and routes `/mcp` and `/healthz`

#### Scenario: Malformed MCP public path or limit fails validation

- **GIVEN** `itgraph_mcp_public_path` neither empty nor a leading slash with one segment, colliding with `itgraph_public_path` on the same host, or any MCP daily/rate/concurrency limit below 1
- **WHEN** the role runs
- **THEN** input validation fails before any cluster call
