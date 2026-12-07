# Tasks

## 1. The grant

- [x] 1.1 A revision after `94747add27b8` under `db/migrations/versions/`: `GRANT SELECT (video_id, text) ON yt_video_summaries TO itgraph_bot`, its downgrade revoking it; the docstring says why by column (design.md, Decision 5). Verify: `tests/test_alert_summary_role.py`, on a database of its own that the migrations built and a seed sowed — a seed channel, a video, its track, a summary and an alert, the ids patterned — that under `itgraph_bot` the selection of `video_id` and `text` succeeds; `lang`, `track_read_at`, `summarizer_key`, `input_tokens`, `output_tokens`, `summarized_at`, `vec`, `model_key` and `embedded_at` are each refused, and so are an insert, an update and a removal; under `itgraph_reader` the row reads; after a downgrade to `94747add27b8` the role has no privilege on `text`, and after the upgrade it has again.

## 2. The alert's wording and its summary

- [x] 2.1 `db/yt_alerts.py`: the reading of a video's stored summary — its `text` alone, `None` where no row is (design.md, Decision 4). Verify: through 2.3.
- [x] 2.2 `bot/render.py`: `render_youtube` as design.md's message shows it — the headline as a Telegram alert's, the bold title with the channel and the age, the summary after «📝» in italics between the video and the link, the note on folded videos after the link; `SUMMARY_CHARS` at 1,500 and the collapse to one paragraph; without `route`, `counters`, `counted_at`, `scored_at` and `zone`, with `summary`. The docstrings of the function, of `_fit` — whose last line is now the link — of the module and of `render_yt_summary_entry`, which explains a suffix the alert no longer has, say what they now do (design.md, Decisions 2, 3, 6 and 7). Verify: `tests/test_bot_yt.py` — an alert on views, on likes and on comments is each one exact message, with a summary and without; a comment alert states its count; a broadcast's age counts from its start; a title, a channel and a summary holding `<` and `&` come out escaped inside closed tags; the longest message — the longest title and channel, a summary at the bound, a fold note — is within the limit; a summary past the bound is cut with «…» and the link is in the message; a summary of two paragraphs reads as one.
- [x] 2.3 `bot/queues.py`: `YoutubeQueue.render` reads the summary in the session that reads the evidence and passes it on (design.md, Decisions 1 and 4). Verify: `tests/test_bot_yt.py` through `deliver()` — an alert whose video has a stored summary carries it between the video and the link; one stored after the alert was raised and before the bot ran is carried too; a video with no summary gives the alert alone; a summary stored after the alert was sent is followed by no message when the bot runs again; a summary made from an English track is in the alert a `ru` channel's video sends to the Russian topic; the entries of a digest each carry their own link and their own summary; the entry of a daily summary stays three lines for a video with a summary; the note on folded videos follows the link.
- [x] 2.4 The tests of the lines that went go with them, in the same commit: in `tests/test_bot_yt.py` the wording block's five — the source named, the counts dated, an older moment's date, a counter not reported, no reading — and `test_the_counts_shown_are_the_newest_stored`, and the counts of «▶️ YouTube» in the two digest tests; in `tests/test_yt_scoring.py` the assertion on «рассчитана itgraph». Verify: no test names a line the message no longer has, and `make test` is green.

## 3. Documents and the delta

- [x] 3.1 The site's three pages, `docs/index.html`, `docs/privacy.html` and `docs/terms.html`, as design.md's Decision 8 lists them, and the dates at the top of the two dated pages. Verify: a read of each sentence; no page says an alert carries counts.
- [x] 3.2 `src/itgraph/README.md` and `src/itgraph/README.ru.md`: the sentence on what the bot reads names a video's stored summary; the part on alerts says an alert quotes a stored summary where there is one; the weekly list's «Message» no longer says an entry shows what the site specifies for alerts. `docs/PLAN.md`'s sentence on what an alert's message holds. Verify: a read of each.
- [x] 3.3 The delta of this change. Verify: `openspec validate trim-youtube-alerts-and-add-summaries --strict`.

## 4. Integration

- [x] 4.1 `make validate` green on the final code. Verify: its output, read whole.

## 5. Operator steps

- [x] 5.1 **(operator)** A release tag; the pin moved and deployed in the test environment first, then in production — the revision and the image in one release.
- [x] 5.2 **(operator)** Whether the privacy policy's silence on summaries — the model provider a video's subtitles are sent to, and that summaries are kept in every dump — is written in this release or in a change of its own.
- [x] 5.3 **(operator)** After some weeks, how many alerts carried a summary, and in which language.

## Workflow follow-up

- Archive the change after the release is deployed and the first alerts with a summary have been read.
