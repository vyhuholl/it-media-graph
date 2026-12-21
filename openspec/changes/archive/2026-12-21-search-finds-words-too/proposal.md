# Proposal

## Why

The bot's search ranks by meaning alone, and a small model's meaning loses a specific word. Asked three ways about AI agents for one configuration tool, its top twenty held no text naming the tool: on the working database on 2026-12-21, of the 148 videos and 130 posts of the bot's corpus that hold the word, the best ranked 43rd and 424th, 0.02 under the top twenty's floor — while asked for the tool alone the same model finds twenty of twenty. The three phrasings also disagreed with one another: the Russian and the English one shared 4 of 20 results. A lexical channel fused with the vectors, simulated in memory over the same texts, put a text holding the word first for all three phrasings, nine or ten of the twenty in the top twenty, and raised the two phrasings' agreement to 9 of 20.

## What Changes

- **The bot's search finds words as well as meaning.** Before the vectors are read, the query is made into lexemes by PostgreSQL's own text search — its `russian` configuration, which stems both scripts, drops the function words of both, and reads `AI-агенты` as `ai-агент`, `ai` and `агент`. A word held by more than one row in fifty of its kind is not searched for. The rows holding each word that remains are read from an index, and ranked by the words they hold: the more, and the rarer, first. Where no word is left, the search is by meaning alone, as it is today.
- **Each list is fused by rank.** A result's place comes from its place by meaning and its place by words, the way two search channels are usually fused — by the reciprocal of each rank. The lists stay twenty, a press under a results message is answered from the same ranking, as now, and `All` sources merges the two lists of a pair by the place each row was fused to.
- **The words are searched where the texts already are.** The migration builds four indexes over the stored texts: a post's message, a video's title and description, its summary with the Russian text beside it, and its subtitle track as one text. Nothing is stored beside the vectors, and the embedding job changes in nothing.
- **The period, the language and a stranger's exclusions narrow the words as they narrow the meaning.**
- **`🔎 Похожее` and the topic radar rank by meaning alone**, as they do: the first brings a vector, not a text.
- **Not in this change:** the console's `itgraph search`, which stays a search by meaning as its spec says; the words of one chunk of subtitles — a video found by a word said in its subtitles shows the moment and the fragment of its best chunk by meaning, as today; the balance of languages by translating the query; a change of model; any preprocessing of the query. Each was measured on 2026-12-21 and is decided apart.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `bot-search`: a search finds words as well as meaning — which texts' words, which words, and how the two rankings are fused; and the scenario of the search prompt, which explains a search by meaning and by words.

## Impact

- **Schema**: one migration — an immutable function that joins a track's lines into one text, and four GIN indexes over expressions of three raw tables and of the summaries. No column, no stored data and no grant: the bot already reads a summary's two texts. **The indexes build inside the migration for about half an hour on the working database** — 43,220 tracks at about 39 ms each on its server, 360k raw posts at 0.2 ms — with the writers stopped as for any schema change; they are estimated at 0.5–1 GB and are to be measured on the test environment first. A dump carries none of it; a restore rebuilds them.
- **Code**: `embed/words.py` (the words' pass: the lexemes, the counts, the bound, the probes) and `embed/rank.py` (the fusion); `db/models.py` (the four indexes declared on their tables) and `db/views.py` (the function `create_all` builds); `src/itgraph/db/migrations/versions/<revision>.py`; one field on a hit in `embed/search.py` — the place a row was fused to, for `All` sources to merge by. The models' tables, the embedding job, the console, the bot's handlers and its rendering change in nothing.
- **Tests**: `tests/test_embed_rank.py` — every scenario of the two requirements at `rank`, the seam where the ranker runs with the database and a faked model; `tests/test_search_words_migration.py` — the function, the indexes and the bot's reading of a summary's two texts under the grants it already holds, pinned to the revision. The tests of the bot's handlers and of the rendering pass unchanged: their searcher is faked, and the lists keep their shape.
- **Deploy**: `deploy/ansible/e2e.sh` — the search block seeds enough posts for the made-up word's post to lie below the first page by meaning, and asserts the page holds it. The role changes in nothing: no setting, input, secret, outbound label or workload; the migration pod's hour covers the build.
- **Documents**: `src/itgraph/README.md` — the "Public search & onboarding" paragraph, which describes the search and lists the bot's grants; the docstrings of `embed/rank.py` and `embed/words.py`; `deploy/runbook.md` — under Deploying and under Restore, the half-hour build.
- **Bot copy.** The search prompt's sentence «Бот ищет по смыслу, а не по точным словам» stops being true. Proposed, and hers to word: «Бот ищет и по смыслу, и по словам: название инструмента или технологии в запросе найдётся и точным совпадением.» The scenario of the prompt in `bot-search` is modified in the delta to say the prompt explains a search by meaning and by words, whatever her sentence.

## Assumptions

Her decisions of 2026-12-21: the lexical channel is captured now, on her word, apart from the model and the translation, which wait for her labels; a query is not preprocessed; a video's subtitles are searched in its track as one text, the fragment shown being the meaning's; the console's `itgraph search` stays by meaning alone. Chosen in `design.md` and for her to confirm: the texts are indexed where they are stored and nothing is written beside the vectors; one row in fifty as the line between a word and a noise word; rank fusion with 60; the `russian` configuration; a track's first million characters; the sentence of the search prompt.
