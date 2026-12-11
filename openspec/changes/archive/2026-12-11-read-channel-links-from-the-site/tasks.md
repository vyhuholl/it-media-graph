# Tasks

## 1. The Table

- [x] 1.1 Add the model to `db/models.py` and one Alembic revision creating `yt_raw_channel_links` with the check `num_nonnulls(links, refused) = 1` (`design.md` Decision 3); the reader takes the table through its default privileges and no other role is granted anything; verify the revision goes up, `alembic check` reports no drift, and one step down and up again on a scratch database whose name ends in `_test`.
- [x] 1.2 Write `db/yt_channel_links.py` — how many channels are due and the first `limit` of them, seeds first and by id among each; a reading stored; a stored reading read back; verify a test per scenario of "A Run Is Bounded By Its Limit" that names the due set and the order, and that the check refuses a row with both a list and a reason and a row with neither.

## 2. The Page

- [x] 2.1 Write `yt/channel_links.py` — the address of a channel's «about» view; `read_page(engine, channel_id)` through the initialized `YoutubeTab` extractor, one request, a page past 16 MiB refused as a page (Decision 2); verify the request is one and counted, at the seam the pass's tests fake the engine at.
- [x] 2.2 Write `parse_page(html, channel_id)`: the initial data read as the channel's only where `metadata.channelMetadataRenderer.externalId` is the id asked for, the entries found by their key wherever they sit, the address kept as the page gave it; verify a test per scenario of "A Reading Holds What The Page Listed" and of "A Failure Ends The Run And Leaves The Channel Due" over a saved, made-up page under `tests/fixtures/` — seven links in the page's order, none, another channel's page, a body with no initial data, the consent wall's shape — with every id spelled `UCfake…`.

## 3. The Run And The Command

- [x] 3.1 Write the run: the open halt read first; the engine, the route and the gap of the pass; each reading committed before the run goes on; a refusal recorded and the third in a row, a bot check, a 429 and a 403 recorded through `record_run` as the pass records its halt, with the error beginning «channel links: » and the bytes the readings do not hold (Decisions 5 and 6); verify a test per scenario of "The Reader Reaches The Site By The Subtitles' Route Alone", "Refusals Are Recorded, Not Retried", "A Bot Check Ends Collection On The Exit", "The Reader's Traffic Is In The Month's Budget", "The Reader Needs No Key And Spends No Unit" and "One Bot Check Ends Collection Until A Person Resumes It" in the `youtube-subtitles` delta.
- [x] 3.2 Make `bytes_in_last_month` in `db/yt_subtitles.py` count the readings beside the runs (Decision 7); verify a test for "What the pass sees" and "The reader's readings", and the pass's own budget tests green with no change.
- [x] 3.3 Write the counts of Decision 8 as a pure function over a reading, the Telegram inventory and the channel's stored description, a link read as `parse_tme_link` reads one and a username resolved as the description signal resolves one; verify a test per scenario of "A Run Reports Counts And Names No Channel" and "Logs Name Ids Only", the latter with logging at debug level.
- [x] 3.4 Add `itgraph yt channel-links` to `cli.py`: `--limit` for a run, an id to print what is stored, neither refused before any request; verify a test per scenario of "No limit" and of "A Channel's Links Are Printed By Id", and that the run's exit is non-zero where it halted or failed.

## 4. Documents

- [x] 4.1 Name the second reader in the paragraph on the exit of `AGENTS.md` (Decision 11); verify the paragraph says what the code does — one reader on a schedule, one by hand under a limit, one budget, one halt.
- [x] 4.2 Document the reader in `src/itgraph/README.md` under "Subtitles", and the two commands and the measuring steps of the Migration Plan in `deploy/runbook.md`; verify each documented command runs as written.

## 5. Integration

- [x] 5.1 Extend the e2e with the reader's refusal without a route — the e2e runs without a key, so the console's plain variant is where it is run — and with the absence of a CronJob for it; verify `make test-e2e` shows both checks.
- [x] 5.2 Run `make validate`; verify it is green.
- [x] 5.3 Run `make test-e2e`; verify it is green.

## 6. The Operator's

- [x] 6.1 Read the "Open Questions" and the "Not Covered By The Requirements" lists of `design.md`. — Read on 2026-12-11: all confirmed, and the change applied on the operator's word.
- [x] 6.2 Commit; tag the release; deploy to the test environment, where the reader exits non-zero naming the setting.
- [x] 6.3 Deploy to production. `scripts/on-host.sh --subtitles yt channel-links --limit 3`, then `scripts/on-host.sh --subtitles yt channel-links <id>` for one of the three, compared with the channel's page by eye.
- [x] 6.4 `--limit 50` a run, each line read. Decide on what the lines say: a signal and a schedule, in a change of their own, or the reader removed.
- [x] 6.5 Bring `README.ru.md` in step; archive this change.

## Workflow follow-up

- The operator took the delta to "Nothing Is Presented As A Person" on 2026-12-11: it goes in with the rest.
- What the measurement found, and what it decided, is written into `proposal.md` before the archive.
