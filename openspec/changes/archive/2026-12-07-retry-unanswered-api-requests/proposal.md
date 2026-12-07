# Proposal

## Why

Ten passes of the YouTube poll loop have failed in its whole history, each on one request to the Data API that got no answer for the whole read timeout, and each ending its Job — which the monitoring reports as a failed run and clears when the next slot's pass succeeds. The journal shows the same ten requests and no others: booked, never answered, `ReadTimeout`. Nine were the fifty-channel `channels.list` the pass opens with, one in 6,270 of those requests; the other 46,303 requests of the other commands never met one. The client asks again on a 5xx and a 429; a request that gets no answer raises at once.

The operator decided on 2026-12-07, «Да, давай повторять»: a request that gets no answer is asked again.

## What Changes

- **A request that gets no answer is asked again** — a timeout, a broken connection — as one answered with a 5xx or a 429 is: inside the client's existing loop, three attempts at most, waiting 2 and then 4 seconds, each attempt booked before it is sent. The attempt without an answer stays in the journal as it is today, its units counted and its outcome unknown.
- **A request that is never answered stops the command** as it does today: the pass `failed`, the exit status 1.
- **Documentation.** The client's docstring and the README's section on the quota say what is asked again.
- **Not in this change:** the summaries provider's client, where a timeout and a failed connection end the run by the operator's decision of 2026-12-07 in `retry-summaries-5xx`; a longer read timeout; the subtitles pass; the alert on a failed run, which goes on reporting one.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `youtube-api-access`: the requirement "Transient Failures", which gains the asking-again after a request that got no answer.

## Impact

- **Code**: `yt/client.py` — the asking-again in `YouTube.get`; `tests/ytfakes.py`, so a test can make the line go silent; `tests/test_yt_client.py`, `tests/test_yt_watch_cli.py`.
- **Documents**: `src/itgraph/README.md`, the client's docstring, the main spec.
- **Untouched**: the schema, the role, the settings, the ledger's rules, both collectors, the subtitles and the summaries passes, the bot.
- **Time and quota**: a hang that clears costs its command the timeout, one pause and one unit more. A route that is down costs a command 96 seconds and three units where it cost 30 and one — inside every command's deadline, the shortest of which is the poll loop's ten minutes.
