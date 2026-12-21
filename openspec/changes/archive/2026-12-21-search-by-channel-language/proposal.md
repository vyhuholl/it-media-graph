# Proposal

## Why

`itgraph search` ranks every text ever embedded, and a query cannot be asked about one language's content alone: what the English channels said about a release is ranked together with what the Russian ones did, and the lines printed are whichever are closest by meaning. The channels' languages are known — YouTube's are labelled by review, and Telegram's have been worked out for the topic radar since 2026-12-16 — but a search reads neither. On the working database on 2026-12-21, under the configured model: 55,373 videos of `en` channels and 17,025 of `ru` channels, 237,314 embedded posts of channels writing in Cyrillic and 21,816 of the others.

## What Changes

- **`itgraph search` takes the language of the channels to look in**: `--lang <en|ru|all>`, `all` by default. Given a language it ranks only the texts of the channels of that language; given `all` or nothing, every text, as now. It goes with `--source` and with the days.
- **YouTube is read by its channels' label, not by a track's language.** A video is ranked where its channel's `yt_channels.lang` is the language; a channel labelled `other`, or none, is left out under either. A track's language is not the video's: of the 17,025 videos of `ru` channels, 2,931 have an English track, and 35 videos of `en` channels have a Russian one. A video is still found by whichever of its four vectors ranks highest — a Russian query finds an English channel's video and the other way round.
- **Telegram's channels are labelled by their texts.** `tg_channels` gains `lang` — `en` or `ru`, none where a channel holds no stored text — by the rule the topic radar has used on the fly: `ru` where at least half of the stored texts that have text hold a Cyrillic letter, `en` where fewer do. Post texts alone: never a channel's title or description.
- **The label is stored, and written in two places.** The migration that adds the column labels every channel; and `itgraph embed`, before it embeds anything, labels every channel again — one statement over the raw layer, about 2.5 s on the working database.
- **The topic radar reads the label** instead of counting each channel's Cyrillic share on a run that judges. The set it compares against is the same, by the same rule.
- **The inventory's listing shows it.** `itgraph tg channels` prints each channel's language as the last column of its row, `-` where none is worked out — as `itgraph yt channels` does.
- **Not in this change:** a language set by hand for a Telegram channel — the column is derived, and the next run writes over it; a search in the bot.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `channel-inventory`: a channel record carries its language, worked out from its stored texts by one rule, and written by nothing else; the inventory's listing shows it.
- `text-embeddings`: the search takes the channels' language and ranks only within it; the embedding job labels the channels at the start of each run.
- `youtube-radar`: the comparison set is the seed channels that are not vacancy feeds and are labelled `ru`, read from the record.

## Impact

- **Schema**: one migration — the enum type `tg_channel_lang`, the column `tg_channels.lang`, labelled for every channel in the upgrade. The reader and the bot select the table whole, so neither's grant changes.
- **Code**: `db/models.py` (`TgChannelLang`, `Channel.lang`); `db/tg_channels.py` (the labelling statement, in the inventory's one home for writes to the table); `db/embed.py` (`run_embed` labels first); `db/yt_radar.py` (`russian_channels` reads the label); `embed/search.py` (the narrowing by language); `cli.py` (`search`'s `--lang` and the line for a language with nothing in it; the `tg channels` row ends with the language).
- **Tests**: `tests/test_tg_channels.py`, `tests/test_tg_cli.py`, `tests/test_embed_db.py` and `tests/test_embed_cli.py` — each scenario at its widest seam; `tests/test_yt_radar_db.py` and `tests/test_yt_radar_run.py` — their seeds carry the label; a migration test of the type, the column and the backfill.
- **Deploy**: `deploy/ansible/e2e.sh` — the radar's block runs `itgraph embed` before the pass, as the nightly job would have. The role changes in nothing: no setting, input, secret, outbound label or workload.
- **Documents**: `src/itgraph/README.md` (the `search` line, the `embed` paragraph, the `tg channels` line); the docstrings of `search`, `embed`, `embed/search.py` and `db/embed.py`.

## Assumptions

Her request of 2026-12-21 fixed: `--lang <en|ru|all>`, `all` by default; YouTube read by `yt_channels.lang`, `other` left out; Telegram read by the Cyrillic rule over post texts alone, as the topic radar used it; a video ranked by all of its vectors, the accuracy of the search coming before the language of what it lists; the label a column of `tg_channels`, with the radar rewritten to read it, in this change. Decided in the explore before this change, on 2026-12-21: the migration labels every channel once, and `itgraph embed` relabels every channel at the start of each run; the radar only reads. Decided on reading the artifacts, the same day: `itgraph tg channels` shows the language, as its last column.

**Not in her request, and agreed on reading the artifacts, the same day:** that every channel with stored text is labelled, whatever its status; what the command says where a language holds nothing; the names — `tg_channel_lang`, `TgChannelLang`, the search's `Lang`. **Still for her to confirm,** made after that reading: where `--backfill`'s column stands beside the language. Each is chosen in `design.md`.
