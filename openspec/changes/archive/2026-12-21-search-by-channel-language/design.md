# Design

## Context

See `proposal.md` for why. What shapes the how — read on 2026-12-21 unless dated:

- **Where a language is.** YouTube's is a column set by review, `yt_channels.lang`: `en`, `ru` or `other`, none for a channel that is not a seed, and `seed_is_labelled` refuses a seed without one. A video's channel is `yt_raw_videos.channel_id`, a column of the raw table, which the radar's replay already joins. On the working database every stored video belongs to a seed channel: 55,373 of `en` channels, 17,025 of `ru` and 769 of `other`, none to a channel without a label. Telegram has none: `tg_channels` holds the identity, the status, the kind and the resolution.
- **The rule, as the radar states it.** `russian_channels` in `db/yt_radar.py`: seed channels that are not vacancy feeds, of which at least half the stored texts that have text match `[А-Яа-яЁё]` — a correlated count over `tg_raw_messages`, run by each pass that judges and by each replay. Of the 4,533 channels, 644 hold text: 623 are `ru` by this rule and 21 `en`, and 3,889 hold none. The 5 rejected channels among them hold text too; no candidate does, history being fetched for seeds alone. 567 of the `ru` channels are the radar's set today.
- **Measured**, server-side on the working database, warm cache. The share of every channel at once — one aggregate over 359,385 raw rows, which the table's one index, its primary key, does not help, so it is a sequential scan with the payloads detoasted: 2.4–2.5 s. The videos of the `en` channels by id: 95 ms, 55,373 rows.
- **The label is stable.** Of the 585 channels with twenty texts or more, the label by the first twenty stored texts differs from the label by all of them in 6, and the older half's from the newer half's in 6 — the same seven channels near the line, their Cyrillic share 0.13–0.59, four of them vacancy feeds. Ten channels in all sit between 0.4 and 0.6. Twenty-two channels hold fewer than ten texts.
- **What a search reads.** `search` in `embed/search.py` scores each kind whole and, where days are given, reads each source's keys once from its raw table and drops the scored rows outside them before the best are chosen — `_published_keys`, `_narrowed` — leaving `_scored`, `_best`, `_best_chunks`, `_youtube` and `_lines` as they were.
- **What the listing reads.** `itgraph tg channels` prints a count per status and then the inventory — or, with `--status` or `--family`, that part alone — one row a channel from `_row` in `cli.py`: id, username, title, status and kind; `--backfill` pads the row to a hundred characters and appends how far collection got. `list_channels` returns the channel records whole, so a new column is in every row already. `itgraph yt channels` ends its rows with the channel's language, `-` where there is none. No test and no block of the suite reads a row's layout.
- **When a label could be written.** `itgraph embed` runs at 04:00, the role's comment says, before anything else wakes, and makes every vector a search reads. The radar's job runs every fifteen minutes where a YouTube key is configured, and embeds on demand what its window lacks. A new type created by `CREATE TYPE` can be used in the transaction that created it; only a value added to an existing type cannot, which is what the autocommit block is for.
- **The radar's verdict is final.** A candidate is judged once and never revised, and one with no close post passes. A comparison set that is empty by accident passes every candidate it judges.
- **The grants.** `tg_channels` is granted to the reader and to the bot as a table, `itgraph_reader=r/itgraph,itgraph_bot=r/itgraph`; the metrics role selects four columns of it and names no language. A column added to a table comes with the table's grant.
- **The restore.** `neutralise.sql` deletes from `tg_channels` the channels discovered by the operator's subscriptions that are not seeds — channels no history was fetched for — and writes no other column of the table; `readback.sql` counts channels by how they were discovered and by their notes.
- **The suite's probe.** `probe` in `deploy/ansible/e2e.sh` waits five minutes for a pod to end, and no block of the suite runs `itgraph embed` today.

## Goals / Non-Goals

**Goals:**

- One rule for a Telegram channel's language, stated and written once, and read by the radar, the search and the listing.
- A search within a language costs what one without it costs, to the second.
- The radar compares against the set it compares against today, by the same rule.

**Non-Goals:**

- A language set by hand, or corrected by review.
- The language of a text — a video's track, a post's alphabet — as distinct from its channel's.
- A search that reads fewer vectors under a language.

## Decisions

### 1. What the operator decided (2026-12-21)

Taken in her request and in the explore before this change:

1. **The search takes `--lang <en|ru|all>`**, `all` by default, and under a language ranks only the channels of it.
2. **YouTube by `yt_channels.lang`.** A channel labelled `other` is left out under either language. Her finding, read again on 2026-12-21: of the 769 videos of `other` channels 40 have an English track, and 2,931 of the `ru` channels' videos do — a track's language is not the content's.
3. **A video by all of its vectors.** She considered ranking a summary only in the language asked for and set it aside: it lowers the accuracy of the search, and what language a reader sees is the channel's.
4. **Telegram by the Cyrillic rule** the radar used — half of the stored texts that have text, post texts alone — which had worked without error for the radar.
5. **The rule's result is a column**, `tg_channels.lang`, and the radar is rewritten to read it, in this change.
6. **Who writes it.** Of three offered — the migration labels once and `itgraph embed` relabels every channel at the start of each run; the same with the radar relabelling before each judging run; a label written once, when a channel first has text — she took the first. The radar only reads.
7. **The listing shows it.** `itgraph tg channels` prints the language as the last column of a row. Her correction, on reading the artifacts: there is no `itgraph tg list` — the command is `itgraph tg channels` — and the language is to be seen there; she agreed to the rest.

### 2. The column and its type — the names

`tg_channels.lang`, an enum type of Telegram's own, `tg_channel_lang`, with `en` and `ru`; nullable, and none where a channel has no stored text to judge by. In Python `TgChannelLang`, beside `YtLang`, and `Channel.lang`.

*Why a type of its own and not `yt_lang`:* Telegram's rule is binary — a channel writes in Cyrillic or it does not — where `other` is a reviewer's judgement about a YouTube channel. A shared type would carry a value one platform never writes. *Why none, and not a value for it:* none is what the rule gives a channel without text, and it is how the readers already see a channel nobody labelled — `IS NULL` on `yt_channels.lang` too.

### 3. One statement, in the inventory's module, run by the migration and by the job

`label_channels` in `db/tg_channels.py` — the inventory's one home for writes to the table — is one statement: the language each channel's stored texts give it, written where it differs from what is stored.

```
UPDATE tg_channels AS c
   SET lang = counted.lang
  FROM (SELECT channel_id,
               CASE WHEN <texts holding Cyrillic> * 2 >= count(*)
                    THEN 'ru' ELSE 'en' END AS lang
          FROM tg_raw_messages
         WHERE COALESCE(payload ->> 'message', '') <> ''
         GROUP BY channel_id) AS counted
 WHERE c.tg_id = counted.channel_id
   AND c.lang IS DISTINCT FROM counted.lang
```

It is run in two places. **The migration**, for every channel, in the upgrade that adds the column. **`run_embed`**, at its start, committed before the first batch. The migration carries its own copy of the statement, as a revision here carries its own SQL: it is a snapshot, and imports no application code. `embed --fetch` runs neither: it reads one video's rows and no other row of the corpus.

*Why the migration's backfill is a requirement and not a convenience:* the radar's verdict is final, and an empty comparison set passes every candidate. Between a deploy and the first nightly run, a radar reading no labels would compare against nothing and pass each candidate it judged — messages to a subscriber that cannot be taken back. With the backfill the labels are there before the first pass runs.

*Why every run, and not once per channel:* a channel has its texts after any backfill — a new seed's history walk, a channel seeded before its first post — so a later write is needed whatever is chosen. A label written once is written from a channel's first texts and kept for good, which is the noise the radar's docstring warned of; and "once" would still need a rule for when a channel is ready to be labelled. Measured, all but 6 of 585 channels are labelled the same by their twentieth text as by all of them, and the statement is 2.5 s a night. A whole refresh needs no such rule, and the column stays what the raw layer says, re-runnable from scratch.

*Why the embedding job:* one writer. It is cross-platform, it runs before anything else wakes, and it makes everything else a search reads, so the labels a search or a radar reads are of the same vintage as the vectors. The radar, the other candidate, is a YouTube job that exists only where a YouTube key is configured: a search's Telegram narrowing would hang on a YouTube job having run. *Why not the collector:* it writes raw payloads and nothing else.

*Why nothing is cleared:* the statement writes a label and takes none away. No code path of the application deletes a raw message or a channel record, so a label cannot outlive the texts that gave it; the one deletion the project has, the restore's, removes channels that never held text.

*What it costs the radar:* it reads a label up to a day old where it counted afresh. A label changes only where a channel crosses the line, and ten channels in all sit within ten points of it. A channel seeded today is in the radar's set from the next night's run, where today it is from its first judging run.

### 4. The radar reads the label

`russian_channels` becomes a read: seed channels that are not vacancy feeds and are labelled `ru`. `CYRILLIC` leaves `db/yt_radar.py` for `db/tg_channels.py`, where the rule is. `run_radar` and `replay_radar` change in nothing else — both already take the list from the one function — and the pass writes nothing new: a run with nothing ready still writes nothing, and a replay still writes nothing. The docstrings that spoke of the share speak of the label.

*Where it is proven:* in `tests/test_yt_radar_db.py`, by a seed whose labels say the opposite of what its texts would — labelled `en` and nine tenths Cyrillic, labelled `ru` and a tenth — so that the test fails where the count is back. Its existing test of the share, `test_the_russian_share_decides_which_channels_are_compared`, is rewritten in the same commit, since the behaviour it named is removed. The seeds of `tests/test_yt_radar_run.py` that relied on a Cyrillic post to make a channel Russian carry the label instead.

### 5. The language narrows the ranking after the scoring, as the days do

Every vector is scored as now. Then, where a language is given, two sets are read and the scored rows outside them are dropped before the best are chosen. Telegram's is the ids of the channels labelled with the language — one small read of the inventory — and a post's key names its channel. YouTube's is the ids of the videos whose channel is labelled with it, read from `yt_raw_videos.channel_id` — 95 ms for the largest set — one set for the four kinds, as the days' is. The language and the days narrow one after the other.

```
 query --> embed --> scored: every vector of a kind, as now
                         |
                         +-- days given? --> keys within the instants --> rows outside dropped
                         |
                         +-- language given?
                               tg: the channels labelled with it   --> other channels' rows dropped
                               yt: the videos of channels labelled --> the four kinds narrowed
                         v
                best `top` --> lines
```

*Why not at the reading:* for the reasons the days gave — the vectors are the cheap part, and `_scored`'s blocks and keyset are the module's delicate part — and because a channel's language is on no embedding row: a video's channel is on its raw row, a post's on its channel's record. *Why the channel ids for Telegram and the video ids for YouTube:* a post's key already names its channel, so the set is small; a video's key names none, so the videos are read by theirs, once.

*Where it is proven:* once, at the command, as the days are; `tests/test_embed_search.py` stays as the path with every channel.

### 6. The command — `--lang`, and what it says where a language holds nothing

- `--lang` is `Lang` of `embed/search.py` — `en`, `ru`, `all` — a typer choice, so a value outside the three is Click's own refusal: `Invalid value for '--lang': 'fr' is not one of 'en', 'ru', 'all'.` Its help: "The language of the channels to look in: English, Russian, or every channel's."
- Where a language is given and nothing ranks, the command says so and exits cleanly, with the days where there are any:

```
nothing embedded in English
nothing embedded in Russian between 2026-12-07 and 2026-12-13
nothing embedded in English from 2026-12-01
```

*Why apart from the lines there are:* "nothing to search yet" says that no text has been embedded, and a line of the days that the days hold nothing; a language with nothing in it says neither. With `all`, or no `--lang`, the lines are as they were.

### 7. Every channel with stored text is labelled, whatever its status

The statement asks which channels have text, not which are seeds. The label is a fact derived from the raw layer, and each reader applies its own condition: the radar its status and kind, the search none — it ranks a rejected channel's posts today, and under a language ranks those of channels of the language. A rule by status would make the column say less than the raw layer does, and would tie the search's narrowing to a review decision made for another purpose.

### 8. The listing ends with the language — `--backfill`'s place **not covered by the requirements**

`_row` in `cli.py` prints the language after the kind, as `_yt_row` does for YouTube: `en` or `ru`, and `-` where none is worked out — the sign the row already gives a channel without a username or a kind. `--backfill`'s column follows the row as it does today, after the padding, so the language stays the last column of the inventory and the state of collection the one asked for beside it.

*Why the column and not a filter or a flag:* she asked for the language where she reads a channel's status and kind, and a channel whose label reads wrong is to be found in the listing, not through the tunnel. *Why nothing in the query:* `list_channels` returns the records whole; the column is on each of them from the day the migration adds it.

*Where it is proven:* once, at the command, in `tests/test_tg_cli.py`: a channel labelled `ru` and one with no language, and the last field of each one's row.

### 9. The e2e block runs the job that labels

The radar's block in `deploy/ansible/e2e.sh` seeds two Telegram channels with posts by SQL and runs the pass, which today counts their share itself; reading a label nobody wrote, it would compare against nothing and pass the covered twin. So the block runs `itgraph embed` in a probe pod after its seed — reaching the database alone, as the job's pod does — and the pass after it; and the second channel's close post is seeded between the two, with no vector. The pass must still make that vector, as "A post of the last hours" says, for the twin to be covered by two families rather than one. The block's assertions stay as they are, and each fails on its own cause: a label not written passes the twin, a post not embedded covers it by one family and passes it.

### 10. What stays

- The line of a search: channel, the UTC date, the head of the text, the link. A video is listed once, by its best vector.
- The listing's summary — a count per status, the families — and its order.
- `_scored`: its count, its blocks and its keyset.
- The grants: the reader and the bot select the table whole. The metrics role reads four of its columns and reads no language.
- The restore's files. A label is derived from post texts, which a restore keeps; it is nothing the operator wrote, and it names no person. `neutralise.sql` deletes no channel that holds text and writes no other column: a copy's labels are what its posts give them, and the next run's statement makes them the same again.
- The role: no setting, workload or label. The embedding job's pod already reaches the database, and reaches nothing more after this change.
- The collector, the bot and the radar's pass: nothing more is asked of Telegram or YouTube.

### 11. What the documents say

`src/itgraph/README.md`: the `search` line takes `[--lang en|ru|all]`, and the paragraph after it says that a language narrows what is ranked to the channels labelled with it — by review on YouTube, by their post texts on Telegram; the `embed` line's comment says it labels the channels first; the `tg channels` line's says the language follows the kind. The docstrings of `search`, `embed`, `embed/search.py` and `db/embed.py` say the same in their own words, those of `db/yt_radar.py` and `yt/radar.py` that spoke of the share speak of the label, and `_row`'s names the language among what a line holds.

## Risks / Trade-offs

- **[The radar reads a label up to a day old]** → a channel crosses the line on the night's run and is in or out from the next morning; ten channels in all sit within ten points of it. A verdict is never revised either way, so a fresher count takes nothing back.
- **[A channel seeded today is invisible until the night]** → to the radar and to a search within a language, not to a search of every channel. From its first night's run it is labelled by every text its history walk collected, where a count at the first judging run would have labelled it by the same texts some hours sooner.
- **[The label is by post texts alone]** → a channel that writes one language and reposts another's texts sits near the line and may fall either way; the vacancy feeds do, and the radar excludes them. The operator's decision: the rule worked without error for the radar, and a rule by title or description would be another rule.
- **[The migration writes to `tg_channels` for about 3 s]** → one statement over a table of 4,533 rows, reading 359k; a deploy stops the writers before it migrates, and takes a full dump first.
- **[A search within a language is no lighter]** → it reads every vector, as a search without one; the language adds two reads, 95 ms for the largest.
- **[Videos of `other` channels are unreachable under a language]** → 769 on the working database; `all` reaches them. The operator's decision.
- **[`itgraph embed` in the suite embeds everything due in its database]** → the first block to run the job at all, and its length is not known: it is read on a kept cluster before the full run (tasks), and `probe` waits five minutes for it.

## Migration Plan

1. Deploy to the test environment first, then to production: the image. The migration creates the type, adds the column and labels every channel — about 3 s on the working database.
2. Read it working, through the console: `itgraph search "<query>" --lang en` lists channels labelled `en` alone, `--lang ru` the others, each with `--source` and with the days; `itgraph tg channels --status seed` ends each row with a language, `-` for a channel with no stored text; `itgraph yt radar --replay` reports what it did before the release: the set is the same, by the same rule.
3. Rollback: the previous tag. The downgrade drops the column and the type; the labels are derived, and the next upgrade's backfill makes them again. On the previous release the radar counts the share as it did.
4. The first night's `itgraph embed` relabels; its line is as it was.

## The Operator's Decisions

Taken on 2026-12-21, in her request, in the explore before this change and on reading its artifacts:

1. **`--lang <en|ru|all>`**, `all` by default.
2. **YouTube by `yt_channels.lang`**, `other` left out.
3. **A video by all of its vectors:** the accuracy of the search comes first.
4. **Telegram by the Cyrillic rule,** over post texts alone.
5. **A column, `tg_channels.lang`,** and the radar rewritten to read it, in this change.
6. **The migration labels once, `itgraph embed` relabels every run, the radar reads.**
7. **`itgraph tg channels` shows the language, as its last column.**
8. **The rest of the design, agreed on reading the artifacts:** every channel with stored text is labelled, whatever its status (Decision 7); where a language holds nothing, the command says so, naming the language and the days (Decision 6); the names of the type, the enum and the search's option (Decision 2); the radar's label up to a day old and a channel seeded today in its set from the next night; the shape of the e2e block (Decision 9).

## Not Covered By The Requirements

Made after the operator read the artifacts on 2026-12-21, and for her to confirm:

- `--backfill`'s column follows the language, as it follows the row today (Decision 8).
