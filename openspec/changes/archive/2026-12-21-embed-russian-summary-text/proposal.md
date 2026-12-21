# Proposal

## Why

Since v1.11.0 a summary made from an English track stores the same in Russian beside it, for readers; the embedding job and `itgraph search` read the English text alone. A Russian query finds an English text less well than a Russian one. Measured on production on 2026-12-20 over 81 videos holding both texts: against a Russian query the vector of the Russian text scores 0.038 above the English summary's (std 0.014), and 0.045 above where a Russian post stands as the query — the same for a query's best videos as for the rest. It is a handicap every English-language video carries against Russian posts and Russian-language videos in one ranking, and nothing sharper: the second vector lifts a video to where a Russian text of the same content stands.

## What Changes

- **A vector of the Russian text beside the summary's own.** `yt_video_summaries` gains `vec_ru`, made from `text_ru` where one is stored. One revision adds the column and grants nothing: nothing reads it but the embedding job and the search.
- **The embedding job embeds a summary whole.** A summary is due when its vectors are of another model, when the vector of its text is missing, or when a Russian text is stored beside it and has no vector. A due summary then gets a vector for every text it holds, in one write under one model key. A summary made again loses both vectors, as it loses its vector today. `embed --fetch` and the radar's on-demand call follow the same rule.
- **Search lists a video once by the best of four vectors**: its title with description, its summary, the Russian text beside it, or the best of its chunks. A video found by the Russian text is listed as one found by its summary: its title, a link to the video and no time.
- **The radar is unchanged.** It compares by the vector of the summary in the language of its track, and never by the Russian text's vector. Its spec says so from this change on, since this is what makes a second vector exist.
- **Not in this change:** a Russian text, and so a vector, for the summaries stored before v1.11.0. By the operator's decision the 11,079 English-track summaries stay as they are; giving them Russian vectors moved 5 places of 400 in a simulated top-20 for twenty Russian queries, 63 to 68. Also not in this change: chunks of a video's Russian track, a single vector of a two-language text, and the radar's thresholds.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `text-embeddings`: what is embedded gains the Russian text beside a summary; a summary is embedded whole; a video is listed once by the best of four vectors; `embed --fetch` and the vectors made on demand include the Russian text's.
- `youtube-radar`: the vector of the Russian text beside a summary is named among those never compared.

## Impact

- **Code:** `db/models.py` and one Alembic revision (`yt_video_summaries.vec_ru`); `db/yt_summaries.py` (`store_summary` clears both vectors); `db/embed.py` (the summary's selection, its write and `embed_video`); `embed/search.py` (a fourth kind of a video's vectors); `cli.py` (the help of `embed` and `search`).
- **Database roles:** none changes. The bot's grant on the table is by column and names no vector; the reader takes the new column by the default privilege.
- **Deploy:** `deploy/ansible/e2e.sh` — the embedding block's summary gains a Russian text, and its check finds both vectors. The role's inputs, templates and schedules are unchanged: no setting is added.
- **Docs:** `src/itgraph/README.md`, `deploy/runbook.md`, the docstring of `YtVideoSummary`, and the purpose of `text-embeddings`, which a delta cannot carry.
- **Unchanged:** the summaries pass and its request; the radar's comparison and thresholds; what a dump holds and what a restore neutralises — a full dump carries the table with its rows, as before.
