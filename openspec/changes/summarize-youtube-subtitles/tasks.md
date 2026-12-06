# Tasks

## 1. Schema and settings

- [ ] 1.1 `db/models.py`: `YtVideoSummary`, `YtSummaryRead`, `YtSummaryRun` and `YtSummaryRunOutcome` (`complete`, `rate_limited`, `halted`, `failed`), their docstrings saying why a summary's vector is on its row, why a read row names a track and a model, and what each outcome means (design.md, Decisions 4 and 7). Verify: `make typecheck`; `test_schema_names`.
- [ ] 1.2 One Alembic revision after `c62f5d0c5021` creating `yt_video_summaries`, `yt_summary_reads` and `yt_summary_runs`, the type `yt_summary_run_outcome` and the indexes on `yt_summary_reads.last_attempt_at` and `yt_summary_runs.started_at`, granting the exporter `started_at`, `finished_at`, `outcome` and `resumed_at` of a run, with no backfill; its docstring on why the tokens are counted on the run and what the downgrade loses (design.md, Decision 4). Verify: `tests/test_yt_summaries_role.py` — the revision goes down and up again; the exporter reads a run's moments and its outcome; the exporter cannot read a run's counts, tokens, error or `wait_until`, nor a summary or a read; the exporter writes nothing. `tests/test_yt_summaries_schema.py` — a video that goes takes its summary and its read; a track that goes takes the summary made from it; a summary without its track is refused; a read without its video is refused; one summary and one read a video; the reader reads all three tables.
- [ ] 1.3 `config.py`: the pass's settings — the key, the base URL, the model, the request extra, the word limit, the character limit, the run's bound, the daily ceiling, the monthly budget, the gap, the retry minutes, the halting codes and the backfill's switch — each with the comment that says what it bounds; settings load with no key, since only the pass reads it (design.md, Decisions 3, 6 and 7). Verify: `tests/test_config.py` — the defaults; settings load with no summaries key; the request extra is a JSON object; the halting codes are read from a comma-separated value.

## 2. The client

- [ ] 2.1 `yt/summaries.py`: the request — one instruction and one message holding a title, a description and a track's lines joined in order without their timings, the track's language named from the track, `temperature`, `max_tokens` at four times the word limit, the extra body beside them; a bearer key, one request at a time, a timeout (design.md, Decisions 2 and 3). Verify: `tests/test_yt_summaries_client.py` with httpx's `MockTransport` — the body for an English track and for a Russian one; no start and no duration in it; a line without text left out; the extra body beside the model; the key in the header and nowhere in the body.
- [ ] 2.2 `yt/summaries.py`: the answer — `200` with an answer that can be stored gives the text trimmed and the two token counts; a 429 gives the rate limit and the moment to wait until, `Retry-After` honoured where it is later; 401, 403 and a 429 of a halting code give the halt; 400, an answer empty, cut off or over three times the limit give the refusal with the reason; a timeout, a connection error and a 5xx give the failure; the key replaced in every message that leaves the client (design.md, Decision 7). Verify: `tests/test_yt_summaries_client.py` — each answer once, the moment from `Retry-After`, the code read from a 429's body, and a provider's message that echoes the key recorded without it.

## 3. The pass

- [ ] 3.1 `db/yt_summaries.py`: the selection — a video's searchable track with no summary row of its language, its reading's time and the configured summarizer, and no refusal under the three; inside the horizon only while the backfill is off; ordered as design.md's Decision 5; the day's count and the month's tokens; `store_summary`, which replaces the row and clears its vector; `record_failure`, `record_refusal`, `open_halt`, `resume`, `retry`, `load_summary` and `record_run`. Verify: `tests/test_yt_summaries_db.py` — both tracks, due from the English; Russian alone; no track, not due; summarized once; a better track, the English track's arrival and another summarizer make a video due again; an unchanged track does not; a removed track makes the video due from its other; a refusal under another track or model does not hold; the backfill off and on; inside the horizon first; never failed first; longest first; newest first.
- [ ] 3.2 `yt/summaries_pass.py`: the run — the open halt and the wait read first; the day's ceiling and the month's budget checked before every video; one video at a time under the gap; a track too long, or with nothing to say, refused without a request; the five ways a request ends as design.md's Decision 7 has them; three refusals in a row; `--limit` by hand; the run recorded once at its end; whatever ends a run on a video, its error naming the video (design.md, Decisions 6 to 8). Verify: `tests/test_yt_summaries_pass.py` with a fake client and a fake clock — every scenario of the `youtube-summaries` spec's ceilings, budget, 429, halt, failure, second failure, refusals and record requirements.
- [ ] 3.3 `db/yt_summaries.py`: a retried video is due again, and one not stored changes nothing; every halted run is marked resumed at once (the `youtube-summaries` spec, "A Refused Video Is Asked Again By Hand" and "Resumed"). Verify: `tests/test_yt_summaries_db.py` — both.

## 4. The command

- [ ] 4.1 `cli.py`: `yt summarize` — a link or an id prints what is stored: the summary with its track, model, tokens and moment, a refusal and its reason, or that nothing is stored; `--limit`, `--resume` and `--retry`; with no key configured it exits non-zero naming what is missing, before any request and any run; a run prints one line of what it did and how it ended; the help says what the pass does. Verify: `tests/test_yt_summaries_cli.py` — the read-back's three cases; each option reaches the pass; `--retry` without a video is refused; no key, non-zero and no run; `uv run itgraph yt summarize --help` from a directory without `.env`.

## 5. Embeddings and search

- [ ] 5.1 `db/embed.py`: the fourth selection — summaries whose vector is missing or of another model, embedded as passages in batches of `BATCH`, their vector, model and moment written; the run's line counts them (design.md, Decision 9). Verify: `tests/test_embed_db.py` — a summary written since the last run is embedded; a replaced summary is embedded again and no vector of the old one remains; a summary of another embedding model is embedded again; the line names the summaries.
- [ ] 5.2 `embed/search.py`: the third YouTube kind — read in blocks by video, ranked only under the query's model; a video one candidate by the best of its title, its summary and its best chunk; one found by its summary printed with its title and a link without a time (design.md, Decision 9). Verify: `tests/test_embed_search.py` — found by its summary alone, listed once with its title and no time; found three times, listed once by the best; a summary of another embedding model is not ranked.
- [ ] 5.3 `embed/search.py`'s docstring and `cli.py`'s help: a video is found by its title, its summary or its best chunk. Verify: `tests/test_embed_cli.py`.

## 6. Series

- [ ] 6.1 `metrics/series.py`: `itgraph_youtube_summaries_last_run_timestamp_seconds{outcome}` over the four outcomes and `itgraph_youtube_summaries_halted`, read from a run's moments and outcome alone (design.md, Decision 12). Verify: `tests/test_metrics.py` — runs by outcome, halted, resumed, no run; `tests/test_metrics_role.py` green as it was.

## 7. Deploy

- [ ] 7.1 `meta/argument_specs.yml` and `defaults/main.yml`: the nine inputs, the key `no_log`; the schedule at :27 (design.md, Decision 10). Verify: `make ansible-lint`.
- [ ] 7.2 `vars/main.yml`: whether a summaries key is configured; the Secret `itgraph-yt-summaries` with the provider's four; the pacing's four in the ConfigMap and out of the long-running workloads' checksums; the CronJob — Forbid, no retry, deadlines of 1800 and 3300, labels database and internet, its own Secret; the console variant `summaries`; both retired by name without a key. `templates/console.yaml.j2`'s comment. Verify: `tests/test_deploy_role.py` — with a key: the job hourly, its pod holding the database's URL and the provider's four and nothing else of the secrets, labelled database and internet; the variant; without a key: no job, no Secret and no variant; a changed key restarts no long-running workload, and neither does a changed ceiling.
- [ ] 7.3 `tasks/inputs.yml`: a summaries key refused where collection is off, beside the YouTube key, naming the inputs and printing neither value. Verify: `tests/test_deploy_role_run.py` — the refusal where collection is off.
- [ ] 7.4 `scripts/on-host.sh`: `--summaries` chooses the variant; the header's comment and the usage line. Verify: the usage line prints; `tests/test_deploy_role.py` asserts the variant's manifest in the console's ConfigMap.
- [ ] 7.5 `deploy/ansible/e2e.sh`: without a key no summaries job, no Secret and no console variant; a synthetic summary seeded on the copy is given its vector by the embedding job. Verify: `make test-e2e`'s output.

## 8. Documents

- [ ] 8.1 `src/itgraph/README.md`: a section on `yt summarize` — what is sent and what is kept, the order, the ceilings, the 429 and the halt, the ways a video stops being asked for, the pilot by hand and the read-back by link; "Running from the host" names `--summaries`; the embeddings section says a summary is embedded and is a video's third vector (design.md, Decisions 2, 5 to 9). Verify: the documented commands run as written.
- [ ] 8.2 `openspec/specs/text-embeddings/spec.md`: the Purpose names a video's summary. Verify: a read of the Purpose.
- [ ] 8.3 `deploy/runbook.md`: the rows of `itgraph-yt-summaries`, its Secret and its console variant; a section on the summaries with the inputs, the pilot by hand, the ceilings, what to read through the tunnel, the halted state, a video refused and `--retry`; the infrastructure repository's part naming the two series. Verify: a read of the rows.

## 9. Integration

- [ ] 9.1 `make validate` green on the final code. Verify: its output.
- [ ] 9.2 `openspec validate summarize-youtube-subtitles --strict`. Verify: its output.
- [ ] 9.3 `make test-e2e` on the throwaway cluster: the role applies with the summaries job, its Secret and its variant only where a key is, and a seeded summary is embedded with the model from the image. Verify: the e2e run's output.

## 10. Operator steps

- [ ] 10.1 **(operator)** Before the release: the off-site tiers against the store's budget — about 100 MB more in a full dump at the stock's end (design.md, Risks).
- [ ] 10.2 **(operator)** The infrastructure repository: the Standard API Key and the provider's settings in the vault; the production inventory with both ceilings at 0 and the backfill off; the pin at the tag; a panel and an alert for the two series; `README.ru.md`.
- [ ] 10.3 **(operator)** A release tag; the pin moved and deployed in the test environment first, then in production.
- [ ] 10.4 **(operator)** The pilot: `scripts/on-host.sh --summaries yt summarize --limit 3`, then what was stored, by `scripts/on-host.sh yt summarize <id>`; then about 200 across the lengths, with `--detach`. Read through the tunnel: lengths and languages of the summaries, refusals and their reasons, the tokens a video. Where the pilot says so: the instruction corrected in a release, and the refused videos brought back with `--retry`.
- [ ] 10.5 **(operator)** The day's ceiling raised, as the runbook suggests; and, after some days of clean runs, the backfill switched on.
- [ ] 10.6 **(operator)** Some weeks in: a dozen queries with `--source yt`, and a word on whether 120 words is the right length and whether a summary outscores what it should not (design.md, Open Questions).

## Workflow follow-up

- `database-backups`, "A Restored Copy Acts On Nobody": one sentence and one scenario, with a task of their own, once the operator says yes to a delta outside the capabilities this capture was confirmed for (design.md, Open Questions).
- Archive the change after the release is deployed and the operator's steps are done.
