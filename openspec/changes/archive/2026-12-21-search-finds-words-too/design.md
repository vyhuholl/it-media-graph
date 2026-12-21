# Design

## Context

See `proposal.md` for why. What shapes the how — read on 2026-12-21 unless dated:

- **What the search does now.** `rank` in `embed/rank.py` embeds the query once, and `_lists` reads the channels a stranger may open, their posts' moments and lengths and the videos' moments and languages. Then it reads the posts' vectors block by block, offering each to nine lists — three periods by three languages — through `_Narrow`, which keeps the best twenty of a list by cosine; the chunks' likewise, a video by its best chunk; and the titles with descriptions, the summaries and the Russian texts whole. A video is one candidate by the best of its four vectors. `rank_against` ranks a stored vector for `🔎 Похожее` the same way, with one list of five.
- **The failure.** The query about AI agents for one configuration tool sits at 0.953 from «AI-агенты» by cosine and at 0.896 from the tool's name; the top twenty of its lists span 0.013–0.022 of cosine. Of the bot's corpus, 148 videos and 130 posts hold the name, the best at ranks 424 and 43.
- **What PostgreSQL's text search makes of these texts**, measured on the working database's server (PostgreSQL 16.15). `to_tsvector('russian', …)` turns «AI-агенты для Ansible» into `ai`, `ai-агент`, `агент`, `ansibl` — «для» is dropped — and «LLM-инженер» into `llm-инженер`, `llm`, `инженер`; an English line keeps its stems and loses *the*, *and*, *with*, *for*: the configuration stems Latin words with the English Snowball stemmer and knows the function words of both scripts. `plainto_tsquery` and `websearch_to_tsquery` ask for every lexeme at once — `'ai-агент' & 'ai' & 'агент' & 'ansibl'` — which a text saying «ИИ-агенты … Ansible» does not match: the query is built a lexeme at a time. A word of 2,048 characters or more is dropped with a notice. PostgreSQL 16 has no `strip_to_tsvector`; a lexicon keeps its positions.
- **How many rows hold a word**, counted with that configuration on 2026-12-21 over every row a search may list — every post, video and summary, and the tracks of one ninety-sixth of the videos, scaled:

  | lexeme | posts (220,109) | a video's title and description (73,165) | a summary (13,585) | a track (39,159) |
  |---|---|---|---|---|
  | `ansibl` | 136 | 153 | 6 | ≈ 180 |
  | `kafka` | 328 | 183 | 21 | ≈ 740 |
  | `ai-агент` | 3,005 | 498 | 58 | — |
  | `собеседован` | 2,716 | — | — | — |
  | `мониторинг` | 3,037 | — | — | ≈ 640 |
  | `llm` | 11,488 | 3,505 | 230 | ≈ 9,400 |
  | `агент` | 22,635 | 1,864 | 387 | ≈ 2,000 |
  | `ai` | 33,490 | 26,367 | 4,627 | ≈ 23,000 |

  One row in fifty is 4,402 of the posts, 1,463 of the videos, 271 of the summaries and 783 of the tracks. Below it stand a tool, a technology, a hyphenated coinage and a topic — in the tracks, `kafka` stands at the line — and above it, a word that says almost nothing about a text.
- **An index over an expression**, measured on a scratch database (PostgreSQL 16.16; 1,000 synthetic tracks of 600 lines): a GIN index over `to_tsvector('russian'::regconfig, left(track_text(lines), 1000000))` serves the same expression in a predicate — a bitmap index scan, its heap blocks exact, nothing rechecked; 0.01 ms for a word no track holds and 0.04 ms for a word a fifth of them hold, against 1.5 ms a track for the predicate without the index. A track of no lines, and one whose lines carry no text, index without error.
- **The same four probes on a synthetic corpus, after the apply began (2026-12-21; 20,000 posts in 500 channels, 2,000 videos, 1,500 tracks, 800 summaries, analyzed, sequential scans left on as in production):** each is a bitmap index scan on its index, `Heap Blocks: exact`, nothing rechecked — 0.02–0.10 ms for a rare word, about 1 ms for a common one, which stops at its bound. On four rows the planner walks the primary key and filters instead, whatever is switched off: so the migration test sows a few hundred rows and lets the planner see them. And `concat_ws` — with which two of these expressions were first written — is stable, not immutable, and no index is built on it: `coalesce` and `||` are immutable and read a missing text the same, as an empty one.
- **What a lexicon would cost to store.** `to_tsvector` takes 0.2 ms a post (1,899 in 392 ms), 3.9 s for the titles and descriptions of 73,165 videos, and 19 ms a track on the scratch database's lines (40 in 772 ms) — 39 ms a track on the working database's server (426 tracks, a mean of 36,000 characters, in 16.7 s), so 43,220 stored tracks are twenty-eight minutes of the build. A track's lexemes are 37 KB with positions on average, 84 KB at most, over 1,843 distinct words: 1.45 GB for the 39,159 tracks a search ranks, and 0.42 GB for the posts. An index stores a lexeme's row ids alone.
- **The longest track** holds 44,008 lines and 1.74 M characters; its lexemes as text are 85 kB. `to_tsvector` refuses a lexicon past its limit, and the expression of an index must never fail a write to the raw layer. Measured after the apply began: the densest million characters — every two-character token of letters and digits, each repeated until it holds the most positions a lexeme keeps — make a lexicon of 42 KB, since PostgreSQL keeps a few positions a lexeme and no more; the cut leaves the limit far out of reach. The words are not only the query's: 32 posts on the working database hold a word of 2,048 characters or more, which PostgreSQL drops with a notice.
- **Three counts a search would make**, timed on the working database: the videos with a vector in 0.2 s, the summaries in 0.09 s and the tracks in 0.07 s.
- **The grants.** The bot selects `tg_post_embeddings`, `yt_video_embeddings` and `yt_subtitle_chunk_embeddings` whole; `yt_subtitle_embeddings` by `video_id`, `lang`, `model_key`; `yt_raw_subtitles` by `video_id`, `lang`, `lines`, `fetched_at`; `yt_video_summaries` by `lang`, `track_read_at`, `summarizer_key`, `model_key`, `vec`, `vec_ru` and — granted by earlier revisions, for an alert's quote and for the radar's — by `video_id`, `text`, `text_ru`, `summarized_at`. It reads `payload` of `tg_raw_messages` and `yt_raw_videos` for the moments. The probes need nothing more.
- **The deploy.** A schema behind the image stops what writes (`deploy.yml`), and `alembic upgrade head` runs in a one-shot pod with an hour's deadline, a full dump taken first.
- **The suite's search block** seeds four posts — three of quantum computing and one of consensus — runs `itgraph embed` in a probe pod, searches «Quantum computing» through the bot and expects a link of the first family.

## Goals / Non-Goals

**Goals:**

- A specific word in a query is never drowned, in any list a press can ask for.
- A query with no specific word ranks as it does today.
- Nothing is stored beside the vectors, and the embedding job writes nothing new.
- A search takes little longer.

**Non-Goals:**

- Ranking a text by how often, or where, it holds a word.
- The words of one chunk of subtitles; the fragment a video found by its subtitles shows.
- The console's search, the radar, the balance of languages, the model, a relevance floor.

## Decisions

### 1. What the operator decided (2026-12-21)

1. **The lexical channel is captured now**, on her word, apart from the model and the translation of the query, which wait for her labels.
2. **A query is not preprocessed**: stop words, a lemmatizer and lowercasing were measured and dropped.
3. **A video's subtitles are searched as one text**, and the fragment a video found by them shows is the meaning's, as today. She chose it over the words of each chunk, which show the fragment where the word is said.
4. **The console's `itgraph search` stays by meaning alone.**

### 2. The words are indexed where the texts are stored — nothing beside the vectors

The migration creates one function and four indexes, and the downgrade drops them:

```
CREATE FUNCTION track_text(lines jsonb) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$ SELECT string_agg(line ->> 'text', ' ') FROM jsonb_array_elements(lines) AS line $$;

tg_raw_messages    to_tsvector('russian'::regconfig, payload ->> 'message')
yt_raw_videos      to_tsvector('russian'::regconfig,
                              (COALESCE(payload #>> '{snippet,title}'::text[], ''::text)
                               || ' '::text)
                              || COALESCE(payload #>> '{snippet,description}'::text[], ''::text))
yt_video_summaries  to_tsvector('russian'::regconfig,
                              (text || ' '::text) || COALESCE(text_ru, ''::text))
yt_raw_subtitles   to_tsvector('russian'::regconfig, left(track_text(lines), 1000000))
```

each under `USING gin (…)`. A search's probe names the same expression, which is what makes the planner use the index. The expressions are written as PostgreSQL names them when it reads an index back — casts and parentheses included — because `alembic check` compares an index's expression with the model's as text; the models are the one home of each (`db/models.py`), the probes read them from there, and the revision keeps its own copy, as every revision does.

*Why not a lexicon stored beside each vector:* 1.9 GB on the working database, in four columns four statements of the job would write and a backfill would fill, and every dump after it carrying them — where an index stores a lexeme's row ids, a dump stores none of it, and the text and its words can never disagree. *Why not the raw layer's own columns:* none is written; an index is derived from the row and rebuilt with it, as `text-embeddings` requires of everything the raw layer gives. *Why an expression is safe on a write:* every function in it is immutable, and `left` keeps the text inside `to_tsvector`'s limit — the longest track on the working database is 1.74 M characters, and nothing a collector writes is refused. *Why a function:* an index's expression cannot hold an aggregate over the row, and `track_text` is the one home of how a track's lines become a text. *Why not `CONCURRENTLY`:* the writers are already stopped for a schema change, and a plain build is the faster of the two and cannot be left invalid as a concurrent one can. *Why `coalesce` and not `concat_ws`:* a summary without its Russian text, and a video without a description, read the same as with an empty one — and `concat_ws`, which does the same, is stable, not immutable, so no index is built on it.

The index of the posts covers every stored post, and those of the subtitles every stored track; a probe joins the vectors, so only what a search may list is ever returned. The indexes are declared in `db/models.py` on their tables as the migration creates them, so that a later `--autogenerate` finds nothing to drop; the function is created before the tables by a DDL event on the metadata (`db/views.py`), as the views are created after them, so that the suite's `create_all` builds it too.

*Where it is proven:* in `tests/test_search_words_migration.py`, pinned to the revision: a track, a post, a video and a summary, each beside its vector and each holding a made-up word, seeded at the revision before, beside a few hundred rows that hold none — four rows alone the planner would rather read by the primary key and filter, whatever is switched off. After the upgrade, analyzed, with sequential scans put off for the session, each of the search's own probes — the statements `embed.words` issues — has a plan that names its index in a bitmap index scan, its heap blocks exact and no row removed by a recheck; the bot runs the probes under its grants; and `alembic check` finds the models and the schema alike. The round trip down and up again brings the indexes and the function back.

### 3. The `russian` configuration

One configuration for both scripts. It stems Latin words in English and Cyrillic in Russian, drops the function words of both, and reads a hyphenated coinage of two scripts whole and by its parts. A configuration of the project's own would add nothing it does not do.

### 4. The query's words, and the bound

The query's words are the lexemes of `to_tsvector('russian', :query)`, each once, at most the first `WORDS = 8` in the query's order — by where each stands first, since a lexicon lists its words by spelling. A hyphenated word gives two or three — `ai-агент`, `ai`, `агент` — and all are kept: a text saying «агенты» is found through `агент`.

Each lexeme is searched for in each of four kinds, under a bound: the kind's rows divided by fifty, rounded down, plus one.

| kind | rows, on the working database | where its count comes from |
|---|---|---|
| posts | 220,109 with a vector, of the kept channels | what the ranker reads for the moments |
| a video's title and description | 73,165 with a vector | one count a search |
| a summary | 13,585 with a vector | one count a search |
| a track | 39,159 with a vector | one count a search |

The three counts are read in one statement before the probes — about a third of a second on the working database.

The probes, one lexeme at a time:

```
SELECT m.channel_id, m.msg_id
  FROM tg_raw_messages m
  JOIN tg_post_embeddings e ON e.channel_id = m.channel_id AND e.msg_id = m.msg_id
 WHERE m.channel_id = ANY(:channels) AND e.model_key = :model_key
   AND to_tsvector('russian'::regconfig, m.payload ->> 'message') @@ CAST(:lexeme AS tsquery)
 LIMIT :bound + 1

SELECT v.video_id FROM yt_raw_videos v JOIN yt_video_embeddings e ON e.video_id = v.video_id
 WHERE e.model_key = :model_key AND <title and description> @@ CAST(:lexeme AS tsquery)
 LIMIT :bound + 1
SELECT s.video_id FROM yt_video_summaries s
 WHERE s.model_key = :model_key AND <summary> @@ CAST(:lexeme AS tsquery) LIMIT :bound + 1
SELECT r.video_id FROM yt_raw_subtitles r
  JOIN yt_subtitle_embeddings e ON e.video_id = r.video_id AND e.lang = r.lang
 WHERE e.model_key = :model_key AND <track> @@ CAST(:lexeme AS tsquery) LIMIT :bound + 1
```

with `:lexeme` the stem in single quotes. *Why a cast and not `to_tsquery`:* the lexeme is already a stem, and stemming a stem again does not always give the same stem. A probe that returns its bound and one more rows says the lexeme is common in that kind, and its rows are dropped from that kind; a lexeme common in every kind is in no ranking by words, and the search is by meaning alone. A probe is read once a search, before the vectors: at most eight lexemes by four kinds, each stopping after its bound — fifty-five thousand rows at the very most, and for a specific word a few hundred, each from an index.

*Why a bound and not a count:* a count reads every row that holds the word — 33,490 for `ai` — where the bound reads a few and stops. *Why by fiftieth and not a number:* the corpus grows, and what is common grows with it. *Why over all the kind's rows, whatever their period:* a word's commonness is the corpus's to say, and a list's period narrows where the word ranks, not whether it is searched. *Why the kept channels in the probe of the posts:* a stranger's exclusions are the ranker's to apply, and a vacancy feed's post is never returned.

### 5. How the words rank

A post holds the lexemes its text holds. A video holds those of its three texts together — a word in its title and another in its subtitles, both — and a word's weight for a video is that of the kind where it is rarest. Every word has a weight, `ln(1 + rows of its kind ÷ rows the probe returned)`: the rarer, the heavier. The ranking by words orders a kind's rows by the number of the query's words they hold, then by the sum of the words' weights, then by their score by meaning; a row holding the same words as another and scoring the same is read in the order the vectors come. The count is looked at first, before the weight: on the working database one very rare word weighs more than two that are merely under the line, and a row holding both of those is still the row that says more of the query.

*Why not `ts_rank`:* where in forty minutes of speech a word stands says little, and with an index over an expression the function would read the track again — 39 ms a video — for every row it ranked.

### 6. The two rankings are fused by rank

```
                 by meaning                                  by words
 posts' vectors  --> nine lists                           probes --> held words
 videos' vectors -->   each its best hundred                --> nine lists, the same
                        |                                      period, language and exclusions,
                        |                                      each its best hundred by words
                        v                                            v
                fused(list) = 1 / (60 + place by meaning) + 1 / (60 + place by words)
                       best twenty first; a row in one ranking alone keeps that one term;
                       a tie goes to the meaning's order
```

A list keeps its best hundred of each ranking, and its fused twenty are exact: a row outside both hundreds scores under 2/160, below the 1/80 that the twentieth of the meaning alone keeps. The lists answer a press as now — the nine are made once, by one ranking.

A video is one row of both rankings: one candidate by the best of its four vectors, as today, and one holder of the words of its three texts. The videos' ranking by words is fused with the videos' by meaning, as the posts' two are.

`All` sources merges the two lists of a pair by the place each row was fused to — a place is a place on either platform, which the meaning's cosines and the words' weights are not — and by the score, as today, where no word was found in either. A kind with no word left keeps the meaning's term alone, so its list comes out in the meaning's order still; only its merge against the other platform's list is by place. `Hit.fused` carries the place.

*Why by rank and not by score:* the meaning's cosines lie within 0.02 of one another, and a word's weights have no scale to match them to; a place is a place. *Why 60:* the constant two search channels are usually fused with — it lets a row first by words and far by meaning reach the top, and keeps the meaning's own first rows there. *Why not a threshold on the words:* nothing measured separates a query's words that matter from those that do not, as nothing separated a relevant cosine from an irrelevant one on 2026-12-21.

### 7. What stays

- The console's `itgraph search`: by meaning, as its spec says.
- `🔎 Похожее`: `rank_against` brings a vector and no text; its list is by meaning alone.
- The radar, the embed job, the models, the bot's handlers, rendering and copy of the results.
- The quota: a search spends a query whether or not a word was found.
- The lists of twenty and the pages of five.
- The restore's scripts: `files/neutralise.sql` and `files/readback.sql` are untouched — no column is added, nothing is stored, and an index acts on nothing that comes back.
- The role: no setting, workload or label. The migration pod's hour holds the build.

### 8. No grant

The probe of a summary reads the two texts, and the bot already reads them: `b73148982163` gave `text` for an alert's quote, `e1bd3912ba37` `text_ru` for the radar's. The revision grants nothing and its downgrade revokes nothing — a grant written here would have added nothing, and revoking it would have taken from the bot what two earlier releases rely on. The three raw tables it already reads for the moments and the fragments, and the two embedding tables come whole.

### 9. The suite's search block

Two more posts of quantum computing are seeded with the block's four, and after them «Zorblek maintenance checklist» — a word no channel uses, spelled so that nobody takes it for a real one. Measured with the suite's model on the eleven posts the two blocks sow, by meaning alone that post is the eighth for the query, on the second page of five: seven posts of quantum computing stand nearer. The search asks «Quantum computing zorblek». For «Quantum zorblek», the query this design first named, the post is third by meaning alone, and nothing would be proven. `quantum` and `computing` are held by seven and by four of the eleven posts, and in so small a corpus more than one post in fifty is two: neither is searched; `zorblek` by this post alone, and the post is first by words — so the page the bot edits in place holds its link, beside the radar's post found by meaning. With no fusion it is on the second page, and that is the assertion. On a kept cluster the radar block and this one pass together with the real model (2026-12-21). The full suite sows about a hundred more texts before them: its run reads whether the post still lies below the first page by meaning alone, where the check proves something.

### 10. What the documents say

`src/itgraph/README.md`: the "Public search & onboarding" paragraph says that a search finds words as well as meaning — the words of a post, of a video's title and description, its summary and its subtitles, each word held by more than one row in fifty left out — that a video found by a word in its subtitles shows the moment by meaning, and among the bot's grants `text` and `text_ru` of `yt_video_summaries`. The docstrings of `embed/rank.py` and `embed/words.py` say the same in their own words. `deploy/runbook.md` says, under Deploying, that a release whose migration builds an index over the raw tables keeps the writers stopped for the build — these four take about half an hour on the working database — and, under Restore, that a restore rebuilds them in the same time.

### 11. The search prompt's sentence **not covered by the requirements**

`search_prompt` says «Бот ищет по смыслу, а не по точным словам: русским запросом найдутся и английские видео». The first half stops being true; the second waits for the translation of the query. Proposed: «Бот ищет и по смыслу, и по словам: название инструмента или технологии в запросе найдётся и точным совпадением. Русским запросом найдутся и английские видео.» The copy is the operator's. The scenario of the prompt in `bot-search` — «the bot explains cross-lingual search by meaning» — is modified in the delta to say the prompt explains a search by meaning and by words, whatever her sentence; the main spec takes it at the archive.

## Risks / Trade-offs

- **[The migration builds four indexes, about half an hour on the working database — the tracks are twenty-eight minutes of it — with the writers stopped and the bot down]** → measured on the test environment first; at twice today's tracks it is the migration pod's hour, and the track's index can then be built by a release of its own. The downgrade drops the indexes in a second.
- **[The indexes are 0.5–1 GB, an estimate]** → read on the test environment; they grow with the corpus, and a vacuum keeps them.
- **[A restore rebuilds them]** → a rehearsal takes about half an hour longer.
- **[A word in one row of fifty or more is not searched]** → `агент`, `ai`, `llm` are not, on the working database; in the tracks `kafka` stands at the line, and is still searched in titles, summaries and posts, where it is rare. A query of common words alone is by meaning, as today.
- **[A word said after a track's millionth character is not found]** → the longest track is 1.74 M characters, a day of speech; the vectors of its chunks are ranked as ever.
- **[A text holding the words and missing the topic rises]** → the fusion halves it: such a row takes a place by words and none by meaning. Her labels score the fused ranking against the one by meaning before the model is chosen.
- **[A notice for a word of 2,048 characters or more]** → PostgreSQL drops the word and says so — 32 posts on the working database; the build's log carries a notice for each, and a collector storing such a post carries one too. Nothing fails.
- **[A search is slower by its three counts and its probes]** → the counts are about a third of a second and the probes milliseconds, each from an index and bounded; read on the test environment beside the search's time today, and read beside the vectors if it shows there.

## Migration Plan

1. The test environment first: the migration's length, the indexes' size, a probe's plan — a bitmap index scan, nothing rechecked — and a search's time.
2. Then production: the release, the migration with the writers stopped, the workloads after it.
3. Read it working, in the bot: the three phrasings of the query about AI agents for the tool each hold texts naming the tool on the first page.
4. Rollback: the previous tag; the downgrade drops the indexes, the function and the grant, and the search is by meaning alone.

## The Operator's Decisions

Taken on 2026-12-21, on the findings of the explore and on her reading of this change:

1. **The lexical channel is captured now**, apart from the model and the translation.
2. **A query is not preprocessed.**
3. **A video's subtitles are searched as one text**, the fragment shown being the meaning's.
4. **The console's `itgraph search` stays by meaning alone.**

## Not Covered By The Requirements

Chosen after her word to capture, for her to confirm:

- The words are indexed where the texts are stored; nothing is beside the vectors, and the migration builds the indexes for about half an hour (Decision 2).
- One row in fifty; the first eight lexemes; rank fusion with 60; the best hundred of each ranking (Decisions 4 and 6).
- The `russian` configuration and a track's first million characters (Decisions 2 and 3).
- The sentence of the search prompt (Decision 11).
- The suite's search block and its made-up word (Decision 9).

Chosen at the apply, for her to confirm with the rest:

- The first eight lexemes are the query's first eight, in the query's order — a lexicon lists its words by spelling, and which word is the ninth depends on it (Decision 4).
- `All` sources merges a pair by the place each row was fused to, where any word was found; by the score where none was. The two lists of a pair are fused each on its own platform, as the diagram has them, and the design said nothing of their merge (Decision 6).
- A row holding the same words as another, at the same weight, is ordered by its score by meaning (Decision 5).

Corrected at the apply, where the design was wrong:

- Two of the four expressions were written with `concat_ws`, which is stable and cannot be indexed; they are written with `coalesce` and `||` (Decision 2).
- The grant of a summary's two texts was already the bot's, and its revoke would have taken what earlier releases gave; there is none (Decision 8).
- Four rows are not enough to show a probe's plan using its index; the migration test sows a few hundred (Decision 2).
- The suite's search block asked «Quantum zorblek», for which the made-up word's post is third by meaning alone with the real model, on the first page. It asks «Quantum computing zorblek», for which the post is eighth (Decision 9).
- The scenario of the search prompt in `bot-search` said the prompt explains search by meaning; the delta modifies it (Decision 11).
