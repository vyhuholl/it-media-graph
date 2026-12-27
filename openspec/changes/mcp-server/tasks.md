# Tasks

## 1. Dependencies, Schema, And Restore Safety

- [x] 1.1 Check the installed `mcp` SDK API (Python 3.14, Streamable HTTP, stateless JSON mode) via `context7` and add it with `uv add mcp`; verify installation via `uv run itgraph --help` and a smoke test run with `uv run pytest`.
- [x] 1.2 Add `McpToken` and `McpUsageDay` ORM models in `src/itgraph/db/models.py` (partial unique index on `mcp_tokens(subscriber) WHERE revoked_at IS NULL`, `UNIQUE` on `token_hash`, FK cascades to `bot_subscribers`) and create an Alembic migration creating both tables, role `itgraph_mcp`, and explicit least-privilege grants for `itgraph_mcp` (column-level `SELECT` on `bot_subscribers`, `tg_channels`, `yt_channels`; `channel_families` views only — no `*_affiliation_candidates`), `itgraph_bot` (`SELECT, INSERT`, `UPDATE (revoked_at)` on `mcp_tokens`; `SELECT` on call columns of `mcp_usage_days`), and `itgraph_metrics` (`SELECT (subscriber, revoked_at, last_used_at)` on `mcp_tokens` — no `token_hash`; `SELECT` on `mcp_usage_days`); verify upgrade on a scratch `*_test` database and write tests asserting allowed reads succeed and forbidden columns/tables fail with permission errors (including `itgraph_metrics` selecting `mcp_tokens.token_hash`).
- [x] 1.3 Add `DELETE FROM mcp_tokens WHERE true;` and `DELETE FROM mcp_usage_days WHERE true;` to `deploy/ansible/itgraph/files/neutralise.sql` and matching checks to `deploy/ansible/itgraph/files/readback.sql`; verify restore-neutralisation tests pass when each statement is removed in turn.
- [x] 1.4 Add `src/itgraph/db/mcp.py` with token issuance/rotation (single active token, `itg_` + `secrets.token_urlsafe(32)`, SHA-256 hash only), token lookup joined with active `bot_subscribers`, throttled `last_used_at` update, atomic 3-bucket `spend_quota` (MSK day reset, matching `bot_trials.spend()`), and refusal/busy counters; verify unit/DB tests cover rotation revoking the old token, concurrent `49/50` spend allowing exactly one call, expired/revoked subscribers, and MSK midnight rollover.

## 2. Config, Search Helpers, And MCP Tool Layer

- [x] 2.1 Add MCP settings to `src/itgraph/config.py` (bind host/port, public URL hint for bot snippets, daily `vector`/`transcript`/`read` limits defaulting to `50`/`60`/`300`, burst `20`/`6` per minute, `max_concurrent_vector` default `2`, `statement_timeout`, transcript char defaults `12000`/`16000`) and verify settings load and reject bounds `< 1`.
- [x] 2.2 Add public-corpus MCP search helpers under `src/itgraph/mcp/search.py` reusing `embed/words.py`, `embed/search.py`, and `embed/rank.py` (`keyword` GIN-only path allowing single-word queries `>= 2` alnum chars, `hybrid` path with target filters instead of 18 bot buckets, and `find_similar` via stored vectors with no model load); verify tests confirm public `seed`-only exclusions (non-vacancies, username IS NOT NULL, caption `< 10` chars), invalid date-range rejection, and single-word `keyword` hits without loading ONNX.
- [x] 2.3 Implement the 10 read-only tools under `src/itgraph/mcp/tools.py` (`search_content`, `get_item` with embedded TG `spread`, `get_video_transcript` with time/char slicing and `next_start_sec`, `get_top_comments` reusing `derive/comments.py`, `find_similar`, `get_outliers`, `get_radar_gaps` for `verdict = 'passed'`, `get_weekly_top`, `get_channel`, `search_channels`), each enforcing strict per-call limits and returning `{data, quota, recommended_chain}`; verify tests cover all 10 tools, curation/personal-data exclusions, unconfirmed affiliation exclusion, transcript slicing, TG `spread` excluding own family, and limit validation spending no quota.

## 3. MCP HTTP Server, Auth, Rate Limiting, And CLI

- [x] 3.1 Implement Streamable HTTP server under `src/itgraph/mcp/server.py` (plus in-memory per-subscriber burst limiter and bounded vector worker/semaphore in `src/itgraph/mcp/limits.py`): `GET /healthz` returning 200 without touching PostgreSQL, `/mcp` enforcing `Authorization: Bearer` (`401` for missing/invalid/revoked token, `403` for revoked/expired `bot_subscribers`), no raw token or query text in logs, actionable quota-exhaustion errors, and `busy` refusal spending no quota; verify tests exercise end-to-end HTTP calls, `401`/`403`, burst `429`, `busy`, restart persistence of daily quotas, and absence of query text/raw tokens in DB and logs.
- [x] 3.2 Register `itgraph mcp` CLI entrypoint in `src/itgraph/cli.py` and document the command and settings in `src/itgraph/README.md`; verify `uv run itgraph mcp --help` renders cleanly and `make validate` passes.

## 4. Bot `🤖 MCP` UX

- [x] 4.1 Add `BTN_MCP = "🤖 MCP"` and Russian MCP screen copy/snippets (Cursor, Claude Code, Kilo Code with `{env:...}`, `curl`, one-time token display warning, `🔑 Выдать токен`, `🔄 Сменить токен`) to `src/itgraph/bot/copy.py`, adhering to `AGENTS.md` `### Bot texts` rules; verify copy tests pass (informal `ты`, no jargon, button rules).
- [x] 4.2 Update `src/itgraph/bot/public.py` (`reply_default`) and add `src/itgraph/bot/mcp.py` so active subscribers (started or unstarted) see `🤖 MCP` right after `🔍 Поиск`, can view status/instructions/today's usage, and can issue or rotate (with confirmation) their one-time token; verify tests confirm non-subscribers, revoked, and expired users neither see `🤖 MCP` nor trigger MCP callbacks, re-opening the screen never reveals a raw token, and rotation revokes the previous token immediately.

## 5. Monitoring Series

- [x] 5.1 Add the five durable `itgraph_mcp_*` gauges (`itgraph_mcp_active_tokens`, `itgraph_mcp_calls_today{bucket}`, `itgraph_mcp_quota_refusals_today{bucket}`, `itgraph_mcp_busy_refusals_today`, `itgraph_mcp_last_call_timestamp_seconds`) to `src/itgraph/metrics/series.py`; verify metrics tests assert values for the current MSK day and zero sensitive data (no hashes, subscriber keys, chat IDs, or query text) in the scraped body.

## 6. Ansible Deployment Role And Tests

- [x] 6.1 Update `deploy/ansible/itgraph/` defaults, `vars/main.yml`, input validation, `templates/mcp.yaml.j2`, `templates/network-policies.yaml.j2`, password rotation, checksums, and rollout/settle list for `Deployment/itgraph-mcp`, `Service/itgraph-mcp`, `Secret/itgraph-mcp`, `itgraph_mcp` DB role, optional `Ingress/itgraph-mcp` + `Middleware/mcp-strip-prefix` + `Certificate/itgraph-mcp-tls` (reusing `itgraph-bot-tls` when sharing `itgraph_public_host` with distinct paths) + `NetworkPolicy/itgraph-mcp-ingress`, strict DNS+database-only egress, `restricted` PSS, `readOnlyRootFilesystem: true`, and route cleanup when omitted.
- [x] 6.2 Add Ansible role render/drift/validation tests covering `itgraph-mcp` secret isolation, egress isolation, password-change restarting only `itgraph-mcp`, test-env refusal of public route, malformed path/limit/collision rejection, shared-host TLS reuse, and route removal; verify `make validate` (including `ansible-lint`) and `make test-e2e` pass.

## 7. Verification, Rollout, And Launch Copy

- [ ] 7.1 Run full `make validate` (lint, typecheck, pytest, ansible-lint) and deploy the pinned release to the test environment first (on a restored copy): verify `neutralise.sql`/`readback.sql`, `/healthz`, internal `/mcp` calls for all 10 tools, `itgraph_mcp` grant denials, and measure real `hybrid` scan latency and peak RSS (adjust resource limits/concurrency if needed).
- [x] 7.2 Add Grafana panels for `itgraph-mcp` and the `itgraph_mcp_*` series in the infrastructure repository. *(Pod health is the shared workload alerts', which cover the new Deployment with no rule of its own; no `itgraph_mcp_*` alert until usage data exists — the operator's decision of 2026-12-26.)*
- [ ] 7.3 Promote the pinned release to production with `itgraph_mcp_public_host` / `itgraph_mcp_public_path` (reviewing `--check --diff` for TLS/Ingress changes) and verify live connectivity from Cursor, Claude Code, Kilo Code (`kilo.jsonc`), and `curl`.
- [x] 7.4 Update `ℹ️ О боте` in `src/itgraph/bot/copy.py` and the public Terms of Use / Privacy Policy pages to cover subscriber MCP access, SHA-256 hashed Bearer tokens, and aggregate daily counters with no query text stored; verify copy tests and `make validate` pass. *(Written with the change, by the operator's decision of 2026-12-26, not after the rollout.)*
- [ ] 7.5 Set the bot's BotFather `Description` and `About` by hand to say the subscription includes MCP access (the operator's, before promotion).

## Workflow follow-up

- Archive the change once implementation, test-environment verification, production rollout, and final copy updates are complete.
