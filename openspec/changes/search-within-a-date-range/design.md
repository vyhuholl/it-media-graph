# Design

## Context

See `proposal.md` for why. What shapes the how — read on 2026-12-13 unless dated:

- **Where a date is.** No embedding table carries one. A post's is in its payload, `tg_raw_messages.payload ->> 'date'`, written by the collector as a `datetime`'s `isoformat()` — `2026-03-19T15:53:17+00:00`, UTC. A video's is in `yt_raw_videos.payload #>> '{snippet,publishedAt}'` as the Data API wrote it, RFC 3339 — `2026-01-29T17:16:21Z`. Every row holds one in its form: 348,336 of 348,336 posts and 71,167 of 71,167 videos on the working database. A result line prints the first ten characters of the same two fields — the UTC date.
- **What a search reads.** `search` in `embed/search.py` embeds the query, then scores each kind asked for whole: `_scored` counts a kind's rows under the model, sizes one float32 matrix and fills it in blocks of 20,000 by primary key. `_best` takes a kind's best `top`, `_best_chunks` a video's best chunk and `_youtube` makes a video one candidate; the lines of the best `top` of both platforms are read after the ranking, in `_lines`.
- **Measured**, server-side on the working database, warm cache, one query a kind. Every vector of the corpus: posts 103 ms, videos 79 ms, chunks 479 ms, summaries 10 ms. The counts a search runs: about 580 ms. The keys of the posts published within 2, 7 and 30 days alike: 1.2–1.5 s, the detoasting of 348k payloads; the videos': 0.2–0.26 s. A read filtered through a join to the raw layer costs that walk once for the count and once more a block.
- **What typer takes.** typer 0.27.0 reads an option annotated `datetime` with Click's `DateTime` — three formats, `%Y-%m-%d`, `%Y-%m-%dT%H:%M:%S` and `%Y-%m-%d %H:%M:%S`, all naive — and supports no `date` annotation at all. The hidden `--now` is read by `_moment` with `datetime.fromisoformat` and fixes a moment for the scoring commands.
- **When a text becomes searchable.** `embed` runs at 04:00, as its rows' `embedded_at` show, and a post is ranked from the run after its publication. At 02:45 on 2026-12-13 the newest embedded post was from the previous day's 01:55 and none of the 443 posts of the last 24 hours was embedded.
- **The console's ceiling.** `__itgraph_heavy_job_resources` in the role's `vars/main.yml`: the model (675 MiB) and every vector as one matrix — 1,050k rows, 1.6 GB, at the end of the subtitles backfill — about 2.5 GB together, under 4Gi.

## Goals / Non-Goals

**Goals:**

- Days narrow what is ranked, on both platforms alike, with nothing stored, indexed or scheduled.
- A day means one thing throughout: the UTC date a line prints.
- The command's contract stays in days; what lies beneath it takes instants, so a caller counting days in another zone changes nothing here.

**Non-Goals:**

- A search that reads fewer vectors: it reads every vector, as it does without days.
- The bot's search, and a day in a reader's own zone.
- An index on a post's date.

## Decisions

### 1. What the operator decided (2026-12-13)

Taken in the explore before this change:

1. **A day is UTC's.** The date a result prints is a UTC date, and a day of another zone would print as another day between that zone's midnight and UTC's: the UTC day differs from the Moscow day for 3.21 per cent of posts and 9.00 per cent of videos. Her reason: the search is to go into the bot for readers in any zone.
2. **`--start` and `--end` take a moment as well as a date,** rounded to the day it falls in. A date alone was offered as the simpler form, since the time of a moment cannot change a range of days.

Her request fixed the rest: `-d`/`--days` counting back from today inclusive, 0 today alone and never negative; a first and a last day, inclusive; the two forms never together; a meaningful error for every bad argument.

### 2. The days become instants where the search is entered — **not covered by the requirements**

`search` takes the range as two aware instants, `since` inclusive and `until` exclusive, either of them `None` where the range is open. The command counts the days and hands over their instants: the first day's first moment, and the moment after the last day's last. Aware, because the columns are: a naive instant compared with one raises rather than guessing an offset.

*Why not days in the search:* a day is a date in a zone, and the search would own a zone. The operator's reason for UTC is the bot's readers; a bot counting "today" in a reader's zone hands over that reader's instants and changes nothing here. *What it costs the command:* two lines — a day opens at midnight UTC and ends at the next day's.

### 3. The days narrow the ranking after the scoring — **not covered by the requirements**

Every vector is scored as now. Then, where a range is given, the keys of the texts published within the instants are read — once for Telegram and once for YouTube, each from its raw table alone — and the rows outside them are dropped from each scored kind before the best are chosen. Nothing else moves: `_best`, `_best_chunks`, `_youtube` and `_lines` see fewer rows and do the same with them.

```
 query --> embed --> scored: every vector of a kind, as now
                         |
          days given? --+-- no --> best `top`             as now
                         |
                        yes
                         v
        keys within the instants: tg_raw_messages, yt_raw_videos
                         |
                         v
        rows outside them dropped --> best `top` --> lines
```

*Why not at the reading:* the vectors are the cheap part — 0.7 s for the whole corpus — and the dates the dear one, 1.2–1.5 s for the posts whatever the days. A read filtered through a join costs that walk once for the count and once more a block: 2.5 s and more for Telegram, where this costs 1.4 s, to save reading a hundred milliseconds of vectors. It would also rewrite `_scored`, whose blocks and keyset are the module's delicate part, where this leaves it untouched. *Why not a date beside each vector:* what a platform returned lives in its raw table only, and the derived layers read it there; a migration and a backfill to copy a field the line already reads. *Why not the dates of the best alone, read in batches down the ranking:* a day's posts are scattered through the corpus by key — a week's are 1.7 per cent of it — so finding twenty of them walks much of the ranking, and the keys of a batch of two thousand cost per row what the walk does.

*What it costs:* a search within days takes about 1.5 s longer than one without and is no lighter in memory. The matrix is whole, as without days; the keys add under 100 MB at the whole corpus, by estimate — 348k pairs and 71k strings — beside a matrix of 1.6 GB.

*Where it is proven:* once, at the command. It is the widest seam that can fail for a day — the options' reading, the instants and the narrowing all stand behind one line of output — so each scenario is a test of the command with the model faked, and `tests/test_embed_search.py` stays as it is: the path without days.

### 4. One statement a source: the raw rows within the instants

Each source's keys come from its raw table alone, with no join to the embedding tables: the posts' `channel_id` and `msg_id` where the payload's date is at or after `since` and before `until`, the videos' `video_id` where `snippet.publishedAt` is. A half is left out where the range is open. Telegram's keys are asked for only where Telegram is searched and YouTube's only where YouTube is; YouTube's three kinds — title with description, summary, chunks — narrow by the one set of videos, a video's day being its publication by whichever of its vectors finds it.

*Why the raw rows and not the embedded ones:* the walk is the same and the statement simpler; a key with no vector under the model is dropped by the narrowing as though it were outside the days. *Why no index:* the 1.4 s is the detoasting of every payload, which no index on an embedding table avoids. An index on the date itself is a migration of about 20 MB on the collector's heaviest table, to be weighed against a second and a half of an operator's console command (Open Questions).

### 5. The command reads the days — the forms the operator's; a moment's zone, the order of the checks and the messages **not covered by the requirements**

- `--days` is an integer option with `min=0` on its declaration, so the option itself refuses a negative count. `--start` and `--end` are strings read by `_day(value, option)` with `datetime.fromisoformat`, the reading of `--now`, so a date and a moment are one parse: `2026-11-13`, `2026-11-13T15:30:00`, `2026-11-13 15:30:00`, with seconds or without, with `Z`, an offset or neither. The day is the moment's date in UTC.
- **A moment naming no zone of its own is UTC's.** The day is UTC's by the operator's decision. A moment read in the process's zone would mean another day for the same command run from another machine, and one read in Moscow would be a third rule. A Moscow moment is written `+03:00`; the two readings differ only between 00:00 and 03:00 Moscow time.
- The checks, in this order: `--days` with `--start` or `--end`; a value that is neither a date nor a moment; a last day before the first. Each is a `BadParameter` raised before the model is loaded or the database reached. The last line below is Click's own, by `min=0`:

```
--days goes without --start and --end: it already names the first and the last day
--start is not a date or a moment, ISO 8601: 13.11.2026
--end 2026-11-01 is before --start 2026-11-05
Invalid value for '-d' / '--days': -1 is not in the range x>=0.
```

- **Today** is the UTC date of `_moment(now) or datetime.now(UTC)`. The hidden `--now` fixes it as it fixes a moment for the scoring commands, and the tests of `--days` pass it.
- **A first day later than today is an empty range and not an error.** Nothing can be published in it, and the line for an empty range names the day, where a mistyped year shows.
- `--days` makes the range of today and the N days before it, both inclusive; `--start` and `--end` each leave the other end of the range open.

### 6. Days with nothing in them

Where days were given and nothing ranks, the command says which days hold nothing and exits cleanly:

```
nothing embedded on 2026-11-13
nothing embedded between 2026-11-07 and 2026-11-13
nothing embedded from 2026-11-01
nothing embedded up to 2026-11-01
```

*Why apart from "nothing to search yet":* that sentence says no text has been embedded, which is not what an empty day says. *Why the command says it and not the search:* the command knows the days it asked for, and the search returns the hits, as now. A database with nothing embedded at all is told of by its days — truly, if less specifically.

### 7. What stays

- The line: channel, the UTC date, the head of the text, the link. A video is still listed once, by its best vector.
- `_scored`: its count, its blocks and its keyset. Without days the path is the same code, with no narrowing in it.
- The schema, the grants and the restore: no revision, and `neutralise.sql` and `readback.sql` change in nothing.
- The role: no setting, workload or label. Its comment on the console's ceiling stays true — the matrix is what sets it.
- The collectors, the embedding job and the bot: nothing is asked of Telegram or YouTube, and the bot's search is a change of its own.

### 8. What the documents say

`src/itgraph/README.md`: `search`'s line takes the two forms — `[--days N | [--start DAY] [--end DAY]]` — and the paragraph after it says that days narrow what is ranked to the texts published within them, by UTC date. The command's docstring and its options' help say the same in the command's words. The docstring of `embed/search.py` says what the memory now holds, the keys of the days among it.

## Risks / Trade-offs

- **[A search within days is slower than one without]** → about 1.5 s: the posts' dates 1.2–1.5 s and the videos' 0.2 s, whatever the days. Measured server-side from the operator's tunnel; read again on the collection host at apply. An index on the date is the lever, and is not pulled here (Open Questions).
- **[Today is UTC's, not the operator's]** → between 00:00 and 03:00 Moscow time `--days 0` searches what is still yesterday by her clock, and prints it with its UTC date. The operator's decision, for the bot's readers; a day of another zone is not this command's to give.
- **[`--days 0` is thin by day]** → the embedding job runs at 04:00, so during the day today holds what was posted before its run. How search already is: a text is ranked from the run after its publication. The operator reads it at apply, on the console.
- **[A date that does not parse fails the search]** → the statement casts every row's date, and a malformed one is the database's error, not a text silently outside every range. None is malformed: every post and every video holds one, the collector writes a `datetime`'s `isoformat()` and the Data API's `publishedAt` is RFC 3339.
- **[A wide range holds many keys]** → at the whole corpus, 348k pairs and 71k strings, under 100 MB by estimate, beside a matrix of 1.6 GB under a ceiling of 4 Gi.
- **[A moment naming no zone is read as UTC]** → it differs from a Moscow reading only between 00:00 and 03:00 Moscow time, and written with its offset a moment means what its writer meant.

## Migration Plan

1. Deploy to the test environment first, then to production: the image and nothing else.
2. Read it working, through the console: `itgraph search "<query>" --days 7` lists only lines dated within the last eight days; `--start`, `--end` and a moment with an offset answer as the scenarios say; a run takes about 1.5 s longer than one without days.
3. Rollback: the previous tag. Nothing is stored, and nothing reaches back.
4. A search without days prints what it did before the release.

## Open Questions

- Does the second and a half matter on the collection host? If it does, an expression index on `tg_raw_messages ((payload ->> 'date')::timestamptz)` — a migration, about 20 MB — turns the posts' keys into a range scan, and the statement of Decision 4 needs no change to use it.
- When the search goes into the bot, whose day does a reader's "today" mean, and where does the bot learn the reader's zone? The search takes instants (Decision 2); the question is the bot's change's.

## The Operator's Decisions

Taken on 2026-12-13, in the explore before this change:

1. **A day is UTC's** — for the readers of the bot's search, who may be in any zone.
2. **`--start` and `--end` take a moment as well as a date,** rounded to the day it falls in.

Her request fixed the rest: `-d`/`--days` counting back from today inclusive, 0 today alone and never negative; `--start` and `--end` inclusive; the two forms never together; a meaningful error for every bad argument.

## Not Covered By The Requirements

Shown to the operator in the explore on 2026-12-13 and not objected to; made while designing, and each is for her to confirm:

- A moment naming no zone of its own is UTC's (Decision 5).
- A first day later than today is an empty range and not an error (Decision 5).
- What the line for days with nothing in them says, and that the command says it rather than the search (Decision 6).
- The days narrow the ranking after the scoring, and every vector is still read (Decision 3).
- The search takes the range as two instants and the command counts the days (Decision 2).
- The hidden `--now` fixes today (Decision 5).
- The messages of the refusals, and the order of the checks (Decision 5).
- The keys come from the raw tables alone, asked for once for each source searched (Decision 4).
- What `datetime.fromisoformat` accepts is what a date or a moment is — `20261113` and a week date among it, as for `--week` (Decision 5).
