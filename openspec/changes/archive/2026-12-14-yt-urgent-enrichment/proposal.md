# Proposal

## Why

Scheduled YouTube enrichment waits behind fixed age gates and deep backlogs before reading or indexing a video: subtitles wait `youtube_subtitles_first_age_hours` (48 hours by default) and `commentThreads.list` reads wait `youtube_comments_first_age_days` (7 days by default), while measured production backlogs hold tens of thousands of unread subtitles and unsummarized tracks against hourly runtime/budget ceilings and a 3,000-unit daily comments ceiling. Across 30 days of EN `seed` long (`>180s`) alerted videos measured on production before this change (67 videos), alert age has `p10 = 4.2h`, `p50 = 27.3h`, `p90 = 168.2h`: 40 of 67 alert before the 48-hour subtitles age and 56 of 67 alert before the 7-day comments age. For manual operator triage and the upcoming topic radar (`yt-topic-radar`), individual videos need on-demand and priority enrichment of subtitles, summaries, embeddings, and top comments while preserving the scheduled 48-hour, 7-day, and 28-day checks that catch late or upgraded tracks and growing threads.

## What Changes

- **Uniform single-video manual fetch across all four enrichment steps (`--fetch <url|id>`):**
  - `itgraph yt subtitles --fetch <url|id>` fetches subtitles for one stored video on demand, bypassing the 48-hour first age, `backfill_enabled`, and daily/per-run video ceilings while still obeying an open halt, the 30-day traffic budget, and the isolated subtitles proxy requirement.
  - `itgraph yt summarize --fetch <url|id>` summarizes one stored video with a searchable track on demand, bypassing daily/per-run ceilings, the monthly token budget, run minutes, and `backfill_enabled`, while still checking the API key, an open halt, and any active 429 cooldown (`waiting_until`).
  - `itgraph embed --fetch <url|id>` embeds one stored video's missing or stale vectors across its title+description, stored summary, and stored subtitle chunks.
  - `itgraph yt comments --fetch <url|id>` introduces a `yt comments` command that fetches one stored video's top comment threads (up to 50 in `relevance` order) from the general API quota pool, bypassing the 7-day first age, `backfill_enabled`, and the daily comments unit ceiling while obeying API key checks, general pool caps, and daily `quotaExceeded` exhaustion. Running `itgraph yt comments` without `--fetch` prints CLI help and leaves the existing offline `itgraph comments <ref>` unchanged.
- **Urgent enrichment priority queue (`yt_urgent_videos`) and pass integration:**
  - Introduces an `yt_urgent_videos` queue table and internal urgent-enrichment entry points in `yt/subtitles_pass.py`, `yt/summaries_pass.py`, `db/embed.py`, and `yt/comments.py` so `yt-topic-radar` can either invoke single-video steps or queue videos for priority pickup in the existing hourly `:07` (`yt subtitles`) and `:27` (`yt summarize`) passes.
  - Scheduled `yt subtitles` and `yt summarize` runs drain queued `yt_urgent_videos` ahead of the regular scheduled queue (including horizon, `<48h` age, backfill, and failure/shelved ordering), subject to halts, budgets, ceilings, and cooldowns.
- **Preserved scheduled checks and newest read-back:**
  - `yt_subtitle_reads` records urgent subtitle attempts separately when taken before `youtube_subtitles_first_age_hours` (unless YouTube permanently refuses the video as unplayable), so a video still receives its scheduled 48-hour and 28-day checks. `itgraph yt subtitles <url|id>` shows the urgent outcome when no newer scheduled outcome applies.
  - `yt_comment_reads` records urgent comment reads separately when taken before `youtube_comments_first_age_days`, so scheduled 7-day (`first_*`) and 28-day (`second_*`) comment reads still run. Both `itgraph comments <ref>` and bot alert follow-ups read the newest reading by timestamp across urgent, first, and second reads.
- **Quota accounting:**
  - Adds `YtCommand.COMMENTS` (`"comments"`) mapped to `YtQuotaPool.GENERAL` so `itgraph yt comments --fetch` (and urgent comment fetches) appear in `itgraph yt quota` under their own command name.
- **Not in this change:** automatic enqueueing or viral trigger evaluation, EN-vs-RU Telegram matching, DM subscriber alerts, webhook/bot handlers (`yt-topic-radar` and `bot-dm-radar`), or new Kubernetes CronJobs/console variants (existing `--subtitles`, `--summaries`, `--embed`, and `--yt` console variants already carry the required secrets and egress labels).

## Capabilities

### New Capabilities

- `youtube-urgent-enrichment`: the urgent enrichment queue (`yt_urgent_videos`), out-of-turn priority scheduling in the hourly subtitle and summary passes, single-video urgent fetch semantics (preconditions, ceiling/budget/halt/rate-limit rules), and reusable in-process entry points for downstream workflows.

### Modified Capabilities

- `youtube-subtitles`: adds `itgraph yt subtitles --fetch <url|id>`, preserves the scheduled 48-hour reading after an early urgent fetch, displays urgent outcomes in `yt subtitles <url|id>` read-back, and prioritizes `yt_urgent_videos` ahead of the scheduled queue.
- `youtube-summaries`: adds `itgraph yt summarize --fetch <url|id>` bypassing daily/monthly/minute ceilings while honoring key/halt/429 waits, and prioritizes `yt_urgent_videos` ahead of the scheduled queue.
- `top-comments`: adds `itgraph yt comments --fetch <url|id>` (and prints help when bare `itgraph yt comments` is invoked without `--fetch`), preserves scheduled 7-day and 28-day readings via urgent read columns when read early, and updates `itgraph comments` read-back to read the newest reading by timestamp across urgent, first, and second reads.
- `alert-comment-followups`: selects YouTube comment follow-up buttons and renders top-comment replies from the newest non-null reading by timestamp across urgent, first, and second reads on `yt_comment_reads`.
- `text-embeddings`: adds `itgraph embed --fetch <url|id>` to embed one stored video's missing or stale title+description, summary, and subtitle chunk vectors without scanning the corpus.
- `youtube-api-access`: registers `YtCommand.COMMENTS` (`comments`) under the general pool in `POOL_OF` and `itgraph yt quota`.
- `youtube-data-retention`: `yt_urgent_videos` rows are removed alongside their video payload and included in full database dumps alongside urgent read columns.

## Impact

- **Code**: `src/itgraph/db/models.py`, one Alembic revision after `9879fa29de8a` (`yt_subtitle_reads` columns, `yt_comment_reads` columns, and `yt_urgent_videos`), `src/itgraph/db/yt_subtitles.py`, `src/itgraph/db/yt_summaries.py`, `src/itgraph/db/yt_comments.py`, `src/itgraph/db/alert_buttons.py`, `src/itgraph/db/embed.py`, `src/itgraph/db/yt_quota.py`, `src/itgraph/yt/subtitles_pass.py`, `src/itgraph/yt/summaries_pass.py`, `src/itgraph/yt/comments.py`, and `src/itgraph/cli.py`.
- **Database roles & backups**: `itgraph_bot` already holds table-level `SELECT` on `yt_comment_reads`, and `itgraph_reader` reads all tables via default privileges; migration grants must preserve `itgraph_bot` read access on new `yt_comment_reads` columns (`SELECT` on table covers new columns automatically) and `itgraph_reader` read access on `yt_urgent_videos`.
- **Docs**: `src/itgraph/README.md` and `deploy/runbook.md` updated with manual `--fetch <url|id>` usage examples via existing console variants.
- **Unchanged**: Telegram collection, YouTube poll loop (`yt run`), existing console/CronJob manifests in `deploy/ansible/itgraph`, and alert delivery behavior (`bot`).
