# Tasks

## 1. Schema

- [x] 1.1 Add `vec_ru` to `YtVideoSummary` in `db/models.py` — a nullable vector of `text_ru`, named by the row's `model_key` and made in the row's `embedded_at` — and correct the model's docstring, which says the Russian text has no vector; write one Alembic revision after `0ef99ba7f0a4` that adds the column and grants nothing; verify with `uv run alembic check` on a scratch `_test` database and the revision up and down there.

## 2. The embedding job

- [x] 2.1 Make `store_summary` in `db/yt_summaries.py` write `vec_ru` as absent with `vec`, in the insert and in the upsert's `set_` alike; verify by the scenario "Made again" in 2.3, where the job then finds the row due.
- [x] 2.2 In `db/embed.py`, have the summary's two selections — the batch's and the one video's — return the Russian text too and find due a summary whose Russian text has no vector; make `run_embed` and `embed_video` embed a due summary whole, the model given every text the row holds and both vectors written in one statement under one model key and one moment; leave the command's line as it is.
- [x] 2.3 In `tests/test_embed_db.py`, prove the job at `run_embed` with the scenarios "Only the Russian text has no vector", "Both embedded", "Both of another model", "No Russian text stored" and "Made again" — the last after a `store_summary` that replaces both texts — and at `embed_video` with "A video without its chunks"; verify the file fails where the Russian vector is not selected, not written, or left beside a replaced summary. `tests/test_yt_summaries_glued_migration.py` asks the job's selection on a database pinned to the revision before the column: it asks it one revision on, where the column is, every sown row given its Russian vector, so that what that revision cleared alone is due.
- [x] 2.4 Correct the help and the docstring of `itgraph embed` — a summary is embedded whole, its text and the Russian text beside it where one is stored — and rewrite `test_the_help_says_a_video_is_found_by_its_title_its_summary_or_its_chunks` in the same commit; the scenarios "Embed only the targeted video" and "Already up to date" being proven at `embed_video` in `tests/test_embed_db.py` (2.3), the widest seam at which the vectors can fail, and the command's own tests in `tests/test_embed_cli.py` staying as they are; correct the embeddings paragraph of `src/itgraph/README.md`; verify the file passes and the paragraph names what the job does.

## 3. Search

- [x] 3.1 In `embed/search.py`, add the Russian text's vector as a fourth kind of a video's vectors — counted and read in blocks as the others — and have `_youtube` take its best rows with the titles', the summaries' and the chunks'; a video found by it keeps the summary's key and prints as a summary's hit; correct the module's docstring.
- [x] 3.2 In `tests/test_embed_search.py`, prove `search()` with the scenarios "Found by its Russian text" and "Found four times"; verify the file fails where the fourth kind is not read or not folded into one candidate.
- [x] 3.3 Correct the help and the docstring of `itgraph search` — the best of four vectors — and the test that reads the help; correct in `src/itgraph/README.md` the search paragraph and the summaries bullet that says the Russian text is not embedded, the same sentence in `deploy/runbook.md`, and the purpose of `openspec/specs/text-embeddings/spec.md`, edited in the main spec because a delta cannot carry it; verify each names what the code does and `openspec validate --specs --strict` reports no warning that was not there before.

## 4. The radar

- [x] 4.1 The radar's code does not change; prove in `tests/test_yt_radar_run.py` at `run_radar` — the widest seam, where the verdict is — that a candidate is compared by its summary's own vector and never by the Russian text's beside it — the scenario "The Russian text beside the summary" (youtube-radar); verify the test fails where the selection reads `vec_ru`.

## 5. Integration

- [x] 5.1 In `deploy/ansible/e2e.sh`, have the embedding block's summary on the restored copy carry a Russian text and its check find both vectors; verify by a run of `make test-e2e` (the operator's go-ahead).
- [x] 5.2 Run `make validate` and fix what it reports; verify it is green with nothing skipped.

## 6. The operator's

- [x] 6.1 Confirm the choices design.md marks **not covered by the requirements**: the column, a due summary embedded whole, the fourth kind read in its own statement, and the defaults of 2026-12-21 (the command's line, no mark on a result).
- [x] 6.2 Commit, release and deploy, the test environment first.
- [x] 6.3 After the first embedding run on production, read that the summaries stored since v1.11.0 have both vectors and that the old stock has its one.

## Workflow follow-up

- Verify the change against its artifacts (`/opsx:verify`) once tasks 1–5 are done, then archive it.
