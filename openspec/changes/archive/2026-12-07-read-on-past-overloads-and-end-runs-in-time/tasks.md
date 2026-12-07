# Tasks

## 1. Settings and the role

- [x] 1.1 `config.py`: `youtube_summaries_run_minutes` (40, a whole number of at least 1), with its comment — what it bounds, a run started without a `--limit`, and that the role's Job ends fifteen minutes later; the comment on the run's count says what was measured, 28 seconds a video at the fastest run and 164 at the slowest, so that the minutes bound a run and the count is its outer bound. `tests/yt_summaries_fakes.py`: `configure()` sets the new setting as its default is, so that no test depends on a default moving (design.md, Decisions 6 and 8). Verify: `tests/test_config.py` — the default.
- [x] 1.2 The role: `itgraph_yt_summaries_run_minutes` (40) in `defaults/main.yml` with its comment and in `meta/argument_specs.yml`; `YOUTUBE_SUMMARIES_RUN_MINUTES` in the shared config beside the summaries' four settings and among `__itgraph_yt_summaries_keys`; the summaries CronJob's `active_deadline` derived from the input — the minutes times sixty and 900 more — its comment saying what was measured and what the fifteen are for; the comment beside `SCHEDULES` in `tests/test_deploy_role.py` likewise (design.md, Decision 6). Verify: `tests/test_deploy_role.py` — at the default the summaries CronJob's deadline is 3,300 as before and its pod reads the setting as `40`; with the input at 30 its deadline is 2,700 and no other Job's moves; `test_the_summaries_settings_reach_the_pods_and_restart_nothing` names the fifth setting, moved and restarting nothing.

## 2. The client

- [x] 2.1 `yt/summaries.py`: `RateLimited` carries `outlasted`, true only where an overload's asking-again is spent and no `Retry-After` was named; a 429 of another code and an overload with a moment named raise with it false (design.md, Decision 2). Verify: `tests/test_yt_summaries_client.py` — ten overloads with no `Retry-After` raise `RateLimited` with `outlasted` true and no moment; a `Retry-After` of forty seconds on the last try raises with the moment and `outlasted` false; one of five minutes raises at once with the moment, `outlasted` false; a 429 of another code raises `outlasted` false.

## 3. The pass

- [x] 3.1 `yt/summaries_pass.py`: a video whose overload is outlasted with no moment named is recorded as asked, as after any 429, and the run reads on — after the overload's pause and the gap — with the row of such videos (`OVERLOADED_IN_A_ROW`, 3) ended by a stored summary; from the third the run ends rate-limited with the wait as today, its error naming the three and the code (design.md, Decisions 3 and 4). `test_an_overload_that_stays_ends_the_run_rate_limited` is rewritten around what replaced it. Verify: `tests/test_yt_summaries_pass.py` — an overload that stays: the second video is asked for after nine pauses, the pause and the gap; ten requests for the first, which is still due with neither a failure nor a refusal, one against the day's ceiling; two that stay and then a summary: the run carries on; three in a row: `rate_limited`, the half-hour's wait, the error naming the three and `code 1305`, thirty requests, three against the day's ceiling; a `Retry-After` on the last try ends the run as before. Each new assertion fails on a mutation of what it names — the row's size, the pause, its clearing.
- [x] 3.2 `yt/summaries_pass.py`: a run started without a `--limit` asks for no video once the minutes have passed since it started, says `the run's minutes are spent` in its line and is recorded complete; the video in hand is finished; a run with `--limit` is not bounded by the minutes. The fakes let a test move the pass's clock as a request is answered (design.md, Decisions 5 and 7). Verify: `tests/test_yt_summaries_pass.py` — three videos due and the clock at the fortieth minute after two: the third is not asked for, the run is `complete` with the note, and the third is still due; a video asked for before the minutes and answered after them is summarized, and the run then ends complete with the note; a run that ends its list inside the minutes carries no note; by hand with `--limit 3` the third is asked for past the minutes. Each fails on a mutation of the bound — not the inclusive boundary, which no test pins: a second at the fortieth minute decides nothing.
- [x] 3.3 `yt/summaries_pass.py`'s docstring: the minutes among the ways a run ends, and what an outlasted overload does. Verify: a read.

## 4. The command and the documents

- [x] 4.1 `cli.py`: the help of `yt summarize` and of its `--limit` — the minutes bound the schedule's run and not a run by hand; an overload that is outlasted leaves its video due and the run reads on, three in a row end it (design.md, Decisions 3 and 5). Verify: a read of each through `uv run itgraph yt summarize --help`.
- [x] 4.2 `src/itgraph/README.md`: "How it is paced" names `YOUTUBE_SUMMARIES_RUN_MINUTES` (40) and says a run by hand is not bounded by it; "How it stops" — the 429 bullet says an outlasted overload no longer ends the run, that three in a row do, and that a `Retry-After` naming a moment ends it; the minutes are a way a run ends, `complete`, and the sentence on the count says what was measured. Verify: a read.
- [x] 4.3 `deploy/runbook.md`: the summaries' table of inputs names `itgraph_yt_summaries_run_minutes`; "The first days" says what was measured — 15 to 85 videos an hour at the pace of 2026-12-07 — so that the day's ceiling is not what bounds a day; "If the pass is waiting" says which 429s end a run and that one outlasted overload does not; Monitoring says what `rate_limited` as the newest is. Verify: a read.

## 5. Integration

- [x] 5.1 The delta read once more against what was built — the pause before the run reads on, the note's words, the deadline — and corrected where the two differ (design.md, Decisions 4, 6 and 7). Verify: `openspec validate read-on-past-overloads-and-end-runs-in-time --strict`.
- [x] 5.2 `make validate` green on the final code. Verify: its output.
- [x] 5.3 `make test-e2e` green: the shared config gains a key, and no long-running workload restarts for it. Verify: its output.

## 6. Operator steps

- [x] 6.1 **(operator)** A release tag; the pin moved and deployed in the test environment first, then in production. Nothing to set in an inventory.
- [x] 6.2 **(operator)** The first days in `yt_summary_runs` and the Jobs' logs: the runs `complete` whose line says the minutes are spent; how many end on the row of three, and whether a video is outlasted run after run — the count and the minutes follow what they say.

## Workflow follow-up

- Archive the change after the release is deployed and some days have been read.
