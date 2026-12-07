# Tasks

## 1. The client

- [x] 1.1 `yt/client.py`: in `YouTube.get`, an `httpx.HTTPError` on an attempt that is not the last is logged at WARNING — the method, the exception's class, which attempt — and asked again after the loop's pause, as a 5xx is; on the last it raises `ApiError(None, None, …)` as today. The attempt's booking is left without an outcome, and each attempt is booked and counted against `--limit` as every attempt is (design.md, Decisions 2, 3, 5 and 6). The module docstring and the `ATTEMPTS` comment say what is asked again and why the next attempt is a new connection's. Verify: `tests/test_yt_client.py` below; `make typecheck`.
- [x] 1.2 `tests/ytfakes.py`: the fake's queue takes an exception beside a response, and its handler raises it in that request's place — the line going silent. Verify: used by 1.3 and 2.1; nothing else in the suite moves.
- [x] 1.3 `tests/test_yt_client.py`: "a request that gets no answer is asked again" — two requests, two units booked, the journal `[unknown, ok]` — replacing `test_no_answer_leaves_the_outcome_unknown` and keeping the unknown outcome it asserted; and "a request that is never answered stops the command" — three requests, three units, `[unknown, unknown, unknown]`, `could not reach YouTube: ReadTimeout` (design.md, Decision 7). Verify: the first red on the old `client.py`, both green on the new.

## 2. The command

- [x] 2.1 `tests/test_yt_watch_cli.py`: "a request that gets no answer is a pass" — `itgraph yt watch` against a fake whose first answer is a read timeout exits 0 and records a complete pass; the module's docstring says a request that fails after every attempt is a failure (design.md, Decision 7). Verify: red on the old `client.py`, green on the new.

## 3. Documents and specs

- [x] 3.1 `src/itgraph/README.md`, "Quota": what is asked again — a server error, a rate limit and a request without an answer, twice at most, each attempt booked, the attempt without an answer kept with its outcome unknown — and that the command stops when the attempts are used up. Verify: the paragraph stands beside "Units are never refunded", and `grep -rn "never got an answer" src/ tests/` finds nothing.
- [x] 3.2 The delta of this change: "Transient Failures" MODIFIED whole, its three scenarios kept and two added. Verify: `openspec validate retry-unanswered-api-requests --strict`.

## 4. Integration

- [x] 4.1 `make validate` green on the final code. Verify: its output, read whole.
- [x] 4.2 `openspec validate retry-unanswered-api-requests --strict`. Verify: its output.

## 5. Operator steps

- [x] 5.1 **(operator)** A release tag; the pin moved and deployed in the test environment first, then in production.
- [x] 5.2 **(operator)** Whether three attempts suffice — in `yt_requests` the bookings without an outcome, each followed inside its run by an answered one, and in `yt_watch_passes` no failed pass on `could not reach YouTube`.

## Workflow follow-up

- Archive the change after the release is deployed and some weeks of the journal have been read.
