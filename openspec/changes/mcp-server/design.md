# Design

## Context

See `proposal.md` for motivation and scope. Relevant existing constraints in this repository:

- `itgraph-bot` runs a single-threaded `Searcher` (`MAX_IN_FLIGHT = 2`, 1.5 GiB memory limit, `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1`) protecting Telegram webhook responses and alert delivery (`src/itgraph/bot/searching.py`, `deploy/ansible/itgraph/vars/main.yml`).
- The embedding corpus spans ~1.09M vectors (~1.07 GB raw tables: `790k` subtitle chunks, `260k` TG posts, `73k` YT videos, `15k` summaries), while `yt_raw_subtitles` is ~1.65 GB (p50 ~18k chars, p95 ~110k chars, max ~529k chars). The ONNX model (~675 MiB) is already baked into the published container image.
- `bot_subscribers` is the single source of truth for active subscriptions (`subscriber` = unkeyed `blake2b` hex of `chat_id`, `expires_at` aligned to `00:00 Europe/Moscow`, `revoked_at`).
- `collection-monitoring` serves Prometheus metrics from durable PostgreSQL state via `itgraph-metrics` on port 9090 rather than scraping in-process counters from other pods.
- `docs/INFRASTRUCTURE.md` requires Ansible-only deployment, test environment verification first, `restricted` PSS, `readOnlyRootFilesystem: true`, isolated DB roles and `NetworkPolicy` egress, and metrics/alerts for every daemon.
- `AGENTS.md` requires all public external reads to filter to `status = 'seed'` (TG also `kind IS DISTINCT FROM 'vacancies'`, `username IS NOT NULL`, and `>= 10` trimmed chars for search/similarity), exclude curation/provenance fields and personal data, keep restore files (`neutralise.sql`, `readback.sql`) current, and run all commands via `uv run`.

## Goals / Non-Goals

**Goals:**
- Run `itgraph mcp` as an isolated Kubernetes Deployment (`itgraph-mcp`) using the existing container image, leaving `itgraph-bot` latency and reliability untouched.
- Authenticate dev tools (Cursor, Claude Code, Kilo Code, etc.) and custom scripts/bots via Streamable HTTP + per-subscriber Bearer tokens tied to `bot_subscribers` with zero shared-secret coordination between `itgraph-bot` and `itgraph-mcp`.
- Enforce database-level least privilege (`itgraph_mcp` role cannot read `chat_id`, `username`, `*_affiliation_candidates`, `bot_search_trials`, `bot_known_chats`, or `yt_quota_*`).
- Reuse existing search, word-probe, comment-ranking, and subscription primitives instead of duplicating ranking or privacy rules.
- Keep `itgraph-mcp` observable via durable DB aggregates in `itgraph-metrics`.

**Non-Goals:**
- OAuth 2.1 / PKCE / RFC 9728 discovery (deferred unless web-UI connectors such as ChatGPT/Claude.ai become a requirement; an OAuth shim can later sit in front of the same `/mcp` tool surface).
- Bulk export endpoints, cursor dumps of the entire corpus, or LLM prompt-wrapper tools.
- Multi-token-per-subscriber management, per-token scopes, or separate MCP billing tiers.
- OAuth-style consent screens or an in-bot onboarding wizard beyond the `🤖 MCP` screen.

## Decisions

### 1. Standalone Deployment (`itgraph-mcp`) from the same image
- **Choice**: Add CLI command `itgraph mcp` served on port `8080` (`POST`/`GET`/`DELETE /mcp`, `GET /healthz`) in a new `Deployment/itgraph-mcp` (`replicas: 1`, `Recreate` or `RollingUpdate` with `maxUnavailable: 0` — `Recreate` is simpler while memory headroom on the shared host is finite; verify in test env). Use the existing `itgraph` image (model already inside) with `requests: {cpu: 100m, memory: 1Gi}`, `limits: {cpu: 2, memory: 2Gi}`, `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1`.
- **Why**: Isolates ~1–4s brute-force vector scans from `itgraph-bot`'s webhook and alert loops, gives MCP its own DB role and egress policy (no internet, no proxy), and avoids maintaining a second Docker image.
- **Alternative rejected**: Mounting `/mcp` onto `itgraph-bot`'s `aiohttp` app — shares `Searcher` (`MAX_IN_FLIGHT = 2`), shares DB role with bot write privileges, and exposes bot's internet egress surface.

### 2. Streamable HTTP + SHA-256 hashed 256-bit Bearer tokens (no shared secret)
- **Choice**: `itgraph-bot` generates `itg_` + `secrets.token_urlsafe(32)` (256 bits of entropy), displays the raw token once, and stores `hashlib.sha256(token.encode()).hexdigest()` in `mcp_tokens`. `itgraph-mcp` computes the same SHA-256 digest of the incoming Bearer token and looks up `mcp_tokens` joined with `bot_subscribers`.
- **Why**: Unlike Telegram `chat_id` (tiny numeric space needing `BOT_SEARCH_HASH_KEY` in `bot_search_trials`), a 256-bit CSPRNG token is brute-force-proof under plain SHA-256. Eliminating a shared hash secret removes secret-sync coupling between `itgraph-bot` and `itgraph-mcp` and avoids invalidating every subscriber's token if a secret rotates.
- **Single active token**: A partial unique index `UNIQUE (subscriber) WHERE revoked_at IS NULL` enforces one active token per subscriber at the schema level. Rotating sets `revoked_at = now()` on the active row and inserts the new row in one transaction.
- **Note on SDK version**: Verify exact `mcp` Python SDK Streamable HTTP server API (`2.x` vs `1.x`, ASGI mounting with `/healthz`, stateless vs stateful session mode — prefer stateless Streamable HTTP so pod restarts don't drop client sessions!) via `context7` when implementing.

### 3. Schema and least-privilege PostgreSQL roles
New tables (no `tg_`/`yt_` prefix per `AGENTS.md` naming rules):

- `mcp_tokens`:
  - `id` (`bigserial`, PK)
  - `subscriber` (`text`, NOT NULL — matches `bot_subscribers.subscriber` without a foreign key, same convention as `yt_radar_deliveries`, so `neutralise.sql` checks each table independently)
  - `token_hash` (`text`, NOT NULL, UNIQUE)
  - `created_at` (`timestamptz`, NOT NULL, default `now()`)
  - `last_used_at` (`timestamptz`, nullable; throttled update e.g. at most once per minute per token to avoid write amplification on every call)
  - `revoked_at` (`timestamptz`, nullable)
  - Partial unique index on `(subscriber) WHERE revoked_at IS NULL`
- `mcp_usage_days`:
  - `subscriber` (`text`, NOT NULL — matches `bot_subscribers.subscriber` without a foreign key, same convention as `yt_radar_deliveries`)
  - `day` (`date`, NOT NULL — calendar date in `Europe/Moscow`)
  - `vector_calls` (`int`, NOT NULL, default `0`)
  - `transcript_calls` (`int`, NOT NULL, default `0`)
  - `read_calls` (`int`, NOT NULL, default `0`)
  - `vector_refusals` (`int`, NOT NULL, default `0`)
  - `transcript_refusals` (`int`, NOT NULL, default `0`)
  - `read_refusals` (`int`, NOT NULL, default `0`)
  - `busy_refusals` (`int`, NOT NULL, default `0`)
  - `updated_at` (`timestamptz`, NOT NULL, default `now()`)
  - PK `(subscriber, day)`

Role grants:
- **`itgraph_mcp`**:
  - `SELECT (subscriber, expires_at, revoked_at)` on `bot_subscribers` (no `chat_id`, no `username`).
  - `SELECT` on `mcp_tokens`, `UPDATE (last_used_at)` on `mcp_tokens`.
  - `SELECT, INSERT, UPDATE` on `mcp_usage_days`.
  - `SELECT` on public read tables/views only: `tg_channels` (explicit safe columns only — exclude `discovered_via`, `reject_reason`, `reject_note`, `kind_note`, `resolve_*`!), `tg_raw_messages`, `tg_post_embeddings`, `tg_message_metrics`, `tg_comment_threads`, `tg_raw_comments`, `tg_edges`, `tg_alerts`, `tg_channel_baselines`, `tg_metric_baselines`, `tg_weekly_lists`, `tg_weekly_entries`, `yt_channels` (safe columns only — exclude `discovered_via`, `reject_reason`, `reject_note`, `kind_note`), `yt_raw_channels`, `yt_raw_channel_links`, `yt_raw_videos`, `yt_video_embeddings`, `yt_raw_subtitles`, `yt_subtitle_embeddings`, `yt_subtitle_chunk_embeddings`, `yt_video_summaries`, `yt_raw_comment_threads`, `yt_raw_video_stats`, `yt_alerts`, `yt_channel_baselines`, `yt_metric_baselines`, `yt_radar_candidates`, `yt_weekly_lists`, `yt_weekly_entries`, and views `channel_families`, `tg_channel_families`, `yt_channel_families`.
  - **No** grants on `*_affiliation_candidates`, `*_offers`, `bot_search_trials`, `bot_known_chats`, `bot_daily_summaries`, `yt_quota_*`, or `tg_pending_*`. (Confirming PostgreSQL view execution runs as owner for `channel_families`, so `itgraph_mcp` never needs access to `*_affiliation_candidates`.)
- **`itgraph_bot`**: `SELECT, INSERT` and `UPDATE (revoked_at)` on `mcp_tokens`; `SELECT (subscriber, day, vector_calls, transcript_calls, read_calls)` on `mcp_usage_days` (to show today's usage on the `🤖 MCP` screen without granting writes).
- **`itgraph_metrics`**: `SELECT (subscriber, revoked_at, last_used_at)` on `mcp_tokens` (explicitly excluding `token_hash`), `SELECT (subscriber, revoked_at, expires_at)` on `bot_subscribers` (check existing grants so nothing regresses), and `SELECT` on `mcp_usage_days` (aggregate sums only exposed in Prometheus output).

### 4. Search, ranking, and tool-layer reuse
- **`search_content`**:
  - `mode="keyword"` runs purely in PostgreSQL using the existing GIN text-search expressions (`POST_WORDS`, `VIDEO_WORDS`, `SUMMARY_WORDS`, `TRACK_WORDS` from `db/models.py` and `embed/words.py` — note we allow single-word queries `>= 2` alnum chars unlike `bot-search`!). Applies `source`, `lang`, `since`/`until`, `kind`, `channel`, public `seed` exclusions, and `MIN_POST = 10` directly in SQL — returns in milliseconds without loading ONNX.
  - `mode="hybrid"` reuses `embed/model.py`, `embed/words.py`, and shared block-reading helpers from `embed/search.py` / `embed/rank.py`, parameterized with a single target filter (`source`, `lang`, `since`/`until`, `kind`, `channel`, `limit <= 25`) instead of building 18 bot-button buckets. Runs on a dedicated worker thread / semaphore (`MCP_MAX_CONCURRENT_VECTOR`, default `2`, short wait timeout -> `busy`) with per-query `statement_timeout`.
- **`find_similar`**: resolves the item's stored vector (for YT: summary blended with title/description or title/description alone, matching `embed/radar.py` / `bot-search` `🔎 Похожее`; for TG: `tg_post_embeddings.vec`), runs block scoring with the item itself excluded and filters applied, never invoking ONNX.
- **`get_top_comments`**: calls `derive/comments.py` (`top_count`, `telegram_order`, `youtube_order`) over the newest reading in `tg_raw_comments` / `yt_raw_comment_threads` — zero duplicated ranking rules.
- **`get_item`**: parses TG/YT URL or `(platform, id)`; fetches full TG text or YT description + `yt_video_summaries` (`text`, `text_ru`), latest `tg_message_metrics` / `yt_raw_video_stats`, latest `*_channel_baselines` reference, latest head/folded `*_alerts` row if any, and for TG posts computes compact `spread` (distinct unaffiliated `channel_families` keys via `tg_edges` where `dst_channel_id = channel_id AND dst_msg_id = msg_id`, excluding the post's own family and keeping public `seed` sources only).
- **`get_video_transcript`**: reads `yt_raw_subtitles` (preferring `en`, falling back to `ru`, matching `text-embeddings`), filters lines by `start_sec`/`end_sec`, formats compact timestamped text up to `max_chars` (default 12,000, max 16,000), returning `has_more` and `next_start_sec`.
- **`get_outliers`**: reads `tg_alerts` / `yt_alerts` (`folded_into IS NULL`), joined to public `seed` channels/raw titles/links.
- **`get_radar_gaps`**: reads `yt_radar_candidates` (`verdict = 'passed'`), joined to `yt_raw_videos`, `yt_raw_channels`, `yt_video_summaries`, `yt_alerts`.
- **`get_weekly_top`**: reads `tg_weekly_lists`/`tg_weekly_entries` and `yt_weekly_lists`/`yt_weekly_entries` filtered to public `seed` items; defaults to the newest ended week stored.
- **`get_channel`** & **`search_channels`**: read public `seed` metadata from `tg_channels` / `yt_channels` + `yt_raw_channels` (never duplicating YT titles in `yt_channels`), `channel_families` (filtering displayed members to public `seed` channels!), latest `*_channel_baselines`, recent alert heads, and top 5 incoming/outgoing `tg_edges` (seed -> seed, public, non-vacancies).
- **Envelope**: every successful tool output returns `{"data": ..., "quota": {"bucket": ..., "used": ..., "limit": ..., "resets_at": ...}, "recommended_chain": [...]}`.

### 5. Atomic quota spending and failure semantics
- Validate inputs, check existence of target item (`get_item`, `get_video_transcript`, `get_top_comments`, `find_similar`, `get_channel`), and check the in-memory per-subscriber burst token bucket (`20/min` total, `6/min` `vector`) and vector concurrency slot **before** spending a daily unit.
- Spend daily quota atomically in one `INSERT ... ON CONFLICT (subscriber, day) DO UPDATE ... WHERE <col> < :limit RETURNING <col>` statement (same race-free pattern as `bot_trials.spend()`). On exhaustion, increment the corresponding `*_refusals` counter and return a structured error with bucket, `used`/`limit`, `00:00` MSK reset time, and cheaper alternative tool suggestions.
- On `busy` (concurrency slot timeout), increment `busy_refusals` and leave `vector_calls` unchanged.
- Never log raw Bearer tokens, query strings, or full transcripts. Log only tool name, bucket, outcome, latency, and subscriber hash prefix (if needed for debugging — better aggregate counters only in Prometheus).

### 6. Ansible routing & certificate sharing
- Add optional inputs: `itgraph_mcp_public_host` (default `""`), `itgraph_mcp_public_path` (default `/itgraph-mcp`), plus MCP limit/concurrency vars (`itgraph_mcp_daily_vector_limit: 50`, `itgraph_mcp_daily_transcript_limit: 60`, `itgraph_mcp_daily_read_limit: 300`, `itgraph_mcp_rate_per_minute: 20`, `itgraph_mcp_vector_rate_per_minute: 6`, `itgraph_mcp_max_concurrent_vector: 2`), and `itgraph_mcp_postgres_password`.
- Public route rules mirror `itgraph-bot`: refused when `itgraph_tg_collection` is false or `itgraph_cluster_issuer` is empty; path validated as single leading-slash segment; if `itgraph_mcp_public_host == itgraph_public_host`, validate `itgraph_mcp_public_path != itgraph_public_path` and reuse `itgraph-bot-tls` (skipping a duplicate `Certificate` for the same DNS name); otherwise create `Certificate/itgraph-mcp-tls`.
- `Ingress/itgraph-mcp` exposes only `<mcp_path>/mcp` and `<mcp_path>/healthz` through `Middleware/mcp-strip-prefix`, with `NetworkPolicy/itgraph-mcp-ingress` admitting the ingress controller alone on TCP `8080`.
- When `itgraph_mcp_public_host` is empty (always in test env), delete route objects if the cluster has their kinds, while keeping `Deployment/itgraph-mcp` and `Service/itgraph-mcp` up internally.

### 7. Restore neutralisation and read-back
- Add `DELETE FROM mcp_tokens WHERE true;` and `DELETE FROM mcp_usage_days WHERE true;` to `deploy/ansible/itgraph/files/neutralise.sql`.
- Add matching zero-row checks to `deploy/ansible/itgraph/files/readback.sql` (and rely on the existing test that removes each `neutralise.sql` statement in turn and verifies `readback.sql` fails).

### 8. Copy and legal updates ship with the change
- The first decision kept the texts after the rollout, so that nothing advertised MCP before it existed. **By the operator's decision of 2026-12-26 they are written with the change instead**, once the server had passed the throwaway cluster of `make test-e2e`: `ℹ️ О боте`, the Terms of Use and the Privacy Policy name the subscriber's MCP access, the hashed tokens and the daily counters. The pages are published from `docs/` on `master`, so they describe MCP once that is pushed, before the release is deployed; the bot's text reaches users with the release itself. BotFather `Description`/`About` the operator sets by hand.

## Risks / Trade-offs

- **CPU/RAM pressure from brute-force vector scans (~1.09M rows / ~1.07 GB per call)** → Separate pod from `itgraph-bot`, `MCP_MAX_CONCURRENT_VECTOR=2` (tunable to `1`), `OPENBLAS_NUM_THREADS=1`, fast `mode="keyword"` GIN path, and real latency/RSS benchmarking in the test environment before production rollout. If scan time exceeds acceptable latency as the corpus grows, approximate indexing (`pgvector` / HNSW) can be evaluated later as a separate change.
- **Account sharing (one subscriber handing a token to a team)** → Single active token per subscriber + 3-bucket daily quotas + burst limits bound blast radius and CPU cost; monitoring `itgraph_mcp_calls_today` / `itgraph_mcp_quota_refusals_today` shows whether limits need tuning.
- **Traefik/MCP Streamable HTTP buffering or idle timeouts** → Configure stateless Streamable HTTP responses (no long-lived SSE requirement when returning direct JSON responses) and verify end-to-end through Traefik in test env before production (including `kilo.jsonc`, Cursor, and Claude Code).
- **Duplicate `bot_subscribers` / `mcp_tokens` exposure** → Column-level `SELECT` grants on `bot_subscribers`, `tg_channels`, `yt_channels`, and `mcp_tokens` enforce the boundary in PostgreSQL itself, not only in Python.
- **Gitleaks false positives in tests** → Spell fake tokens in words (e.g. `itg_fake-test-token-one`), never plausible-looking hex/random strings; synthetic subscriber IDs only.

## Migration Plan

1. Merge code + Alembic migration + Ansible role updates + the launch copy (`ℹ️ О боте`, Terms, Privacy Policy) to `master` (all verified with `make validate`).
2. Add `itgraph_mcp_postgres_password` and test-env vars to test inventory; deploy pinned tag to the **test environment** first (restored copy: verify `neutralise.sql`/`readback.sql` wipe `mcp_tokens` and `mcp_usage_days`, verify `itgraph-mcp` serves `/healthz` and `/mcp` internally, measure real `hybrid` scan latency/RSS, test all 10 tools and `itgraph_mcp` grant denials).
3. Add Grafana panels for `itgraph-mcp` and the `itgraph_mcp_*` series to the infrastructure repository's «itgraph» dashboard. Pod health is the shared workload alerts', which cover the new Deployment with no rule of its own, and no alert reads an `itgraph_mcp_*` series until usage data exists (the operator's decision of 2026-12-26): the counters are on the dashboard to show whether limits need tuning.
4. Before promoting, the operator sets the bot's BotFather `Description`/`About` by hand, then promotes the pinned release to production with `itgraph_mcp_public_host` and `itgraph_mcp_public_path` configured (check `--check --diff` for Let's Encrypt / Ingress / Middleware); verify with real clients (Cursor, Claude Code, Kilo Code, `curl`).
5. **Rollback**: revert the pinned release (and unset `itgraph_mcp_public_host` to drop the Ingress). Downgrading the schema is only run on a scratch `*_test` database per `AGENTS.md`; on production, leaving `mcp_tokens`/`mcp_usage_days` unused is safe and non-destructive.
