# Design

## Context

See proposal.md — Why. What shapes the approach, read in the code and in the journal on 2026-12-07:

- **What exists.** `YouTube.get` in `yt/client.py` makes every request the project sends: for each attempt it books the units, sends, and sorts what comes back. A 5xx and a 429 are asked again while an attempt remains, after 2 and 4 seconds; a 4xx stops the command with what YouTube said. An `httpx.HTTPError` — no answer — raises at once as `ApiError(None, None, "ReadTimeout")`, and its booking is left without an outcome. `watch_pass` turns that into a failed pass and `yt watch` exits 1.
- **Measured.** Ten bookings without an outcome in 140,443 since 2026-10-25, each the end of a pass 30.4–30.7 seconds long. The hung request was the 1st to 12th of its run, after up to eleven answers inside one second: a sudden silence, not a slowing. The fifty-channel `channels.list` answers in 0.10 seconds at the median and took five seconds or more twelve times in fourteen days, so its slow tail is YouTube's own.
- **The connection after a timeout.** httpcore 1.0.9 closes a connection whose request raised — `_response_closed` sees the cycle unfinished and calls `aclose()` — so an attempt asked again is a new connection's, as a 5xx's is a new backend's.
- **Google's own client.** `googleapiclient/http.py`, `_retry_request`: "Retry on SSL errors and socket timeout errors", beside its 5xx and 429.

## Goals / Non-Goals

**Goals:**

- A request that hangs once costs its command the timeout and a pause, and nothing else.
- A route that is down ends the command as today, with the journal as honest as it is.
- The ledger's two rules hold untouched: booked before sent, never returned.

**Non-Goals:**

- The summaries provider's client; a longer or a per-method read timeout; a change to the alert.

## Decisions

### 1. What the operator decided (2026-12-07)

To the reading of the ten passes, «Да, давай повторять»:

- A request that gets no answer is asked again in the client's existing loop, on my proposal: three attempts, the pauses 2 and 4 seconds, each attempt booked as every attempt is.

### 2. "No answer" is every transport failure the client already catches — **not covered by the requirements**

The same `httpx.HTTPError` that raises today: the timeouts — read, connect, write, pool — a connection refused, reset or dropped, and a protocol error. Each means the one thing that matters here: nothing came back to read as an answer, so the booking is left unknown and the request is worth one more attempt. No line is drawn between a request that was sent and one that was not; both are reads, since nothing the project asks of the API writes.

Rejected: a read timeout alone — the measured failure, but a connection that is refused or dropped leaves the same unknown and has the same cure.

### 3. One count, the loop's — **not covered by the requirements**

A request answered 5xx and then left without an answer spends its three attempts together; there are not three for each kind. The bound on one request stays what it was: three attempts, 96 seconds at most when each times out.

Rejected: a count of its own for a no-answer — a request could then cost five attempts, and nothing observed asks for it.

### 4. The booking without an answer is left as it is — the spec's

"Units Are Booked Before a Request" and "Request Journal" already say it: the units stay counted, the outcome stays unknown, since Google may well have answered and charged. The asking-again books its own attempt, so the ledger can only overcount — by one unit a hang, ten in six weeks. Here the summaries' rule differs, on purpose: there a timeout and a failed connection are not asked again, as `youtube-summaries` says, since a provider's tokens are in no answer to count and a request is a minute long.

### 5. The attempt is logged, and the error raised is the last failure's — **not covered by the requirements**

A no-answer that is not the last attempt is logged at WARNING beside a 5xx's line: the method, the exception's class, which attempt. The key cannot be in it, the class name being all the exception gives the line, and the URL is not in it, as it is not in the 5xx's. When the attempts are spent, the command stops with today's message — `could not reach YouTube: ReadTimeout` — the last failure's class.

### 6. `--limit` bounds the asking-again — **not covered by the requirements**

An attempt asked again is a request of the command, as an attempt after a 5xx is: `--limit` counts it and can stop it with `RequestLimitReached`.

### 7. The result is asserted once, at the command

At the widest seam that can fail for it: `itgraph yt watch` run against a fake whose first answer is silence exits 0 and records a complete pass — shown red on the old code. The client's tests keep what the command cannot show: the journal's unknown beside the answered attempt, the two bookings, and three silences ending the command with three unknown.

## Risks / Trade-offs

- [YouTube charged the request that got no answer] → the journal says unknown and the units stay booked; the asking-again books its own, so the ledger overcounts by one unit a hang — ten in six weeks, against a reserve of 4,000 a day.
- [The route is down, not one request] → 96 seconds and three units per command instead of 30 and one, then the failure of today; inside every deadline, the shortest the poll loop's ten minutes.
- [A request that hangs on every attempt] → the command fails as today and the alert fires as today. Only a hang that clears stops being reported.
- [A command slower by up to 66 seconds] → no reading moves: each is stamped with the moment it was taken, as every late one is.
- [Two rules, the API's and the summaries'] → deliberate, and written in both designs: a unit is booked before the request; a provider's tokens are in no answer to count.

## Migration Plan

A release of the image alone: no schema, no setting, no input of the role. Rollback is the previous release — a request without an answer then ends its command at once, as before.

## Open Questions

- Whether three attempts suffice, read after some weeks from `yt_requests`: a row without an outcome that is not the last of its run is one that cleared, and failed passes of the poll loop should be gone from `yt_watch_passes`.
