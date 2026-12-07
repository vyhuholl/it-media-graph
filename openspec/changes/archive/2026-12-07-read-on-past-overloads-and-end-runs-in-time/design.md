# Design

## Context

See proposal.md — Why. What shapes the approach, read in the code and in production on 2026-12-07:

- **What exists.** `ask()` in `yt/summaries.py` asks again after an overload while a try remains, and otherwise raises `RateLimited` — for a 429 of another code, for an overload whose tries are spent, and for an overload whose `Retry-After` names a moment beyond the retries' span, with that moment. The pass in `yt/summaries_pass.py` answers every `RateLimited` alike: the video's moment is written, the run ends rate-limited and waits the half-hour or the named moment. The video stays due with no failure, so the order puts it first again.
- **A row of three exists.** Refusals in a row: a list in the pass, appended on a refusal and cleared when a summary is stored; the third ends the run failed, naming the three.
- **The ceilings' check.** Before each video the pass reads the day's count and the month's tokens; a run by hand — `limit` given — is exempt from both and bounded by its limit alone.
- **The clock.** The pass reads the moment through `Clock` and sleeps through `Sleep`, so a test's clock stands still and its pauses are counted.
- **Two Jobs.** The schedule's is the CronJob's, with a deadline of 3,300 seconds. A run by hand goes through `scripts/on-host.sh`, from the console's manifest, under four hours.
- **The role.** The summaries' four settings are in the shared config, listed in `__itgraph_yt_summaries_keys` so that no long-running workload reads them and moving one restarts nothing. The summaries CronJob's deadline is a literal with a comment that sizes it at ten seconds a video.

## Goals / Non-Goals

**Goals:**

- A run ends complete whenever the provider answers at all, inside its Job's deadline.
- One unlucky video costs its tries and no more.
- What the provider asks to be waited is waited.

**Non-Goals:**

- A rest for a video outlasted run after run; a bound by time on a run by hand; a change to the overload's retries, its pause or the wait; the monitoring's texts.

## Decisions

### 1. What the operator decided (2026-12-07)

«Да, давай один change, два требования.», and to the two questions that followed, «Так. Всё как рекомендуешь.»:

- A video that outlasts the overload's tries stays due and the run reads on; the run is rate-limited, with the half-hour's wait, only when three videos in a row outlast theirs, and its error then names the three.
- The minutes are 40, the Job's deadline 55: fifteen for the video in hand.
- A run by hand is not bounded by time — by its `--limit` alone, as today.
- A `Retry-After` beyond the retries ends the run, as today: the provider asks to be waited. A stored summary ends the row. The video stays due and is first in the next run. A run ended by its minutes is `complete` and says why in its line. The number lives in the role, and the deadline is derived from it; nothing changes in an inventory. What was written at ten seconds a video is corrected.

### 2. How the pass tells an outlasted overload from a cap and from a named moment — **not covered by the requirements**

`RateLimited` carries `outlasted`, false unless an overload's tries were spent and no `Retry-After` was named. The pass reads on only then. An overload whose last answer names any moment — a `Retry-After` inside the retries on its last try, or one beyond them — ends the run as today: the provider named a moment, and reading on would ask before it. A 429 of another code is a cap and ends the run at once. No overload has carried a `Retry-After` in production: every rate-limited row waited exactly the half-hour.

Rejected: reading on whenever the tries are spent — a `Retry-After` of five minutes would be asked after one second; the pass reading the answer itself — the client reads the answer, the pass reads the client.

### 3. The row, and what ends it — **not covered by the requirements**

A list in the pass, as the refusals' row: a video is added when its overload is outlasted, and the list is cleared when a summary is stored, on the line that clears the refusals. A refusal or a second failure between two outlasted videos does not end it: the row is of videos the provider would not answer, and only one it answered ends it. `OVERLOADED_IN_A_ROW` is 3, a constant beside `REFUSALS_IN_A_ROW` — the operator's number, and not a setting.

From the third, the run ends as one 429 ends it today — the video's moment written, the outcome, the wait counted from the moment the run ended — with the error `3 videos in a row outlasted the overload (<id>, <id>, <id>): ` followed by the last answer as the client kept it, the whole cut to a run's 200 characters. With the provider's message of today, the three ids and the code fit.

Rejected: a count over the whole run — a long run would end on overloads hours apart; two — at 78 % two in a row come to one pair in 140, at 89 % to one in ten.

### 4. The pass waits the overload's pause once more before the next video — **not covered by the requirements**

After an outlasted overload the run sleeps `youtube_summaries_overload_seconds`, and then the gap, as before every video. Rejected: the gap alone — the next request would leave one second after a 429, where every request that followed a 429 has waited the pause.

### 5. The minutes bound every run started without a `--limit` — the operator's for a run by hand; the letter is mine

The check is the ceilings', before a video is asked for; the exemption is theirs, `limit` given. A run started by hand without a `--limit` is the schedule's in its behaviour, inside the console's four hours. The minutes are counted from the moment the run reads first, through the pass's clock.

### 6. The number lives in the role, and the deadline is derived from it — the operator's, on my proposal

`itgraph_yt_summaries_run_minutes`, 40, in `defaults/main.yml` and `meta/argument_specs.yml`. `YOUTUBE_SUMMARIES_RUN_MINUTES` is in the shared config beside the summaries' four settings and among `__itgraph_yt_summaries_keys`, so that no long-running workload reads it and moving it restarts nothing. The summaries CronJob's `active_deadline` is the minutes times sixty and 900 more. The image's `youtube_summaries_run_minutes` is 40 by default, for a run the role does not start.

Rejected: the image's setting alone, the role keeping its literal — two numbers that must agree, stated twice; an `env` entry on the summaries CronJob alone — the settings reach the Job through the config, and the console's variant reads the same config, which is what lets a run by hand go past the minutes by its `--limit`.

**The margin, fifteen.** A video in hand at its worst usual: nine pauses, three minutes; two answers of 5xx at the three minutes each took in production, six; an answer, up to three — twelve. Fifteen covers it and ten does not. A request that hangs to its timeout of 600 seconds is covered by no margin: the deadline ends the run, as before this change.

### 7. A run ended by its minutes is `complete` and says why in its line — the operator's

The note `the run's minutes are spent`, as the ceilings' notes: printed by the line the command prints, and not stored — the schema does not move.

### 8. What was written at ten seconds a video says what was measured

The comment on the run's count in `config.py`, the summaries CronJob's in the role, the one beside it in `tests/test_deploy_role.py`: 28 seconds a video at the fastest run measured and 164 at the slowest, so a run is bounded by its minutes and the count is its outer bound.

## Risks / Trade-offs

- [The provider refusing everything] → three videos cost ten minutes and thirty requests before the run ends and waits the half-hour, where today one costs three minutes and ten; the rate of asking is the same, one request in twenty seconds, for three times as long.
- [A refusal rate near 90 %] → one run in three still ends on the row within fifteen videos (0.3 to the third a triple): the provider is then the limit, and the count is the operator's to move.
- [A video refused whatever the day] → it costs its tries, three and a half minutes, in every run, first in the queue; a rest is a later decision, read from the rows' errors.
- [The video in hand overruns the margin] → it takes nine pauses, two 5xx and a slow answer on one video; the deadline ends the run as before this change, and the summaries stored are kept.
- [The minutes cut a list short] → the next run takes the list from its head: the same videos, less those summarized.
- [A video the pass gave up on counts against the day] → as after any 429 today: once, whatever its tries.
- [A first deploy of the role] → the input has a default and the deadline is what it was; nothing for an operator to set.

## Migration Plan

A release of the image and a run of the role, deployed in the test environment first and then in production. No schema, no inventory, and no restart beyond any release's own. Rollback is the previous release with the previous role: an outlasted overload ends the run again, and the deadline sizes nothing.

## Open Questions

- The rate of the overload by the hour, and whether three in a row is the right bound where the rate is near 90 % — the first days, from the rows' errors; the constant follows what they say.
- Whether a video comes to be outlasted run after run — the same rows; then a rest.
- Whether 40 minutes is the right share of the 55 — from how many runs end by their minutes and how many by their list.
