# itgraph

CLI tool for collecting, curating, monitoring, and analyzing IT channels on Telegram and YouTube: inventory, immutable raw ingestion, graph derivation, virality/cascade alerts, comment tops, and semantic search.

All commands run from the repository root (or on the collection host via `scripts/on-host.sh`, see [`deploy/runbook.md`](../../deploy/runbook.md#manual-commands)). Project overview: [root README](../../README.md). Exact contracts and edge cases live in [`openspec/specs/`](../../openspec/specs/); historical design measurements live in [`docs/RESEARCH.md`](../../docs/RESEARCH.md).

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

Required on any collection host so MTProto traffic leaves through an exit shared with real users (`itgraph-proxy`) rather than a single-tenant VPS IP. A second isolated proxy (`itgraph-proxy-youtube`) exists solely for YouTube site requests (`yt subtitles` and `yt channel-links`), since host IPs draw YouTube bot checks.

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
| `bot`, all other `yt` network commands (Data API), `yt summarize` | direct |
| `tg` / `yt` offline commands (`derive`, `alerts`, `baselines`, `score`, `weekly`, `rising`, `offer`, `channels`), `apply-reviews`, `offer-families`, `affiliates`, `family`, `comments`, `embed`, `search`, `metrics`, `mcp`, `backup` | offline (DB only) |

### Moving to another machine

Copy `itgraph.session` instead of re-running `tg login`, keeping `DEVICE_MODEL`, `SYSTEM_VERSION`, and `APP_VERSION` unchanged. The session stores Telethon's `access_hash` peer cache; a fresh session causes `backfill` and `metadata` to mark channels `skipped` until `resolve` warms the cache at ~200 names/day. See [`deploy/runbook.md`](../../deploy/runbook.md#telegram-session) for host moves.

## Telegram

Workflow: `dump-dialogs` / `add` → `mark` → `backfill` → `metadata` → `derive` ↔ `resolve` (or continuous `watch`).

### Channel inventory

```bash
uv run itgraph tg dump-dialogs   # idempotent import of public channels/supergroups with usernames
uv run itgraph tg channels       # summary + list, the language after the kind (--status, --backfill, --family)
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
- **Backfill states:** `-`, `running`, `complete to YYYY-MM-DD`, `skipped` (no cached peer), `failed/permanent`, `failed/transient`.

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

- **YouTube-linked Telegram channels (`youtube_link`):** `derive` also scans descriptions and channel-page links ([Channel links](#channel-links)) of `seed` and `candidate` YouTube channels for `t.me` usernames not yet in the Telegram inventory (`tg_pending_link_sources`). These resolve ahead of plain mentions — FIFO in `tg resolve`, and one per turn in `tg watch` within the shared gap/cap. Each resolution takes one public lookup (no messages read, no joining), creates a `candidate` row (`discovered_via = youtube_link`), and marks users/bots as `not a channel` without storing payloads; `derive` reports how many new names were queued.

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
uv run itgraph yt subtitles                   # scheduled pass (stops at daily/monthly ceiling)
uv run itgraph yt subtitles --limit 3         # manual run (still counts against ceilings)
uv run itgraph yt subtitles --resume          # resume after a halt
uv run itgraph yt subtitles --skip VIDEO_ID   # permanently skip a video failing on the route
uv run itgraph yt subtitles --fetch <url_or_id> # read one stored video now, whatever its age and the ceilings
uv run itgraph yt subtitles <url_or_id>       # print stored tracks from DB only
```

- **Tracks kept:** English (`manual` > original `asr` > English `dub` captions, or channel-language fallback when `en`/`ru`), plus the Russian original (`manual` > `asr`) for Russian videos; never auto-translations or chat replays. Stored in `yt_raw_subtitles` with timestamps.
- **Cadence & pacing:** read at 48h and 28d (`YOUTUBE_SUBTITLES_FIRST_AGE_HOURS`, `YOUTUBE_SUBTITLES_SECOND_AGE_DAYS`); active-horizon videos precede backfill; never-failed and longest precede others. Paced 1 video at a time with `YOUTUBE_SUBTITLES_GAP_SECONDS` (3s), capped by `YOUTUBE_SUBTITLES_RUN_VIDEOS` (150), `YOUTUBE_SUBTITLES_DAILY_VIDEOS` (default `0`), and `YOUTUBE_SUBTITLES_MONTHLY_GIGABYTES` (250).
- **Stop rules:** bot check / 429 / 403, or 3 consecutive refused channels, marks the run `halted` and blocks all future runs until `--resume` (no retries or proxy switching). Unplayable videos (`private`/`removed`/etc.) mark permanently skipped; ambiguous multi-ASR tracks fail once then **shelve** (`verdict_failures >= 2` in `yt_subtitle_reads`, retried after 28d).
- **Out of turn — the urgent queue and `--fetch`:** `yt_urgent_videos` holds the videos to read before their age (one row a video, with `queued_at`); the hourly pass reads them first, oldest first, whatever their age, the backfill switch and any past failure. A reading taken before the 48h age is kept in `urgent_read_at` / `urgent_outcome` of `yt_subtitle_reads` and spends no age — the scheduled 48h and 28d readings still run — unless YouTube refuses the video. A queued video YouTube gives no track leaves the queue; one given a track stays for `yt summarize`. `--fetch` is the same reading by hand for one stored video: it bypasses the first age and the daily and per-run ceilings, obeys an open halt and the monthly budget, records a run, and exits non-zero when nothing was read.

### Channel links

`yt channel-links` reads the external links listed on a channel's YouTube page (its Telegram, chat, sibling channels) — data the Data API does not expose. It makes one request per channel via `yt-dlp` through `itgraph-proxy-youtube` (never the Data API). Where a YouTube key is configured, CronJob `itgraph-yt-channel-links` runs nightly at `20 3 * * *` (`itgraph_yt_channel_links_schedule`) with a limit of `50` (`itgraph_yt_channel_links_limit`).

```bash
uv run itgraph yt channel-links --limit 3     # read 3 unread channels (seeds first, then by ID)
uv run itgraph yt channel-links <channel_id>   # print stored links or error state from DB only
```

- **Read once & shelving:** stores link titles and addresses (or YouTube's refusal, e.g. for gone channels) in `yt_raw_channel_links`, and never re-reads a channel automatically. If a run fails on a non-channel page, it exits failed and leaves the channel due; after 3 failed runs, the channel is shelved in `yt_channel_link_failures` until that row is deleted.
- **Output line:** `due N, read N, linked N, telegram N, known N, new N, unknown N, invites N, shelved N, requests N, bytes N, complete|halted|failed` — no channel names are printed. `known` = Telegram channel already in inventory; `new` = not present in the YouTube channel's own description; `unknown` = Telegram username missing from inventory; `invites` = invite links; `shelved` = skipped due to prior failures.
- **Halts & downstream flow:** shares the monthly traffic budget and halt state with `yt subtitles`. A bot check, 429, 403, or 3 consecutive refused channel pages halts **both** passes until `itgraph yt subtitles --resume`. Unknown `t.me` usernames queue for `tg resolve` ([Graph: reposts and mentions](#graph-reposts-and-mentions)); known ones feed cross-platform [Affiliated channels](#affiliated-channels).

### Summaries

`yt summarize` sends a video's title, description, and stored track (EN preferred, else RU) to an OpenAI-compatible chat endpoint (`YOUTUBE_SUMMARIES_BASE_URL`, `YOUTUBE_SUMMARIES_API_KEY`, `YOUTUBE_SUMMARIES_MODEL`, `YOUTUBE_SUMMARIES_REQUEST_EXTRA`) directly over `https://` TLS (neither proxy), storing a ≤120-word summary (accepted up to 3×) in `yt_video_summaries` for embedding.

```bash
uv run itgraph yt summarize                     # scheduled pass
uv run itgraph yt summarize --limit 3           # manual pilot (ignores ceilings/run-minutes)
uv run itgraph yt summarize --resume            # clear halt state
uv run itgraph yt summarize --retry VIDEO_ID
uv run itgraph yt summarize --fetch <url_or_id> # summarize one stored video now, whatever the ceilings
uv run itgraph yt summarize <url_or_id>         # print the stored summary (and its Russian text where one is stored) or refusal, from DB only
```

- **Two texts of an English track:** the same request asks for the summary and then the same in Russian, separated by a line holding only `---`, and the Russian is stored beside the summary (`text_ru`). It is quoted by the [topic radar](#topic-radar)'s messages and by the Russian topic of the alert chat, and embedded beside the summary (`vec_ru`): `search` lists a video by the best of its vectors, the summary's and its Russian text's among them, while the radar's comparison reads the English text alone. An answer with no divider is split where a blank line parts an English text from a Russian one — the shape the model gives about a third of its answers — and an answer in English alone is stored as the English summary alone; a Russian text past 3× the limit is left out and refuses nothing; the run's line ends `; N in english only` where any video was stored without one. A Russian track is asked for its summary alone. Summaries stored before the Russian text was asked for are quoted in English.

- **Pacing & caps:** sequential (gap `YOUTUBE_SUMMARIES_GAP_SECONDS`, 1s), bounded per run by `YOUTUBE_SUMMARIES_RUN_VIDEOS` (150) and `YOUTUBE_SUMMARIES_RUN_MINUTES` (40), and by `YOUTUBE_SUMMARIES_DAILY_VIDEOS` and `YOUTUBE_SUMMARIES_MONTHLY_TOKENS` (both default `0`). `YOUTUBE_SUMMARIES_BACKFILL_ENABLED` controls past-horizon stock.
- **Outcomes in `yt_summary_runs`:** `complete`, `rate_limited` (429; waits `YOUTUBE_SUMMARIES_RETRY_MINUTES` 30m or `Retry-After`; `YOUTUBE_SUMMARIES_OVERLOAD_CODES` `1305` retries up to 9×20s, and 3 consecutive exhausted videos rate-limit the run), `halted` (401/403/`YOUTUBE_SUMMARIES_HALTING_CODES` — requires `--resume`), and `failed` (route/5xx after 2 retries or 3 consecutive refusals). Tracks > `YOUTUBE_SUMMARIES_MAX_CHARS` (600,000) or 400s refuse on the video (`--retry` clears).
- **Out of turn — the urgent queue and `--fetch`:** the hourly pass summarizes queued `yt_urgent_videos` first, oldest first, bypassing age/horizon/backfill, and deletes each entry on summary or refusal (settled/trackless rows are also cleaned each run). `--fetch` summarizes one stored video with a searchable track out of turn, bypassing daily/per-run/monthly/minute ceilings and backfill while honoring the key check, an open halt, active 429 waits, and existing current-track summaries or refusals, and prints the summary or refusal.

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
uv run itgraph yt radar        # judge alerted videos against Russian Telegram (--replay --since 30 --threshold 0.58 --threshold 0.6 --fallback-threshold 0.63 --max-families 1 --window-days 14 --list)
uv run itgraph yt radar-comments  # read the top comments of passed videos, once each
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

### Topic radar

Every long English video that alerted becomes a radar candidate, queued for urgent enrichment. `yt radar` judges each once against the Russian Telegram of the last `YOUTUBE_RADAR_WINDOW_DAYS` (14) — the seed channels that are not vacancy feeds and carry `ru` on their record, a label `embed` works out and [search](#text-embeddings-embed-and-search) ranks within — by `0.7 × summary + 0.3 × title` where a summary is stored, by the title with description alone otherwise, under `YOUTUBE_RADAR_THRESHOLD` (0.6) and `YOUTUBE_RADAR_FALLBACK_THRESHOLD` (0.63) — the embedding model's scale, derived again from a replay whenever the model changes. Close posts are counted by independent family; a video passes while at most `YOUTUBE_RADAR_MAX_FAMILIES` (1) covered it, and a passed one is copied to each started subscriber who has not turned the hot topics off (`bot_subscribers.hot_topics_off_at`), its message quoting the video's summary in Russian where one is stored beside it ([Summaries](#summaries)) and in English otherwise. Before comparing, the pass embeds the window's missing Telegram texts, so a post of the last hours counts. A candidate still queued waits at most `YOUTUBE_RADAR_MAX_AGE_HOURS` (48). The pass reaches the database alone.

`--replay` judges the last `YOUTUBE_RADAR_REPLAY_DAYS` (30) of alerts as they would have been, each with its window ending at its alert, writing nothing: `--since`, several `--threshold`, `--fallback-threshold`, `--max-families`, `--window-days`, and `--list` for each candidate's best match. It is how the thresholds are calibrated by eye.

### Bot

`itgraph bot` reads alerts/cards from Postgres and sends via Bot API (no MTProto session or proxy) into one supergroup `alert_chat_id` with three topics (`telegram_alert_topic`, `youtube_alert_topic_en`, `youtube_alert_topic_ru`; all four set together; `other` YouTube alerts close as excluded). Turn off BotFather privacy mode for `/status` in group topics.

- **Per-topic accounting:** separate daily caps (`alert_daily_cap` 20, `youtube_alert_daily_cap` 10), quiet hours (default 02:00–07:00), 09:00 multi-part digest (alerts held for cap/quiet hours stay in the digest), and end-of-day summary at quiet-hours start (`bot_daily_summaries`).
- **How it takes updates:** long polling of the Bot API by default. With `TELEGRAM_WEBHOOK_SECRET` set — 1 to 256 characters of `A-Z`, `a-z`, `0-9`, `_` and `-`, and anything else refused when settings load — Telegram instead posts each update to the bot's `POST /webhook` on port `8080`, naming the request with that token in `X-Telegram-Bot-Api-Secret-Token`; a request without the token, or with another, is answered `401` and reaches no handler, and nothing is polled. The address is registered with Telegram separately, with the same token as `secret_token` — the deploy role's `webhook` entry point does it — and until it is the bot receives updates neither way. The port serves `GET /healthz` in both modes (`200`, reading no database: the cluster's probes ask for it), and nothing of Prometheus's. The same handlers and routers serve both modes: `admin_ops` restricts `/status`, review/family callbacks (`rv:`, `yv:`, `tf:`, `yf:`, `cf:`, `tr:`, `yr:`, `ct:`, `cy:`), and `✅ Выдать доступ` (`ea:`) to `BOT_ADMIN_ID` (in the admin DM or legacy alert-group cards); `admin` serves `🛠️ Админка` in the admin's private chat alone; `subscriber` serves `🔎 Похожее` and `👄 Топ комментариев` for the alert chat and active subscribers in PostgreSQL; `public` answers private chats alone for `/start`, `ℹ️ О боте`, `🔍 Поиск` / `↩️ Отмена`, search filter/page presses, `🙋 Хочу подписку`, and, for an active subscriber alone, the hot-topics toggle — `🔥 Темы: вкл` / `🔕 Темы: выкл`, the label naming the subscriber's state, on the second row of their keyboard beside `ℹ️ О боте`, under `🔍 Поиск` | `🤖 MCP`.
- **Admin panel & subscriptions:** `BOT_ADMIN_ID` (required positive integer, held only by the bot) receives manual-review cards (`📈 Растёт`, `🌳 Возможно, семья`, `🌱 Канал из новой семьи`) and early-access applications (`Заявка на ранний доступ` with one-tap `✅ Выдать доступ`) in private chat instead of the alert group; alerts, digests, day summaries, and weekly lists stay in the alert group. Subscription membership, optional expiry in days (`expires_at`, Moscow `00:00` boundary), manual revocation (`revoked_at`), and notification markers (`last_day_notified_at`, `expired_notified_at`) live in `bot_subscribers` (`chat_id`, `username`, `added_at`, nullable `started_at`, `stopped_at`, `hot_topics_off_at` — the subscriber turned the hot-topic alerts off from the keyboard, a choice `/start` and a subscription granted again keep; it closes their unsent radar copies, and the admin reads it as `темы выключены`, apart from `бот заблокирован`). `bot_known_chats` maps `(chat_id, lowercased username, seen_at)` on private-chat updates (no message/query text) so the admin can add subscribers by `@username` among users who have interacted with the bot. When opening `📋 Управление подписками` or a subscriber card (`adm:sub:<id>`), the bot lazily calls `getChat` for displayed started subscribers missing `username` (and once when adding by numeric ID with no known username), saving any returned username to `bot_subscribers.username` alone without touching `bot_known_chats`. At startup, `BOT_SUBSCRIBER_IDS` acts solely as a one-time idempotent bootstrap seed (fills `chat_id` where null and inserts missing rows as unlimited without overwriting admin changes). `itgraph_bot` holds `SELECT, INSERT` and column-level `UPDATE` on `bot_subscribers` and `bot_known_chats` (never `DELETE`). Trial counts in `bot_search_trials` can be reset to `0` by the admin after exact-phrase confirmation (`Сбросить поисковые запросы`), excluding active subscribers and preserving `access_requested_at`.
- **Public search & onboarding:** non-subscribers get `BOT_SEARCH_TRIAL_QUERIES` (`10`) trial searches (two words minimum; Telegram posts under 10 chars, vacancies, rejected channels, and username-less channels excluded; a query's text is written to no table — it lives in the bot's memory, and leaves it for the language model alone, as below). A search ranks by meaning and by words together: the query's first eight lexemes, made by PostgreSQL's `russian` text-search configuration, are looked for in a post's text, a video's title and description, its summary with the Russian text beside it, and its subtitle track as one text, through four GIN indexes over those texts (`ix_*_words`, over `track_text(lines)` for a track) built by the migration; a word held by more than one row in five hundred of its kind is left out; each list fuses the two rankings by rank with the period, the language and the stranger's exclusions narrowing the words as they narrow the meaning; where no word is left, the list is by meaning alone. A video found by a word said in its subtitles shows the moment and fragment of its best chunk by meaning, and `🔎 Похожее` ranks by meaning alone. **The two languages:** where `BOT_TRANSLATION_API_KEY` is set, the job first asks the language model the summaries use — `BOT_TRANSLATION_BASE_URL` and `BOT_TRANSLATION_MODEL`, which the deploy role sets to the summarizer's address and model where the key is given, and each unset meaning the summarizer's own `YOUTUBE_SUMMARIES_*` value — for the query written in the other language (`bot/translation.py`): one request a search, one attempt, five seconds in all, `temperature` 0, `max_tokens` 200 and the model's thinking off, carrying a fixed instruction and the query alone. The direction is read by the rule that labels the channels: a query holding a Cyrillic letter is Russian, any other English. An answer that is empty, longer than three times the query and forty characters, or written in the query's own language is refused. The corpus is then ranked in two lanes, a lane a language, the vectors read once and each row scored against both phrasings: the channels labelled with the query's language — and those with no label — by the query, the other language's by its translation, each lane by its phrasing's meaning and by its phrasing's words. A language filter reads its lane's list; `Все языки` is the two fused by rank, `1 / (60 + place in the lane)` each and a tie to the query's lane, which keeps three of the first six rows in each language. Where no translation came — the model refusing, failing, or slower than five seconds — the lists are those of a search without one, and the model is left alone for a minute; with no key no translator is built and nothing is sent. A translation lives in memory alone, under the normalised query, for an hour and at most a thousand of them; `/status` counts the searches `translated`, `translation_refused` and `translation_skipped`. The console's `itgraph search` and `🔎 Похожее` translate nothing. `BOT_SEARCH_HASH_KEY` (required, 20–64 ASCII letters/digits, held only by the bot) keys the blake2b hash in `bot_search_trials` (`account`, `used`, `first_used_at`, `last_used_at`, `access_requested_at`). `itgraph_bot` holds `SELECT, INSERT` on `bot_search_trials`, `UPDATE` on `used` and the three timestamps, `SELECT` on `tg_post_embeddings`, `yt_video_embeddings`, and `yt_subtitle_chunk_embeddings`, and column-level `SELECT` on `yt_subtitle_embeddings` (`video_id`, `lang`, `model_key`), `yt_raw_subtitles` (`video_id`, `lang`, `lines`, `fetched_at`), and `yt_video_summaries` (`lang`, `track_read_at`, `summarizer_key`, `model_key`, `vec`, `vec_ru` alongside the alert columns `video_id`, `text` and `text_ru`, whose two texts the words are looked for in). Early-access presses go through a bounded rate-limited worker queue (`100` max, one every `5s`) to the admin's private chat with `✅ Выдать доступ`.
- **In-place edits (non-digest alerts only):** adds **«👄 Топ комментариев»** button once comments arrive (pressing replies with the formatted top); edits YouTube alert text once when a video summary is later stored. Radar alerts to subscribers carry **«🔎 Похожее»** from send time and add **«👄 Топ комментариев»** beside it on the same row once comments arrive.
- **Chapter lists:** where a video's stored description lists chapters — three or more consecutive lines opening with a timestamp — a YouTube alert, alone or as a digest entry, carries them after its link under **«🕐 Таймкоды»**, each timestamp a link to that moment of the video. Cut at thirty lines or a thousand characters (a title at eighty), and to the room the message has beside its summary; the last line counts what is left out. Nothing is collected or stored for it: the list is read from the description when the message is rendered, and a daily-summary entry carries none. No message carries more than sixty entities (links and styled spans), so a digest is split by them as well as by length.
- **Database roles:** `itgraph_bot` can write only delivery state, card button decisions, `bot_subscribers` lifecycle/profile columns, `bot_known_chats`, and `bot_search_trials` counts/markers (never `DELETE`, and cannot write `tg_channels`, `yt_channels`, raw layers, or raise/alter alerts). `itgraph_mcp` powers `itgraph mcp` (Streamable HTTP Bearer-token server, port 8080) with read-only access strictly to public `seed` tables, `channel_families` views, and safe columns on `bot_subscribers` (`subscriber`, `expires_at`, `revoked_at`), plus `mcp_tokens.last_used_at` and `mcp_usage_days` counters. The migrations create these roles without passwords — set via `ALTER ROLE ... LOGIN PASSWORD '...';` (or through the Ansible role). Monitoring (`itgraph_metrics`) and read-only tunnel access (`itgraph_reader`) are documented in [`deploy/runbook.md`](../../deploy/runbook.md).

### MCP server: `mcp`

`itgraph mcp` serves the project's public data to the coding agents of active subscribers over Streamable HTTP, as a process of its own on `MCP_PORT` (`8080`, bound at `MCP_BIND_HOST`): `GET /healthz` answers `ok` without touching the database, and `POST /mcp` speaks MCP in stateless JSON — no session, nothing kept between two calls. Connect it as `itgraph_mcp`. It is a second copy of the app image and not a second image: a search by meaning runs the same code as the bot's, seconds of CPU over every vector, and inside the bot it would hold up a webhook or an alert.

- **Tokens:** a subscriber's one token (`itg_…`, 256 bits) is issued in the bot by `🤖 MCP`, shown once, and kept as its SHA-256 hash in `mcp_tokens`. A request carries it as `Authorization: Bearer …`: a missing, unknown or revoked token is `401`, and one whose subscription expired or was revoked is `403`.
- **What it answers:** ten read-only tools over public `seed` data alone — `search_content`, `get_item`, `get_video_transcript`, `get_top_comments`, `find_similar`, `get_outliers`, `get_radar_gaps`, `get_weekly_top`, `get_channel`, `search_channels` — each answering `{data, quota, recommended_chain}`, the `quota` showing the day's bucket beside the rolling minute's counters and every tool's description stating what a call costs and the limits as configured. A curation column, an unconfirmed affiliation and a channel that is not a public `seed` one are read by none of them.
- **Limits, per subscriber:** a Moscow day of `MCP_DAILY_VECTOR_LIMIT` (`50`) searches by meaning, `MCP_DAILY_TRANSCRIPT_LIMIT` (`60`) transcript reads and `MCP_DAILY_READ_LIMIT` (`300`) other calls; a minute of `MCP_RATE_PER_MINUTE` (`20`) calls, `MCP_VECTOR_RATE_PER_MINUTE` (`6`) of them searches; and `MCP_MAX_CONCURRENT_VECTOR` (`2`) searches by meaning at once for all callers together, one more waiting `MCP_VECTOR_WAIT_SECONDS` (`3.0`) before it is refused `busy`. A call refused for a limit, refused busy, invalid or finding nothing spends nothing. `MCP_STATEMENT_TIMEOUT_MS` (`30000`) bounds one statement.
- **Transcripts:** `get_video_transcript` returns `MCP_TRANSCRIPT_DEFAULT_CHARS` (`12000`) characters at most by default and `MCP_TRANSCRIPT_MAX_CHARS` (`16000`) at most at all, from a start second, with the next start to ask for.
- **What is kept:** of a request, nothing — no query text, argument or result; per subscriber and Moscow day, the counts of calls and refusals by bucket (`mcp_usage_days`); and of a token, its hash and the times it was issued, last used and revoked. The log names the tool, its bucket, the outcome and the time it took, and no subscriber.
- **The address the bot shows:** `MCP_PUBLIC_URL`, the route's `/mcp`; the deploy role sets it where the server has a public route ([`deploy/runbook.md`](../../deploy/runbook.md#mcp-server)).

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

- **Reports (`affiliates`):** prints proposed same-author pairs for `tg`, `yt`, `cross` (TG↔YT), or `all` three (`tg`, `yt`, `cross`). Options retain their per-platform names; platform-specific flags are rejected if `--source` does not read them (see `--help`). Only pairs with at least one `seed` show by default (`--any-status` shows all); unconfirmed proposals whose signals disappear are pruned on the next run, while decided pairs stay permanently.
- **Confirming & rejecting (`family`):** identify channels as `tg:@name`, `yt:@handle`, or by ID (bare `@name` works if unique to one inventory). Naming 2+ channels of either/both platforms records all pairwise links (`tg_affiliation_candidates`, `yt_affiliation_candidates`, `affiliation_candidates`). Connected components across all three tables form unified families in `channel_families` (plus single-platform projections `tg_channel_families`, `yt_channel_families`; `family_key` is the minimum ID with no canonical channel). Subtract intra-family reposts in analytics via `COALESCE(f.family_key, c.tg_id)`. `--reject` and `--withdraw` take two channels; `--reject-token` is YouTube-only; `--reject-all` confirms once with per-list counts and rejects all pending pairs across all three lists.
- **Detection signals:**
  - *Telegram:* description link, signed handle in bio, shared token, outgoing edge concentration, mutual edge density.
  - *YouTube:* description link, shared token, corroborated token.
  - *Cross-platform:* description or channel-page link either way, same handle, same title, shared token, a TG family's posts frequently linking one YT channel (`--min-link-posts` 10 over `--min-link-days` 10 with `--min-link-share` ≥`0.7`), or a YT channel's videos linking one TG channel/chat (`--min-videos` 5).
  - *Shared-token rule:* compares `username`/`handle`↔`username`/`handle` or `title`↔`title` (never mixed fields); requires ≥2 shared tokens or one token covering ≥`--min-token-coverage` (`0.6`) of each name (substrings inside longer names are ignored). Tokens appearing on >`--max-token-channels` (`3`) channels on a platform are treated as topics and ignored; TG discussion chats contribute no tokens.
- **Cross-platform output (`affiliates --source cross`):** prints each pair followed by its ready-to-run `itgraph family` command and active evidence columns: `description:<dir>`, `links:<dir>`, `description+links:<dir>`, `handle:same`, `title:same`, `token:<field>:<tok>/<carriers>=<cov>`, `links:<posts> posts/<days> days=<share>`, `videos:<n>` (with `, <m> through a chat`). Uninventoried YT channels appear by ID; confirming the pair inserts them as `candidate` (`discovered_via = affiliation`), while rejecting inserts nothing.
- **Bot review cards (`offer-families`):** sends **«🌳 Возможно, семья»** cards for unoffered seed-touching pairs (never scheduled alongside reports; cross-platform cards go to the Telegram topic with merge sizes and signal breakdown). Confirming a pair with a `candidate` immediately sends a rising-style review card; `apply-reviews` applies pair decisions before candidate reviews.

## Top comments: `comments`

```bash
uv run itgraph comments "https://t.me/some_channel/1234" [--limit 3]
uv run itgraph comments "https://www.youtube.com/watch?v=..."
uv run itgraph yt comments --fetch <url_or_id>  # read one stored video's top comments now
```

Offline/DB-only display of top stored comments: `ceil(COMMENTS_SHARE * C)` clamped to `COMMENTS_FLOOR`..`COMMENTS_CAP` (10..50), ordered by reactions then age on Telegram and relevance on YouTube. It prints the newest reading across a video's urgent, 7-day, and 28-day reads.

`yt comments --fetch` reads the first relevance-ordered page (up to 50 threads) of one stored video now, whatever its age, the backfill switch, and the day's comment ceiling: one request booked under `comments` in the general quota pool, whose cap and a day YouTube declared over still hold it. Before 7 days the reading is kept as an urgent one and spends no age, so the scheduled 7-day and 28-day readings still run; past one, it fills that age too. Comments YouTube withholds are recorded as an empty reading, and a video it no longer returns is removed. Bare `itgraph yt comments` prints its help and touches nothing.

## Text embeddings: `embed` and `search`

```bash
uv run itgraph embed                              # nightly backfill/incremental vectorization; labels the channels first (DB-only)
uv run itgraph embed --fetch <url_or_id>          # embed one stored video, and nothing else
uv run itgraph search "why do pods get evicted" [--source tg|yt|all] [--lang en|ru|all] [--top 5] [--days N | [--start DAY] [--end DAY]]
```

Embeds Telegram posts, YouTube titles+descriptions, video summaries — each whole: the summary, and the Russian text beside it where one is stored (`vec_ru`) — and chunked English/Russian subtitle tracks (~150s speech per chunk in `yt_subtitle_chunk_embeddings`) using `Snowflake/snowflake-arctic-embed-m-v2.0` bundled in the image: the author's int8 ONNX export and its tokenizer, fetched at build at the revision the `Dockerfile` pins, and named in every vector's `model_key` as `snowflake-arctic-embed-m-v2.0-int8`. No embedding library sits between the wrapper (`embed/model.py`) and the weights: a query carries the model's prompt `query: `, a stored text goes bare, and a text's vector is its CLS token, made unit — 768 wide, stored as float16. A developer machine fetches the two files once with `huggingface-hub`'s `snapshot_download` — the `Dockerfile`'s `repo_id`, revision and `allow_patterns` — into a directory, moves `onnx/model_int8.onnx` up beside `tokenizer.json` as the `Dockerfile` does (the loader expects both at the directory's top), and points `EMBED_MODEL_DIR` at it; the code never downloads at runtime, which the embed job's database-only egress makes a hard guarantee. Memory is the run's: a call's texts are sorted by their tokens and sent to the model eight at a time (`RUN`), each run padded to its own longest — 1.9 GiB for eight long texts on the collection host, against the job's 4 Gi — however many a batch holds (`BATCH`, 64: the rows of one selection and one commit).

The selections are drained in order — the posts, the videos' texts, the summaries, and then the tracks — each a batch at a time until nothing of it is due, and the tracks due are taken newest-read first. A night feels nothing of the order; where more is due than one pass covers — the first run on a database, a change of the model — the texts a search lists are back in a day and the tracks' chunks follow over days, newest first, and no track is chunked while a text is waiting. A change of the model is a release whose first nightly run remakes every vector in place, under the new key; the sequence is the deploy runbook's («A model changes»).

Before its first batch, a run labels every Telegram channel with the language its stored post texts give it — `ru` where at least half of the texts that have text hold Cyrillic, `en` otherwise, none where no text is stored — which `search --lang` and the topic radar read. `embed --fetch` writes only that stored video's missing or stale vectors — its title+description, its summary whole, and the chunks of its searchable track — without scanning the rest of the corpus, and labels nothing; a video that is not stored is refused before anything is embedded. `search` ranks all vectors in memory by cosine similarity and lists a video once, by the best of its four vectors — its title+description, its summary, the Russian text beside it, its best chunk (same-language matches score slightly higher across platforms; pass `--source` to isolate one); `--days` (`-d`, today and `N` days before it) or `--start` / `--end` (inclusive dates or ISO 8601 moments) narrow what is ranked to the texts published within them, by UTC date; `--lang en|ru` narrows it to the channels of that language, and goes with `--source` and with the days. A channel's language is its label and never a text's: on YouTube the review's `yt_channels.lang`, where a channel labelled `other` — or not at all — is outside both languages; on Telegram `tg_channels.lang`, the one `embed` works out, which `itgraph tg channels` shows after the kind. A video is still found by whichever of its four vectors ranks, whatever language that vector was made from. A language with nothing embedded in it is said so, as an empty day is.
