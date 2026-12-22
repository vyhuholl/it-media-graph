# Spec Delta

## MODIFIED Requirements

### Requirement: Nothing Outside The Namespace Reaches Its Services

The database and proxies SHALL accept connections only from the namespace's own workloads that need them, and the proxy only from those speaking to Telegram. The node SHALL reach the database for tunnels. When webhook routing is configured, `Ingress` SHALL expose only `<path>/webhook` and `<path>/healthz` over TLS and `itgraph-bot` ingress SHALL admit the ingress controller alone on TCP `8080`. When MCP routing is configured, `Ingress/itgraph-mcp` SHALL expose only `<mcp_path>/mcp` and `<mcp_path>/healthz` over TLS and `itgraph-mcp` ingress SHALL admit the ingress controller alone on TCP `8080`. Otherwise, nothing SHALL leave the cluster.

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

#### Scenario: Without webhook configured, nothing is exposed outside the cluster

- **GIVEN** `itgraph_public_host` and `itgraph_webhook_secret` empty
- **WHEN** the role's objects are rendered
- **THEN** every `Service` is `ClusterIP`, no bot `Ingress` is rendered, and no network policy opens ingress to `itgraph-bot`

#### Scenario: Without MCP routing configured, MCP is not exposed outside the cluster

- **GIVEN** `itgraph_mcp_public_host` empty
- **WHEN** the role's objects are rendered
- **THEN** `Service/itgraph-mcp` is `ClusterIP`, no `Ingress/itgraph-mcp` is rendered, and no network policy opens ingress to `itgraph-mcp`

## ADDED Requirements

### Requirement: The MCP Service Runs Isolated With Probes And Least Privilege

The role SHALL deploy `Deployment/itgraph-mcp` and `Service/itgraph-mcp` (`ClusterIP`, port `80` targeting `http` `8080`) in every environment — including test environments where `itgraph_tg_collection` is false — with `restricted` Pod Security Standard compliance, `readOnlyRootFilesystem: true`, `/healthz` startup/readiness/liveness probes, DNS and database egress alone (no internet and no proxy labels), and Secret `itgraph-mcp` carrying only `itgraph_mcp`'s `DATABASE_URL` and non-secret MCP limit/concurrency settings. Changing `itgraph_mcp`'s password or MCP config SHALL restart `itgraph-mcp` alone.

#### Scenario: MCP pod holds only its own database role and no external egress

- **WHEN** `Deployment/itgraph-mcp` and `Secret/itgraph-mcp` are rendered
- **THEN** `Secret/itgraph-mcp` holds only `DATABASE_URL` for `itgraph_mcp` (no bot token, webhook secret, Telegram API credentials, proxy passwords, YouTube key, summaries key, B2 key, or `itgraph_reader` password)
- **AND** the pod carries `itgraph/database: "true"` and neither `itgraph/internet`, `itgraph/telegram`, nor `itgraph/youtube`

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

#### Scenario: Malformed MCP public path or limit fails validation

- **GIVEN** `itgraph_mcp_public_path` lacking a leading slash or containing nested slashes, colliding with `itgraph_public_path` on the same host, or any MCP daily/rate/concurrency limit below 1
- **WHEN** the role runs
- **THEN** input validation fails before any cluster call
