# Spec Delta

## MODIFIED Requirements

### Requirement: Nothing Outside The Namespace Reaches Its Services

The database and proxies SHALL accept connections only from the namespace's own workloads that need them, and the proxy only from those speaking to Telegram. The node SHALL reach the database for tunnels. When webhook routing is configured, `Ingress` SHALL expose only `<path>/webhook` and `<path>/healthz` over TLS and `itgraph-bot` ingress SHALL admit the ingress controller alone on TCP `8080`. Otherwise, nothing SHALL leave the cluster.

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

#### Scenario: Without webhook configured, nothing is exposed outside the cluster

- **GIVEN** `itgraph_public_host` and `itgraph_webhook_secret` empty
- **WHEN** the role's objects are rendered
- **THEN** every `Service` is `ClusterIP`, no `Ingress` is rendered, and no network policy opens ingress to `itgraph-bot`

### Requirement: Each Workload Holds Only Its Own Secrets

Each workload's pods SHALL receive only the configuration that workload reads. A changed value SHALL restart only the long-running workloads that read it.

#### Scenario: The bot's pod

- **WHEN** the bot's pod is rendered
- **THEN** it holds its own database role's URL, the bot's token, the alert chat's id and the ids of its three topics — Telegram's, English and Russian — and, when webhook routing is configured, `TELEGRAM_WEBHOOK_SECRET`
- **AND** no superuser URL, Telegram API credential, proxy password, B2 key, YouTube key or summaries key

#### Scenario: The analysis jobs

- **WHEN** the detection and baseline jobs, and the YouTube scoring and baseline jobs, are rendered
- **THEN** they hold the database's URL and no other secret

#### Scenario: The collector

- **WHEN** the collector's pod is rendered
- **THEN** it holds the database's URL, the Telegram API credentials and the proxy's settings
- **AND** no bot token, webhook secret, B2 key, YouTube key, summaries key or alert chat id

#### Scenario: The subtitles job

- **WHEN** the subtitles job's pod is rendered
- **THEN** it holds the database's URL and the second proxy's settings
- **AND** no Telegram API credential, no YouTube key, no summaries key, no bot token, no webhook secret, no alert chat id and no password of the collector's proxy

#### Scenario: The summaries job

- **WHEN** the summaries job's pod is rendered
- **THEN** it holds the database's URL, the summaries' key and the provider's settings
- **AND** no Telegram API credential, no password of either proxy, no YouTube key, no bot token, no webhook secret and no alert chat id

#### Scenario: A new bot token

- **WHEN** the bot's token changes and the role runs
- **THEN** the bot restarts and the collector does not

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

## ADDED Requirements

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

### Requirement: Registering The Webhook Is A Run Of Its Own

The role SHALL provide a `webhook` entry point (`tasks/webhook.yml`) that validates its inputs without logging secrets, calls Bot API `deleteWebhook` and then `setWebhook` for `https://<host><path>/webhook` with `secret_token`, `allowed_updates: ["message", "callback_query"]` and optional `drop_pending_updates`. A `main` deploy SHALL NOT call `setWebhook`; one that takes the route away SHALL call `deleteWebhook` first; one in check mode SHALL call neither.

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

#### Scenario: Regular deploy does not register webhook

- **WHEN** the role's `main` entry point runs with webhook configured
- **THEN** no `setWebhook` request is sent to Telegram

#### Scenario: A deploy that takes the route away tells Telegram first

- **GIVEN** `Ingress/itgraph-bot` on the cluster
- **WHEN** the role's `main` entry point runs with the route omitted, not in check mode
- **THEN** `deleteWebhook` is sent before the bot's new template is applied
- **AND** `setWebhook` is not sent

#### Scenario: A deploy with no route to take away calls Telegram of no webhook

- **WHEN** the role's `main` entry point runs in check mode, or with the route omitted and no `Ingress/itgraph-bot` on the cluster
- **THEN** no request about a webhook is sent to Telegram
