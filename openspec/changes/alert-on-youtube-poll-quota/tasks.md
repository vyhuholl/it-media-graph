# Tasks

Tasks marked **(operator)** reach a server or the test environment, and are the operator's. The agent sends no request to YouTube, runs no pass and no CronJob, and points nothing at the production database.

Rules for every task:

- Every task that changes code ends on a green `make validate`.
- No migration: the exporter's role already reads `yt_watch_passes` whole.
- No value from the production database enters a file, an artifact or a commit. Aggregates only.

## 1. The series

- [x] 1.1 `_youtube` in `metrics/series.py` reads the quota day's passes off `yt_watch_passes` by `started_at`: `itgraph_youtube_watch_passes{outcome}` for each outcome of `YtPassOutcome`, 0 where there was none; `itgraph_youtube_watch_deferred_passes` for the passes with a deferred check or a deferred reading. Verify: `tests/test_metrics.py` answers "The quota day's passes by outcome" and "The passes that put work off" at the scrape — the quota day before's spent and deferring passes do not count — and the second is shown red on the old code.
- [x] 1.2 `tests/test_metrics.py`'s `EXPECTED` names the two series, and its quota test reads the watch cap at 4,000. Verify: the same file.

## 2. The reserve

- [x] 2.1 `youtube_watch_reserve` defaults to 4,000, and its comment says what the loop spends a channel a day and what the inventory was when 3,000 was set. Verify: `tests/test_config.py` — the default caps leave five thousand, not six.

## 3. Documents

- [x] 3.1 `src/itgraph/README.md`: the quota table — 4,000 and 5,000 — the paragraph that prices the loop at 500 channels, and the two rows of the series table. Verify: a read-through finds no sentence that still says 3,000 of the reserve or 6,000 of the general pool.
- [x] 3.2 `docs/PLAN.md`: a re-measurement at 894 seeds and the reserve raised, dated, as the paragraphs above it are. Verify: the same read-through.

## 4. Integration

- [x] 4.1 `make validate` green on the final code. Verify: its output.

## 5. The server's repository

- [x] 5.1 Committed to its `main`, not pushed: `ItgraphYoutubeQuotaHigh` removed; `ItgraphYoutubePoolSpent` and `ItgraphYoutubeWatchDeferring` as design.md's Decision 2 gives their expressions and their words; the role's README where it lists the dashboard's panels and the project's alerts; a panel of the two series. Verify: the repository's own tests pass; `promtool test rules`, run through a container since none is installed, fires each rule at its threshold and keeps it silent one below.

## 6. Operator steps

- [ ] 6.1 **(operator)** A release tag; the pin moved and deployed in the test environment, then in production. On the dashboard: the watch cap reads 4,000, the general cap 5,000, and the two series are drawn.
- [ ] 6.2 **(operator)** The server's repository: pushed; `make infra` in the test environment, then `make infra PROD=1` from the controller. The next morning Lookout says nothing at 10:30.
- [x] 6.3 **(operator)** `src/itgraph/README.ru.md`, the operator's translation: the quota table.
