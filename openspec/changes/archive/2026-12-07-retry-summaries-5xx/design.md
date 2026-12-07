# Design

## Context

See proposal.md — Why. What shapes the approach, read in the code and at the provider on 2026-12-07:

- **What exists.** `ask()` in `yt/summaries.py` makes a video's request, asks again after an overload while a try remains, and sorts the answer: a 5xx and a 408 raise `Failure`, as do a timeout and a failed connection. The pass counts the failure and, on a video that has never failed, ends the run `failed`.
- **Measured.** Two by-hand runs with nine overload retries, from 05:05 to 06:03: 88 videos in 143 requests, 55 of them refused 1305 and none exhausted; and two answers of 500, each ending its run, each about three minutes after the run's last summary, both on Russian tracks — in the second run the videos ran from 15 to 65 thousand tokens. The texts were "Operation failed" and "Internal network failure, error id: …, please try again later".
- **The provider's table.** Its 500s are "Internal Error", 1200 "API Call Error", 1230 "API call process error" and 1234, a network error that says to try again later. The first run's text is on none of them.
- **The client's timeout** is 600 seconds: the provider answered inside it both times.

## Goals / Non-Goals

**Goals:**

- A 5xx that is the provider's moment costs seconds, and the run reads on.
- A 5xx that stays ends the run as today, with nothing else marked.
- The spec says of a summary what is stored.

**Non-Goals:**

- A retry for a timeout or a connection that fails; a retry of a 408; an end to the first failure ending the run.

## Decisions

### 1. What the operator decided (2026-12-07)

To the reading of the two runs, «Повторять, исправить первое предложение.»:

- An answer of 5xx is asked again inside the run, on my proposal — twice, at the overload's pause.
- A 5xx that stays ends the run as today; a timeout and a connection that fails are not asked again.
- The first sentence of the requirement on a summary's form is corrected, and the limit is not enforced.

### 2. The count is a setting of the image, `youtube_summaries_failure_retries`, 2 by default — **not covered by the requirements**

Two and not nine: a 500 takes about three minutes to arrive, where a 1305 takes a second, so nine asking-agains would be half an hour on a video. A setting and not a literal, as the overload's count is; of the image and not of the role, as its three are.

Rejected: the overload's own count for both — nine tries of three minutes each is a deadline lost.

### 3. The pause is the overload's, and a 5xx's `Retry-After` is not read — **not covered by the requirements**

`youtube_summaries_overload_seconds`, 20 by default: one pause before every asking-again, whichever answer asked for it. The provider's 5xx carries no `Retry-After`; where one comes, the fixed pause is waited and no more.

### 4. 5xx alone; a 408, a timeout and a failed connection stay as they are — **not covered by the requirements**

An answer of 5xx is the provider saying it failed. A request that timed out or could not connect may have been answered and paid for without the answer arriving: asked again, it would be paid for twice, and its tokens are in no answer to count. A 408 is left with them: it has not been met.

### 5. The asking-again is the client's, beside the overload's, each with its own count — **not covered by the requirements**

In `ask()`: an answer of 5xx, while its tries remain, is slept off and asked again, each try a request of the run's as an overload's is. The two counts do not share: a 5xx spends one of its own and an overload one of its own, and whichever is spent on the last answer decides what is raised. A try is logged with the status and the wait, never the body and never the key.

Rejected: one count for both — an overload and a 5xx would end each other's tries.

### 6. Both deltas carry the same pacing text — **not covered by the requirements**

`retry-overload-and-halt-on-plan-codes` is active, and its delta already rewrites "Nothing Paces The Pass But Itself"; a delta replaces the whole requirement when it is archived. This change's delta carries that text with the 5xx added, and the active change's now carries the same, so that whichever is archived last leaves the spec saying both. The active change's "A 429 Ends The Run And Is Waited Out" said that nothing else is retried in that run; it says now that no other 429 is — this change's delta does not carry that requirement, so the two cannot disagree.

### 7. The requirement on a summary's form says what is stored — the operator's decision

The first sentence promised a summary "of no more than 120 words"; the last said an answer is not stored only past three times the limit, and the code follows the last: 146 words were stored, and `TOO_LONG` is 3. The first sentence now asks the request for the limit and says the model may run past it. The main spec is corrected at once, and the delta carries the same text.

## Risks / Trade-offs

- [A 5xx tied to one video] → two more requests and about six minutes before the run ends as today; from its second failure the video is refused and the run reads on.
- [A 5xx that took the provider three minutes to fail] → each asking-again may cost the same three: at most about six minutes on a video, inside the run's deadline.
- [The tokens of a failed request] → in no answer, and not counted; 1.4 % of requests bounds what goes uncounted.
- [One pause, two answers] → `youtube_summaries_overload_seconds` is read for both, and its comment and the README say so.
- [The two changes archived in either order] → the pacing text is the same in both deltas, and nothing else overlaps.

## Migration Plan

A release of the image alone: no schema, no input of the role, and no restart beyond any release's own. Rollback is the previous release — a 5xx then ends the run at once, as before.

## Open Questions

- How many of the 5xx are moments and how many are the video's — the first days, read from `yt_summary_runs` and the asking-agains in the Job's log; the count is a setting.
