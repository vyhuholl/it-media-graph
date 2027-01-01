# mcp-server Specification

## Purpose

Subscriber-only remote Streamable HTTP MCP server exposing curated, read-only IT-media intelligence over public `seed` data so AI editors and custom agents can query the corpus under strict subscription, privacy, and quota enforcement.

## Requirements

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

Every tool SHALL expose only public `seed` data: Telegram channels with `status = 'seed'`, `kind IS DISTINCT FROM 'vacancies'`, and `username IS NOT NULL` (posts `>= 10` trimmed chars in search/similarity), and YouTube channels with `status = 'seed'`. Tools MUST NOT expose `discovered_via`, `reject_*`, `kind_note`, `decision_note`, unconfirmed affiliation pairs, raw payloads, `bot_*`/`yt_quota_*`, or personal data.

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

### Requirement: Read-Only Tool Surface

The server SHALL expose exactly ten read-only MCP tools with strict per-call bounds and no write actions: `search_content`, `get_item`, `get_video_transcript`, `get_top_comments`, `find_similar`, `get_outliers`, `get_radar_gaps`, `get_weekly_top`, `get_channel`, and `search_channels`.

#### Scenario: Limit above maximum is refused

- **WHEN** a client calls `search_content` with `limit=100` or `get_video_transcript` with `max_chars=50000`
- **THEN** the tool returns a validation error without executing the query or spending quota

### Requirement: Tool Schemas Declare What They Accept

Each tool's input schema SHALL declare the values of its enumerated arguments (`source`, `lang`, `mode`, `kind`, `signal`) and the bounds of its counted ones, so a client reads the valid call from `tools/list` and the schema refuses an invalid one before any quota is spent.

#### Scenario: Value outside an enumeration is refused

- **WHEN** a client calls `get_outliers` with `source="youtube"` or `search_content` with `kind="tg"`
- **THEN** the tool returns a validation error naming the valid values and spends no quota

### Requirement: Kind And Signal Name What They Filter

`kind` SHALL be a channel's kind (the kinds of both platforms, vacancy feeds excluded) and `signal` an alert's signal, as the tool descriptions say. A value that is neither SHALL be refused as a validation error, never answered with an empty list.

#### Scenario: A platform passed as kind is refused

- **WHEN** a client calls `search_content` or `get_outliers` with `kind="tg"` or `kind="post"`
- **THEN** the tool refuses the call, says that `kind` is the channel's type, and names the platform argument as `source`

### Requirement: Content Search Tool

`search_content` SHALL search public posts and videos (titles/descriptions, summaries, Russian summary texts, and subtitle chunks with timestamps) via `mode` (`hybrid` default or `keyword` full-text only), `source`, `lang`, mutually exclusive `days` or `since`/`until`, `kind`, `channel`, and `limit` (default 10, max 25). Single-word queries of `>= 2` alphanumeric characters SHALL be accepted; impossible ranges SHALL fail before work.

#### Scenario: Keyword mode runs without loading the embedding model

- **GIVEN** an authenticated subscriber with zero `vector` quota left
- **WHEN** the client calls `search_content` with `mode="keyword"` and a single specific term like `"leidenalg"`
- **THEN** matching public posts and videos are returned from text-search indexes and one `read` unit is spent (not `vector`)

#### Scenario: Keyword ties go to the newer item

- **GIVEN** two posts matching the same word of the query, one older than the other
- **WHEN** `search_content` runs in keyword mode
- **THEN** both carry the same score, the newer stands first, and each hit names in `matched_words` the words it matched

#### Scenario: Hybrid hits are ranked, not sorted by score

- **WHEN** `search_content` runs in hybrid mode
- **THEN** items stand by meaning and words together, so a hit that also matched a query word may stand above a semantically closer one; `score` is the similarity of the best matching text and need not decrease down the list, and `match_source` says why each item ranked

#### Scenario: Invalid date range is refused before ranking

- **WHEN** a client calls `search_content` with both `days` and `since`, or with `until < since`
- **THEN** the tool returns a clear validation error and spends no quota

### Requirement: Search Hits Carry Their Metrics

Every `search_content` and `find_similar` hit SHALL carry its latest stored reading under the keys `get_item` gives it, and `null` where none was read. A YouTube hit SHALL also carry the video's `duration`, so a match on one fragment of a long video is read as one.

#### Scenario: A hit shows its engagement without a second call

- **GIVEN** a post with a stored reading and one never read
- **WHEN** `search_content` lists both
- **THEN** the first carries its latest counts with `observed_at` and the second `metrics: null`

#### Scenario: A video hit says how long the video is

- **WHEN** `search_content` returns a YouTube video
- **THEN** the hit carries the video's `duration` beside its `at_sec`, where the match is a fragment of its subtitles

### Requirement: Item Lookup And Telegram Spread Tool

`get_item` SHALL return a public post or video by `ref` (URL or platform + id): full text (TG) or description plus stored `yt_video_summaries` (`text`, `text_ru`) (YT), latest metric summary, channel baseline reference where available, and its alerts. For TG posts it SHALL embed a compact `spread` of distinct unaffiliated public families carrying the post.

#### Scenario: Get item embeds spread for Telegram posts

- **GIVEN** a public `seed` Telegram post forwarded/mentioned by two channels of the same external family, one unrelated channel, and one channel of the post's own family
- **WHEN** the client calls `get_item` for that post
- **THEN** the response includes the post's text, metrics, and a compact `spread` listing two unaffiliated families (excluding the post's own family)

### Requirement: An Alert Looks The Same Wherever It Appears

Wherever a tool shows an alert — `get_item`'s `alerts`, `get_outliers`' items, `get_channel`'s `recent_outliers` — it SHALL carry the same keys (`signal`, `band`, `z_score`, `observed`, `expected`, `raised_at`), each filled or `null`, never absent. `get_item` SHALL list every alert raised for the item that is not folded into another's, newest first.

#### Scenario: An item with two alerts lists both

- **GIVEN** a video that raised a comment spike and then a views spike
- **WHEN** the client calls `get_item` for it
- **THEN** `alerts` holds both, newest first, and the channel's `recent_outliers` shows the same alerts under the same keys

#### Scenario: An alert's count is read from where it was recorded

- **GIVEN** a YouTube views spike with its scored reading stored, and a Telegram views spike
- **WHEN** the alerts are shown
- **THEN** the first carries `observed` from that reading and its stored `expected`, and the second `null` for both — never an absent key

### Requirement: An Item Carries Its Weekly Entry

Where an item is on a stored weekly list, `get_item` SHALL carry that entry as `weekly` — the week, its rank, the metric, the score and the count and expectation it was scored against, with the reading's moment — apart from the alerts, and `null` where it is on none.

#### Scenario: A post's weekly entry stands beside its alert

- **GIVEN** a post alerted in a week and ranked on that week's list, and a post on no list
- **WHEN** the client calls `get_item` for each
- **THEN** the first carries the entry with its `observed` and `expected` beside the alert, and the second `weekly: null`

### Requirement: Transcript Slicing And Top Comments Tools

`get_video_transcript` SHALL return stored subtitle segments for a public YT video ordered by time, filtered by optional `start_sec`/`end_sec` and capped at `max_chars` (default 12,000, max 16,000), with `has_more` and `next_start_sec` when truncated. `get_top_comments` SHALL return top comments for a public item under `top-comments` rules (max 50), omitting author names, avatars, URLs, and IDs.

#### Scenario: Long transcript is sliced safely

- **GIVEN** a YouTube video whose stored subtitle track exceeds 100,000 characters
- **WHEN** the client calls `get_video_transcript` without specifying `end_sec`
- **THEN** at most 12,000 characters (or `max_chars` up to 16,000) are returned along with `has_more: true` and `next_start_sec`

### Requirement: Similarity, Outliers, Radar, And Weekly Tools

`find_similar` SHALL rank public items by a stored item's vector (no model run, self excluded, `source`/`lang`/`days`, max 25). `get_outliers` SHALL return alert heads (`folded_into IS NULL`) with `observed`, `expected`, `z_score`, and `band` (`source`/`lang`/`days`/`kind`/`signal`, max 25). `get_radar_gaps` SHALL return `passed` `yt_radar_candidates` with summaries (`days`, max 25). `get_weekly_top` SHALL return ended-week entries (default latest, max 25).

#### Scenario: Radar gaps returns only passed verdicts

- **GIVEN** radar candidates with verdicts `passed` and `covered`
- **WHEN** the client calls `get_radar_gaps`
- **THEN** only `passed` candidates are returned

#### Scenario: A weekly entry is the measurement get_item gives it

- **WHEN** `get_weekly_top` lists an item
- **THEN** its entry carries the same weekly measurement `get_item` gives the item — `z_score`, `observed`, `expected`, `scored_at` — and the description says it is not an alert's z-score, which was measured at another reading

#### Scenario: A list's size is known before it is met

- **WHEN** a client reads `get_weekly_top`'s description
- **THEN** it says how many entries a week's list holds on each platform as configured, so a larger `limit` is not mistaken for a longer list

### Requirement: Channel Profile And Discovery Tools

`get_channel` SHALL return a public `seed` channel profile (`@username`, numeric id, YT channel id, or URL): `kind`, `lang`, latest baseline medians, confirmed `channel_families` members, recent outlier heads, and for TG the top 5 incoming and outgoing public `seed` citation partners. `search_channels` SHALL search public `seed` channels by `query`, `source`, `lang`, `kind`, and `has_family` (max 25).

#### Scenario: Channel profile shows confirmed family and public citations

- **GIVEN** a public `seed` Telegram channel in a confirmed cross-platform family with public `seed` citations
- **WHEN** the client calls `get_channel`
- **THEN** the response returns its baseline medians, confirmed family members, recent outlier heads, and up to 5 incoming and 5 outgoing citation partners

### Requirement: Channel Search Cuts No Platform First And Says When Cut

`search_channels` SHALL interleave the two platforms' matches rather than list one platform's before the other's, and SHALL answer `truncated: true` when more channels matched than it returned.

#### Scenario: A small limit shows both platforms

- **GIVEN** more matching channels than `limit` on Telegram, and one on YouTube
- **WHEN** the client calls `search_channels` with `source="all"` and `limit=2`
- **THEN** the answer holds one channel of each platform and `truncated` is `true`

### Requirement: Response Envelope Includes Quota And Follow-Up Hints

Every successful tool call SHALL return structured output containing the tool's `data`, a `quota` summary (`bucket`, `used`, `limit`, `resets_at` at `00:00` MSK), and a concise `recommended_chain` list suggesting logical follow-up tool calls with relevant pre-filled identifiers (for example `get_item`, `get_top_comments`, `get_video_transcript`, `find_similar`, or `get_channel`).

#### Scenario: Search response guides follow-up calls and shows quota

- **WHEN** `search_content` returns matching Telegram posts and YouTube videos
- **THEN** the response includes `quota` for the spent bucket (`vector` or `read`) and `recommended_chain` entries referencing returned item or channel identifiers

### Requirement: A Suggested Call Stands As Written

Every `recommended_chain` entry SHALL be a call that stands as written, with each required argument filled: an entry a client cannot send as it stands is not suggested.

#### Scenario: A channel suggests no search without a query

- **WHEN** `get_channel` returns its `recommended_chain`
- **THEN** no entry calls `search_content`, whose `query` a channel cannot supply, and the latest alert's `get_item` is suggested where there is one

### Requirement: Three-Bucket Daily Quotas

The server SHALL enforce configurable daily quotas per subscriber resetting at `00:00` MSK in `mcp_usage_days`: `vector` (50/day: `search_content(mode="hybrid")`, `find_similar`), `transcript` (60/day: `get_video_transcript`), and `read` (300/day: `search_content(mode="keyword")` and the remaining 7 tools). Refusals SHALL name bucket, `used`/`limit`, reset time, and cheaper alternatives.

#### Scenario: Daily quota survives restart

- **GIVEN** a subscriber who has consumed 50 of 50 `vector` units on the current MSK day
- **WHEN** `itgraph-mcp` restarts and the subscriber calls `search_content(mode="hybrid")` again the same MSK day
- **THEN** the call is refused naming `vector` (`50/50`), the `00:00` MSK reset time, and suggesting `mode="keyword"` or `get_outliers`

#### Scenario: Concurrent spend at the limit allows only one call

- **GIVEN** a subscriber at `49/50` `vector` units
- **WHEN** two `find_similar` calls arrive concurrently
- **THEN** exactly one succeeds (`50/50`) and the other is refused as quota exhausted

#### Scenario: Quota resets at midnight Moscow time

- **GIVEN** a subscriber at `50/50` `vector` units at 23:59 MSK
- **WHEN** they call `search_content(mode="hybrid")` at 00:01 MSK the next day
- **THEN** the call succeeds with `used: 1` for the new MSK day

### Requirement: Burst Limits, Concurrency Cap, And Non-Spending Errors

The server SHALL enforce configurable per-subscriber burst limits (default 20 calls/min total, 6 `vector`/min) and a global vector-scan concurrency cap (default 2 parallel scans). Validation errors, unknown items, burst refusals, and concurrency `busy` responses SHALL NOT spend daily quota.

#### Scenario: Validation error, missing item, and burst refusal spend nothing

- **GIVEN** a subscriber at `0/300` `read` units and `0/50` `vector` units
- **WHEN** they submit an invalid `ref`, request a nonexistent video, or exceed the per-minute burst limit
- **THEN** their daily `read` and `vector` counters remain `0`

#### Scenario: Vector concurrency cap rejects excess scans fast

- **GIVEN** the maximum number of concurrent vector scans already running
- **WHEN** another `search_content(mode="hybrid")` call arrives and does not acquire a slot within the short wait
- **THEN** it returns a `busy` error whose retry guidance says how long a search by meaning has taken, once one has finished, and spends no `vector` quota

### Requirement: Limits Are Read Before They Are Met

Each tool's description SHALL state the bucket a call spends and the limits as configured, and every envelope's `quota` SHALL carry the rolling-minute counters beside the day's.

#### Scenario: A response shows the rolling minute

- **WHEN** a call succeeds
- **THEN** its `quota` carries `minute` with the calls made in the rolling minute, the searches by meaning among them, and the per-minute limits

### Requirement: No Query Text Or Raw Token Is Stored

Neither `mcp_tokens`, `mcp_usage_days`, nor server logs SHALL store raw Bearer tokens or query text. `mcp_tokens` SHALL store only the token hash, subscriber key, creation/last-used/revocation timestamps, and no `chat_id` or `@username`.

#### Scenario: Search leaves no query text or token in Postgres

- **WHEN** a subscriber runs `search_content` with a distinctive phrase
- **THEN** `mcp_usage_days` contains only aggregate counters for that subscriber and MSK day, and no MCP table or log line holds the phrase or raw Bearer token

### Requirement: Bot MCP Menu And Setup Instructions

Active subscribers in private chats SHALL open MCP management via `🤖 MCP`. The screen SHALL show token status (none vs active with creation/last-used timestamps), a short universal connection instruction (endpoint URL and `Authorization: Bearer` header placeholder, without per-client config snippets or a daily usage block), copyable example prompts, and `🔑 Выдать токен` or `🔄 Сменить токен`. Copy SHALL follow `AGENTS.md` `### Bot texts` rules.

#### Scenario: Non-subscriber cannot access MCP callbacks

- **GIVEN** a private chat without an active subscription
- **WHEN** it sends `🤖 MCP` or triggers an MCP issue/rotate callback
- **THEN** no token is created or rotated, and no MCP endpoint credential is returned

### Requirement: One-Time Token Display And Immediate Rotation

Issuing or rotating a token in `🤖 MCP` SHALL immediately revoke any previous token for that subscriber and display the new raw token once with a warning that it will not be shown again. Re-opening `🤖 MCP` MUST show a placeholder, never the raw token.

#### Scenario: Active subscriber issues first token

- **GIVEN** an active subscriber with no MCP token
- **WHEN** they press `🤖 MCP` and then `🔑 Выдать токен`
- **THEN** a single active token hash is stored in `mcp_tokens`, the raw token is shown once in the chat alongside the universal connection instruction (endpoint URL and `Authorization: Bearer` header placeholder), and a notice warns that it will not be shown again

#### Scenario: Rotating revokes the old token immediately

- **GIVEN** an active subscriber with an existing MCP token `old`
- **WHEN** they press `🔄 Сменить токен` and confirm
- **THEN** `old` immediately fails authentication at `/mcp` with HTTP 401 and the new token authenticates successfully

#### Scenario: Re-opening MCP menu does not reveal raw token

- **GIVEN** a subscriber who already issued a token
- **WHEN** they press `🤖 MCP` again
- **THEN** the bot shows active token status and setup instructions with a placeholder instead of the raw token, offering `🔄 Сменить токен`
