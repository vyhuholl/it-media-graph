# Proposal

## Why

The summaries pass takes every 429 that carries no halting code for a cap reached, and ends the run for half an hour. That is right for the provider's codes that name a limit and wrong for the one that names a moment. The pilot's first request, on 2026-12-07 at 01:08 Moscow time, was answered 429 with the code 1305 — "The service may be temporarily overloaded, please try again later" — and cost the run its half-hour, although nineteen minutes later the same key and the same model took a prompt of the same length in characters — 106,521 tokens — and answered 200. The operator decided the same night: an overload is asked again a few times inside the run, three times twenty seconds apart on my proposal. The pilot, later that night, said how often the overload comes — 12 of 20 requests — and the count became nine: design.md, Decision 9.

The same reading of the provider's table found four more 429 codes that waiting cannot mend — 1309, a coding plan expired; 1311, a plan without the model; 1314, an enterprise package expired; 1315, a key for enterprise coding only — which the default `youtube_summaries_halting_codes` waits out for half an hour at a time and never halts on. The operator decided: they halt.

## What Changes

- **An overload is asked again inside the run.** A 429 whose error code is in `youtube_summaries_overload_codes`, `1305` by default, is asked again up to `youtube_summaries_overload_retries` times, 9 by default, `youtube_summaries_overload_seconds` apart, 20 by default: at most three and a half minutes of waiting on a video. A `Retry-After` inside the pauses together is waited instead of the pause; a longer one ends the run at once, as every 429 does today. Once the retries are spent the run ends as it does today, rate-limited, and the half-hour wait follows. No other answer is retried.
- **Every 429 is recorded with its code.** The run's error names the code the provider answered, as a halt's error does, so an overload is told from a cap once the run is over.
- **The day's ceiling counts videos; the run's record counts requests.** A video asked ten times is one against the ceiling and ten among the run's requests.
- **Four more codes halt.** The default of `youtube_summaries_halting_codes` becomes `1113,1309,1311,1313,1314,1315`.
- **Documentation.** The README's section on the pass and the runbook's say what is retried and which codes halt. Wherever else a halt was "a code that names the account" — the README's table of series, the runbook's monitoring, the command's help, the halted series' help, the type's docstring — it is the account, its plan or its key; the operator asked for this on 2026-12-07, once the rest was applied.
- **Not in this change:** a retry for any other answer — a 5xx stays the route's failure, which ends the first run and refuses the video from the second; a retry by hand, a shorter half-hour, or a different provider; the order of the videos.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `youtube-summaries`: an overload is retried briefly inside the run — the pacing requirement, since a video may cost more than one request; the 429 requirement, since a 429 no longer always ends the run at once; and the halting requirement, which gains the codes that name the plan.
- `collection-monitoring`: the row of `itgraph_youtube_summaries_halted` names the codes that halt, as the series' help does.

## Impact

- **Code**: `yt/summaries.py` — the retry around a video's request, and the code in a 429's message; `yt/summaries_pass.py` — the videos this run has asked for, counted apart from its requests; `config.py` — three settings and the halting default; `cli.py` and `metrics/series.py` — the help and the comment that say what halts; their tests in `tests/test_yt_summaries_client.py`, `tests/test_yt_summaries_pass.py` and `tests/test_config.py`.
- **Documents**: `src/itgraph/README.md`, `deploy/runbook.md`.
- **Untouched**: the schema, the role — the three settings are the image's, as the gap and the half-hour are — the series, both collectors, the raw layer, the subtitles pass, the embedding job and the bot.
- **Time**: at most three and a half minutes more on a video. The pauses add up over a run as the provider refuses — about half a minute a video at the pilot night's rate, which a run of 150 does not fit its fifty-five minutes in; the daytime rate says whether the pause wants lowering.
