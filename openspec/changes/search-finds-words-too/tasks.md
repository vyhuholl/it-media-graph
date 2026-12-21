# Tasks

Tasks marked **(operator)** reach a server, Telegram or the test environment, and are the operator's. The agent sends no request to Telegram, runs no collector, scoring pass or CronJob, and points nothing at the production database.

Rules for every task:

- Every task that changes code ends on a green `make validate`.
- Fixtures are synthetic: fake ids are spelled as obviously fake, and no real channel, video or title is used.
- No value from the production database enters a file, an artifact or a commit. Aggregates only.
- A scenario is asserted once, at its widest seam — here `rank`, where the ranker runs against the database with a faked model — and no test is added below it, beyond what that seam cannot see: a boundary, a numerical case.
- The words' pass runs on a database the migrations built, so its indexes are there; nothing in the suite may alter the schema, and a test that needs its own builds its own database.

## 1. The Words Are Indexed Where The Texts Are

- [ ] 1.1 The migration (`src/itgraph/db/migrations/versions/<revision>.py`): `track_text(jsonb)` — `IMMUTABLE`, parallel safe — created before the indexes and dropped after them; four GIN indexes over the expressions of `design.md`'s Decision 2, one each on `tg_raw_messages`, `yt_raw_videos`, `yt_video_summaries` and `yt_raw_subtitles`; and `GRANT SELECT (text, text_ru) ON yt_video_summaries TO itgraph_bot`. The downgrade revokes, drops the indexes and drops the function. In `db/models.py` the four indexes are declared on their tables as the migration creates them. Verify in `tests/test_search_words_migration.py`, pinned to its revision: a track, a post, a video and a summary, each beside its vector, seeded at the revision before; after the upgrade — with sequential scans put off for the session, since four rows would otherwise be read whole — each of the four probes' plan names its index in a bitmap index scan that removes no row by a recheck; the bot selects `text` and `text_ru` of a summary and nothing else of the table; the round trip down and up again brings the indexes, the function and the grant back; and `uv run alembic check` on a scratch database finds no difference between the models and the schema.

## 2. The Words' Pass

- [ ] 2.1 In `src/itgraph/embed/words.py`: `WORDS` — eight — and `lexemes`, the query's lexemes by `to_tsvector('russian', …)`, each once, the first eight in their order; the three counts, read in one statement; and `held`, which takes the channels, the posts' count and the model's key, reads a bound per kind, probes the four kinds a lexeme at a time — the expressions of Decision 4, a lexeme passed as the stem in single quotes — and returns what each row holds and each word's weight (`design.md`, Decisions 4 and 5). The module's docstring says what it does and why nothing is stored (`design.md`, Decision 10). Verified at `rank` (3.1), where its boundaries are seen too: a query of nine made-up words searches the first eight, and a hyphenated word is searched whole and by its parts.

## 3. The Two Rankings Are Fused

- [ ] 3.1 In `src/itgraph/embed/rank.py`: `rank` runs `held` before the vectors are read; `_Narrow` keeps each list's best hundred by meaning and, of the rows holding words, its best hundred by words — the same period, language and exclusions; `ranked()` fuses the two by rank with 60, cuts each list to twenty and breaks a tie by the meaning's order; where no word is left the lists are the meaning's, as today (`design.md`, Decisions 5 and 6). `rank_against` is untouched: it brings a vector and no text. The module's docstring says what a list is made of now (`design.md`, Decision 10). Verify in `tests/test_embed_rank.py` a test per scenario of "A Search Finds Words Too" and "A Search's Words Are The Stored Texts'" (bot-search): "A specific word is not drowned", "Another form of the word", "A query of common words alone", "More words first", "A filter narrows the words as the meaning", "A word said in the subtitles", "The stranger's exclusions hold for words", "A track longer than a million characters" — and "Similar search brings no words" by the tests of `rank_against` passing unchanged. Seeds are sown as the bound needs: a kind of under a hundred rows calls a word held by two common, so where two rows must hold a word and it stay searched, a hundred are sown. And that "A specific word is not drowned" fails where the fusion is taken out; "A query of common words alone" fails where a common word is still searched; "More words first" fails where a row's place by words ignores how many of the words it holds; "A filter narrows the words as the meaning" fails where a row is ranked by words outside its period or its language; "The stranger's exclusions hold for words" fails where the probe reads a vacancy feed's or a username-less channel's post, or the ten-character floor is not applied to a row found by words; "A track longer than a million characters" fails where the cut is left out — the same word before it finds the video.
- [ ] 3.2 Two numerical cases of the fusion, in `tests/test_embed_rank.py`: a row first by words and a hundred and first by meaning comes before every row by meaning alone — what the hundred is for; and a row in one ranking alone keeps that one term. Verify `tests/test_embed_db.py`, the tests of the bot's handlers and of the rendering, and `tests/test_bot_searching.py` pass unchanged: the embedding job writes nothing new, the handlers' searcher is faked, and the lists keep their shape.

## 4. The Search Prompt

- [ ] 4.1 **(operator)** The sentence of `search_prompt` in `src/itgraph/bot/copy.py` — hers to word (`design.md`, Decision 11, not covered by the requirements). Once she gives it: the copy takes it, and `make validate` is green with the copy rule's test.

## 5. The Suite's Search Block

- [ ] 5.1 In `deploy/ansible/e2e.sh`: the search block seeds two more posts of quantum computing with its four, and after them the post of the made-up word; the search asks «Quantum zorblek»; the page the bot edits in place holds that post's link, where by meaning alone it is on the second page (`design.md`, Decision 9). Verify the block alone on a kept cluster first; after the edit `bash -n`, `head -1` and the executable bit as the script asks; then `make test-e2e` on the operator's word (8.2).

## 6. Documents

- [ ] 6.1 `src/itgraph/README.md`: the "Public search & onboarding" paragraph says that a search finds words as well as meaning — whose words, which words are left out, and that a video found by a word in its subtitles shows the moment by meaning — and lists `text` and `text_ru` among the bot's grants on `yt_video_summaries` (`design.md`, Decision 10). `deploy/runbook.md`: under Deploying, that a release whose migration builds an index over the raw tables keeps the writers stopped for the build, these four about half an hour on the working database; under Restore, that a restore rebuilds them in the same time. Verify nothing in the repository still says the bot's search is by meaning alone — a search for `а не по точным словам` and for `by meaning` over `docs`, `src`, `deploy` and `openspec/specs` finds the console's search and `🔎 Похожее` alone — and `make validate` is green.

## 7. Integration

- [ ] 7.1 The role is untouched — `git diff --stat` names nothing under `deploy/ansible/itgraph/` — the migration is the only change to the schema, and `make validate` is green with everything above.

## 8. The Operator's

- [ ] 8.1 Confirm the choices made after her reading of the artifacts (`design.md`, Not Covered By The Requirements): the words are indexed where the texts are stored and nothing is beside the vectors; the migration builds the indexes for about half an hour; one row in fifty is the line, at which `kafka` stands in the tracks; the first eight lexemes; rank fusion with 60 and the best hundred of each ranking; the `russian` configuration; a track's first million characters; the sentence of the search prompt; the suite's search block and its made-up word. — The word to commit and apply.
- [ ] 8.2 `make test-e2e` — about forty-five minutes, once for the change — green.
- [ ] 8.3 Tag the release; deploy to the test environment first, and read there: the migration's length, the indexes' size, a probe's plan — a bitmap index scan, nothing rechecked — and a search's time beside the last release's. Then production: the writers are stopped for about half an hour by the migration, and the collector's log is read for PostgreSQL's notice about a long word.
- [ ] 8.4 In the bot: the three phrasings of the query about AI agents for the configuration tool each hold texts naming the tool on the first page; a query of common words alone reads as before; `🔎 Похожее` reads as before. Verify each is seen.
- [ ] 8.5 The next restore rehearsal takes about half an hour longer: read it there.
- [ ] 8.6 Bring `README.ru.md` in step, and archive this change.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
