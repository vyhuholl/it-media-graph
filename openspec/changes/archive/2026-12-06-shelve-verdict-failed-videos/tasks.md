# Tasks

## 1. The verdict and the row

- [x] 1.1 `yt/subtitles.py`: `Verdict`, a class of `Failure`, raised by `_in_the_channel_s` for both of its messages; the docstrings of `Failure`, `Verdict` and `_in_the_channel_s` say which ends every run and which shelves a video (design.md, Decision 1). Verify: `tests/test_yt_subtitles_engine.py` — `test_where_nothing_names_the_video_s_and_the_channel_cannot` raises `Verdict`.
- [x] 1.2 `db/models.py`: `YtSubtitleRead.verdict_failures` and its docstring; a revision adding the column, not null, default 0, after `7be1c4d2a9f0` (design.md, Decisions 2 and 3). Verify: `uv run alembic revision --autogenerate` on the development database proposes that column and nothing else; the suite's schema fixture, which runs `alembic upgrade head` on every worker's database, builds it.
- [x] 1.3 `db/yt_subtitles.py`: `SHELVED_AT` and `_SHELVED`; `record_failure` takes `verdict` and returns whether the video is now shelved; `_due` keeps a shelved video back until the second age from `last_attempt_at`; `due_videos` orders it last (design.md, Decisions 2, 4 and 5). Verify: `tests/test_yt_subtitles_db.py` — the new tests design.md's Decision 8 lists.

## 2. The run

- [x] 2.1 `yt/subtitles_pass.py`: a `Verdict` that shelved the video is not raised — its id goes to the summary, the refusals' streak is cleared, the loop takes the next video, and the line ends `; shelved <id>`; any other `Failure` ends the run there, a shelved video's as any other's (design.md, Decision 6). Verify: `tests/test_yt_subtitles_pass.py` — the new test of design.md's Decision 8: the first run failed and naming the video, the second complete, reading on to the backfill's video, 27 days later asking nothing of it and 29 days later reading it; and the test of a route failure on a shelved video, which ends the run.
- [x] 2.2 `yt/subtitles_pass.py`: `_read_video` raises a `Failure` or a `Halt` again with the video's id first (design.md, Decision 7). Verify: in the same file the tests of Decision 8 that assert the id — the verdict's, the route's, the refused track's and the track that cannot be read.

## 3. Documents

- [x] 3.1 `src/itgraph/README.md`, "Subtitles: `yt subtitles`": "When" and "How it stops" as design.md's Decision 10 says. Verify: a read-through finds no sentence saying that a video the pass cannot choose a track for ends run after run.
- [x] 3.2 `deploy/runbook.md`, "Subtitles": the paragraph "A video that keeps failing" is rewritten around the verdict, the skip and the second age; "If collection is halted" says the error names the video (design.md, Decision 10). Verify: a read-through of the two.
- [x] 3.3 The docstrings: the pass's module, `_read_video`, and the command's in `cli.py` (design.md, Decision 10). Verify: `make lint` and `make typecheck` are green.

## 4. Integration

- [x] 4.1 `make validate` green on the final code. Verify: its output.
- [x] 4.2 `openspec validate shelve-verdict-failed-videos --strict`. Verify: its output.

## 5. Operator steps

- [x] 5.1 **(operator)** A commit and a release tag; the pin moved and deployed in the test environment first, then in production. The revision adds one column; no revision of rows runs.
- [x] 5.2 **(operator)** Either before the release `scripts/on-host.sh --subtitles yt subtitles --skip <id>` for each video now ending the runs — the ids are the rows of `yt_subtitle_reads` with failures and no reading — or nothing by hand: after the release each ends one run more as failed and is shelved by the next.
- [x] 5.3 **(operator)** Over the first days: `yt_subtitle_runs` shows complete runs hourly, `ItgraphSubtitlesNotCompleting` has cleared, and the videos past the horizon are asked for.

## Workflow follow-up

- Archive the change after the release is deployed and the operator's steps are done.
