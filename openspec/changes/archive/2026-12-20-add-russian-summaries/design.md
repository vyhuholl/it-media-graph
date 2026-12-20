# Design

## Context

See `proposal.md` for why. What shapes the implementation:

- **What the summaries pass is today.** `yt/summaries.py` holds the instruction's wording and reads an answer; `yt/summaries_pass.py` asks for one video at a time and writes each before the next, through `store_summary` in `db/yt_summaries.py`. A summary is one row a video (`yt_video_summaries`), named by its track and the model that wrote it: the text is `text`, the embedding job makes the summary's vector from it, and the upsert replaces the row whole and clears the vector with it.
- **What reads a stored summary.** The embedding job and `itgraph search` (`text` and its vector), the radar's comparison (`stored_summary_vectors`), the replay (`stored_summary_texts`), and the bot's renderer through `summary_text` in `db/yt_alerts.py` — the bot's grant on the table is by column: `video_id`, `text`, and `summarized_at` since `c7d38e697506`.
- **What is measured on the data** (production, aggregates, 2026-12-20): 12,674 summaries, 10,854 of them from English tracks. A request averages 12,060 input and 84 output tokens, and the longest answer is 458 tokens against a `max_tokens` of 480. Of 3,416 summaries of `ru`-channel videos 1,605 are English, since a video is summarized from its English track wherever one is stored. Of 101 first alerts of long English videos over 30 days, 18 had the summary stored before the alert, and every alert came within eight days of its video's publication. The pass summarizes 600–1,400 videos a day, and 1–4 runs a day end failed on the provider's 500.
- **The language gap, measured.** The best cosine of a video's blend (0.7 summary + 0.3 title) against the Russian comparison set's posts published 60–90 days before the video, which cannot be coverage of it: an English channel's video with an English summary, n 4,475, median 0.856, 15 % with a post at 0.87 or more; a Russian channel's video with an English summary, n 853, median 0.873, 60 %; a Russian channel's video with a Russian summary, n 205, median 0.896, 94 % and 40 % at 0.90. A Russian text compared with Russian posts puts what is unrelated above the radar's threshold, which is why the radar keeps its English basis.
- **Alembic head** is `5b3fa6fcead1`; production was at it when this change was written.

## Goals / Non-Goals

**Goals:**

- A reader of the radar's messages and of the Russian topic is shown a Russian text wherever the video's summary was written after this change, and the English summary stays what it was.
- Nothing changes for the provider: one request a video, the same askings-again, ceilings and halts. The rules of refusal are the English text's alone.
- A Russian text that is missing, unusable or stale cannot make a message wrong or a video refused: it is quoted where it is stored, and only then.

**Non-Goals:**

- A vector of the Russian text, a search over it, a Russian basis for the radar's comparison.
- A Russian text for the summaries stored before this change.
- Which track a video is summarized from, and what a video with two tracks is summarized by.

## Decisions

### 1. What the operator decided

Taken in explore, 2026-12-20:

1. **One request writes both texts**, not a second request translating the stored English summary.
2. **No Russian text is made for the summaries stored before this change.**
3. **Where no Russian text is stored, a message quotes the English summary.**
4. **An unusable Russian text is left out and never refuses the video**; the English text keeps today's rules.
5. **The Russian topic of the alert chat quotes the Russian text too**, beside the radar.
6. **The radar's comparison stays on the English summary.** A vector of the Russian text and a search over it are a second change.

### 2. Schema: one revision after `5b3fa6fcead1` — **not covered by the requirements**

```
yt_video_summaries
  text_ru   text  NULL   -- beside an English summary: the same in Russian; NULL for a Russian track's
```

- **A column of the summary's row, not a table of its own.** One request writes both texts and one write replaces both; the summary's keys — its track and its model — name the two alike. Nothing else moves: no vector, no model key and no moment of its own, because the text is shown and is not embedded.
- **The grant.** The bot's grant on the table is by column, so the revision grants `SELECT (text_ru)` to `itgraph_bot`; the reader reads the column by the default privilege, as every table's; the exporter has nothing on the table. The downgrade drops the column, and its grant with it.
- **No backfill, and no revision of the summarizer's name.** A video is summarized again only when its track or the configured model changes, and the operator decided not to ask again for the stock. A new summarizer key would summarize all 12,674 videos again, each with its whole track as input.

### 3. The request: two texts and a divider — **not covered by the requirements**

- For an English track the instruction asks for the English summary, then «a line holding only `---`», then the Russian text, naming things as the English text names them. For a Russian track it is today's instruction, unchanged.
- **`max_tokens` doubles for an English track** — 960 at the default 120 words. Today's 480 is nearly reached by the longest answer, 458 tokens, and an answer cut off by its limit refuses the video.
- **Why a divider and not JSON.** JSON mode is a switch of the provider's that this pass has never been shown; an answer meant as JSON and not read as one would be stored as prose. A divider asks nothing of the provider but the instruction, and an answer without one is exactly today's answer.
- **Why not a second request translating the English summary.** It is the operator's decision, with the cost stated: it would make two requests of every video against a provider that already ends 1–4 runs a day with a 500 and most days one with a 429, and it would open a moment in which the radar judges and the bot renders a summary whose Russian text is not yet written.

### 4. How an answer is split — **not covered by the requirements**

The answer is cut at its divider lines and the empty pieces are dropped:

- **one piece** — the English summary alone, as every answer was read before this change;
- **two** — the English summary and the Russian text;
- **three or more** — the first is the English summary and no Russian text is stored: a model that used the divider as a rule inside a text gives the pass an answer it cannot part, and the English side is never made to pay for it.

The English text is judged by today's rules — empty, cut off by the answer's limit, or over three times the word limit refuses the video. A Russian text over three times the limit is not stored, and nothing else is marked.

- **Why the Russian text cannot refuse.** A refusal would cost the video the summary its English text is: the radar would judge it by its title and an alert would go without a summary, for a text that nobody is shown unless it is stored.
- **A summary made again replaces the row whole**, `text_ru` in the same upsert `set_` as `text`. A Russian text left beside a new English summary would describe the track that was replaced.

### 5. The pass stores and counts

`Answer` gains `text_ru`; `_summarize` hands it to `store_summary`. `RunSummary` counts the videos it stored from an English track without a Russian text, and the run's line says so where there are any — `; 2 in english only`. That count is what makes a wording the model stops following visible in every hourly run's line, with no read-back asked for; a summary made from a Russian track is not counted.

### 6. What a message quotes

`summary_text` takes `russian`: with it, the Russian text where one is stored and the English summary otherwise. `YoutubeQueue.render` asks for it by the destination's route for the Russian topic, and by a named argument for a radar message, a subscriber's destination having no route. The edit that writes a summary into a sent message renders the alert as it was delivered, through the same method, so the Russian topic's message is made to carry the Russian text. The English topic's render changes nothing, and neither does `render_youtube`: a Russian text is cut by the bound an English summary is.

### 7. The read-back

`itgraph yt summarize <id>` prints the summary and, where one is stored, the Russian text on the line after it, after «In Russian: ».

### 8. Tests and the e2e

- **The role.** A test on a database the migrations built: under `itgraph_bot` the queue's own statements quote the Russian text, `has_column_privilege` says the column is the bot's, and the reader still selects the whole row — the pattern of `test_alert_summary_added_role.py`. The suite's other tests run as the owner, so a missing column grant shows only here.
- **The e2e.** The radar's block stores a summary with a Russian text beside the passed video and finds the Russian text, and not the English, in the subscriber's message: the one place the bot runs under its real grant.

### 9. The documents

`src/itgraph/README.md` (Summaries), `deploy/runbook.md` (Summaries, and what the radar's and the Russian topic's messages quote), and the purpose of `youtube-summaries`, which says a summary is in the language of its track.

## Risks / Trade-offs

- [The model writes both texts and no divider] → The answer is stored as the English summary alone, as the operator decided, and the run's line counts the video as stored in English alone. The pilot reads the first answers; a follow-up can refuse such an answer where it is largely not English (Open Questions).
- [Summaries stored before this change have no Russian text] → They are quoted in English. Every alert of the last 30 days came within eight days of its video's publication, so the radar meets none of them after about eight days; in those 30 days it was 18 of 101 whose summary was stored before the alert.
- [A Russian channel's video is summarized from its auto-translated English track, so its Russian text is made from a translation] → The operator decided the Russian topic quotes it; which track a video is summarized from is not this change's to move.
- [A longer answer costs time and tokens] → About 150 output tokens more on 12,000 input, under one per cent; a request's time is the reading of the track. `max_tokens` is doubled for an English track so that no answer is cut off by the old bound.
- [The Russian text is never embedded, so the radar's verdict and the search do not see it] → By the operator's decision and the measurement above: the same-language comparison puts unrelated posts at the radar's threshold. A vector of the text is the second change's, to be measured on its own.

## Migration Plan

1. One revision, verified up and down on a scratch `_test` database, with `alembic check` against the models and the role test on a migrated database.
2. A deploy is the operator's, the test environment first. The first summaries run after it asks with the new instruction; the role's inputs, templates and schedules are unchanged.
3. **The pilot.** The operator reads several fresh summaries with `itgraph yt summarize <id>` from a console — reading needs no variant — and finds the Russian text there and reading well. A wording the model follows poorly is a correction to the instruction and a release; the videos stored meanwhile keep an English summary alone and are quoted in English.
4. **Rollback.** The previous image reads `text` as it did; the column stays and harms nothing. The revision's downgrade drops it, and with it every Russian text stored.

## Open Questions

- **An answer with both texts and no divider.** Today it is stored as the English summary alone, as the operator decided, and counted in the run's line as stored in English alone. If the pilot meets such answers, the follow-up is a refusal for an undivided answer that is largely not English — a scenario of its own, to be asked for then, and not a guess made now.
- **The wording of the instruction and of the divider** is what the pilot calibrates.
