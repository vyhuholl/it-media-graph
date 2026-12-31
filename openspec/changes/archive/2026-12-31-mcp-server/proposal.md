# Proposal

## Why

First prospective subscribers asked for an API/MCP interface so their own AI agents and coding editors (Cursor, Claude Code, Kilo Code, custom bots/scripts) can query the `it-media-graph` corpus directly instead of copying results out of Telegram by hand. Exposing the repository's curated, bilingual, cross-platform intelligence (semantic+keyword search, virality outliers, EN->RU radar gaps, summaries, transcript slices, top comments, author families, and citation graph) turns the existing `bot_subscribers` subscription into an in-editor research tool with a clear moat over generic creator MCP servers.

## What Changes

- Introduce a standalone remote **MCP server** (`itgraph mcp`, deployed as `itgraph-mcp` from the same container image — never inside `itgraph-bot`), speaking **Streamable HTTP** at `/mcp` with `GET /healthz` probes.
- Authenticate requests with a per-subscriber **Bearer token** (`Authorization: Bearer itg_...`) backed by `bot_subscribers`:
  - Included in the regular `bot_subscribers` subscription with no separate tier or flag.
  - One active token per subscriber, shown once upon issue/rotation; only a hash is stored in `mcp_tokens` (keyed to `bot_subscribers.subscriber`, with no `chat_id`).
  - Every request verifies both an unrevoked token and an active, non-expired subscription, so revocation or expiry cuts access immediately.
  - Web-connector OAuth 2.1 / PKCE (ChatGPT / Claude.ai web UI) is explicitly out of scope for v1.
- Expose **10 compact, read-only tools** (Scenario A: analyst/creator intelligence, not bulk database dumps), all strictly filtered to public `seed` channels (excluding TG `vacancies`, username-less TG channels, TG posts shorter than 10 characters in search, all curation notes/provenance fields, unconfirmed affiliation candidates, raw payloads, `bot_*`/`yt_quota_*`, and personal data), each returning `quota` metadata and Hooklayer-style `recommended_chain` hints:
  1. `search_content` (`mode`: `hybrid` or `keyword`)
  2. `get_item` (full post text or video metadata + summaries + metrics/baseline + alert flag; embeds compact `spread` for TG posts)
  3. `get_video_transcript` (time-range sliced with strict character cap)
  4. `get_top_comments`
  5. `find_similar`
  6. `get_outliers`
  7. `get_radar_gaps`
  8. `get_weekly_top`
  9. `get_channel`
  10. `search_channels`
- Enforce configurable **3-bucket daily quotas** resetting at `00:00` MSK (`mcp_usage_days`, counters only — query text is never stored), plus in-memory per-subscriber burst limits and a global vector-scan concurrency cap:
  - `vector`: 50/day (`search_content(mode="hybrid")`, `find_similar`)
  - `transcript`: 60 slices/day (up to 16,000 chars/slice; `get_video_transcript`)
  - `read`: 300/day (`search_content(mode="keyword")`, `get_item`, `get_top_comments`, `get_outliers`, `get_radar_gaps`, `get_weekly_top`, `get_channel`, `search_channels`)
  - Burst: 20 calls/min total, 6 `vector`/min; global vector concurrency: 1–2 parallel scans.
  - Validation errors, missing items, burst `429`s, and `busy` responses do not spend daily quota; quota exhaustion returns an actionable message pointing agents to cheaper tools.
- Add subscriber-only MCP access in the Telegram bot:
  - Persistent reply-keyboard button `🤖 MCP` right after `🔍 Поиск`, visible exclusively to active subscribers.
  - Pressing `🤖 MCP` shows status (whether a token exists, last used/quota), concise setup snippets for Cursor / Claude Code / Kilo Code / `curl`, and inline buttons to issue or rotate the token (`🔄 Сменить токен` revokes the previous token immediately).
- Add dedicated PostgreSQL least-privilege role `itgraph_mcp` (SELECT only on public read tables/views — `channel_families` view without `*_affiliation_candidates`, column-level `SELECT (subscriber, expires_at, revoked_at)` on `bot_subscribers`, minimal access on `mcp_tokens` and `mcp_usage_days`), isolated Kubernetes `NetworkPolicy` (no internet, no proxy egress), `restricted` PSS + `readOnlyRootFilesystem: true`, durable metrics in `itgraph-metrics`, and restore neutralisation/readback checks for `mcp_tokens` and `mcp_usage_days`.
- **Launch copy, written with the change (the operator's decision of 2026-12-26):** `ℹ️ О боте` and the public Terms of Use / Privacy Policy pages mention MCP access and token/usage-counter handling; BotFather `Description` and `About` the operator sets by hand before promotion.

## Capabilities

### New Capabilities

- `mcp-server`: Subscriber-only remote Streamable HTTP MCP server exposing 10 curated read-only analytics tools over public `seed` data, Bearer-token authentication bound to `bot_subscribers`, 3-bucket daily quotas with burst/concurrency protection, no query-text storage, and `itgraph-bot` token issuance/instructions UX.

### Modified Capabilities

- `bot-search`: Private-chat default reply keyboard includes `🤖 MCP` immediately after `🔍 Поиск` for active subscribers only (non-subscribers continue to see `🔍 Поиск` and `ℹ️ О боте` alone).
- `bot-subscriptions`: Active subscriptions include MCP access and `🤖 MCP` token management; strangers and revoked/expired subscribers are rejected by both bot MCP callbacks and the MCP server. Copy for `ℹ️ О боте`, Terms, and Privacy Policy is written with the change; `Description` and `About` are set by the operator by hand before promotion.
- `collection-deploy`: Adds `itgraph-mcp` Deployment, Service, Secret, `itgraph_mcp` database role/password mark, optional public route (`Ingress`, `StripPrefix` `Middleware`, `Certificate`, ingress `NetworkPolicy`), strict egress policy (DNS + Postgres only), and test-environment guards.
- `collection-monitoring`: Adds durable MCP usage and token-activity Prometheus series served by `itgraph-metrics` under minimal `itgraph_metrics` grants (no subscriber identifiers, token hashes, or query text).
- `database-backups`: Restore neutralisation clears `mcp_tokens` and `mcp_usage_days`, and `readback.sql` fails if any row remains in a restored copy.

## Impact

- **Python dependencies**: `uv add mcp` (official Python MCP SDK supporting Python 3.14 and Streamable HTTP).
- **Schema / Migrations**: New Alembic revision adding `mcp_tokens`, `mcp_usage_days`, PostgreSQL role `itgraph_mcp` with explicit column/table/view grants, `itgraph_bot` grants for `mcp_tokens`, and `itgraph_metrics` grants for aggregate MCP monitoring.
- **Application code**:
  - New `src/itgraph/mcp/` package (server, auth, rate-limiting/quotas, tool handlers, response envelopes with `quota` and `recommended_chain`, shared read-only SQL queries).
  - Lightweight public-corpus search helper reusing `embed/words.py` and `embed/search.py` / `embed/rank.py` (`hybrid` with pre-output filters, `keyword`-only GIN path, and `find_similar` via `rank_against`), plus `derive/comments.py` reuse for `get_top_comments`.
  - New CLI command `itgraph mcp` in `src/itgraph/cli.py` and MCP settings in `src/itgraph/config.py`.
  - Bot updates in `src/itgraph/bot/public.py`, `src/itgraph/bot/copy.py`, and new `src/itgraph/bot/mcp.py` for `🤖 MCP` keyboard entry, instructions, and token issue/rotate callbacks.
  - Metrics series in `src/itgraph/metrics/series.py`.
- **Deploy / Backups**:
  - Updates under `deploy/ansible/itgraph/` (defaults, vars, input validation, `mcp.yaml.j2`, `network-policies.yaml.j2`, password rotation, checksums, settle/rollout list, test coverage in `tests/`).
  - Updates to `deploy/ansible/itgraph/files/neutralise.sql` and `deploy/ansible/itgraph/files/readback.sql`.
- **Docs / Legal**: `ℹ️ О боте`, the Terms/Privacy Policy pages in `docs/` (GitHub Pages), `src/itgraph/README.md`, `README.md` / `README.ru.md` if applicable; BotFather `About`/`Description` by the operator by hand.
