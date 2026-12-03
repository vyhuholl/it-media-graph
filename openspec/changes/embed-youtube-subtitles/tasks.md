# Tasks

## 1. Schema

- [x] 1.1 One Alembic revision after `029cdddf15c6` creating `yt_subtitle_embeddings` (primary key `video_id`; foreign key `(video_id, lang)` to `yt_raw_subtitles` cascading; `track_read_at`, `model_key`, `embedded_at`) and `yt_subtitle_chunk_embeddings` (primary key `video_id, chunk_no`; foreign key to the video's row cascading; `first_line`, `last_line`, `vec`), with no grant and no backfill; its docstring says why a reading's time names a track's content and why there is a row a video (design.md, Decision 5). Verify: `tests/test_embeddings_schema.py` — a video that goes takes its subtitle row and its chunks; a track removed takes its row and its chunks; a chunk without its video's row is refused; a video holds one row.

## 2. The chunker and the token count

- [x] 2.1 `embed/model.py`: `count_tokens`, read off the same tokenizer file loaded a second time without truncation (design.md, Decisions 3 and 8). Verify: `tests/test_embed_model.py` with an in-memory tokenizer — the embedding instance stops at the window and the counting one counts past it.
- [x] 2.2 `embed/chunks.py`: the chunker as a pure function of a track's lines and a token count — `PAUSE_MS`, the budget from the model's window, lines taken in order, a cut before the line that would not fit or at a pause among the last fifth, a chunk closed only when its lines read joined fit, a long line split between words, a line without text not counted (design.md, Decisions 2 to 4). Verify: `tests/test_embed_chunks.py` with a counting fake — both cases of the cut, a line longer than the window, every line in exactly one chunk, nothing over the budget, a track with nothing to say gives no chunks.

## 3. The job

- [x] 3.1 `db/models.py`: `YtSubtitleEmbedding` and `YtSubtitleChunkEmbedding`, their docstrings saying what a chunk is a run of and why the row is a video's. Verify: `make typecheck`.
- [x] 3.2 `db/embed.py`: the third selection — the searchable track of up to four videos, English first, oldest read first, due by a missing row or a row of another language, another reading or another model; each video chunked and its chunks embedded in batches of `BATCH`; four videos' rows and chunks written in one commit; a track with nothing to say given its row; the loop ending when nothing is due; the summary counting videos and chunks (design.md, Decision 6). Verify: `tests/test_embed_db.py` — a video with both tracks is chunked from the English one alone; Russian alone is chunked; an unchanged track is left alone; a better track re-chunks and no old chunk remains; the English track arriving re-chunks and no Russian chunk remains; another model re-chunks under its name; a track with nothing to say is not selected again; a run dying before the commit leaves no row and no chunk, and the next run chunks from the first line.
- [x] 3.3 `cli.py`: `embed`'s docstring names subtitle chunks, and its line says how many videos were chunked and how many chunks were made. Verify: `tests/test_embed_cli.py`.

## 4. Search

- [x] 4.1 `embed/search.py`: the sources; vectors loaded by kind in blocks of 20,000 by primary key into a matrix sized by a count; a video's chunks ranked only where its row names the query's model; a video one candidate, its title and description or its best chunk; the fields a line prints read after the ranking for the `top` rows; a fragment's time and its link with `&t=` (design.md, Decisions 7 and 8). Verify: `tests/test_embed_search.py` — Telegram alone, YouTube alone, both; found in its subtitles, with its time and link; found twice, listed once by the better; found by its title alone, with no time; chunks of a video whose row names another model are not ranked.
- [x] 4.2 `cli.py`: `search` takes `--source tg|yt|all`, `all` by default; a fragment's line prints its time; `search`'s and `embed`'s help says what they do now. Verify: `tests/test_embed_cli.py` — the option reaches the search and the fragment's line prints; `uv run itgraph search --help`.

## 5. Deploy

- [x] 5.1 `deploy/ansible/itgraph/vars/main.yml`: `__itgraph_heavy_job_resources` limits memory to 4Gi, its comment sized again — the model, the matrix at the end of the subtitles backfill and its growth (design.md, Decision 8). Verify: `tests/test_deploy_role.py` asserts the console's heavy limit as it does the embed job's; `make ansible-lint`.

## 6. Documents

- [x] 6.1 `src/itgraph/README.md`: a section on `embed` and `search`, which the file has none of — what is embedded (post texts, titles with descriptions, subtitle chunks: one track a video, English where stored and otherwise Russian), the nightly run and the first pass over the stock, `search` with `--source`, a fragment's time and link, and that one list over both sources leans to the query's language (design.md, Decisions 1, 2, 6 and 7). Verify: the documented commands run as written.
- [x] 6.2 `openspec/specs/text-embeddings/spec.md`: the Purpose names a video's subtitles and cites no document outside the specs. Verify: a read of the Purpose.
- [x] 6.3 `deploy/runbook.md`: the row of `itgraph-embed` says it chunks subtitles too, and that its first runs after this release take hours, not minutes (design.md, Migration Plan). Verify: a read of the row.

## 7. Integration

- [x] 7.1 `make validate` green on the final code. Verify: its output.
- [x] 7.2 `openspec validate embed-youtube-subtitles --strict`. Verify: its output.
- [x] 7.3 `make test-e2e` on the throwaway cluster: the role applies with the console's new limit, the embed CronJob is as it was, and its pass chunks a synthetic subtitle track whole with the image's tokenizer and model. Verify: the e2e run's output.

## 8. Operator steps

- [ ] 8.1 **(operator)** Before the release: the off-site tiers against the store's budget — a full dump grows by about 2 GB, the tracks of the subtitles change already deployed and the chunks of this one (design.md, Risks).
- [ ] 8.2 **(operator)** A release tag; the pin moved and deployed in the test environment first, then in production. The test environment's first embed run chunks its restored copy for hours: the deploy and its checks are timed outside it.
- [ ] 8.3 **(operator)** The first pass in production: left to the nightly runs, two or three of them, or `scripts/on-host.sh embed` once by hand; then `itgraph embed`'s nightly line counts videos, not chunks, most nights.
- [ ] 8.4 **(operator)** Some weeks in: a dozen queries with `--source yt`, and the same with `--source tg`, then a word on whether a chunk should be shorter and whether the model is enough (design.md, Open Questions).

## Workflow follow-up

- Archive the change after the release is deployed and the operator's steps are done.
- The operator's next change is summarization over the whole stock; it reads the chunks the chunker makes.
