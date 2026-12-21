# Design

## Context

See `proposal.md` for why. What shapes the implementation:

- **What a summary's row is today.** One row a video in `yt_video_summaries`: `text`, the summary in the language of its track, and `text_ru`, the same in Russian where the track was English and the model gave it. `vec` is the vector of `text`, with `model_key` and `embedded_at`, and is absent until the embedding job makes it. A summary changes only by being replaced, whole, in one write — `store_summary` in `db/yt_summaries.py` — which writes the vector as absent and leaves the two texts beside each other.
- **Three places read a summary's vector, and no others.** The embedding job's own selection and write (`db/embed.py`, in the loop and in `embed_video`, which `embed --fetch` and the topic radar call); the radar, through `video_vectors` in `db/yt_radar.py` and `stored_summary_vectors` in `db/yt_summaries.py`; and `itgraph search`'s `_SUMMARIES` in `embed/search.py`. The bot's grant on the table is by column and names no vector.
- **What is measured on the data** (production, 2026-12-20 and 2026-12-21): since the fix of v1.11.1 every summary made from an English track holds its Russian text — 198 of 198 at 01:12. The Russian text is 61 words on average and 960 characters at most, well inside the model's window, so it is one text and one vector. A vector is 768 bytes; there are 12,132 summary vectors, so a second column is about 9 MB today and grows by under 1 MB a day. Search reads the summaries in 10 ms on the server.
- **The old stock.** 11,079 English-track summaries were stored before v1.11.0 and have no Russian text; 76 % of them are videos of Q4 2026. They are never made again unless their track or the summarizer changes.
- **Alembic head** is `0ef99ba7f0a4`; production is at it.

## Goals / Non-Goals

**Goals:**

- Every summary that has a Russian text has a vector of it, made by the nightly job with no setting, no schedule and no command of its own.
- A Russian query ranks a video by the best of what the video says in either language.
- The radar's comparison is exactly what it is today.

**Non-Goals:**

- A Russian text or a vector of one for the old stock.
- Vectors of a video's Russian subtitle track, or chunks of it.
- A different vector for a query in each language: one query vector scores every kind, as now.

## Decisions

### 1. What the operator decided

Taken in explore, 2026-12-20 and 2026-12-21:

1. **The embedding job embeds the Russian text as a second vector**, and `itgraph search` lists a video by the best of its vectors.
2. **The old stock stays in English.** No translation of the stored summaries, no making them again.
3. **The shape**: a column on the summary's row; a due summary is embedded whole; a video is listed once by the best of four vectors; the radar reads the English vector alone.
4. **Defaults, and the choices the requirements did not cover — confirmed on 2026-12-21**: the `embed` command's line stays as it is, a summary being one row; a result carries no mark of which vector found it; `embed --fetch` and the radar's on-demand call write the Russian vector too; the column on the summary's row, a due summary embedded whole, and the fourth kind read in its own statement.

### 2. Schema: one column on the summary's row, one revision after `0ef99ba7f0a4`

```
yt_video_summaries
  vec_ru   bytea  NULL   -- the vector of text_ru; NULL where no Russian text is stored
```

- **Why a column and not a table of its own.** One request writes both texts and one write replaces both; the row's `model_key` names the two vectors alike and `embedded_at` their one moment, because they are made in one write. A table would need a model key, a moment and a cascade of its own to say what the row already says.
- **Why not one vector of the two texts together.** For search it is as good — measured on the 26 two-language summaries stored before v1.11.1, their vector is within 0.005 of the Russian one for Russian queries and within 0.001 of the English one for English queries. But the radar takes the summary's vector as its English basis, and its thresholds were measured on English summaries: a two-language vector reads like a Russian one and raised the radar's best cosine by 0.032. Two vectors keep the radar on `vec` and give search the better of the two.
- **No grant and no backfill.** Nothing reads the column but the job and the search, both the application's own connection. The reader takes the column by the default privilege. Full dumps carry the table with its rows, as before; the inventory dump holds no summaries.
- **Storage.** 768 bytes a row where a Russian text is stored.

### 3. The job: one rule for a due summary, embedded whole

A summary is due when its `model_key` is not the configured model, when `vec` is absent, or when `text_ru` is stored and `vec_ru` is absent. A due summary is then embedded whole: the model is given every text the row holds, and both vectors are written in one statement with one model key and one moment.

- **Why whole and not only what is missing.** One path through the loop and through `embed_video`, one statement, and nothing that can leave a row with a vector of one text under one model and of the other under another. The price is making the English vector again where only the Russian one is missing — the same text gives the same vector, and it happens once, to the summaries stored between v1.11.0 and this release: about a minute of the job's time.
- **A summary made again** is left as it is today: `store_summary` writes both vectors as absent with the row, so the job finds the row due and embeds the new texts.
- **The old stock is never due.** No Russian text, so no second condition; the first two are today's.
- **The command's line does not change.** It counts summaries, and a summary is still one row.

### 4. Search: a fourth kind of a video's vectors

`embed/search.py` gains a kind beside `_SUMMARIES`, reading `video_id, vec_ru` of the rows whose vector is present and of the configured model, counted and read in blocks as every kind is. `_youtube` takes its best rows with the titles', the summaries' and the chunks', and a video is still one candidate by the highest of them. A candidate found by the Russian text has the summary's key — the video alone — so its line prints as a summary's does: the title, a link to the video and no time. A range of days narrows it by the video's publication, as the other three.

- **Why its own statement and not both vectors in one.** Each kind is one `_Kind`: a count and a blockwise read. A union of two columns would save one round trip and cost a statement unlike any other in the module.
- **What it costs.** One count and one read of the rows that have the vector: about 10 ms on the server and 18 MB in memory at today's count.

### 5. The radar: untouched, and said to be

`stored_summary_vectors` reads `vec` and nothing else, so the code does not change. This is what makes a second vector exist, so the radar's spec names it among the vectors never compared, and a test at `run_radar` — where the verdict is — gives a candidate a far `vec` and a near `vec_ru` and reads the verdict the far one gives.

### 6. The old stock

Left as it is, by the operator's decision. What a Russian vector buys is a level shift — 0.038 for a query's best videos and for the rest alike — and in a simulated top-20 for twenty Russian queries, Russian vectors on the whole old stock moved YouTube from 63 places of 400 to 68. A translation pass would be a new request to the provider for 11,000 videos and a change of its own. The handicap of the old stock thins as the pass reaches the 25,298 tracks never summarized, every one of which gets its Russian text.

### 7. Tests

- **The job, at `run_embed`** in `tests/test_embed_db.py`: a summary due for its Russian text alone is embedded whole under one model key and one moment; one with both vectors is left alone; both of another model are made again; one without a Russian text gets one vector; and a summary made again by `store_summary` loses both old vectors. `embed_video` is proved by the vectors-on-demand scenario, in the same file.
- **Search, at `search()`** in `tests/test_embed_search.py`: found by its Russian text alone, and found four times is listed once by the best. The help of `search` and `embed` is read by the test that reads it today, rewritten with the help.
- **The radar, at `run_radar`** in `tests/test_yt_radar_run.py`: a candidate whose English summary lies far from every post of the window and whose Russian text lies on one passes uncovered — the verdict the English vector alone gives, where the Russian one would have it covered.
- **The e2e.** The embedding block's summary on the restored copy gains a Russian text, and its check finds both vectors: the one place the real model meets a database the migrations built.

### 8. The documents

`src/itgraph/README.md` says in three places what is no longer so — that the Russian text is not embedded, that a video is listed by the best of three vectors, and what `embed --fetch` writes — and `deploy/runbook.md` and the docstring of `YtVideoSummary` say it once each. The purpose of `text-embeddings` gains the Russian text, edited in the main spec because a delta cannot carry a purpose. `youtube-summaries` needs no delta: none of its requirements speaks of vectors.

## Risks / Trade-offs

- [The first run after the deploy makes the English vector again for summaries that have a Russian text] → The summaries stored since v1.11.0 alone, about a minute of the job's time, once.
- [A Russian vector lifts English videos that are not about the query as much as those that are] → Measured, and it is the point: the shift removes a handicap rather than sharpening a match. A list holds English videos in the proportion their texts earn at the level of Russian ones.
- [The old stock keeps its handicap of about 0.04 against Russian texts] → The operator's decision, with the measurement above; it shrinks in share as the corpus grows.
- [Search reads one more kind] → About 10 ms and 18 MB today; the summaries grow by under 1,000 rows a day.
- [A summary stored with its two languages in one text] → Fixed in v1.11.1: since it, every English-track summary on production holds its Russian text, and revision `0ef99ba7f0a4` parted the ones stored before.

## Migration Plan

1. One revision, verified up and down on a scratch `_test` database with `uv run alembic check` against the models.
2. A deploy is the operator's, the test environment first. The role's inputs, templates and schedules are unchanged. The first embedding run after it — nightly, or `embed --fetch` by hand for one video — embeds whole every summary that has a Russian text and no vector of it.
3. **Rollback.** The previous image ignores `vec_ru`: its job selects by `vec` and its search never reads the column. A summary it makes again clears `vec` alone, and the next run under this release finds the row due by that and writes both vectors from the texts as they are then. The revision's downgrade drops the column, and the run after a later upgrade makes every Russian vector again from the stored texts.

## Open Questions

None. The choices the requirements did not cover were confirmed by the operator on 2026-12-21, before the release (task 6.1).
