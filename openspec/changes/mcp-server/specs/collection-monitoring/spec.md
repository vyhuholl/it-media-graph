# Spec Delta

## ADDED Requirements

### Requirement: The MCP Service Series

`itgraph-metrics` SHALL serve durable MCP series derived from `mcp_tokens` and `mcp_usage_days` (never in-memory counters inside `itgraph-mcp` and never subscriber IDs, token hashes, or query text):

| Series | Type | From |
|---|---|---|
| `itgraph_mcp_active_tokens` | gauge | unrevoked rows in `mcp_tokens` whose linked subscriber is currently active |
| `itgraph_mcp_calls_today{bucket}` | gauge | sum of calls on the current MSK day in `mcp_usage_days` for `vector`, `transcript`, and `read` |
| `itgraph_mcp_quota_refusals_today{bucket}` | gauge | sum of daily-quota refusals on the current MSK day in `mcp_usage_days` by bucket |
| `itgraph_mcp_busy_refusals_today` | gauge | sum of vector-concurrency `busy` refusals on the current MSK day |
| `itgraph_mcp_last_call_timestamp_seconds` | gauge | newest `last_used_at` in `mcp_tokens`, `0` when none |

Enforced by its database role, `itgraph_metrics` SHALL read only aggregate-relevant columns (`mcp_tokens.revoked_at`, `mcp_tokens.last_used_at`, `mcp_tokens.subscriber`, `bot_subscribers.revoked_at`, `bot_subscribers.expires_at`, `mcp_usage_days` columns) and MUST NOT read `mcp_tokens.token_hash`.

#### Scenario: Scrape exposes MCP series without sensitive data

- **GIVEN** active MCP tokens and daily usage rows for the current MSK day
- **WHEN** a client scrapes `GET /metrics`
- **THEN** all five `itgraph_mcp_*` series are emitted with accurate values
- **AND** no token hash, subscriber key, chat ID, or query text appears in the output

#### Scenario: Exporter role cannot read token hashes

- **GIVEN** the `itgraph_metrics` database role
- **WHEN** it selects `token_hash` from `mcp_tokens`
- **THEN** PostgreSQL refuses with a permission error
