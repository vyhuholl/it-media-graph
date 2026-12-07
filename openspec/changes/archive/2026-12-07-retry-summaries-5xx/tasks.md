# Tasks

## 1. Settings

- [x] 1.1 `config.py`: `youtube_summaries_failure_retries` (2), with the comment that says why two and what is not asked again; the comment of `youtube_summaries_overload_seconds` says the pause is taken after a 5xx too (design.md, Decisions 2 and 3). Verify: `tests/test_config.py` — the default, and a negative value refused.

## 2. The client

- [x] 2.1 `tests/yt_summaries_fakes.py`: `configure()` sets the new setting as its default is, so that no test depends on a default moving. `Provider` fails a test that asks more than `ASKINGS` times: a try that never runs out is then a failure and not a hang, as a mutation check found.
- [x] 2.2 `yt/summaries.py`: `ask()` asks again after an answer of 5xx, up to `youtube_summaries_failure_retries` times, `youtube_summaries_overload_seconds` apart; each try is a request; a try is logged with the status and its wait; a 408, a timeout and a failed connection raise at once; the overload's count and the 5xx's are each their own (design.md, Decisions 3 to 5). Verify: `tests/test_yt_summaries_client.py` — a 500 and then a 200 gives the answer after two requests and one pause, the try logged; a 500 that stays raises `Failure` after three requests and two pauses; a 500 and then an overload are each asked again; the count is asked again as configured; a 408, a timeout and a failed connection raise after one request.
- [x] 2.3 `yt/summaries.py`'s and `yt/summaries_pass.py`'s docstrings say what is asked again.

## 3. The pass

- [x] 3.1 `yt/summaries_pass.py`: nothing moves but the count — a 5xx that clears is summarized and the run reads on with no failure counted; one that stays ends the run `failed` as today, after its tries, each among the run's requests (design.md, Decision 5). Verify: `tests/test_yt_summaries_pass.py` — a 500 that clears: two videos summarized, three requests, one pause beside the gap, no failure counted; one that stays: `failed`, three requests, two pauses, the video due with one failure; the second failure on one video refuses it after its tries, and the run reads on.

## 4. Documents and specs

- [x] 4.1 `src/itgraph/README.md`: "What is sent and what is kept" and "How it is paced" say a video is asked again after a 5xx too; "How it stops" and the sentence after it name the new setting and say what is not asked again; the opening paragraph asks for the word limit and says an answer may run past it. `deploy/runbook.md`'s Monitoring says what a `failed` run now is. The help of `yt summarize` says a 5xx is asked again twice first. Verify: a read of each.
- [x] 4.2 The delta of this change; the delta of `retry-overload-and-halt-on-plan-codes` carries the same pacing text; the main spec's requirement on a summary's form is corrected at once (design.md, Decisions 6 and 7). Verify: `openspec validate retry-summaries-5xx --strict` and `openspec validate retry-overload-and-halt-on-plan-codes --strict`.

## 5. Integration

- [x] 5.1 `make validate` green on the final code. Verify: its output.
- [x] 5.2 `openspec validate retry-summaries-5xx --strict`. Verify: its output.

## 6. Operator steps

- [x] 6.1 **(operator)** A release tag; the pin moved and deployed in the test environment first, then in production.
- [x] 6.2 **(operator)** Whether the asking-agains clear the 5xx — in `yt_summary_runs` the runs `failed` on a 500, and in the Job's log the lines that ask again — the count follows what they say.

## Workflow follow-up

- Archive the change after the release is deployed and the first 5xx have been read.
