# Design

## Context

See proposal.md — Why. What shapes the approach, read in the code and in the working database on 2026-12-07:

- **What exists.** `YoutubeQueue.render` in `bot/queues.py` reads a video's evidence in one session — `video_evidence` of `db/yt_alerts.py`: the video's payload, its channel's, the newest reading and the scored one — and hands it to `render_youtube` in `bot/render.py`. One function draws the alert sent alone and an entry of a digest. The entries of a daily summary are drawn apart, in three lines, and go without a link preview; an alert goes with one.
- **What an alert is today.** Five lines with no blank between them: «▶️ YouTube · EN», the bold title with the channel and the age, the link, «Данные YouTube на …» with three counts, and «📈 Оценка itgraph на … (рассчитана itgraph, не метрика YouTube): …».
- **Measured.** 156 head alerts in the month the data is kept: 74 sent alone, 82 in a digest. 82 were raised on videos under 48 hours old and 74 past it. A video's first track is read at 48 hours (`youtube_subtitles_first_age_hours`); on 2026-12-07 5,665 seed videos with a track and no summary waited inside the horizon of 29 days, longest first, and the pilot's first day stored 124 summaries. A stored summary is one paragraph of 418 characters at the median and 1,058 at most; the longest video title stored is 100 characters and the longest channel's 50. Of the 3,593 videos of channels labelled `ru` that have a track, 1,168 have an English one, and a summary is made from the English track where one is stored.
- **The site.** `docs/index.html`, `docs/privacy.html` and `docs/terms.html` say that an alert carries the counts with the time they were read, and itgraph's score, labelled as its own and always beside them. None of the three says anything of summaries.
- **The bot's grants.** `itgraph_bot` reads what it renders by grants named one by one, from the revision that created the role (`c5a30b71e8d4`) on. The revision that created `yt_video_summaries` (`94747add27b8`) gave it nothing on that table.

## Goals / Non-Goals

**Goals:**

- A YouTube alert reads as a Telegram alert does, with the video's title bold.
- Where a summary is stored when the message is rendered, the alert quotes it.
- The site, the READMEs and the spec say what an alert holds.
- The bot reads a summary's text and nothing else of its row.

**Non-Goals:**

- A message sent after an alert, with a summary made later.
- A change to the weekly list, the second wind or the entries of a daily summary.
- A summary in the language of the channel rather than of the track it was made from.

## Decisions

### 1. What the operator decided (2026-12-07)

- **The alert reads as a Telegram alert does.** The header, the counts with their time and the sentence framing the score go; the note on folded videos stays.
- **The summary is marked «📝» and set in italics**, with no word naming it, between the video and the link.
- **The video's title stays bold.**
- On my proposals: the headline of views and likes loses «для канала», as Telegram's reads and as the entries of a daily summary already do; the weekly list and the second wind are untouched, and the site's «each with the same content as an alert» is corrected; the summary is read when the message is rendered, not when the alert is raised; a summary made from an English track is shown in the Russian topic all the same; an alert that carried none is answered by nothing when one is made later.

The message, with a summary and with folded videos:

```
💬 Комментарии — 117, обычно около 5 (z 3.8)
<b>A fake video's title</b> — A fake channel · опубликовано 4 ч 08 мин назад

📝 <i>A fake summary of a fake video, as a model wrote it.</i>

https://www.youtube.com/watch?v=fakeVid0001

📶 Вместе с ним выше нормы ещё 2 видео канала — похоже, вырос охват всего канала, а не интерес к этому видео.
```

Without a summary the third and fourth lines are not there; without folded videos the last two are not.

### 2. A quoted summary is bounded at 1,500 characters — **not covered by the requirements**

A message that does not fit is given up line by line from its end (`_fit`), and the end is now the link. The rest of the message is at most about 1,100 units as Telegram counts them — a title of 100 characters and a channel of 50 with every character escaped, the headline, the link and the note — against the 3,800 an entry may take. At 1,500 the message fits whole whatever the model wrote.

The longest summary stored is 1,058 characters, and the pass stores an answer of up to three times the limit of 120 words, which can run past 1,500. Past the bound the summary is cut and ends with «…», as a post's excerpt does.

Rejected: no bound — a long answer would make `_fit` give up the note and then the link.

### 3. The summary is shown as one paragraph — **not covered by the requirements**

Its line breaks are collapsed to spaces, as a post's excerpt's are. The italics then never span lines, and no cut can leave a tag open. A model is asked for connected prose, and every summary stored so far is one line.

### 4. The summary is read by a query of its own, beside the evidence — **not covered by the requirements**

In `YoutubeQueue.render`, in the session that reads the rest: a selection of the summary's `text` by the video's id, giving `None` where no row is. The row that is there is the row quoted — one of another track or model is still a summary of the video until the pass replaces it.

Rejected: through `video_evidence`, which the weekly list and the top-comments follow-up read as well and need no summary; through `stored()` of `db/yt_summaries.py`, which loads the whole row, the vector included, and would fail under the bot's grant.

### 5. The grant is by column — on my proposal, agreed

A revision of its own after `94747add27b8`: `GRANT SELECT (video_id, text) ON yt_video_summaries TO itgraph_bot`, and its downgrade revokes it. A test runs the bot's own selection under the role, on a database the migrations built, and shows every other column refused.

Rejected: the whole table, as the bot's earlier tables were granted — the row carries the summary's vector and its tokens, which the bot has no use for.

### 6. What `render_youtube` stops taking — **not covered by the requirements**

`route`, `counters`, `counted_at`, `scored_at` and `zone` go with the lines that read them, and `summary` comes in their place. `YtEvidence` keeps the newest reading, which the entries of the weekly list show, and a comment alert's count stays that of the reading it was scored on.

### 7. The wording is tested as whole messages — **not covered by the requirements**

An exact string for an alert on views, on likes and on comments, each with a summary and without, in place of the tests of the lines that went. The message is the result, and a test that looks for one line of it does not say what the reader gets.

### 8. What the site will say — the operator's to change

- **Alerts** (`index.html`): «the video's title and channel, a link to it on YouTube, and, where one has been made, a short summary of its subtitles written by a language model».
- **Weekly lists** (`index.html`, `privacy.html`): «each with the video's counts and itgraph's score», where both pages said «each with the same content as an alert».
- **The score** (all three pages): calculated independently by itgraph, not a YouTube metric, and labelled as itgraph's own where it is shown next to the counts YouTube reports.
- **The counts** (`terms.html`): those in itgraph's weekly lists are the counts YouTube reports at the time they were read.

The two dated pages name the day they change.

## Risks / Trade-offs

- [An alert on a video under 48 hours old] → it carries no summary, by the subtitles' first age: 82 of the 156 head alerts of the month read. The alert is complete without one.
- [The summaries pass behind] → of the other 74, few carry one until it catches up. How many do is read after some weeks.
- [A summary in English in the Russian topic] → 1,168 of the 3,593 such videos; shown, by the operator's decision.
- [A model's text taken for the video's own] → «📝» and italics mark it as something else than a description.
- [A summary replaced after the alert was sent] → the message stays as sent, as every message does.
- [The bot on an image without the revision] → its selection is refused, the alert stays outstanding and is sent once the revision is in. Both go in one release.
- [No line names YouTube in an alert] → every alert and every entry of a digest links to youtube.com, and the preview under it is YouTube's card.

## Migration Plan

One revision, a grant alone: nothing is created or changed, nothing is backfilled, and a grant acts on no data, so the restore has nothing to neutralise. The role takes its dump before the upgrade as before. Rollback is the previous image; the revision may stay, since a grant nothing reads harms nothing, or be downgraded with the guard's rules.

## Open Questions

- The privacy policy says nothing of summaries: neither that a video's subtitles are sent to a model provider, nor that summaries are kept beyond YouTube's data and in every dump. Whether that is written in this release or in a change of its own is the operator's (tasks, group 5).
- How many alerts carry a summary in the first weeks: head alerts whose video's summary is older than the alert's delivery, counted on the working database.
