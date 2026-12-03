# Proposal

## Why

`itgraph search` finds a YouTube video by its title and description alone. Since `add-youtube-subtitles` a video's subtitles are stored — the English track where YouTube has one, the Russian original of a Russian video — which is what the video says, and none of it is searchable. Measured on production on 2026-12-03: 2,175 tracks on 1,902 videos, and not one English track fits the model's window — the shortest is over 2,000 characters, half are over 35,000 — so the embedding a title gets cannot simply be extended to them. The operator decided the same day: subtitles are embedded as chunks, a search chooses its platform, and summarization is a change of its own afterwards.

## What Changes

- **Subtitles are embedded as chunks.** A video has one searchable track — its English one where it is stored, otherwise its Russian one — cut at line boundaries into chunks that each fit the model's window, every line in exactly one chunk and nothing discarded. One vector a chunk, each naming the lines it was made from. Two derived tables carry them: `yt_subtitle_embeddings`, one row a video, saying which track and which reading its chunks were made from and which model made them, and `yt_subtitle_chunk_embeddings`, its chunks.
- **`itgraph embed` chunks and embeds tracks** that are new, whose track was replaced by a better one, whose other-language track has arrived or whose model is no longer the configured one — and nothing else, beside the texts it embeds today. A video's chunks are written whole, in one commit.
- **`itgraph search` gains `--source tg|yt|all`**, both by default, as it searches today. In YouTube a video is listed at most once, by its best vector — the one made from its title and description, or a chunk — and a chunk's result carries its time in the video and a link that opens the video at it.
- **The console's memory limit for `search` rises from 3 GiB to 4 GiB.** The chunk corpus is about 650,000 to 750,000 vectors when the subtitles backfill ends; `search` loads vectors in blocks, and what a result line prints only for what ranks.
- **Documentation.** `src/itgraph/README.md` gains the section on `embed` and `search` it has none of, and the `text-embeddings` spec's Purpose names subtitles.
- **Not in this change:** summarizing a video — the operator's next change, over the whole stock, its model and provider to be chosen there; a bot button; another embedding model; any correction of the merged ranking for `all`.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `text-embeddings`: what is embedded grows by a video's subtitles, as chunks rather than by the head; when a video's chunks are made again; what the embedding job does with a track; the search's sources, a video listed once, and a chunk's result with its time and its link.
- `youtube-data-retention`: subtitle embeddings join the two enumerations — they are not removed by age, and a video YouTube stops returning takes them with it.

## Impact

- **Code**: `src/itgraph/embed/` — a chunker, a token count on the model wrapper, and `search` with sources, one line a video and fragments; `src/itgraph/db/embed.py` — a third selection beside posts and videos; `src/itgraph/db/models.py`; `src/itgraph/cli.py` — the `--source` option; one Alembic revision creating the two tables.
- **Deploy**: the console's heavy profile, memory limit 3 GiB to 4 GiB, with its sizing comment; the embed CronJob is unchanged.
- **Database**: about +0.7 GB of vectors when the subtitles backfill ends — 768 bytes a chunk and a row around it — carried by every full dump.
- **Compute**: the first pass over the stock is about 15 to 35 hours on four threads, taken by the nightly runs or by one Job started by hand; after it a night is minutes.
- **Untouched**: both collectors, the raw layer, the subtitles pass, the model and its weights, the bot, every network policy.
