# Tasks

Tasks marked **(operator)** reach a server, YouTube or the test environment, and are the operator's. The agent sends no request to YouTube, runs no pass and no CronJob, and points nothing at the production database.

Rules for every task:

- Every task that changes code ends on a green `make validate`.
- Migrations are verified on a scratch database whose name ends in `_test`.
- Fixtures are synthetic: fake ids are spelled as obviously fake, and no real channel, video, title or line of a subtitle is used. The listing under `tests/fixtures/` is written for the tests, shaped as a probe printed a dubbed video's on 2026-12-02.
- No value from the production database enters a file, an artifact or a commit. Aggregates only.
- The engine is never run in a test: a fake stands behind the seam of task 1.1.

## 1. The engine's seam

- [x] 1.1 `tracks_of` in `yt/subtitles.py`: within a language the first entry of the video's own — one without `tlang` — and a language whose entries are all translations is no track; `live_chat` is left out; the `-orig` listings still are. `extract` returns the tracks with the original audio's languages as the engine names them from the formats — preference 10, and where no format has it, 5 — matched on the primary subtag. Verify: unit tests over a synthetic listing written for them (`tests/fixtures/subtitles_listing_dubs.json`: `ar` first with its own address, `en` after entries translated from `ar`, an `-orig` twin for each, a `live_chat` entry) — the English track is found and kept, the Arabic is not the only one, the replay is not a track; a result with no formats names no original.
- [x] 1.2 `choose` takes the original audio's languages and the channel's language, and decides as design.md's Decisions 1 and 2 say: one language; the original audio's; YouTube's mark of the original's (`variant=gemini`, a dub's being `timing-optimized`); the channel's language, a track by hand before a generated one, where that is English or Russian; otherwise a `Failure` naming the languages found. A track by hand in the language chosen wins, and one that needs a token is passed over, as before. Verify: `tests/test_yt_subtitles_engine.py` answers every scenario of "One Track A Video" and of "The Channel's Language Decides Where Nothing Else Does"; the existing table test still passes.

## 2. The database side

- [x] 2.1 `due_videos` in `db/yt_subtitles.py` selects each video's channel and the channel's language onto `DueVideo`, and orders by the horizon first while the backfill is on: inside it before past it, then never failed before failed, longest first, newest first. Verify: `tests/test_yt_subtitles_db.py` answers both scenarios of "Videos Inside The Horizon Are Read Before The Backfill's"; with the backfill off the existing order tests pass unchanged.
- [x] 2.2 `take_back` is removed from `db/yt_subtitles.py`, with its test: nothing calls it after task 3.2. Verify: `tests/test_yt_subtitles_db.py` no longer has the taking-back test, and `make validate` is green.

## 3. The pass

- [x] 3.1 `_day_spent` in `yt/subtitles_pass.py` adds the run's own reads back before it compares: a run reads what the day has left. Verify: `tests/test_yt_subtitles_pass.py` answers "What the day has left" at the pass's seam — the ceiling at 5, one video asked for in the last 24 hours and ten due read four, and the next run reads none with the note — shown red on the old code.
- [x] 3.2 Refusals: the pass keeps the videos refused in a row, and once three channels are among them the run ends halted with an error naming the three ids; the readings stay recorded with YouTube's reason; no later run makes a request until `--resume`; `_take_back` is removed. Verify: `tests/test_yt_subtitles_pass.py` answers "Three in a row" (three channels: halted, the three recorded, a later run asks nothing, a resumed one reads), "Three of one channel" and "Two, then a good one", and two channels refused in the order channel, channel, first channel again carry on. A refusal halt is recorded as the `halted` row the exporter already reads, so `tests/test_metrics.py` needs no test of its own.
- [x] 3.3 `_read_video` hands `choose` the channel's language; a `Failure` from it ends the run as any failure does. Verify: a pass test with a video of a channel in another language whose listing names no original — the run is failed with the languages in its error, and the reading row counts one failure and no reading.

## 4. The revision

- [x] 4.1 A revision after `42739126aec3` deletes every `yt_raw_subtitles` row that is generated and whose language's primary subtag is neither `en` nor `ru`, and the `yt_subtitle_reads` row of each of those videos; its docstring says why, as `fb31bd0b6656` does; the downgrade does nothing. Verify: on a scratch `_test` database brought to the revision before it, rows are sown — a generated Arabic track with a video read at both stages, a generated Bengali one, a generated English one stored as `en-US`, a generated Russian one and a track by hand in Hebrew — and after `upgrade head` the two first tracks and their readings are gone and the three others lie as they were; then a generated German track is stored as the mended pass stores one, and a later `upgrade head` — what a later deploy runs — leaves it and applies nothing; `downgrade` to the revision before and `upgrade` again end cleanly.

## 5. Documents

- [x] 5.1 `src/itgraph/README.md`, "Subtitles: `yt subtitles`": the paragraph of which track is kept says what is done where a video has generated tracks in several languages and where nothing names the video's; the paragraph of when says videos inside the horizon are read before the backfill's; the paragraph of how the pass stops says refusals halt at three channels and stay recorded; the row of `itgraph_youtube_subtitles_halted` names both causes. Verify: a read-through finds no sentence that still says three refusals end a run as failed or are asked again.
- [x] 5.2 `deploy/runbook.md`, "Subtitles": the halt paragraph names the second cause and where its reasons are read; step 4 says the videos inside the horizon go first. Verify: the same read-through.
- [x] 5.3 AGENTS.md: the invariant of the bot check gains a sentence that refusals from three channels in a row end collection the same way, and why a channel's own refusals do not. Verify: the sentence is there and names no provider.
- [x] 5.4 The docstrings that say what `halted` means — the pass's module, `YtSubtitleRunOutcome`, `YtSubtitleRun`, the README's table — say a bot check or refusals. Verify: `grep -rn "halted" src/itgraph/yt/subtitles_pass.py src/itgraph/db/models.py` finds none that names the bot check alone.

## 6. Integration

- [x] 6.1 `make validate` green on the final code. Verify: its output.

## 7. Operator steps

- [ ] 7.1 **(operator)** In the server's repository, the text of `ItgraphSubtitlesHalted` as design.md's Decision 8 words it, in the test environment first.
- [ ] 7.2 **(operator)** A release tag; the pin moved and deployed in the test environment, then in production, with the ceiling at 0 and the backfill off. The revision runs at the upgrade. Through the tunnel: no generated track outside English and Russian in `yt_raw_subtitles`, and the videos inside the horizon due again.
- [ ] 7.3 **(operator)** `scripts/on-host.sh --subtitles yt subtitles --limit 3`, then `scripts/on-host.sh yt subtitles <id>` for each: a track in the channel's language.
- [ ] 7.4 **(operator)** The ceiling to 3,000 and the backfill on, as the runbook's step 4 says; over the first days, the languages stored for the videos read again — design.md's Open Question 1.
