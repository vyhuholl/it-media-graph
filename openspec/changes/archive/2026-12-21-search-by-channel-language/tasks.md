# Tasks

Tasks marked **(operator)** reach a server, Telegram or the test environment, and are the operator's. The agent sends no request to Telegram, runs no collector, scoring pass or CronJob, and points nothing at the production database.

Rules for every task:

- Every task that changes code ends on a green `make validate`.
- Fixtures are synthetic: fake ids are spelled as obviously fake, and no real channel, video or title is used.
- No value from the production database enters a file, an artifact or a commit. Aggregates only.
- A scenario is asserted once, at its widest seam — the command for the search, the job for the labelling — and no test is added below it, beyond what that seam cannot see.

## 1. A Channel's Language

- [x] 1.1 The migration: the enum type `tg_channel_lang` with `en` and `ru`; the column `tg_channels.lang`, nullable; and, in the same upgrade, every channel labelled by the statement of `design.md`'s Decision 3 — the migration's own copy of the SQL, its two values cast to the type. The downgrade drops the column and the type. Verify in `tests/test_tg_channel_lang_migration.py`, pinned to its revision: channels and posts seeded at the revision before, the upgrade labels them — half Cyrillic `ru`, fewer `en`, no text none; the round trip down and up again brings the column back labelled; and `uv run alembic check` on a scratch database finds no difference between the models and the schema.
- [x] 1.2 In `db/models.py`: `TgChannelLang`, `en` and `ru`, and `Channel.lang` under the type `tg_channel_lang`. In `db/tg_channels.py`: `label_channels`, the one statement of Decision 3. Verify in `tests/test_tg_channels.py` a test per scenario of "A Channel's Language" (channel-inventory): "Writing in Cyrillic", "Writing in Latin letters", "At the line", "Only the texts are read", "A text with no words", "No text to judge by", "Worked out again" — and that "At the line" and "A text with no words" fail where the half is counted over every stored text rather than those that have text, or where more than half is asked.
- [x] 1.3 Nothing else that writes a channel writes its language: the imports, the resolution and the review in `db/tg_channels.py` name no `lang`. Verify in `tests/test_tg_channels.py` the scenario "A review leaves it": a channel labelled `ru` is accepted, resolved and refreshed, and is `ru` after each.
- [x] 1.4 In `cli.py`: `_row` prints the language after the kind — `en` or `ru`, `-` where none is worked out — as `_yt_row` does, and `--backfill`'s column follows the row as it does today; `_row`'s docstring names the language among what a line holds (`design.md`, Decision 8). Verify in `tests/test_tg_cli.py`, through the command, the scenarios of "Inventory Listing" (channel-inventory) that this change touches: "The language is the last column" — a channel labelled `ru` whose row ends with `ru`, one with no language whose ends with `-` — with each row read whole, as "Listing by status" says: id, username, title, status, kind and language, in that order.

## 2. The Embedding Job Labels The Channels

- [x] 2.1 In `db/embed.py`: `run_embed` runs `label_channels` before its first batch and commits; `embed_video` is untouched. The module's docstring and the `embed` command's say that a run labels the channels first (`design.md`, Decisions 3 and 11). Verify in `tests/test_embed_db.py` a test per scenario of "The Embedding Job Labels The Channels" (text-embeddings): "A channel's texts have arrived", "Nothing to embed", "One video by hand" — and that "A channel's texts have arrived" fails where the call is taken out of `run_embed`.

## 3. The Radar Reads The Label

- [x] 3.1 In `db/yt_radar.py`: `russian_channels` selects the seed channels that are not vacancy feeds and are labelled `ru`; `CYRILLIC` leaves for `db/tg_channels.py`; the docstrings that spoke of the share, here and in `yt/radar.py`, speak of the label (`design.md`, Decision 4). Verify in `tests/test_yt_radar_db.py` the scenarios of "A Video Is Compared With The Russian Telegram Of The Window" (youtube-radar) that this change touches: "A channel writing in another language" and "The label decides, and not the texts of the moment" — the seed's labels saying the opposite of its texts — the second failing where the count is put back; `test_the_russian_share_decides_which_channels_are_compared`, whose behaviour is removed, is rewritten into them in the same commit. In `tests/test_yt_radar_run.py` the three seeds that made a channel Russian by its post — of "A post of the last hours", of "A covered candidate makes no copy" and of "The Russian text beside a summary is never compared" — and the replay's seed in `tests/test_yt_radar_cli.py` carry the label instead.

## 4. The Search Takes The Channels' Language

- [x] 4.1 In `embed/search.py`: `Lang` — `en`, `ru`, `all` — and `search` takes `lang`. After a source's kinds are scored, and after the days' narrowing, the rows outside the language are dropped: Telegram's by the ids of the channels labelled with it, YouTube's by the ids of the videos whose channel is labelled with it, one set for the four kinds; a source's set is read only where that source is searched. With `all` nothing is read and nothing dropped. The module's docstring says what the memory now holds (`design.md`, Decision 5). Verify `tests/test_embed_search.py` passes unchanged, since it is the path with every channel.
- [x] 4.2 In `cli.py`: `search` takes `--lang`, with the help of `design.md`'s Decision 6, and where a language is given and nothing ranks, the line that names the language and the days. The command's docstring says what a language does (`design.md`, Decisions 6 and 11). Verify in `tests/test_embed_cli.py`, through the command with the model faked, a test per scenario of "A Search Takes The Channels' Language" (text-embeddings): "English channels alone", "Russian channels alone", "A video outside the language", "A channel of no language", "One source", "With the days", "Every channel's" — each asserting the link of the text that ranks and the absence of the link of the one that does not — and "Nothing in the language", the exact line `nothing embedded in English` and exit code 0, and "Nothing in the language within the days", `nothing embedded in English between … and …`; and that a value outside the three is refused. The tests of the days' lines pass unchanged.
- [x] 4.3 `make validate` is green with everything above, and the test files that pass `to=` to `migrated_database` pass: a channel loaded by production code now selects a column a database at an older revision has not got.

## 5. The Suite's Radar Block

- [x] 5.1 In `deploy/ansible/e2e.sh`: the radar's block runs `itgraph embed` in a probe pod — the database's label and the radar's own probe's configuration — between its seed and the pass; the second channel's close post is seeded after that run; the comment that said a channel is compared once half its texts are Cyrillic says that the job labels it (`design.md`, Decision 9). Verify the block alone on a kept cluster first, reading how long `itgraph embed` takes there beside the five minutes `probe` waits; after the edit `bash -n`, `head -1` and the executable bit as the script asks; then `make test-e2e` on the operator's word (8.2).

## 6. Documents

- [x] 6.1 `src/itgraph/README.md`: the `search` line of "Text embeddings" takes `[--lang en|ru|all]`; the paragraph after it says that a language narrows what is ranked to the channels labelled with it — by review on YouTube, by their post texts on Telegram; the `embed` line's comment says it labels the channels first; the `tg channels` line's says the language follows the kind (`design.md`, Decision 11). Verify nothing in the repository still says the radar counts a share as it runs — a search for `cyrillic` and for `half` over `docs`, `src`, `deploy` and `openspec/specs` finds the radar's share nowhere outside the labelling — and `make validate` is green.

## 7. Integration

- [x] 7.1 The role is untouched — `git diff --stat` names nothing under `deploy/ansible/itgraph/` — the migration is the only change to the schema, and `make validate` is green with everything above.

## 8. The Operator's

- [x] 8.1 Confirm the one choice made after her reading of the artifacts — where `--backfill`'s column stands beside the language (`design.md`, Decision 8). What else was not in her request she agreed to on 2026-12-21: every channel with stored text is labelled, whatever its status; the radar reads a label up to a day old, and a channel seeded today is in its set from the next night; the suite's radar block runs `itgraph embed` for the first time, and how long it takes there is not known. — The word to commit and apply.
- [x] 8.2 `make test-e2e` — about 45 minutes, once for the change — green.
- [x] 8.3 Tag the release; deploy to the test environment, then to production. The migration labels every channel: about 3 s on the working database.
- [x] 8.4 Through the console: `itgraph search "<query>" --lang en` lists channels labelled `en` alone and `--lang ru` the others, each with `--source` and with `--days`; `itgraph tg channels --status seed` ends each row with a language, `-` for a channel with no stored text; `itgraph yt radar --replay` reports what it did before the release. Verify each is seen.
- [x] 8.5 Bring `README.ru.md` in step, and archive this change.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
