# Proposal

## Why

Two by-hand runs of the pass, on 2026-12-07 from 05:05 to 06:03 Moscow time, were each ended by the provider's 500: 38 videos in the first and 50 in the second, and then the run's error — `the provider answered 500: Operation failed`, and `the provider answered 500: Internal network failure, error id: …, please try again later`, which is the provider's own wording for a network error. Two in 143 requests, each about three minutes after the run's last summary. By the requirement "A Failure Ends The Run And Leaves The Video Due" a 5xx is the route's failure and ends the run at once, so at that rate a run of 150 videos meets one almost always and is cut at about its 45th video, and `complete` is almost never the newest outcome. The overload, asked again nine times since `retry-overload-and-halt-on-plan-codes`, held through both runs.

The operator decided the same day: an answer of 5xx is asked again inside the run.

On the same reading the operator decided a second thing. One of the first fourteen summaries stored was 146 words: the request asks for at most 120 and the pass stores what comes up to three times that, as the last sentence of the requirement "A Summary Is Prose In The Track's Language" says — while its first promised a summary of no more than 120 words. The sentence is corrected; the limit is not enforced.

## What Changes

- **An answer of 5xx is asked again inside the run.** Up to `youtube_summaries_failure_retries` times, 2 by default, `youtube_summaries_overload_seconds` apart, 20 by default: each try one of the run's requests, the video once against the day's ceiling. A 5xx that stays, a timeout and a connection that fails end the run as they do today — failed, the video due, the failure counted. No `Retry-After` is read from a 5xx.
- **The requirement on a summary's form says what is stored.** The request asks for the limit; the model may run past it, and is stored as it came. Nothing in the code moves.
- **Documentation.** The README's section on the pass, the runbook and the command's help say what is asked again and what is not.
- **Not in this change:** a retry for a timeout or a connection that fails — the request may have been answered and paid for; a retry of a 408; an end to the rule that a first failure ends the run.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `youtube-summaries`: the pacing requirement, since a video may cost more than one request after a 5xx too; the failure requirement, which gains the asking-again; and the requirement on a summary's form, whose first sentence is corrected.

## Impact

- **Code**: `yt/summaries.py` — the asking-again after a 5xx in `ask()`; `config.py` — one setting; `cli.py` and `yt/summaries_pass.py` — the help and the docstring; their tests in `tests/test_yt_summaries_client.py`, `tests/test_yt_summaries_pass.py` and `tests/test_config.py`.
- **Documents**: `src/itgraph/README.md`, `deploy/runbook.md`, the main spec.
- **Untouched**: the schema, the role, the series — the setting is the image's — both collectors, the raw layer, the subtitles pass, the embedding job and the bot.
- **Time**: a 5xx that clears costs one or two pauses on its video; one that stays costs two requests more before the run ends as today.
