# Tasks

## 1. Schema

- [x] 1.1 Add `text_ru` to `YtVideoSummary` in `db/models.py` — a nullable text, the Russian text beside an English summary — and write one Alembic revision after `5b3fa6fcead1` that adds the column and grants `SELECT (text_ru)` on `yt_video_summaries` to `itgraph_bot`; verify with `uv run alembic check` on a scratch `_test` database and `tests/test_yt_summaries_schema.py` passing.
- [x] 1.2 Prove the revision on a database the migrations built, in `tests/test_alert_summary_russian_role.py`: the column is not there at `5b3fa6fcead1` and is at head, the bot's grant on it follows, and it goes down and up again; verify the file passes alone and under `make test`.

## 2. The request and the answer

- [x] 2.1 In `yt/summaries.py`, make the instruction of an English track ask for the English summary, then a line holding only the divider, then the Russian text of at most the same words, and double `max_tokens` for that track; leave a Russian track's request as it is; verify with the scenarios "What the request asks of an English track" and "A Russian track" in `tests/test_yt_summaries_client.py`, and `max_tokens` read as 960 and 480.
- [x] 2.2 Split an answer at its divider lines into `Answer.text` and `Answer.text_ru` as design.md says, the Russian text over three times the limit left out and the English text judged by today's rules; verify with the scenarios "Two texts", "No divider", "A Russian text too long" and "An English summary too long" in `tests/test_yt_summaries_client.py`, and every existing refusal test unchanged.

## 3. The pass stores, replaces and counts

- [x] 3.1 Make `store_summary` in `db/yt_summaries.py` take `text_ru` and write it in the insert and in the upsert's `set_` alike; verify in `tests/test_yt_summaries_db.py` that a stored Russian text is read back and that the scenario "Made again" leaves none beside the new summary.
- [x] 3.2 Make `_summarize` hand the Russian text over, and `RunSummary` count the videos stored from an English track without one, the run's line saying so where there are any; verify in `tests/test_yt_summaries_pass.py` with the scenarios "The run's line", "None" and "A Russian track", and that a video answered with two texts stores both.

## 4. What a message quotes

- [x] 4.1 Give `summary_text` in `db/yt_alerts.py` its `russian` switch — the Russian text where one is stored, the English summary otherwise — and make `YoutubeQueue.render` ask for it for the Russian topic and for a radar message; verify in `tests/test_alert_summaries_delivery.py` with "A Russian text beside the summary" and "The same summary to the English topic" at `YoutubeQueue.render`, and "A Russian text, in the Russian topic" through `deliver_once`.
- [x] 4.2 Make `bot/radar.py` have the radar's message quote the Russian text where one is stored; verify in `tests/test_bot_radar_delivery.py` at `deliver_radar` with the scenarios "The message" and "No Russian text stored" (youtube-radar).
- [x] 4.3 In `tests/test_alert_summary_russian_role.py`, have the bot's role quote the Russian text by the queue's own statements and the reader select the column; verify the file fails with `permission denied` where the revision's grant is taken out, and passes with it.

## 5. The read-back and the documents

- [x] 5.1 Make `itgraph yt summarize <id>` print the Russian text after the summary where one is stored; verify in `tests/test_yt_summaries_cli.py` with "A Russian text beside it", the read-back of a summary without one unchanged.
- [x] 5.2 Correct `src/itgraph/README.md` (Summaries: the two texts of an English track, the read-back), `deploy/runbook.md` (Summaries; what the radar's and the Russian topic's messages quote) and the purpose of `openspec/specs/youtube-summaries/spec.md`; verify each names what the code does and `openspec validate --specs --strict` reports no warning that was not there before.

## 6. Integration

- [x] 6.1 In `deploy/ansible/e2e.sh`, have the radar's block store a summary with a Russian text beside the passed video and find the Russian text, and not the English, in the subscriber's message; verify by a run of `make test-e2e` (the operator's go-ahead). The block's SQL and its check are rehearsed on a scratch database and with `jq`.
- [x] 6.2 Run `make validate` and fix what it reports; verify it is green with nothing skipped.

## 7. The operator's

- [x] 7.1 Confirm the choices design.md marks **not covered by the requirements**: the column, the instruction and its divider, how an answer with three or more pieces is read, the run's line's wording and the read-back's.
- [x] 7.2 After the deploy, read several fresh summaries with `itgraph yt summarize <id>` from a console, and say whether the Russian text is there and reads well.
- [x] 7.3 Commit, release and deploy, the test environment first.

## Workflow follow-up

- Verify the change against its artifacts (`/opsx:verify`) once tasks 1–6 are done, then archive it.
- The vector of the Russian text and the search over it are a change of their own, on the operator's word.
