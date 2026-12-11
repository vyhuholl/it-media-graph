# itgraph

**English** | [Русский](README.ru.md)

CLI tool for collecting, curating, monitoring, and analyzing IT channels on Telegram and YouTube: inventory, immutable raw ingestion, graph derivation, virality/cascade alerts, comment tops, and semantic search.

All commands run from the repository root (or on the collection host via `scripts/on-host.sh`, see [`deploy/runbook.md`](../../deploy/runbook.md#manual-commands)). Project overview: [root README](../../README.md). Exact contracts and edge cases live in [`openspec/specs/`](../../openspec/specs/); historical design measurements live in [`docs/PLAN.md`](../../docs/PLAN.md).

- [Requirements & Installation](#requirements--installation) — `uv`, Postgres, `backup`, `tg login`, [Proxy](#proxy)
- [Telegram](#telegram) — `tg dump-dialogs`, `add`, `mark`, `backfill`, `metadata`, `watch`, `derive`, `resolve`
- [YouTube](#youtube) — `yt quota`, `add`, `refresh`, `review-export`/`review-apply`, `watch`, `backfill`, `subtitles`, `channel-links`, `summarize`, `mentions`, `tg-candidates`
- [Alerts and bot](#alerts-and-bot) — `tg alerts`/`score`, `yt score`, `bot`, roles
- [Weekly lists](#weekly-lists) — `tg weekly`, `yt weekly`, [Second wind](#second-wind)
- [Rising channels](#rising-channels) — `tg rising`/`offer`, `yt rising`/`offer`, `apply-reviews`
- [Affiliated channels](#affiliated-channels) — `affiliates`, `family`, `offer-families`
- [Top comments](#top-comments-comments) — `comments`
- [Text embeddings & search](#text-embeddings-embed-and-search) — `embed`, `search`

## Requirements & Installation

- **[uv](https://docs.astral.sh/uv/)** — manages the Python environment; never invoke `python` or `pip` directly.
- **Python 3.14.3** — pinned to an exact version in `.python-version` (a looser `3.14` spec can pick a beta where `pydantic` fails on import).
- **Docker** (for local Postgres) and `api_id` / `api_hash` from [my.telegram.org](https://my.telegram.org).

```bash
uv sync
cp .env.example .env          # fill in TELEGRAM_API_ID and TELEGRAM_API_HASH
docker compose up -d          # Postgres on port 5433
uv run alembic upgrade head   # apply schema
```

`DATABASE_URL` is required by every command. `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` must be set together and are required only by commands connecting to Telegram (`login`, `dump-dialogs`, `add`, `backfill`, `resolve`, `metadata`, `watch`). On the collection host, each workload receives only its own credentials and database role.

### Database

`alembic downgrade` drops tables along with manual curation, so downgrades are blocked unless the database name ends in `_test`:

```bash
uv run alembic downgrade --sql head:base   # preview without touching anything
DATABASE_URL=postgresql+asyncpg://itgraph:itgraph@localhost:5433/itgraph_scratch_test \
  uv run alembic downgrade base
```

To downgrade the working database deliberately, take a full backup first (`uv run itgraph backup --full`) and set `ITGRAPH_ALLOW_DESTRUCTIVE=1` for that single run.

### Backups

Manual curation (`tg_channels`, `yt_channels`, `*_affiliation_candidates`, `yt_search_queries`) and time-series snapshots (`yt_raw_video_stats`) cannot be rebuilt from raw messages. Every dump is verified with `pg_restore --list` before counting or pruning, and writes a relative `*-LATEST.dump` symlink in its directory:

| tier | contents | frequency | retention |
|---|---|---|---|
| `daily/` | curation tables + `tg_backfill_state` + `yt_search_queries` | every 20h | 30 copies |
| `weekly/` | entire database | weekly | all within 28d, min 4 |
| `premigration/` | entire database | before `alembic upgrade` (non-empty DB) | last 5 by count |

```bash
uv run itgraph backup             # take whatever is due
uv run itgraph backup --full      # full dump now
uv run itgraph backup --inventory # curation tables only
```

Backups live outside the repo (`~/itgraph-backups` locally, `itgraph-backups` volume on the host; `BACKUP_DIR`). Filenames use UTC (`Z`). PostgreSQL tools run inside the Postgres Compose container locally (`docker exec`) or from the app image on the host. If a pre-migration dump fails, `alembic upgrade` aborts (override once with `ITGRAPH_SKIP_BACKUP=1`).

#### Restore

Verify backups locally into a scratch database ending in `_test`:

```bash
docker compose exec -T postgres psql -U itgraph -d postgres -c 'CREATE DATABASE itgraph_restore_test'
docker compose exec -T postgres bash -c \
  'cat > /tmp/r.dump && pg_restore -U itgraph -d itgraph_restore_test --no-owner /tmp/r.dump' \
  < ~/itgraph-backups/weekly/full-LATEST.dump
docker compose exec -T postgres psql -U itgraph -d itgraph_restore_test \
  -c 'SELECT status, count(*) FROM tg_channels GROUP BY status'
```

On the collection host, production restores and automated test-environment restore rehearsals are documented in [`deploy/runbook.md`](../../deploy/runbook.md#restore).

#### Off-site backups

On the host, every verified `daily/` and `weekly/` dump younger than 7 days (`premigration/` stays local) is encrypted with `age` (`itgraph_backup_age_recipient`) and uploaded to a private Backblaze B2 bucket (`inventory/...`, `full/...`, `.age`) using a write-only key (`listFiles`, `writeFiles`, \$0 billing cap). Transient B2 errors retry 5 times; failed uploads leave local dumps and pruning untouched.

To restore from B2 on the operator's machine (where the `age` private identity lives in the password manager):

```bash
b2 download-file-by-name <bucket> full/full-YYYYMMDDTHHMMSSZ.dump.age /tmp/full.dump.age
age -d -i <identity-file> -o /tmp/full.dump /tmp/full.dump.age
pg_restore --list /tmp/full.dump | head
# restore into itgraph_restore_test as above, verify seed count, then delete /tmp/full.dump*
```

### Telegram authorization

One-time setup (`itgraph.session` by default via `TELEGRAM_SESSION`). Uses MTProto as a user account because the Bot API cannot read channel history.

```bash
uv run itgraph tg login        # phone + service-chat code + optional 2FA
uv run itgraph tg login --qr   # bypasses missing login codes (Settings -> Devices -> Link Desktop Device)
```

Do not loop `login` if the code does not arrive — failed attempts trigger a multi-hour `FloodWaitError`. Never commit or back up `*.session` (full account access).

## Proxy

Required on any collection host so MTProto traffic leaves through an exit shared with real users (`itgraph-proxy`) rather than a single-tenant VPS IP. A second isolated proxy (`itgraph-proxy-youtube`) exists solely for YouTube site requests (`yt subtitles`), since host IPs draw YouTube bot checks.

```bash
PROXY_TYPE=socks5   # socks5 or http
PROXY_HOST=proxy.example.com
PROXY_PORT=1080
PROXY_USERNAME=     # optional
PROXY_PASSWORD=     # optional; never commit
```

Proxy settings are validated atomically at settings load; half-configured values fail immediately. **There is no fallback to direct connections**: an unreachable proxy exits non-zero rather than leaking the host IP. The route taken (`proxy` vs `direct`) prints on the first log line (`itgraph.tg.client`).

| command group | network route |
|---|---|
| `tg` (`login`, `dump-dialogs`, `add`, `backfill`, `resolve`, `metadata`, `watch`) | `itgraph-proxy` (or direct if unset) |
| `yt subtitles`, `yt channel-links` | `itgraph-proxy-youtube` |
| `bot`, all other `yt` commands (Data API), `yt summarize` | direct |
| `derive`, `alerts`, `score`, `baselines`, `affiliates`, `comments`, `embed`, `search` | offline (DB only) |

### Moving to another machine

Copy `itgraph.session` instead of re-running `tg login`, keeping `DEVICE_MODEL`, `SYSTEM_VERSION`, and `APP_VERSION` unchanged. The session stores Telethon's `access_hash` peer cache; a fresh session causes `backfill` and `metadata` to mark channels `skipped` until `resolve` warms the cache at ~200 names/day. See [`deploy/runbook.md`](../../deploy/runbook.md#telegram-session) for host moves.

## Telegram

Workflow: `dump-dialogs` / `add` → `mark` → `backfill` → `metadata` → `derive` ↔ `resolve` (or continuous `watch`).

### Channel inventory

```bash
uv run itgraph tg dump-dialogs   # idempotent import of public channels/supergroups with usernames
uv run itgraph tg channels       # summary + list (--status, --backfill, --family)
uv run itgraph tg mark <tg_id|@username> --seed --kind personal
uv run itgraph tg mark <tg_id|@username> --reject --reason crypto --note "trading signals"
uv run itgraph tg mark <tg_id|@username> --maybe
uv run itgraph tg add @example_channel
uv run itgraph tg add --from-file channels.txt --limit 25 --failures-out failed.txt
```

- **Public channels only:** private dialogs, legacy basic groups (`Chat`), and channels without usernames are skipped (counts only). Rejected channels stay in Postgres as negative examples.
- **No joining:** `add` resolves via `contacts.resolveUsername` without joining (`channels.joinChannel` is a ban signal). Accepted file inputs: `name`, `@name`, `t.me/name`, `t.me/s/name`, `t.me/name/123` (`+` / `joinchat` rejected upfront with line numbers before any network call).
- **Daily budget:** `contacts.resolveUsername` (~200/day, unbatched) is shared between `add`, `resolve`, and `watch`, logged in `tg_resolutions` without storing queried usernames. Existing inventory rows cost 0 requests (`--limit` counts requests). `--seed`/`--kind` cannot be used with `--from-file`.
- **`--kind`:** `personal`, `aggregator`, `company`, `vacancies`, `media`, `community`, `event`.
- **`--reason`:** `not_it`, `adjacent`, `crypto`, `infobiz`, `ads`, `content_farm`, `other_scene`.

### History collection and metadata

```bash
uv run itgraph tg backfill --since 2026-01-01   # --limit, --delay (4.0s), --batch-size (100), --max-messages (2000; 0=none)
uv run itgraph tg metadata --limit 50           # --delay (4.0s), --refresh
uv run itgraph tg channels --backfill           # inspect cursor state
```

- **Immutable raw layer & privacy:** `tg_raw_messages` stores raw payloads once, except `without_people` in `tg/payload.py` strips user accounts, user-ID mentions, and author signatures before insert. Media is never downloaded. Every JSON value, here and in every other table, is written through `dump` in `db/payload.py`, which drops the NUL character PostgreSQL cannot hold.
- **`--max-messages`:** permanent per-channel ceiling (counting already-stored rows) so noisy news aggregators do not dominate the corpus (`watch` forward polling is uncapped).
- **`metadata` is separate:** `channels.getFullChannel` (channel description + linked discussion chat) spends daily quota, whereas `messages.getHistory` is burst-limited. Metadata stays fresh for `channel_metadata_max_age_days` (30).
- **Session cache & flood handling:** `backfill` and `metadata` read `access_hash` strictly from `itgraph.session` (`skipped` if missing, never resolving usernames). Short `FloodWaitError`s sleep; waits past `flood_abort_threshold` (1800s) commit progress, print the resume timestamp, and exit 1. Every wait ≥ `flood_sleep_threshold` (60s) logs to `tg_flood_events` with its `command` to verify quota isolation.
- **Pacing settings (`.env`):** `pacing_jitter` (0.5), `pacing_long_pause_chance` (0.02), `pacing_long_pause_min`/`_max` (20/60s), `backfill_channel_pause_min`/`_max` (10/40s), `request_timeout_seconds` (180s, must exceed `flood_sleep_threshold`).
- **Backfill states:** `-`, `running`, `complete to YYYY-MM-DD`, `skipped` (missing username or cached peer), `failed/permanent`, `failed/transient`.

### Real-time watching

```bash
uv run itgraph tg watch          # continuous poll loop
uv run itgraph tg watch-status   # queue lag and snapshot counts (takes no session lease)
```

- **Exclusive session lease:** every networked `tg` command acquires a Postgres advisory lock; stop `watch` before running `backfill`, `metadata`, `resolve`, or `add`.
- **Polling & snapshots:** `messages.getHistory` fetches new posts and live counters together on a decaying age schedule (15m, 30m, 1h, 2h, 4h, 8h, 24h, 48h). Missed early snapshots are dropped rather than backfilled — always compute age as `observed_at - published_at`. Older posts still appearing in the window take free late readings at `watch_late_offsets_days` (`[3,4,5,7,10,14,21,30]`) up to `watch_late_horizon_days` (35) for [Second wind](#second-wind).
- **Quiet hours:** polls pause overnight (`watch_quiet_from_hour`–`watch_quiet_to_hour`, 02:00–07:00 in `watch_timezone`; set equal to disable).
- **Resilience:** long `FloodWait`s shift the schedule instead of exiting. A separate watchdog task (`watch_stall_minutes`, 30) exits non-zero if polls stop completing; dead sockets are closed on request timeout (`watch_reconnect_delay_seconds`, 30).
- **Idle work (when no poll is overdue):**
  1. *New seeds:* walks down to `history_walk_since` (2025-07-24), one page at a time, honoring `backfill_max_messages`.
  2. *Rising resolution:* resolves pending family-offer peers first, then the [Rising channels](#rising-channels) head, respecting `rising_resolve_gap_minutes` (20) and `resolution_cap` (10 across all commands in 24h); a flood wait pauses resolution only, and pending usernames are never logged.
  3. *Comments:* reads full comment threads via discussion chats at 48h and 7d (`COMMENTS_FIRST_AGE_HOURS`, `COMMENTS_SECOND_AGE_DAYS`) with authors stripped; unreadable chats go to `tg_unreadable_chats`. When `COMMENTS_BACKFILL_ENABLED` is on, seeds older posts up to `COMMENTS_BACKFILL_DAILY_READS` (2,000/day).
- `watch` writes only raw rows and snapshots; edges, baselines, scores, and alerts stay separate.

### Graph: reposts and mentions

```bash
uv run itgraph tg derive     # offline; repeat after resolve to materialize mention edges
uv run itgraph tg resolve    # hits network for both ID and username queues
```

`forward` edges carry target IDs and materialize in one `derive` pass (`ON CONFLICT DO NOTHING`); `@username` and `t.me/...` mentions carry only names, so they queue in `tg_pending_mentions`, resolve via `resolve`, and become edges on the next `derive`.

A second kind of name waits in the same queue, parked by `derive` after the messages: every `t.me` link that a YouTube channel of the inventory with status `seed` or `candidate` wrote — among the links its page lists or in its stored description, see [Channel links](#channel-links) — and that names by a username a channel the inventory does not hold. Who linked it is in `tg_pending_link_sources`. Such a name is taken before any that is mentioned alone: by `tg resolve`, the earliest parked first, and by the poll loop's turn, one a turn under the resolution's gap and cap. Its resolution costs one public lookup, reads no message and joins nothing, and makes the record a `candidate` under the discovery source `youtube_link`; a user or a bot behind the name is marked not a channel, as a mentioned one is, and nothing of the answer is stored. A link to a channel the inventory already holds parks nothing. The derivation's line counts the names the links newly parked.

- **`tg derive` options:** `--rebuild` (clears `tg_edges`, `tg_pending_mentions`, mention sources and link sources, keeping `tg_channels` and raw rows — required for newly rejected sources to stop emitting edges), `--batch-size` (1000). Sources are non-`is_chat` channels with status `candidate`, `seed`, or `maybe`; service links (`addlist`, `addstickers`, `joinchat`, `+...`, etc.) and self-reposts are ignored; albums keep one edge per message (`grouped_id`).
- **`tg resolve` options:** optional `TG_ID` (resolves one pending ID without touching mentions; omit `-100`), `--limit`, `--delay`, `--retry-failed`, `--min-sources`.
- **Mentions queue:** `derive` tracks distinct `(channel -> username)` pairs with `first_referenced_at` / `last_referenced_at`, so `resolve` drains multi-source usernames before degree-1 leaves and skips names already matched in `tg_channels`. Users/bots resolve as `not a channel` without creating inventory rows.

## YouTube

All YouTube commands sit under `itgraph yt` (`uv run itgraph yt --help`). Data API commands use `YOUTUBE_API_KEY` (sent via header, never URL) and connect directly without a Telegram session or proxy. Only [Subtitles](#subtitles) and [Channel links](#channel-links) route through `itgraph-proxy-youtube`. Offline commands (`quota`, `channels`, `mark`, review parsing) work without a key.

### API key and quota

Daily project quota is 10,000 units (`channels.list`, `playlistItems.list`, `videos.list`, `channelSections.list`, `commentThreads.list` = 1 unit/call, errors billed too), resetting at midnight Pacific time. Every request reserves units in Postgres before hitting the wire, with up to 2 retries (2s, 4s) on server errors/timeouts; `quotaExceeded` freezes the entire bucket for the day.

| pool | daily cap | callers |
|---|---|---|
| safety buffer | 10% (1,000) | unspent margin against Google Console drift |
| watch reserve | 4,000 | `yt watch` only |
| general pool | 5,000 | `yt add`, `refresh`, `backfill`, `tg-lookup`, `mention-lookup`, `rising-lookups`, `offer-families` |
| search pool | 90 (`YOUTUBE_SEARCH_DAILY_QUOTA`) | `yt search` only (separate 100/day Google bucket) |

Inspect current spending and reset time with `uv run itgraph yt quota`.

### Inventory, adding, `refresh`, and review

```bash
uv run itgraph yt add --from-file seeds.txt --limit 50 --failures failed.txt
uv run itgraph yt refresh
```

- **`yt add`:** accepts `@handle`, `handle`, `youtube.com/@handle`, `/channel/UC...`, `UC...`, `/user/NAME`; rejects `/c/NAME`, bare custom URLs, and video/playlist links upfront before any network call. Known inventory entries cost 0 quota; IDs batch 50/unit, handles cost 1/unit. New rows enter as `candidate` without changing existing curation.
- **Refresh model (`yt_raw_*`):** `yt_channels` holds only ID and curation; titles, handles, and descriptions live solely in `yt_raw_channels` (refreshed after `YOUTUBE_REFRESH_AFTER_DAYS`, 25, at 50/unit; missing channels mark `gone`). `yt refresh` also:
  1. appends `yt_raw_channel_sections` every `YOUTUBE_SECTIONS_AFTER_DAYS` (7) for featured lists (valid `youtube_answers_fresh_days`, 30);
  2. when `YOUTUBE_BACKFILL_ENABLED` is on, refreshes past uploads (29d–1y old) every 25 days and reads late counter snapshots daily until `youtube_late_daily_until_days` (120) then every `youtube_late_weekly_interval_days` (7);
  3. reads up to `COMMENTS_CAP` (50) relevance-ordered comment threads at 7d and 28d (`YOUTUBE_COMMENTS_FIRST_AGE_DAYS`, `YOUTUBE_COMMENTS_SECOND_AGE_DAYS`) under `YOUTUBE_COMMENTS_DAILY_UNITS` (3,000).

#### YouTube: review

```bash
mkdir -p ~/itgraph-review
scripts/on-host.sh yt review-export > ~/itgraph-review/batch.review.tsv
# edit locally (preserve tabs); open channel link in last column
scripts/on-host.sh yt review-apply - < ~/itgraph-review/batch.review.tsv
rm ~/itgraph-review/batch.review.tsv
```

- Exports unreviewed `candidate` rows (`--status maybe` includes deferred). Never commit `*.review.tsv`.
- Editable columns: `decision` (`seed`, `maybe`, `reject`, blank = skip), `kind` (`personal`, `company`, `media`, `event`, `education`), `lang` (`en`, `ru`, `other`), `reason` (`not_it`, `adjacent`, `crypto`, `infobiz`, `ads`, `content_farm`, `consumer_tech`), `note` (free text). Read-only context columns (`handle`, `title`, `subscribers`, `declared`, `link`, `source`) are ignored on apply.
- **Validation & conflicts:** `review-apply` is all-or-nothing on errors (missing kind/lang/reason, typos, converted tabs, stale headers). Rows curated since export become skipped conflicts rather than overwriting.
- **Individual updates:** `uv run itgraph yt mark <UC...|@handle> --seed|--maybe|--reject ...` (omitted `--kind`/`--lang`/`--note` keep existing values; new `--reject` without `--note` clears the rejection note) and `uv run itgraph yt channels [--status seed]`.
- **IT boundary:** devlogs/engines and CS/math pop-sci → `seed`; general pop-sci → `reject adjacent`; gadget reviews/PC builds → `reject consumer_tech`; gaming → `reject not_it`; AI money schemes → `reject infobiz`; faceless AI / stolen reuploads → `reject content_farm`. Third-language IT channels are `seed` with `lang other` (no alerts).

### Polling and upload history

```bash
uv run itgraph yt watch          # 15-min pass: count-triggered discovery + due snapshots
uv run itgraph yt watch-status   # tracked videos, pool pace, 7-day discovery path breakdown
uv run itgraph yt backfill       # --whole, --limit; one-year upload walk (yt backfill-status)
```

- **`yt watch`:** queries all seeds (50/unit), lists uploads (`playlistItems.list`, 1/channel) only when video count changed or once per 24h, and reads due videos (50/unit) on schedule (discovery, 1h, 2h, 4h, 8h, 12h, 18h, 24h, 36h, 2d–5d, 7d, 10d, 14d, 21d, 28d; streams start from actual start; no quiet hours). Defers daily sweeps and >7d readings when ahead of reserve pace; exits **0** when pool/quota is exhausted or another pass holds the lock.
- **`yt backfill`:** walks 1 year (`YOUTUBE_BACKFILL_DAYS`, max `YOUTUBE_BACKFILL_MAX_VIDEOS` 1,000) stopping once videos predate the cutoff (tracks `out_of_order`, `undated`, `not_returned` anomalies in `yt_backfill_walks`). Controlled by `YOUTUBE_BACKFILL_ENABLED` and leaves `YOUTUBE_BACKFILL_GENERAL_FLOOR` (2,000) in the general pool.

### Subtitles

`yt subtitles` reads caption tracks from YouTube's site via `yt-dlp` (no JS runtime, no account) through `itgraph-proxy-youtube` — **never** the Data API.

```bash
uv run itgraph yt subtitles                 # scheduled pass (stops at daily/monthly ceiling)
uv run itgraph yt subtitles --limit 3       # manual run (still counts against ceilings)
uv run itgraph yt subtitles --resume        # resume after a halt
uv run itgraph yt subtitles --skip VIDEO_ID # permanently skip a video failing on the route
uv run itgraph yt subtitles <url_or_id>     # print stored tracks from DB only
```

- **Tracks kept:** English (`manual` > original `asr` > English `dub` captions, or channel-language fallback when `en`/`ru`), plus the Russian original (`manual` > `asr`) for Russian videos; never auto-translations or chat replays. Stored in `yt_raw_subtitles` with timestamps.
- **Cadence & pacing:** read at 48h and 28d (`YOUTUBE_SUBTITLES_FIRST_AGE_HOURS`, `YOUTUBE_SUBTITLES_SECOND_AGE_DAYS`); active-horizon videos precede backfill; never-failed and longest precede others. Paced 1 video at a time with `YOUTUBE_SUBTITLES_GAP_SECONDS` (3s), capped by `YOUTUBE_SUBTITLES_RUN_VIDEOS` (150), `YOUTUBE_SUBTITLES_DAILY_VIDEOS` (default `0`), and `YOUTUBE_SUBTITLES_MONTHLY_GIGABYTES` (250).
- **Stop rules:** bot check / 429 / 403, or 3 consecutive refused channels, marks the run `halted` and blocks all future runs until `--resume` (no retries or proxy switching). Unplayable videos (`private`/`removed`/etc.) mark permanently skipped; ambiguous multi-ASR tracks fail once then **shelve** (`verdict_failures >= 2` in `yt_subtitle_reads`, retried after 28d).

### Channel links

`yt channel-links` reads the links a channel lists on its page — its Telegram, its chat, its siblings — which the Data API does not carry: one request a channel, through the same engine and the same exit as the subtitles pass, **never** the Data API. A nightly job runs it where a YouTube key is configured, and it runs by hand; each channel is read once.

```bash
uv run itgraph yt channel-links --limit 3     # read the pages of three channels: seeds first, then by id
uv run itgraph yt channel-links <channel_id>   # print what is stored of a channel, from DB only
```

- **Schedule:** the CronJob `itgraph-yt-channel-links`, `20 3 * * *` by default (`itgraph_yt_channel_links_schedule`), reading at most `itgraph_yt_channel_links_limit` (`50`) channels a run. Where no key is configured there is no exit to read through, and nothing of the kind is scheduled.
- **Stored:** `yt_raw_channel_links` — each link's title and address as the page gave it, in the page's order, or YouTube's reason where it would not serve the page (a channel that is gone answers with a page carrying an error alert). A channel is read once; nothing re-reads it.
- **Shelved:** a channel whose page ends three runs failed is shelved — no run asks for it again, every run's line counts it, and the print by id says after how many failed runs and what the last one said. Its row of `yt_channel_link_failures` is what holds it: an owner's statement deleting the row is what puts it back among the due.
- **The line:** `due N, read N, linked N, telegram N, known N, new N, unknown N, invites N, shelved N, requests N, bytes N, complete|halted|failed` — `known` names a Telegram channel the inventory holds, `new` one the channel's own description does not name, `unknown` a username the inventory does not hold, `invites` an invite link, `shelved` a channel shelved. It names no channel.
- **Stop rules:** the subtitles' own. The readings are in the month's budget of the exit; a bot check, a 429, a 403 or three channel pages refused in a row is recorded among the runs of the pass and ends collection for both until `itgraph yt subtitles --resume`; a page that is not the channel's ends the run failed, naming the channel, which stays due — and is shelved by the third such end. A refusal is YouTube's answer and counts for none of it.
- **Followed:** a link to a Telegram channel or chat the inventory does not hold parks its name for resolution — see [Graph: reposts and mentions](#graph-reposts-and-mentions). A link to a channel the inventory holds proposes a pair across the platforms — see [Affiliated channels](#affiliated-channels).

### Summaries

`yt summarize` sends a video's title, description, and stored track (EN preferred, else RU) to an OpenAI-compatible chat endpoint (`YOUTUBE_SUMMARIES_BASE_URL`, `YOUTUBE_SUMMARIES_API_KEY`, `YOUTUBE_SUMMARIES_MODEL`, `YOUTUBE_SUMMARIES_REQUEST_EXTRA`) directly over `https://` TLS (neither proxy), storing a ≤120-word summary (accepted up to 3×) in `yt_video_summaries` for embedding.

```bash
uv run itgraph yt summarize                 # scheduled pass
uv run itgraph yt summarize --limit 3       # manual pilot (ignores ceilings/run-minutes)
uv run itgraph yt summarize --resume        # clear halt state
uv run itgraph yt summarize --retry VIDEO_ID
uv run itgraph yt summarize <url_or_id>     # print stored summary/refusal from DB only
```

- **Pacing & caps:** sequential (gap `YOUTUBE_SUMMARIES_GAP_SECONDS`, 1s), bounded per run by `YOUTUBE_SUMMARIES_RUN_VIDEOS` (150) and `YOUTUBE_SUMMARIES_RUN_MINUTES` (40), and by `YOUTUBE_SUMMARIES_DAILY_VIDEOS` and `YOUTUBE_SUMMARIES_MONTHLY_TOKENS` (both default `0`). `YOUTUBE_SUMMARIES_BACKFILL_ENABLED` controls past-horizon stock.
- **Outcomes in `yt_summary_runs`:** `complete`, `rate_limited` (429; waits `YOUTUBE_SUMMARIES_RETRY_MINUTES` 30m or `Retry-After`; `YOUTUBE_SUMMARIES_OVERLOAD_CODES` `1305` retries up to 9×20s, and 3 consecutive exhausted videos rate-limit the run), `halted` (401/403/`YOUTUBE_SUMMARIES_HALTING_CODES` — requires `--resume`), and `failed` (route/5xx after 2 retries or 3 consecutive refusals). Tracks > `YOUTUBE_SUMMARIES_MAX_CHARS` (600,000) or 400s refuse on the video (`--retry` clears).

### Mentions and candidate queues

```bash
uv run itgraph yt mentions --min-seeds 2        # offline/keyless graph from seed video descriptions & featured lists
uv run itgraph yt tg-lookup [--limit 5]         # resolve YouTube URLs found in Telegram seed posts
uv run itgraph yt tg-candidates [--add]         # rank & import Telegram-sourced candidates
uv run itgraph yt rising-lookups                # scheduled daily cap for both TG + YT mention lookups
```

- **Link rules:** extracts channel URLs, video URLs, and bare `@handle` only when already in inventory (avoids X/Twitter noise). Never scheduled — `yt mentions` and `yt *-candidates` print handles and must run interactively, never in CronJobs.
- **Four discovery queues (Round to 500):** `yt tg-candidates` (`telegram`), `yt mention-candidates` (`mention`, after `yt mention-lookup`), `yt featured-candidates` (`featured`), and `yt search-candidates` (`search`, after `yt search --from-file ... [--type video|channel]`). `yt_raw_lookups` caches lookups for `YOUTUBE_ANSWERS_FRESH_DAYS` (30).

## Alerts and bot

```bash
uv run itgraph tg alerts       # Telegram repost cascades (≥2 unaffiliated families)
uv run itgraph tg baselines    # daily channel norms (04:30 MSK)
uv run itgraph tg score        # Telegram spikes (--replay --threshold 3.7 --since 7)
uv run itgraph yt baselines    # daily YouTube norms (05:30 MSK)
uv run itgraph yt score        # YouTube spikes (--replay --threshold 3.0 --comments-min 10 --since 7 --list --late-settled)
uv run itgraph bot             # delivery daemon (uses itgraph_bot role)
```

### Virality scoring

Both platforms compare each post/video against `expected = reference × factor × curve(age)` on log-ratios (views, reactions/forwards/likes) and negative-binomial counts (comments, minimum `10`, no settled-history fallback):

| setting / behavior | Telegram | YouTube |
|---|---|---|
| default threshold | `alert_spike_z` (`3.7`) | `youtube_alert_spike_z` (`3.0`) |
| formats & exclusions | non-chat seeds; bursts ≤`60s` & albums fold to first post | short (≤`180s`) vs long separate; broadcasts & `other` lang skipped |
| scoring window | 10m – 9.5h (alert window) | 3h – 8.5d (11 scheduled bands) |
| channel reference | median at 8h of 20 newest posts (≥10, ≤90d; excl. quiet hours); fallback: settled 28–120d | median at 1d of 20 newest format videos (≥10, ≤180d); fallback: settled 29–120d |
| same-channel folding | `alert_spike_fold_hours` (`6h`) | `youtube_alert_spike_fold_hours` (`24h`) |

One post/video emits one alert on its highest-z metric. Alerts depend on fresh `tg derive` (Telegram edges) and daily `baselines`.

### Bot

`itgraph bot` reads alerts/cards from Postgres and sends via Bot API (no MTProto session or proxy) into one supergroup `alert_chat_id` with three topics (`telegram_alert_topic`, `youtube_alert_topic_en`, `youtube_alert_topic_ru`; all four set together; `other` YouTube alerts close as excluded). Turn off BotFather privacy mode for `/status` in group topics.

- **Per-topic accounting:** separate daily caps (`alert_daily_cap` 20, `youtube_alert_daily_cap` 10), quiet hours (default 02:00–07:00), 09:00 multi-part digest (alerts held for cap/quiet hours stay in the digest), and end-of-day summary at quiet-hours start (`bot_daily_summaries`).
- **In-place edits (non-digest alerts only):** adds **«👄 Топ комментариев»** button once comments arrive (pressing replies with the formatted top); edits YouTube alert text once when a video summary is later stored.
- **Database roles:** `itgraph_bot` can write only delivery state and card button decisions (cannot write `tg_channels`, `yt_channels`, raw layers, or raise/alter alerts). The migration creates it without a password — set via `ALTER ROLE itgraph_bot LOGIN PASSWORD '...';`. Monitoring (`itgraph_metrics`) and read-only tunnel access (`itgraph_reader`) are documented in [`deploy/runbook.md`](../../deploy/runbook.md).

## Weekly lists

```bash
uv run itgraph tg weekly [--preview] [--week YYYY-MM-DD]
uv run itgraph yt weekly [--preview] [--week YYYY-MM-DD]
```

Computes top `10` channels for a completed Monday–Monday MSK week (per language on YouTube; threshold `youtube_weekly_list_z` `2.0` on YT, `alert_spike_z` on TG) by scoring each reading against the baseline run active when it was recorded. Empty weeks still send a notice; delivery splits long lists and ignores cap/quiet hours.

#### Second wind

Section appended to weekly lists for older items whose weekly view rate accelerated ≥`3x` over the prior week (or started growing from zero) and gained ≥`0.5` of channel norm (`tg_weekly_revivals` / `yt_weekly_revivals`, up to `5` entries, views only; long-form within `365d` on YT, within `35d` on TG). Currently in **shadow mode** (`weekly_second_wind_enabled` / `youtube_weekly_second_wind_enabled` off by default; printed by `--preview`, omitted by bot). Changing the toggle or thresholds is a code release in `config.py`, never a role input.

## Rising channels

```bash
uv run itgraph tg rising            # ranked candidate/maybe channels or pending mentions
uv run itgraph yt rising [--top N]   # ranked non-inventory channels from TG links, YT mentions, featured changes
uv run itgraph tg offer [--preview]
uv run itgraph yt offer [--preview]
uv run itgraph apply-reviews         # applies bot button decisions into inventory
```

Channels referenced by ≥ `rising_min_families` (`2`) unaffiliated seed families within `rising_window_days` (`14`) days (excluding the channel's own family; on YouTube a family joined across the platforms is one) rise; ties favor newer arrivals. Daily `offer` jobs pick top unoffered channels once per day (`5` on TG, `3` on YT; `yt offer` creates `candidate` rows and fetches payloads in 1 unit when keyed) and send review cards to the bot. `itgraph-detect` runs `apply-reviews` every 15 minutes (`tg_rising_offers` / `yt_rising_offers` → `tg mark` / `yt mark`; never overwrites an existing manual decision). Never schedule `tg rising` or `yt rising` (logs hold channel names/titles).

## Affiliated channels

```bash
uv run itgraph affiliates [--source tg|yt|cross|all] [--any-status] [--min-token-coverage 0.6]
uv run itgraph family tg:@main tg:@podcast [--reject | --withdraw]
uv run itgraph family yt:@a yt:@b yt:@c [--reject-token TOK | --reject-all]
uv run itgraph family tg:@main yt:@main [--reject | --withdraw]
uv run itgraph offer-families [--source tg|yt|cross|all]
```

`affiliates` prints the report of the source asked for — Telegram's, YouTube's, that of the pairs across the platforms, or all three with no source, Telegram first and the pairs across the platforms last. Every option keeps the name its platform's command gave it: one every report reads reaches each, one a single report reads is refused under a source that does not read it, and its help names the report. `family` names a channel `tg:@name`, `yt:@handle` or by its id; a bare `@name` is taken where one inventory alone carries it, and refused where both do until it is spelled with its platform. A statement may name channels of both platforms, and every pair among them is recorded: two of one platform in that platform's pairs, a Telegram channel with a YouTube one as a pair across the platforms. `--reject` and `--withdraw` take two channels, of one platform or one of each. `--reject-token` is YouTube's alone, and `--reject-all` asks once how many pairs each list awaits — Telegram's, YouTube's and the pairs across the platforms — and rejects the shown pairs of all three.

Proposes same-author pairs within **Telegram** (description link, signed handle in bio, shared token, outgoing edge concentration, mutual edge density), within **YouTube** (description link, shared token, corroborated token) and **across the two** (description link either way — on YouTube a link the channel's page lists is read as a description's is — same handle, same title, shared token, a Telegram family's own posts often linking one YouTube channel — `--min-link-posts` (`10`) of them on `--min-link-days` (`10`) days, naming it in `--min-link-share` (`0.7`) of the posts that name a channel — and a channel's stored videos linking one Telegram channel, `--min-videos` (`5`) of them, a link to its discussion chat counting for the channel). Confirmations write pairwise edges via `family`: into `tg_affiliation_candidates`, `yt_affiliation_candidates` or `affiliation_candidates`, by the platforms of the pair. The `channel_families` view is the connected components over all three tables, a platform beside each channel; `tg_channel_families` and `yt_channel_families` are its projections on one platform, so a Telegram family and a YouTube one are one family once a confirmed pair joins them (`family_key` = a label for the component, its smallest ID there, no canonical channel). Subtract intra-family reposts in analytics via `COALESCE(f.family_key, c.tg_id)`.

A shared token is read from both of a channel's names — its username and title on Telegram, its handle and title on YouTube — and proposes a pair in one name at a time: two usernames or two titles, two handles or two titles, and across the platforms a username against a handle or a title against a title, never one name against another. It proposes when the two names share two tokens, or when one token is at least `--min-token-coverage` (`0.6`) of each name; a word inside two longer names proposes nothing. A token on more than `--max-token-channels` (`3`) channels is a subject and proposes nothing — across the platforms, on either of them — and on Telegram a channel's own discussion chat carries no token. The report's evidence says where the token sat: `token:username:x/2`, `token:title:x/2`, `token:handle:x/2`.

Only pairs with a seed on a side are shown and offered, on every list; `--any-status` lists the rest while a signal proposes them. A hidden pair no signal proposes any more is removed by the run that left it out, and a decided pair is never removed.

A pair across the platforms is a Telegram channel and a YouTube one. `affiliates --source cross` gives it one row — the Telegram channel by its username, the YouTube one by its title — and under the row the `itgraph family tg:@name yt:@handle` line that would confirm it. Its evidence is one column per signal that fired: `description:<direction>` for a link the YouTube channel's description carries, `links:<direction>` for one among the links its page lists and `description+links:<direction>` where both do, `handle:same`, `title:same`, `token:<field>:<token>/<carriers>=<coverage>`, `links:<posts> posts/<days> days=<share>` and `videos:<n>`, with `, <m> through a chat` where the videos link the discussion chat. A YouTube channel the inventory does not hold is named by its id, with neither a handle nor a status; confirming the pair is what creates its record, as a `candidate` under the discovery source `affiliation`, and rejecting the pair creates nothing.

Unattended `offer-families` sends **«🌳 Возможно, семья»** cards to the bot for the pairs of the sources asked for (never scheduled with reports); a pair across the platforms gets its card in Telegram's topic with the platforms' own, saying what confirming it joins on each side — the channel alone, or its family with how many channels it holds — and why it was proposed, each signal with what it measured; the link signal's clause says which channel linked which and, where the YouTube one did, whether in its description or among the links its page lists. Confirming a pair containing a `candidate` immediately sends a rising-style review card for it, and `apply-reviews` applies pair decisions before candidate reviews — the pairs across the platforms' the same way, each under its own line.

## Top comments: `comments`

```bash
uv run itgraph comments "https://t.me/some_channel/1234" [--limit 3]
uv run itgraph comments "https://www.youtube.com/watch?v=..."
```

Offline/DB-only display of top stored comments: `ceil(COMMENTS_SHARE * C)` clamped to `COMMENTS_FLOOR`..`COMMENTS_CAP` (10..50), ordered by reactions then age on Telegram and relevance on YouTube.

## Text embeddings: `embed` and `search`

```bash
uv run itgraph embed                              # nightly backfill/incremental vectorization (DB-only)
uv run itgraph search "why do pods get evicted" [--source tg|yt|all] [--top 5]
```

Embeds Telegram posts, YouTube titles+descriptions, video summaries, and chunked English/Russian subtitle tracks (~150s speech per chunk in `yt_subtitle_chunk_embeddings`) using `intfloat/multilingual-e5-small` bundled in the image. `search` ranks all vectors in memory by cosine similarity (same-language matches score slightly higher across platforms; pass `--source` to isolate one).
