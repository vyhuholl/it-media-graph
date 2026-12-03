# Design

## Context

See proposal.md — Why. What shapes the approach, measured on production on 2026-12-03 as aggregates, and with the project's own wrapper and tokenizer file on the developer's machine:

- **The stock.** 68,526 videos, 27,572 hours; 7,737 videos longer than an hour hold 53% of the hours; about 82 hours of video arrive a day. Tracks are read longest first, up to 3,000 videos a day, 66,245 being due that morning. `contentDetails.hasCaptions` is not stored, so how many videos have a track is known only as they are read — 97% in the long first sample.
- **A track.** An English track is 49,000 characters an hour, a Russian one 47,000. An English track is p50 35,000 characters and 37 minutes, p99 about half a million, the longest a million (19.5 hours). The lines of a generated track overlap in time — one starts every 2.3 s and stays 4.3 s — and 2.6% of the intervals between starts exceed 4.6 s: the pauses. None says who speaks: the bracketed tags of generated tracks are 44 distinct sound tags.
- **The window.** `<s>`, the `passage: ` prefix and `</s>` take five of the tokenizer's 512 tokens. Lines tokenized apart sum to the joined text's count (116 and 116 on a probe of seven lines). A tokenizer loaded without truncation counts past the window where the embedding one stops at it.
- **The model on full windows.** Four threads on the developer's machine: 12 chunks a second of 512 tokens, 22 MiB of memory a chunk in a batch, so a batch of 64 peaks at 2.16 GiB — inside the embed job's 4 GiB. A text made to look generated (lowercase, no punctuation) scores as its punctuated form. The collection host embeds short texts at 8.5 a second and is taken at half to one of the Mac: the stock's 650,000 to 750,000 chunks are 15 to 35 hours, and the longest videos, read first, bring 60,000 to 120,000 chunks a night at the start.
- **What exists.** `db/embed.py` selects due posts and videos in SQL, 64 at a time, and commits a batch; a video's row carries `content_hash` of its title and description. `embed/search.py` loads every row of both tables with the fields a result line prints into one float32 matrix; the console's heavy profile allows 3 GiB, sized in the role for 675 MiB of model and about 340 MiB of matrix at 285,000 rows. A stored track is replaced only by a better kind, its lines and its time together (`store_track`; "A Video's Second Reading").
- **The language bias.** On twelve synthetic pairs, a passage in the query's language scores 0.011 (a Russian query) to 0.032 (an English one) above the same passage in the other language, against a margin of 0.04 to 0.06 between a relevant and an unrelated text.

## Goals / Non-Goals

**Goals:**
- Every stored track searchable by what is said in it, down to the moment it is said.
- A search that can be pointed at one platform.
- The first pass taken by resumable nightly runs, inside the limits the role already gives the embed job.
- `itgraph search` inside a ceiling one step above today's at the end of the subtitles backfill.

**Non-Goals:**
- Summarizing a video, and who speaks in it.
- A chunk length or a model chosen before there is a search to read them off.
- A merge of the two sources other than by cosine.
- A bot button, an index, semantic clustering — the last reads the same tables.

## Decisions

### 1. One searchable track a video — the operator's decision

English where it is stored, otherwise Russian (2026-12-03): a video with both is chunked once, from the English one. When the English track arrives after the Russian one was chunked, the video is chunked again and the Russian chunks go (the requirement "A Video Is Chunked Again When Its Track Changes"). Which track is searchable is worked out when the job and the search ask, never stored ahead of them: a revision that deletes tracks, as one deleted the auto-dub tracks, changes the answer for those videos without a migration of its own.

### 2. A chunk is as long as the window — **not covered by the requirements**

512 tokens is about 150 seconds of speech. Why the window and not less: a vector costs 768 bytes in the database and 1,536 in the search's matrix, and rides in every full dump. Half the window would be twice the rows — about 1.5 million, 1.4 GB in the database and 2.3 GB in the matrix — to resolve moments of 75 seconds. Why no overlap: adjacent chunks sharing lines make a near-duplicate hit for every video, and a cut between lines already falls at a sentence's edge most of the time. What it costs: a statement of a few seconds is averaged with some forty others, so a query about a passing mention ranks its chunk below a query about the chunk's subject. The length is not a number of its own: the wrapper derives the budget from the window, and a shorter chunk is one cap on that budget — the tables and the job do not change with it, a re-chunk is one run, and it is the first thing to calibrate once a few thousand videos are in.

### 3. A cut falls between lines, at a pause where there is one — **not covered by the requirements**

Lines are taken in order while their tokens fit the budget: the window, less what the tokenizer puts around every passage — `<s>`, the `passage: ` prefix and `</s>`, five tokens of this tokenizer's, as the wrapper counts them. When the next line would not fit, the chunk ends before it. Where a pause — an interval between starts longer than `PAUSE_MS`, 4,000 by the measured distribution — falls among the last fifth of the chunk, the chunk ends at the pause and the lines after it open the next one. A line too long for a window is split between words, its pieces in order; a line without text is not counted. A chunk is closed only when its lines, read joined, fit: lines are counted one at a time to fill it and the model reads them joined, so the joined count is the one asked last, and a chunk gives lines back until it passes. Nothing else in a track is treated specially: sound tags are embedded as they stand, 7,726 lines in 3.4 million.

Why pauses: a generated track carries no punctuation, so a pause is the only mark of a sentence's end, and a cut at one keeps the halves of a sentence out of two chunks. It is a preference — a third of the chunks find no pause in their last fifth and cut at the window's edge, as they would without the rule.

### 4. A chunk is a run of a track's lines — **not covered by the requirements**

A chunk's row holds the positions of its first and last line in the track's `lines`, and its vector. The chunk's time is the start of its first line and its text is its lines joined by a space, both read from `yt_raw_subtitles` when a result line is printed — for `top` rows of a search, never for the corpus. What YouTube said lives in `yt_raw_*` and nowhere else; a copied start or text would be one more place to correct.

### 5. Two tables, and a reading names a track's content

```
yt_subtitle_embeddings                  one row a video: its track as one model saw it
  video_id        text          PK
  lang            yt_subtitle_lang     FK (video_id, lang) -> yt_raw_subtitles, ON DELETE CASCADE
  track_read_at   timestamptz           the reading the chunks were made from
  model_key       text
  embedded_at     timestamptz

yt_subtitle_chunk_embeddings
  video_id        text          PK, FK -> yt_subtitle_embeddings ON DELETE CASCADE
  chunk_no        integer       PK, from 1
  first_line      integer       positions in the track's lines
  last_line       integer
  vec             bytea         384 float16 little-endian, as every embedding table's
```

Why not `content_hash`, as `yt_video_embeddings` has it: a hash of the text is hashed in SQL for every track on every run — 1.3 billion characters of `jsonb_array_elements` and `sha256` a night at the stock's end — to learn what the subtitles layer already states. A stored track is replaced only by a better kind, its lines and its time together, or not at all, so the reading's time names the content, and the job compares times. The track's language is in the key because which track is searchable changes when the other one arrives.

Why a row a video beside the chunks: a track with nothing to say must be recorded as done, or the job would select it for ever; and the model's name is the video's property here, not each chunk's. Both keys cascade: a video YouTube stops returning takes its tracks, its row and its chunks; a track removed on its own — a revision, never the pass — takes its row and its chunks, and a video left with its other track is chunked again from it. The reader takes both tables through its default privileges, and no workload reads them but the console. The downgrade drops two tables that use no type of their own.

### 6. The job: a third selection, a video written whole — **not covered by the requirements**

`db/embed.py` gains a selection beside posts and videos: up to four videos whose searchable track has no row, or a row of another language, another reading or another model — `DISTINCT ON (video_id)` over `yt_raw_subtitles`, English ordered first — the oldest read first. Each video is chunked and its chunks embedded in batches of the 64 texts that bound memory (2.16 GiB at full windows; the limit holds), and then four videos' rows and chunks are written in one commit. A run that dies inside a video loses that video's chunks and nothing else: no half video is ever ranked, and the next run starts the video at its first line. The three selections interleave as the two do, so a long track does not hold back the day's posts.

The first pass is 15 to 35 hours on four threads: two or three nights inside the 12-hour deadline, or one Job started by hand from the CronJob's template, as the first backfill was run.

### 7. Search: the sources, once a video, a fragment with its time

The sources are the operator's decision: `--source tg|yt|all`, `all` by default, and for `all` one ranking by cosine as today. The bias above is answered by choosing a source; a correction of the merge — two lists, a rank-based merge, an offset per language — waits until the lists are in use. The sources are an option of the one command and not `tg search` and `yt search`: `itgraph yt search` is the discovery search over `search.list`.

**Not covered by the requirements:** in YouTube a video is one candidate — the vector of its title and description or its best chunk, whichever scores higher — so one long video cannot fill a list with its moments, and its title and description still find it when its subtitles do not. A result found by a chunk prints its time after the platform (`youtube 12:34`), the chunk's first characters where a title goes, and links to `watch?v=<id>&t=<seconds>s`.

### 8. Search memory: blocks, late fields, a ceiling of 4 GiB — **not covered by the requirements**

`search` materializes every row with the fields its line prints, then fills a matrix from the rows. At 1,050,000 rows — 231,000 posts, 68,000 videos, 750,000 chunks — the rows come to about a gigabyte beside the matrix's 1.6 GB. So a `count` a kind sizes the matrix; rows come in blocks of 20,000 by primary key, each filling its place and dropped; and the fields a line prints are read after the ranking, for the `top` rows alone. The peak is then the model and the matrix, about 2.5 GB at the end of the backfill, and the console's heavy limit rises from 3 GiB to 4 GiB with its sizing comment.

Rejected: a float16 matrix cast a block at a time (half the memory, another thing to keep true); a server-side cursor (a driver's behaviour to depend on, for what keyset blocks do); pgvector and an index (a Postgres image change for under a gigaflop of arithmetic). The corpus grows about 5 MB a day in the matrix, so the ceiling holds about a year; what follows it is a later change's.

### 9. The model stays, and summarization waits — the operator's decisions

`multilingual-e5-small-o4` embeds the chunks: the probe on generated-looking text says a generated track needs no cleaning before the model. Its weakness in English — 48.0 nDCG@10 on MIRACL against 59.1 in Russian — is read off the chunk search once it exists, and a model change is a `model_key` and one run, as it is for every table. Summarizing a video is the operator's next change, over the whole stock. Nothing is built for it here beyond what chunking needs anyway; the chunker is a pure function of a track's lines and a token count, so that change can feed a model the same chunks.

## Risks / Trade-offs

- [A chunk of 512 tokens dilutes a passing mention] → read first once a few thousand videos are chunked; the budget is one number in the wrapper, and a re-chunk is one run.
- [The merged list for `all` leans to the query's language] → measured; the operator's answer is `--source`; a merge that corrects it waits for lists in use.
- [A chunk's cosine and a short post's are not on one scale] → the same reading; if `all` drifts to one kind, normalise within a kind, in a later change.
- [Full dumps grow by about 2 GB] → about 1.3 GB of tracks from the subtitles change already deployed and 0.7 GB of chunks; the off-site tiers are checked before the release. Embeddings are derived, so a restore is completed by `itgraph embed`.
- [The test environment after the deploy] → its embed job chunks the restored copy for hours on four vCPUs; the deploy and its checks are timed outside that run, as on 2026-11-22.
- [The first weeks' nights] → the longest videos come first: 60,000 to 120,000 chunks a night, 3 to 6 hours on four threads, inside the deadline; a Job by hand is the alternative.
- [Lines are counted apart while the model reads them joined] → a chunk is closed only when its lines, read joined, fit; the wrapper counts with the same tokenizer file loaded a second time, without truncation.
- [A pause is not always a sentence's end] → a preference only; a cut elsewhere loses what the window's edge would have lost anyway.

## Migration Plan

One Alembic revision creates the two tables; no grant is written, the reader's default privileges cover them, and no revision backfills. Deploy order is the usual: image, the role at the new tag (the console's heavy limit at 4 GiB), the migration, then the first `itgraph embed` run chunks what the subtitles pass has stored — night by night, while the pass keeps storing. Rollback is a restore of the pre-migration dump; the rows are a derivation. The test environment comes first, where the first embed run chunks the restored copy's tracks.

Operator steps after the release: read the off-site tiers against the store's budget; some weeks in, read `itgraph search --source yt` on a dozen queries and say whether a chunk should be shorter and whether the model is enough.

## Open Questions

- The chunk length, calibrated on real lists (Decision 2).
- Whether the first pass is the nightly runs or one Job by hand (Decision 6).
- Which model and provider summarizes, once that change is opened (Decision 9).
