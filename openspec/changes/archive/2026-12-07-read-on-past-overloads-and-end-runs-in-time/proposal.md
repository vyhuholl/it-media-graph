# Proposal

## Why

On 2026-12-07, the first day of the scheduled pass with the ceilings on, no run ended complete after 07:27 Moscow time, and at 10:27 the monitoring said so — three hours without a complete run. Two things keep `complete` out of reach, both measured that morning.

**An overload that outlasts its tries ends the whole run.** The run of 08:27 stored 15 summaries in 41 minutes and ended rate-limited on one video — the longest then due — answered 429/1305 ten times in a row. The 09:27 run fell inside the half-hour's wait. The 10:27 run began with the same video, since a 429 leaves it due, never failed and still first, and was answered so ten more times. The 11:27 run began with it a third time, and it passed on its thirtieth request of the day. From 09:07 to 11:30 the pass stored nothing. The provider refused 78 % of that first run's 67 requests, all ten of the second's and 89 % of the third's first 35, against 37–41 % in the two runs of 05:00–06:00: at 78 % one video in twelve outlasts nine retries, at 89 % one in three. The overload is random by the request — the next video is no less likely to pass — and the wait was designed for a cap.

**A run of 150 videos never fits the Job's 55 minutes.** The deadline was sized at ten seconds a video. The fastest pace measured is 28 seconds — 50 videos in 23 minutes 40 seconds — which makes 150 videos 71 minutes; the run of 08:27 took 164 seconds a video. `yt summarize` handles no signal, so a run the deadline kills records no row, as "Each Run Is Recorded" says: it is in no series, it is a failed Job, and the budget — read from the runs' rows — never counts its tokens. No run has reached the deadline yet; the longest ran 40 minutes 54 seconds. This is read from the code and the role.

The operator decided the same day: one change, two requirements — the run reads on past a video that outlasts the overload's tries, and ends by itself before its deadline.

## What Changes

- **A video that outlasts the overload's tries no longer ends the run.** It stays due, counted once against the day's ceiling as after any 429, and the run reads on to the next video, after the pause and the gap. A stored summary ends the row of such videos. Three in a row end the run as rate-limited, with the half-hour's wait and an error naming the three: the provider is then refusing whatever the video. A 429 of another code, and an overload whose `Retry-After` names a moment beyond the retries, end the run as today.
- **A scheduled run asks for no video once `youtube_summaries_run_minutes`, 40 by default, have passed since it started**, and is recorded as complete, its line saying that the minutes are spent. The video in hand is finished. The count of videos stays as the outer bound. **A run by hand is not bounded by the minutes**: by its `--limit` alone, as today — its Job has four hours.
- **The role owns the number.** `itgraph_yt_summaries_run_minutes`, 40 by default, reaches the summaries Job as its setting, and the Job's `activeDeadlineSeconds` is derived from it: the minutes and fifteen for the video in hand — 55 as today, so the hourly slot and the deploy's wait do not move. No inventory changes.
- **Documentation.** What was written at ten seconds a video — `config.py`, the role and its test, the README, the runbook — says what was measured.
- **Not in this change:** a rest for a video outlasted run after run — it is first again in the next run, as after any 429 today, and costs at most its tries; a bound by time on a run by hand; the count of the overload's retries and its pause; the text of the monitoring's alerts, which lives in the infrastructure repository.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `youtube-summaries`: the requirement on a 429 — only the third overload in a row ends the run, and a `Retry-After` beyond the retries ends it at once; the requirement on the overload — its scenario of one that stays is rewritten; a requirement added — an outlasted overload leaves its video due and the run reads on, three in a row ending it; a requirement added — a scheduled run ends by its minutes and is recorded complete; the requirement on a run by hand — the minutes do not bound it.

## Impact

- **Code**: `yt/summaries.py` — `RateLimited` says whether an overload was outlasted; `yt/summaries_pass.py` — the row of outlasted videos, the minutes, the docstring; `config.py` — one setting and the comments that said ten seconds; `cli.py` — the help of `yt summarize`. Their tests: `tests/test_yt_summaries_client.py`, `tests/test_yt_summaries_pass.py`, `tests/test_config.py`, `tests/yt_summaries_fakes.py`.
- **The role**: the input in `defaults/main.yml` and `meta/argument_specs.yml`; the setting among the summaries' keys of `vars/main.yml`, and the summaries CronJob's deadline derived from the input; `tests/test_deploy_role.py`.
- **Documents**: `src/itgraph/README.md`, `deploy/runbook.md`, the main spec.
- **Untouched**: the schema, the series, both collectors, the raw layer, the subtitles pass, the embedding job and the bot.
- **Time**: where the provider refuses everything, three videos cost ten minutes and thirty requests before the run ends and waits, where today one costs three minutes and ten; a run ended by its minutes asks for one video more, at most its tries.
