# Tasks

## 1. Schema and migrations

- [x] 1.1 `src/itgraph/db/models.py`: add `YtUrgentVideo` (`yt_urgent_videos`), nullable `urgent_read_at` / `urgent_outcome` on `YtSubtitleRead`, nullable `urgent_read_at` / `urgent_stored` / `urgent_total` on `YtCommentRead`, and `YtCommand.COMMENTS = "comments"`, with concise docstrings (design.md, Decision 2). Verify: `make typecheck` and `tests/test_schema_names.py`.
- [x] 1.2 One Alembic revision after `9879fa29de8a` creating `yt_urgent_videos` (`ON DELETE CASCADE` from `yt_raw_videos.video_id`), adding the five `urgent_*` columns, and running `ALTER TYPE yt_command ADD VALUE IF NOT EXISTS 'comments'`; confirm `itgraph_reader` reads `yt_urgent_videos` via default privileges and `itgraph_bot` retains `SELECT` on `yt_comment_reads` (design.md, Decisions 2 and 7). Verify: downgrade/upgrade round-trip on a `_test` database and cascade delete test.

## 2. Subtitles urgent reads and priority queue

- [x] 2.1 `src/itgraph/db/yt_subtitles.py`: add urgent queue helpers (`enqueue_urgent`, `dequeue_urgent`), prioritize `yt_urgent_videos` (`queued_at` ascending) ahead of horizon/backlog/failed/shelved order in `due_videos` while bypassing `<48h` and `backfill_enabled`, record `<48h` urgent attempts in `urgent_read_at`/`urgent_outcome` (keeping the 48h check due unless `unplayable`), dequeue on `--skip`, and update `load_subtitles` read-back to show the newest urgent/scheduled outcome (design.md, Decisions 2, 3, and 5). Verify: `tests/test_yt_subtitles_db.py`.
- [x] 2.2 `src/itgraph/yt/subtitles_pass.py`: expose `fetch_video_subtitles(database, video_id, ...)` bypassing `<48h`, `backfill_enabled`, `run_videos`, and `daily_videos` while checking video existence, proxy route, `open_halt`, and 30-day byte budget and recording a `YtSubtitleRun`; in `run_subtitles`, dequeue `NONE`/`UNREADABLE` urgent rows while leaving `TRACKS` queued for `:27` (design.md, Decisions 3 and 4). Verify: `tests/test_yt_subtitles_pass.py`.
- [x] 2.3 `src/itgraph/cli.py`: add `--fetch <url|id>` to `yt subtitles` (rejecting non-YouTube refs and combinations with positional `<ref>`, `--limit`, `--resume`, or `--skip` via `typer.BadParameter` before DB/proxy calls), wire `fetch_video_subtitles`, and document `yt subtitles --fetch` in `src/itgraph/README.md` and `deploy/runbook.md` (`--subtitles` variant) (design.md, Decision 6). Verify: `tests/test_yt_subtitles_cli.py` and documented help output.

## 3. Summaries urgent pass and priority queue

- [x] 3.1 `src/itgraph/db/yt_summaries.py`: prioritize `yt_urgent_videos` (`queued_at` ascending) ahead of horizon/backlog/failed order in `due_videos` (bypassing `backfill_enabled` and horizon), and add queue cleanup helpers for finished, refused, or trackless urgent videos (design.md, Decision 3). Verify: `tests/test_yt_summaries_db.py`.
- [x] 3.2 `src/itgraph/yt/summaries_pass.py`: expose `summarize_video(database, video_id, ...)` bypassing `daily_videos`, `run_videos`, `monthly_tokens`, `run_minutes`, and `backfill_enabled` while enforcing API key, `open_halt`, `waiting_until`, video & searchable track presence, and existing current-track summaries/refusals, writing a `YtSummaryRun` row, and clearing `yt_urgent_videos` on summary or refusal (design.md, Decisions 3 and 4). Verify: `tests/test_yt_summaries_pass.py`.
- [x] 3.3 `src/itgraph/cli.py`: add `--fetch <url|id>` to `yt summarize` mutually exclusive with `<ref>`, `--limit`, `--resume`, and `--retry`, and document `yt summarize --fetch` in `src/itgraph/README.md` and `deploy/runbook.md` (`--summaries` variant) (design.md, Decision 6). Verify: `tests/test_yt_summaries_cli.py`.

## 4. Urgent comments and bot follow-up compatibility

- [x] 4.1 `src/itgraph/db/yt_quota.py`, `src/itgraph/db/yt_comments.py`, and `src/itgraph/db/alert_buttons.py`: map `YtCommand.COMMENTS` to `YtQuotaPool.GENERAL`; write `urgent_*` in `record_video_read(..., urgent=True)` preserving `<7d` `first_*`/`second_*` as `NULL` (and advancing elapsed `first_*`/`second_*` once past age); update `load_video_comments` and bot follow-up button/reply queries to pick the newest non-null timestamp across `{urgent, first, second}` on `yt_comment_reads` (design.md, Decisions 2 and 5). Verify: `tests/test_yt_comments.py`, `tests/test_yt_quota.py`, and `tests/test_alert_buttons_db.py`.
- [x] 4.2 `src/itgraph/yt/comments.py`: expose `fetch_video_comments(database, video_id, ...)` checking video existence in `yt_raw_videos`, opening `yt_client.youtube(database, YtCommand.COMMENTS)`, calling `read_video_comments`, deleting the video if absent from YouTube, recording empty urgent reads on `commentsDisabled`/`forbidden`, bypassing `7d`, `backfill_enabled`, and `youtube_comments_daily_units` while respecting general pool caps and daily exhaustion (design.md, Decision 4). Verify: `tests/test_yt_comments_steps.py`.
- [x] 4.3 `src/itgraph/cli.py`: add `yt comments` with optional `--fetch <url|id>` (printing help and exiting `0` cleanly when `--fetch` is omitted), and document `yt comments --fetch` in `src/itgraph/README.md` and `deploy/runbook.md` (the `plain` console variant) (design.md, Decision 6). Verify: `tests/test_comments_cli.py` and `tests/test_yt_quota.py`.

## 5. Single-video embedding

- [x] 5.1 `src/itgraph/db/embed.py`: expose `embed_video(database, model, *, video_id, model_key=MODEL_KEY, batch=BATCH)` verifying the video exists in `yt_raw_videos` and updating only missing or stale vectors across `YtVideoEmbedding`, `YtVideoSummary.vec`, and `YtSubtitleEmbedding` / `YtSubtitleChunkEmbedding` for that video without scanning other rows (design.md, Decision 4). Verify: `tests/test_embed_db.py`.
- [x] 5.2 `src/itgraph/cli.py`: add `--fetch <url|id>` to `embed` validating a YouTube link/id and calling `embed_video`, and document `embed --fetch` in `src/itgraph/README.md` and `deploy/runbook.md` (the `plain` console variant) (design.md, Decision 6). Verify: `tests/test_embed_cli.py`.

## 6. Integration

- [x] 6.1 Run `make validate` against local test PostgreSQL and verify lint, typecheck, ansible-lint, schema/role/backup tests, and coverage pass cleanly.
- [x] 6.2 Run `openspec validate yt-urgent-enrichment --strict` and verify clean validation.

## Workflow follow-up

- Proceed with `/openspec-apply-change` for `yt-urgent-enrichment`, deploy to test then production, exercise `--fetch` on host, and archive `yt-urgent-enrichment` cleanly before starting `yt-topic-radar`.
