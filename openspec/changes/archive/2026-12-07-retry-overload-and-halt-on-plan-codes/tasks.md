# Tasks

## 1. Settings

- [x] 1.1 `config.py`: `youtube_summaries_overload_codes` (`1305`), `youtube_summaries_overload_retries` (3) and `youtube_summaries_overload_seconds` (20), each with the comment that says what it bounds; `summaries_overload_codes`, read as the halting codes are; the default of `youtube_summaries_halting_codes` with the four codes, its comment saying what each of the six names (design.md, Decisions 2, 3 and 7). `src/itgraph/README.md`'s list of the default halting codes. Verify: `tests/test_config.py` — the three defaults; the overload codes read from a comma-separated value; the halting default holds the six.

## 2. The client

- [x] 2.1 `tests/yt_summaries_fakes.py`: `configure()` sets the three settings as their defaults are and the halting codes as the new default, so that no test depends on a default moving. Verify: `tests/test_yt_summaries_client.py` — the four codes halt beside `1113` and `1313`.
- [x] 2.2 `yt/summaries.py`: `ask()` asks again for an overload — a 429 whose code is in `youtube_summaries_overload_codes` — up to `youtube_summaries_overload_retries` times, `youtube_summaries_overload_seconds` apart; a `Retry-After` later than the pause and no later than the retries' span is waited in its place, and a longer one raises at once with its moment; each try is a request; the halting codes are read first; a try is logged with its code and its wait, and never the key; the pause is taken as the clock is, so that a test's stands still. Every 429's message names its code where the body has one (design.md, Decisions 2 to 4 and 6). Verify: `tests/test_yt_summaries_client.py` with `MockTransport` — an overload and then a 200 gives the answer after two requests and one pause of twenty seconds; four overloads raise `RateLimited` naming `1305` after three pauses; a `Retry-After` of forty seconds makes the pause forty; of five minutes raises at once with the moment, after one request; a 429 of another code raises at once, after one request; a code in both lists halts; no retries asks once; a body with no code reads as before. `test_a_429_of_another_code_does_not_halt`, whose `1305` is now asked again, is rewritten around a code in neither list.
- [x] 2.3 `src/itgraph/README.md`, "How it stops": the 429 names the retries, the code in the error and the codes that halt; its closing sentence says what is retried and what is not. `deploy/runbook.md`, "If the pass is waiting": an overload is asked again three times before the run ends, and the row's error names the code that ended it. Verify: a read of both.
- [x] 2.4 Wherever else a halt was "a code that names the account" it is the account, its plan or its key — the operator's word of 2026-12-07, given once 1.1 to 4.2 were applied: `src/itgraph/README.md`'s table of series, `deploy/runbook.md`'s "Monitoring", the help of `yt summarize` — which also says an overload is asked again first — `metrics/series.py`'s help and comment, `YtSummaryRunOutcome`'s docstring and the revision `94747add27b8`'s; and a delta on `collection-monitoring` widens the series' row. Verify: a read of each; `openspec validate --strict`.

## 3. The pass

- [x] 3.1 `yt/summaries_pass.py`: the pass hands `ask()` its sleep, and an overload that outlasts the retries ends the run as any 429 does — the video still due with only the moment it was asked for, the half-hour's wait, the error naming the video — with every try among the run's requests (design.md, Decision 4). Verify: `tests/test_yt_summaries_pass.py` — an overload that clears: the video is summarized, the run reads on, two requests, and one pause of twenty seconds beside the gap; one that stays: `rate_limited`, the wait, the error naming the video and the code, four requests, and the video due with neither a failure nor a refusal.
- [x] 3.2 `yt/summaries_pass.py`: the day's ceiling is read inside a run from the day's count as it is, which already holds the videos the run has asked for, with no requests added to it (design.md, Decision 5). `src/itgraph/README.md`'s sentence on what counts as asked says that a video asked again is one. Verify: `tests/test_yt_summaries_pass.py` — the ceiling is read again before every video: with room for three in the day and another run's asks spending it during the run, the run asks for no more, saying the day's ceiling is spent; and a video asked four times is one of the day's.

## 4. Integration

- [x] 4.1 `make validate` green on the final code. Verify: its output.
- [x] 4.2 `openspec validate retry-overload-and-halt-on-plan-codes --strict`. Verify: its output.

## 5. Operator steps

- [x] 5.1 **(operator)** A release tag; the pin moved and deployed in the test environment first, then in production.
- [x] 5.2 **(operator)** The first days in `yt_summary_runs`: the share of `rate_limited`, the codes in the errors, and whether nine retries twenty seconds apart suffice — the three settings follow what they say.

## 6. The count after the pilot

Given on 2026-12-07 once the pilot had passed: the free tier refused 12 of 20 requests that night, which three retries do not hold (design.md, Decision 9). Tasks 1.1 to 3.2 above record what was built that night, in three retries and four requests; 6.1 to 6.3 raised both to nine and ten.

- [x] 6.1 `config.py`: `youtube_summaries_overload_retries` is 9 by default, its comment saying what nine cost and what measured them. Verify: `tests/test_config.py` — the default; `tests/yt_summaries_fakes.py` — `configure()` follows it.
- [x] 6.2 `tests/test_yt_summaries_client.py`, `tests/test_yt_summaries_pass.py`: an overload that stays is ten requests and nine pauses; a `Retry-After` is waited in its place up to the pauses together, 180 seconds at nine (design.md, Decisions 3 and 9).
- [x] 6.3 `src/itgraph/README.md`, `deploy/runbook.md` and the help of `yt summarize` name nine. Verify: a read of each.
- [x] 6.4 The delta, `proposal.md` and `design.md` say nine, and the proposal's line on time no longer says the pauses cannot add up over a run — they do, on every video that clears late. Verify: a read.
- [x] 6.5 `make validate` green on the final code. Verify: its output.
- [x] 6.6 `openspec validate retry-overload-and-halt-on-plan-codes --strict`. Verify: its output.

## Workflow follow-up

- Archive the change after the release is deployed and the first days have been read.
