# Design

## Context

See `proposal.md` for why. What shapes the implementation:

- **Observed timing and backlog sizes on production (measured before this change, aggregates only):**
  - Across 30 days of EN `seed` long (`>180s`) alerted videos (67 videos), alert age has `p10 = 4.2h`, `p50 = 27.3h`, `p90 = 168.2h`; 40 of 67 alert before `youtube_subtitles_first_age_hours` (48h) and 56 of 67 before `youtube_comments_first_age_days` (7d).
  - Scheduled backlogs hold 45,388 unread videos in subtitles, 21,175 unsummarized tracks hitting the 40-minute ceiling (~48/hour) in summaries, and `commentThreads.list` hitting the `youtube_comments_daily_units = 3,000` ceiling.
- **Current code layout:**
  - Alembic head revision is `9879fa29de8a`. Revision `42739126aec3` already grants table-level `SELECT ON yt_comment_reads TO itgraph_bot`.
  - `src/itgraph/cli.py` already has `_parse_ref(ref: str) -> tuple[str, str, int]` parsing YouTube URLs and raw 11-character IDs (`kind == "youtube"`).
  - `deploy/ansible/itgraph` already ships console variants `--subtitles`, `--summaries`, `--embed`, and `--yt` with their required Secrets and egress labels.
  - `metrics/series.py` derives Prometheus status from `YtSubtitleRun` and `YtSummaryRun` timestamps, `outcome`, and `resumed_at`.

## Goals / Non-Goals

**Goals:**

- Enrich any single stored video out of turn — subtitles, summary, embeddings, and top comments — via uniform CLI `--fetch <url|id>` and reusable in-process Python entry points.
- Drain queued `yt_urgent_videos` ahead of scheduled horizons, age gates, and backlogs in the hourly `:07` and `:27` passes.
- Preserve scheduled 48-hour subtitles and 7-day / 28-day comment checks whenever urgent reads occur before those ages, while serving newest readings on read-back and in bot follow-up buttons.
- Respect global safety guards (open halts, `429` cooldowns, missing keys/proxy routes, general API quota caps/exhaustion, 30-day subtitle traffic budget) on every urgent path.

**Non-Goals:**

- Topic-radar triggering, scoring, EN-vs-RU Telegram matching, or DM alerts (`yt-topic-radar` and `bot-dm-radar`).
- New CronJobs, Secrets, network labels, or console Pod variants.
- Splitting or changing scheduled selection behavior when `yt_urgent_videos` is empty.

## Decisions

### 1. What the operator decided

Taken during explore for `yt-urgent-enrichment`:

1. **Preserve scheduled checks (`48h` subtitles, `7d`/`28d` comments):** Urgent reads taken before the first scheduled age do not skip the later scheduled reads (unless subtitles permanently hit an unplayable refusal), so late/upgraded tracks and grown comment threads are still captured.
2. **Uniform CLI flag `--fetch <url|id>`:** Same flag name across `itgraph yt subtitles --fetch`, `itgraph yt summarize --fetch`, `itgraph embed --fetch`, and the new `itgraph yt comments --fetch`. Calling `itgraph yt comments` without `--fetch` prints CLI help and exits cleanly, leaving offline `itgraph comments <ref>` unambiguously read-only.
3. **Ceilings vs safety guards:** Single-video `--fetch` bypasses per-run/daily count ceilings (`daily_videos`, `run_videos`, `youtube_comments_daily_units`, `run_minutes`, `monthly_tokens`) and age/backfill gates, while honoring open halts, active `429` cooldowns, API keys, proxy routes, 30-day byte budget, and general quota caps/exhaustion.
4. **Priority queue + reusable internals included now:** `yt_urgent_videos`, priority draining in `:07`/`27`, and async Python helpers live in this change so `yt-topic-radar` can invoke and queue onto them directly.

### 2. Schema additions in one Alembic revision after `9879fa29de8a` — **not covered by the requirements**

```
yt_urgent_videos
  video_id   text         PK, FK -> yt_raw_videos(video_id) ON DELETE CASCADE
  queued_at  timestamptz  NOT NULL DEFAULT now()

yt_subtitle_reads (new nullable columns)
  urgent_read_at  timestamptz       NULL
  urgent_outcome  yt_subtitle_reading NULL   -- uses existing enum: tracks | none | unreadable

yt_comment_reads (new nullable columns)
  urgent_read_at  timestamptz  NULL
  urgent_stored   integer      NULL
  urgent_total    integer      NULL

yt_command enum
  ADD VALUE IF NOT EXISTS 'comments'
```

- **Separate queue table vs column on `yt_raw_videos`:** `yt_raw_videos` belongs solely to the raw layer (`youtube-data-retention`). A tiny FK-cascading queue table keeps the raw layer untouched, makes urgent-due joins indexed by primary key and `(queued_at, video_id)`, and cleans up automatically when disappeared videos are deleted.
- **`yt_subtitle_reads` early urgent columns:** Writing `urgent_read_at` and `urgent_outcome` on `<48h` urgent reads leaves `first_read_at` and `second_read_at` `NULL`, so `db/yt_subtitles.py:due_videos` still schedules the 48h and 28d reads once those ages pass — except when `urgent_outcome == UNREADABLE`, which excludes the video from future scheduled reads just as `first_outcome == UNREADABLE` does. If an urgent read takes place when the video is already past `48h` (`>= first_age`) with `first_read_at IS NULL` (or past `28d` with `second_read_at IS NULL`), recording into `first_*` / `second_*` (or both `urgent_*` and the elapsed scheduled slot) prevents a duplicate fetch in the next scheduled pass while keeping read-back unambiguous.
- **`yt_comment_reads` early urgent columns:** Always record `urgent_read_at`, `urgent_stored`, `urgent_total` on urgent comment fetches; additionally populate `first_*` (if `age >= first_age` and `first_read_at IS NULL`) or `second_*` (if `age >= second_age` and `second_read_at IS NULL`), leaving `first_*`/`second_*` `NULL` when `age < first_age`. Thus `<7d` urgent reads keep both `7d` and `28d` checks intact while `>=7d` urgent reads do not immediately trigger redundant scheduled refreshes hours later.
- **`yt_command` downgrade note:** Per repository migration convention (`ALTER TYPE ... ADD VALUE IF NOT EXISTS 'comments'`), PostgreSQL cannot drop a single enum value in `downgrade()`. Downgrade drops `yt_urgent_videos` and the five new columns (`urgent_*`), noting that enum value `'comments'` remains unused on `yt_command`.

### 3. Urgent queue (`yt_urgent_videos`) scheduling and dequeue lifecycle — **not covered by the requirements**

```
   enqueued (video_id, queued_at)
        |
        v
  +-----------------------------+
  | Hourly yt subtitles (:07)   |  due if urgent_read_at IS NULL, no stored track, not UNREADABLE
  | (urgent FIFO before regular)|
  +-----------------------------+
     |                    |
  stored TRACKS      NONE / UNREADABLE
     |                    +------------------> delete from yt_urgent_videos
     v
  +-----------------------------+
  | Hourly yt summarize (:27)   |  due if searchable track lacks current summary & refusal
  | (urgent FIFO before regular)|
  +-----------------------------+
     |
  summarized OR refused ---------------------> delete from yt_urgent_videos
```

- **Priority order in `db/yt_subtitles.py:due_videos` and `db/yt_summaries.py:due_videos`:** Both queries include queued `yt_urgent_videos` rows that still need that step first in `(u.queued_at ASC, video_id ASC)` order, bypassing `backfill_enabled`, `horizon`, `<48h` first age, `failures > 0`, and `shelved_until`. Unreleased premieres / ongoing live streams remain excluded until ended (`broadcast_ended`).
- **Dequeue rules:**
  - `yt subtitles` removes a queued video from `yt_urgent_videos` only when the urgent attempt ends as `NONE` or `UNREADABLE` (no searchable track exists for `:27` to summarize); storing `TRACKS` leaves it in `yt_urgent_videos` so `:27` summarizes it out of turn. Route failures and halts leave it queued.
  - `yt summarize` removes a queued video from `yt_urgent_videos` once it stores a summary or records a refusal under the current track/model, and also clears any stale urgent rows whose current summary/refusal is already recorded or whose urgent subtitle attempt finished without a searchable track. Route failures, `429` waits, and halts leave it queued.
  - Both passes still honor their own global ceilings, run bounds, monthly budgets, halts, and `waiting_until` on urgent items — if an urgent video cannot run now (e.g. `daily_videos == 0` in cron, halted, or `429` cooldown), it stays queued for the next run or `--fetch`.
- **Dequeue on manual `--fetch`:** Completing `summarize_video` (summary stored or refused) or `fetch_video_subtitles` ending in `NONE`/`UNREADABLE` also removes `video_id` from `yt_urgent_videos` if present, keeping manual and scheduled queue state consistent.

### 4. Single-video `--fetch` flows and reusable entry points — **not covered by the requirements**

Each `--fetch` CLI option delegates directly to a reusable async DB/YT entry point that validates the target `video_id` in `yt_raw_videos` before external calls and shares all rules with programmatic callers (`yt-topic-radar`):

| Entry point | Bypasses | Still enforces | Persistent side effects |
|---|---|---|---|
| `yt/subtitles_pass.py:fetch_video_subtitles` | `<48h`, `backfill`, `run_videos`, `daily_videos`, `horizon`, `shelved_until`, failed-last order | Isolated proxy route, `open_halt`, 30d byte budget, video in `yt_raw_videos`, ended broadcast | Track in `yt_raw_subtitles`, `urgent_*` (or `first_*`/`second_*` if past age) on `yt_subtitle_reads`, 1 `YtSubtitleRun` row; `403`/bot/429 halts pass |
| `yt/summaries_pass.py:summarize_video` | `backfill`, `horizon`, `run_videos`, `daily_videos`, `monthly_tokens`, `run_minutes`, `failures` sort | Summaries API key, `open_halt`, `waiting_until`, video & searchable track present, not already summarized/refused for `(lang, read_at, summarizer_key)` | Row in `yt_video_summaries`, attempt/refusal/failure in `yt_summary_reads`, 1 `YtSummaryRun` row; halts / sets `waiting_until` on 401/403/429 |
| `db/embed.py:embed_video` | Full-corpus batching scan | Model loaded from image, video in `yt_raw_videos` | Updates missing/stale rows across `yt_video_embeddings`, `yt_video_summaries.vec`, `yt_subtitle_embeddings` + `yt_subtitle_chunk_embeddings` |
| `yt/comments.py:fetch_video_comments` | `7d` age, `backfill`, `youtube_comments_daily_units`, stale `commentCount = 0` snapshot hint | `YOUTUBE_API_KEY`, general pool cap, main-bucket daily `quotaExceeded`, video in `yt_raw_videos` | Books 1 unit (`YtCommand.COMMENTS`, `YtQuotaPool.GENERAL`), replaces `yt_raw_comment_threads` or purges deleted video or records empty urgent read on `commentsDisabled`/`forbidden`, updates `yt_comment_reads` |

- **Comment count when `--fetch` / `fetch_video_comments` is called — **not covered by the requirements**:** If `commentThreads.list` returns `commentsDisabled` or `forbidden`, `yt_comment_reads` records an empty reading (`0` stored) and does not error, matching `top-comments` ("A Video YouTube Withholds Is An Empty Reading"). Asking `commentThreads.list` directly for the single requested video even if the last stored `statistics.commentCount` snapshot is stale (older than an ongoing comment spike) catches newly commented videos at the cost of 1 unit; `read_video_comments` still deletes the video cleanly if `None` (`videoNotFound`) is returned.
- **Run rows for single-video subtitles and summaries — **not covered by the requirements**:** Writing `YtSubtitleRun` / `YtSummaryRun` for `fetch_video_subtitles` and `summarize_video` guarantees that `bytes_in_last_month`, `asked_in_last_day`, `tokens_in_last_month`, `open_halt`, `waiting_until`, and `metrics/series.py` stay accurate when single-video fetches trigger halts or rate limits.

### 5. Newest-reading read-back across CLI and bot — **not covered by the requirements**

- **YouTube subtitle read-back (`db/yt_subtitles.py:load_subtitles`):** Continue showing stored tracks first; when choosing the status note (unplayable reason, none, unread), compare `(second_read_at, second_outcome)`, `(first_read_at, first_outcome)`, and `(urgent_read_at, urgent_outcome)` and surface the newest non-null outcome (preferring permanently `unplayable` if recorded).
- **YouTube comment read-back (`db/yt_comments.py:load_video_comments`) and bot follow-ups (`db/alert_buttons.py`):**
  - Keep existing `newest_reading(first_at, first_stored, second_at, second_stored)` for `CommentThread` (Telegram has no urgent columns).
  - Add a shared newest-by-timestamp helper over `{urgent, first, second}` on `YtCommentRead` (`urgent_read_at/urgent_stored`, `first_read_at/first_stored`, `second_read_at/second_stored`) so both `itgraph comments` and bot `due_videos` / button press handling pick the exact reading whose threads currently live in `yt_raw_comment_threads`.
  - `itgraph_bot` already holds table-level `SELECT ON yt_comment_reads` from revision `42739126aec3`, so reading the three new columns needs no grant change in the migration.

### 6. CLI mutual exclusion and input validation — **not covered by the requirements**

- Parse `--fetch <url|id>` via `_parse_ref(value)`. If `kind != "youtube"`, exit with `typer.BadParameter` before DB/network calls.
- Reject contradictory flag combinations with `typer.BadParameter` before DB/network calls:
  - `yt subtitles`: `--fetch` conflicts with `ref`, `--limit`, `--resume`, `--skip`.
  - `yt summarize`: `--fetch` conflicts with `ref`, `--limit`, `--resume`, `--retry`.
- `yt comments` (registered on `yt_app`): accepts `--fetch <url|id>` (`str | None = None`). When omitted, prints CLI help (`ctx.get_help()`) and exits `0` without touching settings, DB, or quota.

### 7. Roles, backups, and restore neutralisation — **not covered by the requirements**

- `itgraph_reader` receives `SELECT` on `yt_urgent_videos` and the new `yt_*_reads` columns through default privileges.
- `itgraph_metrics` reads only `YtSubtitleRun`/`YtSummaryRun` timing/outcome columns and needs no new grants.
- Full dumps include `yt_urgent_videos` and all `urgent_*` columns automatically.
- **Restore neutralisation checked (`files/neutralise.sql` / `files/readback.sql`):** Test environments forbid `itgraph_yt_api_key` and `itgraph_yt_summaries_api_key`, route subtitles through a `blackhole` proxy, set `itgraph_tg_collection: false`, and run with `daily_videos: 0`. `yt_urgent_videos` holds only `video_id` + `queued_at` (no operator notes, no personal data, no external effect in test), so leaving `yt_urgent_videos` untouched during restore neutralisation lets restored test copies inspect and rehearse queue state safely with zero external side effects.

## Risks / Trade-offs

- [Repeated `--fetch` on summaries when `open_halt` or `waiting_until` is active refuses to run] → Intentional guard protecting account/key health across the whole project; operator resolves with `yt summarize --resume` or waits out `waiting_until`.
- [Single-video `yt summarize --fetch` bypasses `monthly_tokens` and `daily_videos` yet still writes its token/request count to `YtSummaryRun`] → Intentional: explicit operator CLI action runs even under `0` scheduled ceilings, and recording its spend keeps monthly accounting honest. Scheduled passes and `yt-topic-radar` still check budgets/ceilings as specified.
- [A scheduled `:07` failure or halt leaves `yt_urgent_videos` populated until fixed] → Next run drains FIFO automatically; if a video becomes unwanted or unplayable, `yt subtitles --skip <id>` marks `UNREADABLE` and disappeared-video deletion clears the queue row.
- [PostgreSQL cannot drop enum value `'comments'` from `yt_command` on Alembic downgrade] → Same documented pattern as revisions `24a189012c7b`, `5d2b8e17c4a9`, and `eccc180aac8e`: upgrade uses `ALTER TYPE yt_command ADD VALUE IF NOT EXISTS 'comments'` and downgrade drops the new table/columns cleanly.

## Migration Plan

1. Apply one Alembic revision on top of `9879fa29de8a`: add `yt_urgent_videos`, columns on `yt_subtitle_reads` and `yt_comment_reads`, and `'comments'` to `yt_command`. No backfill.
2. Verify downgrade and upgrade on a disposable `_test` database, plus schema-naming and `readback.sql`/`neutralise.sql` suites.
3. Deploy the image through the test environment first (rehearsing migration and zero outbound actions), then production; existing `:07`, `:27`, `embed`, and `yt refresh` schedules pick up queued items and `--fetch` works via existing `scripts/on-host.sh` console variants (`--subtitles`, `--summaries`, `--embed`, `--yt`).

## Open Questions

- None for `yt-urgent-enrichment`. Viral trigger criteria, `yt_urgent_videos` enqueueing from alerts, EN-vs-RU similarity thresholds, and DM alerts live in the subsequent `yt-topic-radar` and `bot-dm-radar` changes.
