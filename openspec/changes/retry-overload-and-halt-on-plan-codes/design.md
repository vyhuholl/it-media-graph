# Design

## Context

See proposal.md — Why. What shapes the approach, read in the code and at the provider on 2026-12-07:

- **What exists.** `ask()` in `yt/summaries.py` makes a video's one request and sorts the answer: a 429 whose code is halting raises `Halt`, any other 429 `RateLimited` with the moment a `Retry-After` names; 401 and 403 halt; a 5xx, a 408, a timeout and a failed connection are the route's failure; the rest refuse. The pass ends the run on `RateLimited`, writes the moment the video was asked for, and keeps the half-hour's wait. A run counts its `requests`, one a request; and inside a run the day's ceiling is checked against that count, since the database's count already holds the videos the run has asked for.
- **Measured.** The pilot's first request — a track of 529,322 characters — was answered 429, code 1305, in 1.2 seconds. Nineteen minutes later the same key and model answered 200 to 529,322 characters of invented prose, 106,521 tokens, in about 28 seconds; a transcript is about a tenth denser in tokens. So the size of the prompt refused nothing, and the overload was a moment. The rest of that night said how often the moment is: of 20 requests from the host and from the operator's own machine, 12 were refused 1305, each in about a second, and each 200 took 29 to 86 seconds. The same video passed from the host on its third try, which cleared the host's address and the track; at a refusal on three requests in five, three tries are outlasted by one video in eight.
- **The provider's table.** Among the 429s: 1113, no balance; 1302, a rate limit on requests; 1305, overloaded; 1308, 1310 and 1316 to 1321, usage limits that each name when they reset; 1309, a coding plan expired; 1311, a plan without the model; 1313, an account flagged; 1314, an enterprise package expired; 1315, a key for enterprise coding alone. An unknown model is a 400 with the code 1211, a prompt too long a 400 with 1261. Every error carries its code in `error.code`; the client already reads it for the halting check, and the run's error kept only the message.

## Goals / Non-Goals

**Goals:**

- An overload costs seconds and a cap still costs the half-hour, with no person needed for either.
- A code that names the plan, the package or the key stops the pass, as the balance and the account do.
- The row of a run says which code ended it.

**Non-Goals:**

- A retry for any answer but the overload's; a pause that doubles; a series that tells an overload from a cap.
- A change in the order of the videos, or in the half-hour.

## Decisions

### 1. What the operator decided (2026-12-07)

- An overload is asked again a few times inside the run, and the four codes that name the plan are among the halting ones.
- Three retries twenty seconds apart, on my proposal — until the pilot, the same night: nine, in Decision 9.
- A change of its own, the first one archived first.
- After the pilot: nine retries and the pause as it is, on my proposal — «Делай как предлагаешь».

### 2. The overload is a list of codes, 1305 by default — **not covered by the requirements**

`youtube_summaries_overload_codes`, read from a comma-separated value as the halting codes are. A setting and not a literal in the code: the provider is three inputs, and another one names its overload otherwise. The halting codes are read first, so a code in both lists halts.

Rejected: retrying every 429 that does not halt — 1302, 1308 and 1310 are caps, which nine more requests mend nothing of and spend against; a cap names when it resets.

### 3. A fixed pause, and a `Retry-After` only inside the pauses together — the numbers are the operator's; the rule for `Retry-After` **not covered by the requirements**

The pause does not double: a pause that stays the same needs no chain kept straight, and the spec can say it in one line. Where the answer's `Retry-After` is later than the pause and no later than the whole of the retries' span, it is waited instead — the provider said when. A later one ends the run at once, as every 429 does today, and waits until it: an answer that asks for longer than all the pauses together — three minutes at nine retries — is a cap's by another name.

### 4. The retry is the client's, around a video's request — **not covered by the requirements**

In `ask()`: the request, and where the answer is an overload and a try remains, the pause and the request again. One place sorts the answers, so the pause, the code and the key's replacement are written once. The pass hears of an overload only as the `RateLimited` raised once the tries are spent, which it handles as it does today. Each try counts as a request, as the first does.

Rejected: the retry in the pass — it would read the code a second time to tell an overload from a cap, and the pacing would live in two places.

### 5. The ceiling counts videos, the record counts requests — **not covered by the requirements**

A video asked ten times is one against the day's ceiling, as the spec says of every video, and ten among the run's requests. The pass keeps its own count of the videos it has asked for, apart from `requests`, and the ceiling reads that one.

Rejected: counting tries against the ceiling — a ceiling in videos would be spent ten times over by one video on a bad minute, and the run's row would disagree with the day's count.

### 6. The code goes into every 429's error — **not covered by the requirements**

"The provider answered 429 (code 1305): …", as a halt's error does; a 429 whose body names no code reads as before. Without the code a row cannot tell an overload that outlasted the retries from a cap, which is the reading the first days need.

### 7. Which codes halt, and which are waited out — the four are the operator's decision; the reading of the rest **not covered by the requirements**

The default becomes `1113,1309,1311,1313,1314,1315`: the balance, the account, the plan, the package and the key's kind — nothing that waiting mends. Waited out stay 1302, 1308, 1310 and 1316 to 1321: each names a limit and when it resets, which is what the half-hour is for.

Rejected: halting on every 429 — the first change's reasoning holds, that under a free tier the caps will come every day.

### 8. Three settings of the image, and no input of the role — **not covered by the requirements**

As the gap and the half-hour are: read by the pass alone, and changed by a release. A host has nothing to say about them until the first weeks have.

### 9. Nine retries by default — the operator's decision of 2026-12-07, on my proposal

The pilot's night refused 12 of 20 requests with 1305, each in about a second, and passed each of its three videos on the second or the third try. At a refusal on three requests in five, three retries are outlasted by one video in eight — each ending its run, about eight videos an hourly run — and nine by one in 165. So `youtube_summaries_overload_retries` is 9: ten requests and at most three and a half minutes on a video, where it was four and a minute.

The pause stays at twenty seconds. What the 1305 is — a pool that is full, or a limit the free tier does not name — is not known, and a shorter pause would be a hammer were it the second. By Decision 3 the span a `Retry-After` may name grows with the count: three minutes.

Rejected: ending the run no more on an overload that outlasts its tries, or a shorter half-hour after it — at nine retries one video in 165 ends so, which costs little; and a smaller count, which the night's rate outlasts. The daytime rate is unread: if it is the night's, a run of 150 does not fit its deadline in pauses, and the pause is the next of the operator's decisions.

## Risks / Trade-offs

- [Nine more requests for a video the provider keeps refusing] → only for the overload's code, twenty seconds apart, and the first overload to outlast them ends the run: nine extra requests in a run that so ends.
- [An overload that lasts minutes] → nine retries cover three and a half minutes; one that lasts longer outlasts them, and the half-hour follows, as before the retries.
- [A provider that names no code] → nothing is retried, and every 429 ends the run as before; its overload codes are one of its inputs.
- [Pauses lost near the Job's deadline] → at most three and a half minutes on a video, and they add up over a run as the provider refuses: about half a minute a video at the pilot night's rate, more than the fifty-five minutes a run of 150 has. A run its deadline kills leaves no row and its tokens uncounted; the daytime rate says whether the pause wants lowering.
- [A code in both lists] → the halting list is read first: it halts.
- [An overload every few requests] → it was so on the pilot's night, three requests in five, which nine retries outlast on one video in 165; the share of `rate_limited` in `yt_summary_runs` says when they do not, and the pause and the count are two settings.

## Migration Plan

A release of the image alone: no schema, no input of the role, and no restart beyond any release's own. Rollback is the previous release — a run ended by an overload is then recorded as it was, and the next one waits the half-hour.

## Open Questions

- How often the free tier answers 1305 by day — one night, from two addresses, measured 12 of 20 requests — and what the code is: the first days, read from `yt_summary_runs`; the three settings follow what they say.
- Whether a provider other than the first names an overload with a 429 at all — when one is configured.
