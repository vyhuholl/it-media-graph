# collection-monitoring Specification

## Purpose
What the project tells the shared monitoring: which series it serves, where they come from, on which port, who may read them, and that they carry nothing YouTube said. The alerts and the dashboard built on them belong to the infrastructure repository.

## Requirements

### Requirement: The Series Are Served By A Process Of Their Own

The system SHALL serve its series from one read-only process at `GET /metrics` on port 9090, in Prometheus's text format. That port SHALL serve no other path or method. A scrape SHALL change nothing and make no request to Telegram, YouTube or B2. The collector SHALL open no listening port; the bot SHALL listen only on port 8080 (for `GET /healthz` and, when configured, `POST /webhook`), SHALL NOT serve Prometheus metrics, and SHALL NOT listen on port 9090.

#### Scenario: A scrape

- **GIVEN** the exporter running against a database with rows in every table it reads
- **WHEN** a client sends `GET /metrics` to port 9090
- **THEN** the response is 200 with Prometheus's text content type, and declares each series with its type
- **AND** no row in the database has changed

#### Scenario: Another path or method

- **WHEN** a client sends `GET /` or `POST /metrics` to port 9090
- **THEN** the response is 404 or 405, and no query is made

#### Scenario: The database does not answer

- **GIVEN** a database that refuses connections
- **WHEN** a client scrapes
- **THEN** the response is 503, so that the shared alert on a source of metrics down fires
- **AND** the process keeps running

#### Scenario: Nothing else listens

- **WHEN** the collector and the bot are running
- **THEN** the collector has no listening socket
- **AND** the bot does not open port 9090 or serve `/metrics`, listening on port 8080 alone for `/healthz` and optional `/webhook`

### Requirement: The Series Come From What Is Already Recorded

Every series SHALL be worked out at scrape time from durable state in the database or from settings, not from counters inside another process, so that a stopped or stuck collector is measured the same as a working one. A series SHALL NOT need a sequential scan of `tg_raw_messages` or `tg_message_metrics`.

#### Scenario: A collector that stopped

- **GIVEN** a collector that last polled two hours ago, outside quiet hours
- **WHEN** a client scrapes
- **THEN** `itgraph_telegram_last_poll_timestamp_seconds` is that moment
- **AND** `itgraph_telegram_quiet_hours` is 0

#### Scenario: The quota day's passes by outcome

- **GIVEN** four passes that completed, one that stopped on a spent pool and one that failed in this quota day, and a pass that stopped on a spent pool in the quota day before
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_watch_passes` is 4 for `outcome="complete"`, 1 for `outcome="pool_spent"` and 1 for `outcome="failed"`, and 0 for `outcome="exhausted"`

#### Scenario: The passes that put work off

- **GIVEN** three passes of this quota day that each deferred a daily check or a reading of a video older than a week, among others that deferred nothing, and two such passes in the quota day before
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_watch_deferred_passes` is 3

#### Scenario: The series that are served

- **WHEN** a client scrapes
- **THEN** the body declares each of these

| Series | Type | From |
|---|---|---|
| `itgraph_telegram_last_poll_timestamp_seconds` | gauge | the newest poll recorded |
| `itgraph_telegram_oldest_overdue_seconds` | gauge | the poll queue's oldest due channel, 0 when none |
| `itgraph_telegram_failing_channels` | gauge | channels whose last poll failed |
| `itgraph_telegram_quiet_hours` | gauge | 1 inside the collector's quiet hours, else 0 |
| `itgraph_telegram_last_flood_timestamp_seconds` | gauge | the newest rate limit recorded, 0 when none |
| `itgraph_youtube_quota_spent_units{pool}` | gauge | this quota day's ledger |
| `itgraph_youtube_quota_cap_units{pool}` | gauge | the pool's cap |
| `itgraph_youtube_quota_exhausted{bucket}` | gauge | 1 when this quota day was declared over for that bucket |
| `itgraph_youtube_watch_passes{outcome}` | gauge | passes that started in this quota day, by outcome — `complete`, `pool_spent`, `exhausted`, `failed` — 0 for an outcome with none |
| `itgraph_youtube_watch_deferred_passes` | gauge | passes that started in this quota day and deferred a daily check or a reading of a video older than a week |
| `itgraph_youtube_last_complete_pass_timestamp_seconds` | gauge | the newest poll pass that completed, 0 when none |
| `itgraph_youtube_last_complete_refresh_timestamp_seconds` | gauge | when the newest refresh that completed ended, 0 when none |
| `itgraph_youtube_oldest_payload_age_seconds{kind}` | gauge | how long ago the oldest stored channel payload was read, `kind="channel"` only; absent when there is none |
| `itgraph_youtube_rising_lookups_timestamp_seconds` | gauge | when the newest scheduled lookup pass ended, 0 when none |
| `itgraph_youtube_subtitles_last_run_timestamp_seconds{outcome}` | gauge | when the newest subtitles run that ended with that outcome — `complete`, `halted` or `failed` — ended, 0 when none |
| `itgraph_youtube_subtitles_halted` | gauge | 1 while the newest ended subtitles run stopped — on a bot check, or on refusals from three channels in a row — and has not been resumed, else 0 |
| `itgraph_youtube_summaries_last_run_timestamp_seconds{outcome}` | gauge | when the newest summaries run that ended with that outcome — `complete`, `rate_limited`, `halted` or `failed` — ended, 0 when none |
| `itgraph_youtube_summaries_halted` | gauge | 1 while the newest ended summaries run stopped — on a refused key, or on a code that names the account, its plan or its key — and has not been resumed, else 0 |
| `itgraph_alerts_oldest_undelivered_seconds{platform}` | gauge | the oldest alert of that platform's queue not delivered, held ones included, 0 when none |
| `itgraph_alerts_failing{platform}` | gauge | undelivered alerts of that platform's queue past the failure-report attempts |
| `itgraph_baselines_completed_timestamp_seconds{platform}` | gauge | that platform's newest completed baseline run, 0 when none |
| `itgraph_baselines_channels{platform,state}` | gauge | that run's channels in scope (`state="in_scope"`) and with a baseline (`state="with_baseline"`), 0 when there is no run |
| `itgraph_youtube_weekly_list_computed_timestamp_seconds{route}` | gauge | when the newest weekly list of that language was computed, 0 when none |
| `itgraph_youtube_weekly_list_delivered_timestamp_seconds{route}` | gauge | when the newest delivered weekly list of that language went out, 0 when none |
| `itgraph_telegram_weekly_list_computed_timestamp_seconds` | gauge | when Telegram's newest weekly list was computed, 0 when none |
| `itgraph_telegram_weekly_list_delivered_timestamp_seconds` | gauge | when Telegram's newest delivered weekly list went out, 0 when none |
| `itgraph_telegram_seeds_awaiting_history` | gauge | seeds in scope whose history walk is not complete |
| `itgraph_telegram_oldest_awaiting_history_seconds` | gauge | how long ago the earliest of them was marked a seed, 0 when none |
| `itgraph_telegram_resolutions_24h{command}` | gauge | resolutions recorded in the last 24 hours, per command that made them: `resolve`, `add`, `watch`; 0 for a command that made none |
| `itgraph_telegram_rising_offers_computed_timestamp_seconds` | gauge | when the newest day's selection of rising channels was computed, an empty one included; 0 when none |
| `itgraph_telegram_rising_offers_oldest_undelivered_seconds` | gauge | how long the oldest rising offer not yet delivered has waited since it was offered; 0 when none |
| `itgraph_telegram_rising_decisions_oldest_unapplied_seconds` | gauge | how long the oldest decision on a rising offer has waited to be applied since it was taken; 0 when none |
| `itgraph_youtube_rising_offers_computed_timestamp_seconds` | gauge | when the newest day's selection of YouTube's rising channels was computed, an empty one included; 0 when none |
| `itgraph_youtube_rising_offers_oldest_undelivered_seconds` | gauge | how long the oldest YouTube rising offer not yet delivered has waited since it was offered; 0 when none |
| `itgraph_youtube_rising_decisions_oldest_unapplied_seconds` | gauge | how long the oldest decision on a YouTube rising offer has waited to be applied since it was taken; 0 when none |

#### Scenario: Quiet hours

- **GIVEN** a moment inside the collector's quiet hours in Moscow time
- **WHEN** a client scrapes
- **THEN** `itgraph_telegram_quiet_hours` is 1

#### Scenario: The alert series per platform

- **GIVEN** an undelivered Telegram alert raised an hour ago and no undelivered YouTube alert
- **WHEN** a client scrapes
- **THEN** `itgraph_alerts_oldest_undelivered_seconds{platform="telegram"}` is about 3600 and `{platform="youtube"}` is 0

#### Scenario: An excluded YouTube alert

- **GIVEN** a YouTube alert closed as excluded
- **WHEN** a client scrapes
- **THEN** it counts in neither alert series

#### Scenario: Baselines that stopped being refreshed

- **GIVEN** a newest completed YouTube baseline run three days old, and a Telegram one from this morning
- **WHEN** a client scrapes
- **THEN** `itgraph_baselines_completed_timestamp_seconds{platform="youtube"}` is the moment of the three-day-old run, and `{platform="telegram"}` this morning's

#### Scenario: A run in progress

- **GIVEN** a YouTube baseline run started and not completed, after a completed one
- **WHEN** a client scrapes
- **THEN** both baseline series of YouTube describe the completed run

#### Scenario: A list computed and not sent

- **GIVEN** this week's Russian list computed and undelivered, and last week's delivered
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_weekly_list_computed_timestamp_seconds{route="ru"}` is this week's moment and `itgraph_youtube_weekly_list_delivered_timestamp_seconds{route="ru"}` last week's

#### Scenario: No list yet

- **GIVEN** no weekly list of either language
- **WHEN** a client scrapes
- **THEN** both weekly list series are 0 for `route="en"` and `route="ru"`

#### Scenario: Telegram's list computed and not sent

- **GIVEN** this week's Telegram list computed and undelivered, and last week's delivered
- **WHEN** a client scrapes
- **THEN** `itgraph_telegram_weekly_list_computed_timestamp_seconds` is this week's moment and `itgraph_telegram_weekly_list_delivered_timestamp_seconds` last week's

#### Scenario: No Telegram list yet

- **GIVEN** no Telegram weekly list
- **WHEN** a client scrapes
- **THEN** both Telegram weekly list series are 0

#### Scenario: A refresh that stopped for quota

- **GIVEN** a refresh that completed yesterday and one today that stopped for quota
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_last_complete_refresh_timestamp_seconds` is when yesterday's ended

#### Scenario: No refresh yet

- **GIVEN** no refresh recorded
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_last_complete_refresh_timestamp_seconds` is 0

#### Scenario: The lookups of the day

- **GIVEN** a scheduled lookup pass that ended at 06:00
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_rising_lookups_timestamp_seconds` is 06:00

#### Scenario: Subtitles runs by outcome

- **GIVEN** a subtitles run that completed this morning, one that failed at noon, and none that stopped on a bot check
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_subtitles_last_run_timestamp_seconds{outcome="complete"}` is this morning's and `{outcome="failed"}` noon's
- **AND** `{outcome="halted"}` is 0 and `itgraph_youtube_subtitles_halted` is 0

#### Scenario: Subtitles halted

- **GIVEN** a subtitles run that stopped on a bot check an hour ago and was not resumed, the newest to have ended
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_subtitles_last_run_timestamp_seconds{outcome="halted"}` is an hour ago
- **AND** `itgraph_youtube_subtitles_halted` is 1

#### Scenario: Subtitles halted on refusals

- **GIVEN** a subtitles run that stopped on refusals from three channels in a row an hour ago and was not resumed, the newest to have ended
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_subtitles_last_run_timestamp_seconds{outcome="halted"}` is an hour ago
- **AND** `itgraph_youtube_subtitles_halted` is 1

#### Scenario: Subtitles resumed

- **GIVEN** a subtitles run that stopped on a bot check, since resumed, and no run after it
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_subtitles_halted` is 0

#### Scenario: No subtitles run

- **GIVEN** no subtitles run recorded
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_subtitles_last_run_timestamp_seconds` is 0 for each outcome, and `itgraph_youtube_subtitles_halted` is 0

#### Scenario: Summaries runs by outcome

- **GIVEN** a summaries run that completed this morning, one that a 429 ended at noon, and none that halted
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_summaries_last_run_timestamp_seconds{outcome="complete"}` is this morning's and `{outcome="rate_limited"}` noon's
- **AND** `{outcome="halted"}` is 0 and `itgraph_youtube_summaries_halted` is 0

#### Scenario: Summaries halted

- **GIVEN** a summaries run that stopped on a refused key an hour ago and was not resumed, the newest to have ended
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_summaries_last_run_timestamp_seconds{outcome="halted"}` is an hour ago
- **AND** `itgraph_youtube_summaries_halted` is 1

#### Scenario: Summaries resumed

- **GIVEN** a summaries run that stopped on a refused key, since resumed, and no run after it
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_summaries_halted` is 0

#### Scenario: No summaries run

- **GIVEN** no summaries run recorded
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_summaries_last_run_timestamp_seconds` is 0 for each outcome, and `itgraph_youtube_summaries_halted` is 0

#### Scenario: Seeds awaiting their walk

- **GIVEN** two seeds marked three hours and one hour ago, neither walked, and a seed whose walk is complete
- **WHEN** a client scrapes
- **THEN** `itgraph_telegram_seeds_awaiting_history` is 2
- **AND** `itgraph_telegram_oldest_awaiting_history_seconds` is about 10800

#### Scenario: What is out of scope does not wait

- **GIVEN** a rejected channel, a discussion chat and a seed whose walk failed permanently, none walked
- **WHEN** a client scrapes
- **THEN** both series are 0

#### Scenario: Resolutions by command

- **GIVEN** three resolutions by `resolve` and two by `watch` in the last 24 hours, and one by `add` a day and a half ago
- **WHEN** a client scrapes
- **THEN** `itgraph_telegram_resolutions_24h` is 3 for `command="resolve"`, 2 for `command="watch"` and 0 for `command="add"`

#### Scenario: The rising selection and its decisions

- **GIVEN** today's selection computed at 11:00 with nothing offered, an offer of yesterday's not delivered, and a decision taken an hour ago and not applied
- **WHEN** a client scrapes
- **THEN** `itgraph_telegram_rising_offers_computed_timestamp_seconds` is today's 11:00
- **AND** `itgraph_telegram_rising_offers_oldest_undelivered_seconds` is how long ago yesterday's selection was computed
- **AND** `itgraph_telegram_rising_decisions_oldest_unapplied_seconds` is about 3600

#### Scenario: YouTube's rising selection and its decisions

- **GIVEN** today's YouTube selection computed at 11:00 with nothing offered, an offer of yesterday's not delivered, and a decision taken an hour ago and not applied
- **WHEN** a client scrapes
- **THEN** `itgraph_youtube_rising_offers_computed_timestamp_seconds` is today's 11:00
- **AND** `itgraph_youtube_rising_offers_oldest_undelivered_seconds` is how long ago yesterday's selection was computed
- **AND** `itgraph_youtube_rising_decisions_oldest_unapplied_seconds` is about 3600

### Requirement: Metrics Carry Nothing YouTube Said

No series SHALL carry a title, handle, description, channel id, video id or statistic read from YouTube. What the exporter reads of YouTube's tables SHALL be limited to when each row was fetched, enforced by the database role it connects as.

#### Scenario: The role cannot read a title

- **GIVEN** the exporter's database role
- **WHEN** it selects `payload` from any `yt_raw_*` table
- **THEN** the database refuses with a permission error

#### Scenario: The role can write nothing

- **WHEN** the exporter's role attempts an insert, update or delete on any table
- **THEN** the database refuses

#### Scenario: A label names no channel

- **WHEN** a client scrapes
- **THEN** no label value in the body names a Telegram or YouTube channel, a video or a person

### Requirement: The Exporter Reads Only Moments And Outcomes

Enforced by its database role, the exporter SHALL read only moments and delivery state of a YouTube alert; completion time and channel counts of either platform's baseline run; moments (and for YouTube, language) of weekly lists, with nothing of entries or second wind entries; and computation, offer, delivery, decision and application times of either platform's rising selection.

#### Scenario: The role cannot read what an alert is about

- **GIVEN** the exporter's database role
- **WHEN** it selects the video, the reading or the score of a YouTube alert
- **THEN** the database refuses with a permission error

#### Scenario: The role cannot read a baseline

- **GIVEN** the exporter's database role
- **WHEN** it selects a channel's reference, a curve point or a factor of either platform
- **THEN** the database refuses with a permission error

#### Scenario: The role cannot read what a list holds

- **GIVEN** the exporter's database role
- **WHEN** it selects any column of a weekly list's entries or second wind entries of either platform, or a list's week, counts or parameters
- **THEN** the database refuses with a permission error

#### Scenario: The role cannot read what was offered or decided

- **GIVEN** the exporter's database role
- **WHEN** it selects a rising offer's channel, rank, numbers, decision, kind or reason, or a day's date
- **THEN** the database refuses with a permission error

### Requirement: The Exporter Reads Only Timing And Outcomes Of Runs

Enforced by its database role, the exporter SHALL read only when a refresh ended and how; when a resolution was made and by which command; the moments of a scheduled lookup run; and when a subtitles run or a summaries run started, ended, how it ended and when it was resumed.

#### Scenario: The role cannot read a refresh's counts

- **GIVEN** the exporter's database role
- **WHEN** it selects how many late readings a refresh found due or took, or its error
- **THEN** the database refuses with a permission error

#### Scenario: The role cannot read a subtitles run's counts

- **GIVEN** the exporter's database role
- **WHEN** it selects how many videos a subtitles run found due or read, or its requests, its bytes or its error
- **THEN** the database refuses with a permission error

#### Scenario: The role cannot read a summaries run's counts

- **GIVEN** the exporter's database role
- **WHEN** it selects how many videos a summaries run found due, summarized or refused, or its requests, its tokens, its error or the moment it waits until
- **THEN** the database refuses with a permission error

#### Scenario: The role cannot read what a resolution found

- **GIVEN** the exporter's database role
- **WHEN** it selects a resolution's kind or outcome
- **THEN** the database refuses with a permission error

#### Scenario: The role cannot read a lookup run's counts

- **GIVEN** the exporter's database role
- **WHEN** it selects a scheduled lookup run's counts or how it ended
- **THEN** the database refuses with a permission error

### Requirement: Only The Monitoring's Scraper Reads The Series

The metrics port SHALL admit only pods with the labels given as an input, in the namespace given as an input. No route and no public address SHALL lead to it.

#### Scenario: The scraper

- **GIVEN** a pod with the scraper's labels in the scraper's namespace
- **WHEN** it connects to the metrics port
- **THEN** the connection is accepted

#### Scenario: Anything else

- **WHEN** a pod without those labels, in any namespace, connects to the metrics port
- **THEN** the connection is refused or dropped

### Requirement: A Test Environment Serves The Same Series

The exporter SHALL run wherever the role runs, so that its series, its role's grants and its network policy are tried in a test environment before production, on restored data.

#### Scenario: Restored data with no collector

- **GIVEN** a test environment on a restored copy, with the collector at zero replicas and no YouTube key
- **WHEN** a client scrapes
- **THEN** the response is 200

### Requirement: The Exporter Reads No Channel's Name Or Notes

Of Telegram's inventory the exporter SHALL read only a channel's id, status, whether it is a chat and when it was reviewed; of a channel's history walk, only its status and the kind of its failure. This SHALL be enforced by the database role it connects as.

#### Scenario: The role reads when a channel was reviewed

- **GIVEN** the exporter's database role
- **WHEN** it selects the review time of the inventory's channels and the status of their walks
- **THEN** the rows are returned

#### Scenario: The role cannot read a channel's name or notes

- **GIVEN** the exporter's database role
- **WHEN** it selects a channel's username, title, kind, rejection reason, or either note
- **THEN** the database refuses with a permission error

#### Scenario: The role cannot read a walk's cursor or its failure's text

- **GIVEN** the exporter's database role
- **WHEN** it selects a walk's message cursors, its cutoff or its failure detail
- **THEN** the database refuses with a permission error

### Requirement: The Radar Alert Series

The exporter SHALL serve two series of the radar's deliveries, worked out from their rows as the alert series are: how long the oldest radar alert not delivered to a subscriber has waited since it passed, and how many are past the failure-report attempts. Copies closed unsent SHALL count in neither.

#### Scenario: A copy not delivered

- **GIVEN** a radar alert that passed an hour ago, whose copy to a subscriber is not delivered
- **WHEN** a client scrapes
- **THEN** `itgraph_radar_alerts_oldest_undelivered_seconds` is about 3600 and `itgraph_radar_alerts_failing` is 0

#### Scenario: A copy past the attempts

- **GIVEN** a copy whose send has failed as often as the failure report counts
- **WHEN** a client scrapes
- **THEN** `itgraph_radar_alerts_failing` is 1

#### Scenario: Nothing waiting

- **GIVEN** every copy delivered or closed unsent
- **WHEN** a client scrapes
- **THEN** both series are 0

#### Scenario: What the exporter reads

- **WHEN** the exporter's grants are rendered
- **THEN** they let it read the radar deliveries' attempts, moments and outcomes, and no likeness, verdict or text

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
