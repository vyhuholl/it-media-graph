# Tasks

Tasks marked **(operator)** reach a server, Telegram or the test environment, and are the operator's. The agent sends no request to Telegram, runs no collector, scoring pass or CronJob, and points nothing at the production database.

Rules for every task:

- Every task that changes code ends on a green `make validate`.
- Fixtures are synthetic: fake ids are spelled as obviously fake, and no real channel, video or title is used.
- No value from the production database enters a file, an artifact or a commit. Aggregates only.
- No test reaches a model: the wrapper is tested on a fake session and fake tokenizers, as it is today, and the fakes carry no weight file.
- A scenario is asserted once, at its widest seam — `run_embed` for the job's order, `rank` for the bound — and no test is added below it, beyond what that seam cannot see: a pooling rule, a feed, a frame, the runs of a call.

## 1. The Wrapper

- [ ] 1.1 In `src/itgraph/embed/model.py`: `MODEL_KEY`, `WEIGHTS_FILE`, the prefixes, CLS pooling, the feed built from the inputs the session declares, truncation and padding set for the embedding tokenizer and switched off for the counting one, `passage_budget` counting the whole frame, and `RUN = 8` — a call's texts sorted by their tokens, run eight at a time, their vectors returned in the order they came. The module's docstring names arctic and its recipe.
- [ ] 1.2 In `tests/test_embed_model.py` and `tests/embedfakes.py`: the key; CLS and not the mean, by a fake session whose hidden states tell the two apart; a session that declares `input_ids` and `attention_mask` alone is fed those alone; the prefixes; a counting tokenizer that starts with truncation and padding on has both switched off and counts past the window; `passage_budget` two short of the window; more than eight texts leave in runs of eight, each sorted by length, and come back in the order they went.

## 2. The Job

- [ ] 2.1 In `src/itgraph/db/embed.py`: `run_embed` drains the posts, the videos' texts and the summaries before a track is chunked; `_DUE_TRACKS` orders newest-read first; the module's docstring and `BATCH`'s comment say what is true now — `BATCH` is a commit's rows, and the memory is the wrapper's `RUN`.
- [ ] 2.2 In `tests/test_embed_db.py`: at `run_embed`, a model change writes every post, video and summary before the first track, the newest-read track is chunked before older ones, and a night's increment is embedded as before.

## 3. The Words Bound

- [ ] 3.1 In `src/itgraph/embed/words.py`: `COMMON = 500`, and its comment.
- [ ] 3.2 In `tests/test_embed_rank.py`: at `rank`, a word held by more than one row in five hundred of its kind is not searched and one held by fewer is.

## 4. The Image And Its Settings

- [ ] 4.1 In `Dockerfile`: the fetch step names arctic, its revision and its two files, into `/app/models/snowflake-arctic-embed-m-v2.0`; the two `-s` checks with them; e5-small is gone from the file and its comments.
- [ ] 4.2 In `src/itgraph/config.py`: `embed_model_dir`'s default and its comment.
- [ ] 4.3 In `tests/test_embeddings_schema.py`, `tests/test_embed_search.py`, `tests/test_embed_cli.py`: the key's new literal where they pin it.

## 5. The Radar's Thresholds

- [ ] 5.1 In `src/itgraph/config.py` and `deploy/ansible/itgraph/defaults/main.yml`: the defaults of `youtube_radar_threshold` / `itgraph_yt_radar_threshold` and of the fallback, as `design.md`'s Decision 7 gives them. In `tests/test_config.py` and `tests/test_deploy_role.py` where they are stated.
- [ ] 5.2 In `deploy/runbook.md` (the variables' table) and `src/itgraph/README.md`: the two numbers.

## 6. The Role

- [ ] 6.1 In `deploy/ansible/itgraph/defaults/main.yml` and `vars/main.yml`: the input `itgraph_embed_active_deadline` (43200) into the embed CronJob's `active_deadline`, with a comment on a model change's run; `__itgraph_embed_resources`' comment carries arctic's measured memory — a run of eight long texts at 1.9 GiB.
- [ ] 6.2 In `tests/test_deploy_role.py`: the rendered CronJob carries the input's default, and another value when one is given.

## 7. Documents

- [ ] 7.1 `src/itgraph/README.md`: the model's name, the fetch a developer machine makes once, the run of eight and the job's order. `src/itgraph/AGENTS.md`: its line on `embed/`. `deploy/runbook.md`: the input in the variables' table, the CronJob's line, and a section «A model changes» with the sequence of `design.md`'s Migration Plan — the evening deploy, the 04:00 run, why `scripts/on-host.sh embed` stays out of it, the deadline back afterwards.

## 8. Integration

- [ ] 8.1 `make validate` is green with everything above; `git diff --stat` names under `deploy/ansible/itgraph/` only the defaults and the variables' comments.
- [ ] 8.2 `deploy/ansible/e2e.sh`: the radar block's seeds were measured on e5-small — re-measure them on the new model, by meaning alone on the scratch database, before touching an assertion; the search block's seeds likewise where the model moves them. A k3d dry run of both blocks.

## 9. The Operator's

- [ ] 9.1 Confirm the choices made after her reading of the artifacts (`design.md`, Not Covered By The Requirements): the key and the directory's name; a run of eight and the sort; the frame of `passage_budget`; the tracks newest first; the input's name and fourteen days for this release; the bound of one in five hundred; the two thresholds, on the replay's tables; the bot pod's memory left as it is.
- [ ] 9.2 `make test-e2e` — about forty-five minutes, once for the change — green.
- [ ] 9.3 In the infrastructure repository: `itgraph_embed_active_deadline: 1209600` in both inventories for this release; tag the release; deploy to the test environment, then to production the same day, in the evening before 04:00 Moscow.
- [ ] 9.4 The first day: the embed Job is running and its pod within 4 GiB; the bot pod within its limit; a search or two as the posts return, channel by channel.
- [ ] 9.5 When the Job is `Complete` — 4–8 days — the deadline back to the default by the next role run; her 550 marks read again against production — the words bound, and the fragments in the pools this time.
- [ ] 9.6 Bring `README.ru.md` in step, and archive this change.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
