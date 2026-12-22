# Spec Delta

## Purpose

Subscriber-only remote Streamable HTTP MCP server exposing curated, read-only IT-media intelligence over public `seed` data so AI editors and custom agents can query the corpus under strict subscription, privacy, and quota enforcement.

## ADDED Requirements

### Requirement: Standalone Streamable HTTP Endpoint

The system SHALL expose an MCP server speaking Streamable HTTP at `/mcp` and a database-free liveness/readiness endpoint `GET /healthz` from a standalone process (`itgraph mcp`), separate from `itgraph-bot` and `itgraph-metrics`.

#### Scenario: Health probe does not depend on the database

- **GIVEN** `itgraph-mcp` running while PostgreSQL is unreachable
- **WHEN** a client sends `GET /healthz`
- **THEN** the response is HTTP 200 without querying the database

#### Scenario: Bot process does not serve MCP

- **WHEN** `itgraph-bot` is running
- **THEN** it does not expose `/mcp` or run MCP tool handlers

### Requirement: Bearer Token Authentication Bound To Active Subscriptions

Every request to `/mcp` SHALL require `Authorization: Bearer <token>`. The server SHALL validate the token's hash against an unrevoked row in `mcp_tokens` and check the linked `bot_subscribers` row on every request. An active, non-expired subscription (started or unstarted) SHALL grant access; a missing, malformed, unknown, or revoked token SHALL receive HTTP 401; a valid token whose subscription is revoked or expired SHALL receive HTTP 403.

#### Scenario: Active subscriber token succeeds

- **GIVEN** an unrevoked token linked to an active, non-expired subscriber (started or unstarted)
- **WHEN** the client sends a Streamable HTTP MCP request with that Bearer token
- **THEN** the request is authenticated and handled

#### Scenario: Missing or unknown token is refused

- **WHEN** a client calls `/mcp` without an `Authorization` header, with a non-Bearer scheme, or with an unknown/revoked token
- **THEN** the server responds with HTTP 401 before executing any tool

#### Scenario: Revoked or expired subscription is refused immediately

- **GIVEN** a previously issued, unrevoked token whose subscriber row has since been revoked or reached `expires_at <= now`
- **WHEN** the client calls `/mcp` with that token
- **THEN** the server responds with HTTP 403 before executing any tool

### Requirement: Public Seed-Only Visibility And Privacy

Every MCP tool SHALL expose only public `seed` channel data and SHALL enforce the same public exclusions as bot search: Telegram channels with `status = 'seed'`, `kind IS DISTINCT FROM 'vacancies'`, and `username IS NOT NULL` (and posts with at least 10 trimmed characters in search and similarity ranking); YouTube channels with `status = 'seed'`. Tools MUST NOT expose `discovered_via`, `reject_reason`, `reject_note`, `kind_note`, `decision_note`, unconfirmed affiliation candidates (`decision != 'confirmed'`), raw payloads, `bot_*` or `yt_quota_*` data, or personal data.

#### Scenario: Non-seed, vacancy, and username-less Telegram channels are excluded

- **GIVEN** matching posts, alerts, citations, and profiles across `rejected`, `candidate`, `vacancies`, username-less `seed`, and public non-vacancy `seed` Telegram channels
- **WHEN** any MCP tool runs
- **THEN** only public non-vacancy `seed` Telegram data is returned

#### Scenario: Unconfirmed family pairs and curation notes are excluded

- **GIVEN** a channel with `kind_note`, `reject_note`, `discovered_via`, and an unconfirmed affiliation pair carrying `decision_note`
- **WHEN** `get_channel` or `search_channels` returns that channel
- **THEN** only confirmed family members appear, and none of the curation/provenance fields or notes are present

#### Scenario: Caption-only posts are excluded from search and similarity

- **GIVEN** a public `seed` Telegram post shorter than 10 trimmed characters whose vector ranks closest
- **WHEN** `search_content` or `find_similar` runs
- **THEN** that post is omitted and the next eligible item takes its place

### Requirement: Ten Curated Read-Only Tools

The server SHALL expose exactly ten read-only MCP tools with strict per-call bounds and no write actions:

1. `search_content` — searches public posts and videos (titles/descriptions, summaries, Russian summary texts, and subtitle chunks with timestamps). Supports `mode` (`hybrid` default: meaning + words, or `keyword`: PostgreSQL full-text only), `source` (`tg`, `yt`, `all`), `lang` (`ru`, `en`, `all`), `days` or `since`/`until` (mutually exclusive; impossible ranges refused before work), `kind`, `channel`, and `limit` (default 10, max 25). Accepts single-word queries of at least 2 alphanumeric characters. Returns compact snippets and item references.
2. `get_item` — returns a single public post or video by `ref` (URL or platform + id): full text (TG) or description plus stored `yt_video_summaries` (`text`, `text_ru` where present) (YT), latest metric summary, channel baseline reference where available, outlier alert details if alerted, and for TG posts a compact `spread` listing distinct unaffiliated public families carrying the post (excluding its own family).
3. `get_video_transcript` — returns stored subtitle segments for a public YT video ordered by time, filtered by optional `start_sec` / `end_sec`, capped by `max_chars` (default 12,000, max 16,000), returning `next_start_sec` and `has_more` when truncated.
4. `get_top_comments` — returns top comments for a public post or video using the `top-comments` ordering and count rules, capped by `limit` (max 50), with no author names, avatars, URLs, or IDs (marking YT video-author replies with a boolean only).
5. `find_similar` — ranks public posts and videos against a stored item's embedding vector (without running the embedding model), excluding the item itself, supporting `source`, `lang`, `days`, and `limit` (default 10, max 25).
6. `get_outliers` — returns alert heads (`folded_into IS NULL`) from `tg_alerts` and `yt_alerts` for public `seed` items, supporting `source`, `lang`, `days`, `kind`, `signal`, and `limit` (default 10, max 25), including `observed`, `expected`, `value`, `band`, and publication moment.
7. `get_radar_gaps` — returns `yt_radar_candidates` with `verdict = 'passed'` for public `seed` videos, supporting `days` and `limit` (default 10, max 25), with stored summaries (`text`, `text_ru` where present) and alert context.
8. `get_weekly_top` — returns entries from stored weekly lists (`tg_weekly_*`, `yt_weekly_*`) filtered to public `seed` items, supporting `source`, `lang`, optional `week` (Monday date of an ended week; defaults to latest ended week), and `limit` (default 10, max 25).
9. `get_channel` — returns a public `seed` channel profile by `@username`, numeric id, YouTube channel id, or channel URL: `kind`, `lang`, latest baseline medians, confirmed cross-platform family (`channel_families`), recent outlier heads, and for TG the top 5 incoming and top 5 outgoing public `seed` citation partners.
10. `search_channels` — finds public `seed` channels by optional `query` (title/username/handle), `source`, `lang`, `kind`, optional `has_family`, and `limit` (default 10, max 25).

#### Scenario: Keyword mode runs without loading the embedding model

- **GIVEN** an authenticated subscriber with zero `vector` quota left
- **WHEN** the client calls `search_content` with `mode="keyword"` and a single specific term like `"leidenalg"`
- **THEN** matching public posts and videos are returned from text-search indexes and one `read` unit is spent (not `vector`)

#### Scenario: Invalid date range is refused before ranking

- **WHEN** a client calls `search_content` with both `days` and `since`, or with `until < since`
- **THEN** the tool returns a clear validation error and spends no quota

#### Scenario: Long transcript is sliced safely

- **GIVEN** a YouTube video whose stored subtitle track exceeds 100,000 characters
- **WHEN** the client calls `get_video_transcript` without specifying `end_sec`
- **THEN** at most 12,000 characters (or `max_chars` up to 16,000) are returned along with `has_more: true` and `next_start_sec`

#### Scenario: Get item embeds spread for Telegram posts

- **GIVEN** a public `seed` Telegram post forwarded/mentioned by two channels of the same external family, one unrelated channel, and one channel of the post's own family
- **WHEN** the client calls `get_item` for that post
- **THEN** the response includes the post's text, metrics, and a compact `spread` listing two unaffiliated families (excluding the post's own family)

#### Scenario: Radar gaps returns only passed verdicts

- **GIVEN** radar candidates with verdicts `passed` and `covered`
- **WHEN** the client calls `get_radar_gaps`
- **THEN** only `passed` candidates are returned

#### Scenario: Limit above maximum is refused

- **WHEN** a client calls `search_content` with `limit=100` or `get_video_transcript` with `max_chars=50000`
- **THEN** the tool returns a validation error without executing the query or spending quota

### Requirement: Response Envelope Includes Quota And Follow-Up Hints

Every successful tool call SHALL return structured output containing the tool's `data`, a `quota` summary (`bucket`, `used`, `limit`, `resets_at` at `00:00` MSK), and a concise `recommended_chain` list suggesting logical follow-up tool calls with relevant pre-filled identifiers (for example `get_item`, `get_top_comments`, `get_video_transcript`, `find_similar`, or `get_channel`).

#### Scenario: Search response guides follow-up calls and shows quota

- **WHEN** `search_content` returns matching Telegram posts and YouTube videos
- **THEN** the response includes `quota` for the spent bucket (`vector` or `read`) and `recommended_chain` entries referencing returned item or channel identifiers

### Requirement: Three-Bucket Daily Quotas, Burst Limits, And Concurrency Cap

The server SHALL enforce configurable per-subscriber daily quotas resetting at `00:00` MSK and persisted across restarts in `mcp_usage_days`:
- `vector` (default 50/day): `search_content(mode="hybrid")`, `find_similar`
- `transcript` (default 60 slices/day): `get_video_transcript`
- `read` (default 300/day): `search_content(mode="keyword")`, `get_item`, `get_top_comments`, `get_outliers`, `get_radar_gaps`, `get_weekly_top`, `get_channel`, `search_channels`

The server SHALL also enforce configurable per-subscriber burst limits (default 20 calls/min total, 6 `vector`/min) and a global vector-scan concurrency cap (default 2 parallel scans). Quota refusal messages SHALL name the bucket, `used`/`limit`, the `00:00` MSK reset time, and cheaper alternative tools. Validation errors, unknown items, burst refusals, and concurrency `busy` responses SHALL NOT spend daily quota.

#### Scenario: Daily quota survives restart

- **GIVEN** a subscriber who has consumed 50 of 50 `vector` units on the current MSK day
- **WHEN** `itgraph-mcp` restarts and the subscriber calls `search_content(mode="hybrid")` again the same MSK day
- **THEN** the call is refused naming `vector` (`50/50`), the `00:00` MSK reset time, and suggesting `mode="keyword"` or `get_outliers`

#### Scenario: Concurrent spend at the limit allows only one call

- **GIVEN** a subscriber at `49/50` `vector` units
- **WHEN** two `find_similar` calls arrive concurrently
- **THEN** exactly one succeeds (`50/50`) and the other is refused as quota exhausted

#### Scenario: Validation error, missing item, and burst refusal spend nothing

- **GIVEN** a subscriber at `0/300` `read` units and `0/50` `vector` units
- **WHEN** they submit an invalid `ref`, request a nonexistent video, or exceed the per-minute burst limit
- **THEN** their daily `read` and `vector` counters remain `0`

#### Scenario: Vector concurrency cap rejects excess scans fast

- **GIVEN** the maximum number of concurrent vector scans already running
- **WHEN** another `search_content(mode="hybrid")` call arrives and does not acquire a slot within the short wait
- **THEN** it returns a `busy` error with retry guidance and spends no `vector` quota

#### Scenario: Quota resets at midnight Moscow time

- **GIVEN** a subscriber at `50/50` `vector` units at 23:59 MSK
- **WHEN** they call `search_content(mode="hybrid")` at 00:01 MSK the next day
- **THEN** the call succeeds with `used: 1` for the new MSK day

### Requirement: No Query Text Or Raw Token Is Stored

Neither `mcp_tokens`, `mcp_usage_days`, nor server logs SHALL store raw Bearer tokens or query text. `mcp_tokens` SHALL store only the token hash, subscriber key, creation/last-used/revocation timestamps, and no `chat_id` or `@username`.

#### Scenario: Search leaves no query text or token in Postgres

- **WHEN** a subscriber runs `search_content` with a distinctive phrase
- **THEN** `mcp_usage_days` contains only aggregate counters for that subscriber and MSK day, and no MCP table or log line holds the phrase or raw Bearer token

### Requirement: Bot Issues, Displays Once, And Rotates Personal Tokens

Active subscribers in private chats SHALL access MCP management via `🤖 MCP` in the default reply keyboard. The screen SHALL show token status (none vs active with creation/last-used timestamps), concise setup snippets for Cursor, Claude Code, Kilo Code (using `{env:...}` for the token), and `curl`, plus `🔑 Выдать токен` (when no active token exists) or `🔄 Сменить токен` (when one exists). Generating or rotating a token SHALL immediately revoke any previous token for that subscriber and display the new raw token once. All external-facing Russian text and buttons SHALL follow `AGENTS.md` `### Bot texts` rules (informal `ты`, no internal jargon, buttons 1–3 words with leading emoji and no trailing punctuation).

#### Scenario: Active subscriber issues first token

- **GIVEN** an active subscriber with no MCP token
- **WHEN** they press `🤖 MCP` and then `🔑 Выдать токен`
- **THEN** a single active token hash is stored in `mcp_tokens`, the raw token is shown once in the chat alongside ready-to-paste setup snippets for Cursor, Claude Code, Kilo Code, and `curl`, and a notice warns that it will not be shown again

#### Scenario: Rotating revokes the old token immediately

- **GIVEN** an active subscriber with an existing MCP token `old`
- **WHEN** they press `🔄 Сменить токен` and confirm
- **THEN** `old` immediately fails authentication at `/mcp` with HTTP 401 and the new token authenticates successfully

#### Scenario: Re-opening MCP menu does not reveal raw token

- **GIVEN** a subscriber who already issued a token
- **WHEN** they press `🤖 MCP` again
- **THEN** the bot shows active token status and setup instructions with a placeholder instead of the raw token, offering `🔄 Сменить токен`

#### Scenario: Non-subscriber cannot access MCP callbacks

- **GIVEN** a private chat without an active subscription
- **WHEN** it sends `🤖 MCP` or triggers an MCP issue/rotate callback
- **THEN** no token is created or rotated, and no MCP endpoint credential is returned
