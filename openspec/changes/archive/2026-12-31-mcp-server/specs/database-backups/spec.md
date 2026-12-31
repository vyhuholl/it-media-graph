# Spec Delta

## ADDED Requirements

### Requirement: A Restored Copy Holds No MCP Tokens Or Usage Counters

Before workloads start after a restore, every row in `mcp_tokens` and `mcp_usage_days` SHALL be deleted so that no production Bearer token validates against a restored copy and no production subscriber usage history leaks into it. `readback.sql` SHALL fail while any row remains in either table.

#### Scenario: Tokens and usage rows in a dump are wiped on restore

- **GIVEN** a full dump containing rows in `mcp_tokens` and `mcp_usage_days`
- **WHEN** the restore finishes and `neutralise.sql` and `readback.sql` run
- **THEN** both tables are empty and `readback.sql` succeeds

#### Scenario: Read-back catches unneutralised MCP tokens or usage

- **GIVEN** a restored copy where the deletion of `mcp_tokens` or `mcp_usage_days` is skipped
- **WHEN** `readback.sql` runs
- **THEN** it fails naming the remaining MCP tokens or usage rows
