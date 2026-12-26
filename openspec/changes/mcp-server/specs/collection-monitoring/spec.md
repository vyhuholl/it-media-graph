# Spec Delta

## ADDED Requirements

### Requirement: The MCP Service Series

`itgraph-metrics` SHALL serve five durable gauges derived from `mcp_tokens` and `mcp_usage_days` — `itgraph_mcp_active_tokens`, `itgraph_mcp_calls_today{bucket}`, `itgraph_mcp_quota_refusals_today{bucket}`, `itgraph_mcp_busy_refusals_today`, and `itgraph_mcp_last_call_timestamp_seconds` (`0` when none) — with no subscriber IDs, token hashes, or query text.

#### Scenario: Scrape exposes MCP series without sensitive data

- **GIVEN** active MCP tokens and daily usage rows for the current MSK day
- **WHEN** a client scrapes `GET /metrics`
- **THEN** all five `itgraph_mcp_*` series are emitted with accurate values
- **AND** no token hash, subscriber key, chat ID, or query text appears in the output

### Requirement: The Exporter Reads No MCP Token Hash

Enforced by its database role, `itgraph_metrics` SHALL read only `mcp_active_token_states`, `mcp_tokens` `(last_used_at)`, and `mcp_usage_days`, and MUST NOT read `mcp_tokens.token_hash`, `mcp_tokens.subscriber`, or `bot_subscribers`.

#### Scenario: Exporter role cannot read token hashes or subscribers

- **GIVEN** the `itgraph_metrics` database role
- **WHEN** it selects `token_hash` or `subscriber` from `mcp_tokens`, or `subscriber` from `bot_subscribers`
- **THEN** PostgreSQL refuses with a permission error
