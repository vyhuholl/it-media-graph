# Proposal

## Why

Every vector in the database is `intfloat/multilingual-e5-small`'s, 384 wide, and on her marks of 2026-12-21 that model's meaning is what the words channel had to carry. By nDCG@6 inside the labelled pools the search with words reads 0.776 and `Snowflake/snowflake-arctic-embed-m-v2.0` alone 0.874 — 0.875 when played again on 2026-12-22 — with 3.74 of the first six exactly right against 3.21 and 0.18 misses against 0.53; over `bge-m3`, the heavier candidate, by +0.051 [+0.000, +0.104] at half its cost. A rare term stops drowning and a query's language stops deciding before its topic: the two phrasings of one topic share 1.31 of six rows against 0.19.

The price was measured on the collection host on 2026-12-22, both as ONNX int8 at four threads: 2.9 long texts a second against 7.1, so the nightly increment takes 2.6–6.8 hours inside the job's twelve; and every vector is made again — 4–8 days of four threads, during which the search ranks only what is already remade. She chose the swap on those numbers for the release after the translation's, in place after the deploy: the vector tables hold one row a text, so each old vector is overwritten as its new one is made, and nothing can run beside the working release.

## What Changes

- **The embedding model is arctic** — its author's int8 ONNX export, `onnx/model_int8.onnx` (311 MB), fetched into the image at the revision every measurement ran on — and every vector is remade under the key `snowflake-arctic-embed-m-v2.0-int8`. Vectors are 768 wide: the vector tables grow by ≈0.9 GB, and a search reads twice the bytes.
- **The wrapper takes the model's own recipe**: the CLS token pooled, not the mean; `query: ` before a query and nothing before a stored text; the tokenizer's truncation and padding set by the wrapper, which the new tokenizer's file carries built in; a run of eight texts, each call sorted by length — memory is the run's (1.9 GiB at eight, 3.1 at sixteen, over ten at sixty-four, against the job's limit of four) and the speed does not depend on it.
- **A re-embed puts the texts before the tracks**: posts, videos' texts and summaries are embedded before a subtitle track is chunked, and the tracks due are taken newest-read first. As the job interleaves its selections today, a model change would bring Telegram back channel by channel over about thirteen days.
- **The role takes one input, `itgraph_embed_active_deadline`** (43200 by default). The re-embed is the nightly job's own run — one pod for as long as the work takes — and its deadline is what lets it.
- **The radar's two thresholds are derived again** under the new model, by a replay of thirty days (`design.md`, Decision 7), and become the role's defaults.
- **The words channel's bound rises from one row in fifty to one in five hundred**: on her marks, under the channel's production rules, the words cost the better model 0.029 at fifty and 0.009 at five hundred, with the rare terms still held.
- **Not in this change:** a window longer than 512 tokens (the chunks are cut as before); a shorter vector by Matryoshka truncation; the translation of the query (the release before); a cleanup of old vectors — none is left, they are overwritten in place.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `text-embeddings`: the job's order where more is due than one pass covers — the texts before the tracks, the newest track first.
- `youtube-radar`: the defaults of the two thresholds, on the new model's scale.
- `bot-search`: the words channel's bound.

## Impact

- **Schema**: none. No migration — a model change is a re-embed of every row, never a migration, and the rows are rewritten where they are. No second set of vectors exists and nothing is left to clean up; a rollback to the previous tag remakes the old vectors the same way, in two to three days, the old model being 2.5 times faster.
- **Code**: `embed/model.py` (the key, the files, the prefixes, the pooling, a run of eight and the sort, the tokenizer's truncation and padding, the frame of `passage_budget`); `db/embed.py` (the loop's order, the tracks' selection, `BATCH`'s comment); `embed/words.py` (`COMMON`); `config.py` (the model directory's default, the radar's thresholds); `Dockerfile` (the fetch and its two checks); `deploy/ansible/itgraph/` (the deadline's input, the radar thresholds' defaults, the resources' comment).
- **Tests**: `tests/test_embed_model.py`, `tests/test_embed_db.py`, `tests/test_embed_search.py`, `tests/test_embed_cli.py`, `tests/test_embeddings_schema.py`, `tests/embedfakes.py` (the key, the recipe, the order); `tests/test_embed_rank.py` (the bound, at `rank`); `tests/test_config.py`, `tests/test_deploy_role.py` (the radar's defaults, the deadline's input).
- **The days after the deploy**: the search ranks only what is remade. Posts, video texts and summaries are 14–31 hours of the model's time at four threads, then 781,640 chunks 60–75 hours; with the job's measured overhead the whole run is 4–8 days, and subtitle fragments return newest first. The radar depends on none of it — it makes the vectors it compares — and its first passes are about an hour late. The deploy wants to land before the job's 04:00 (Moscow), whose run starts the re-embed.
- **Documents**: `src/itgraph/README.md`, `src/itgraph/AGENTS.md`, `deploy/runbook.md` (the input, the thresholds, and a model change's sequence).

## Assumptions

Her decisions of 2026-12-21 and 2026-12-22: the model is arctic; «Меняем, 4 потока»; the re-embed is made in place after the deploy, not on a copy of the database nor behind a migration to two models side by side; the test environment gets the role's run alone and production follows the same day; the words channel's bound is raised in this change; the translation releases first. Chosen in `design.md` and for her to confirm: the key's literal and the model directory's name; a run of eight and the sort inside a call; the tracks newest first; the input's name and its fourteen days for this release; the bound's value, one in five hundred, measured today on her marks; the radar's two thresholds, on the replay's numbers; the bot pod's memory limit left as it is, to be watched on the first day.
