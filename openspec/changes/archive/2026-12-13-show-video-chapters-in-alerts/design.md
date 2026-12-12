# Design

## Context

See `proposal.md` for why. What shapes the how — read on 2026-12-13 unless dated:

- **Where the description is.** The poll loop's request (`LOOP` in `yt/videos.py`) asks for `snippet.description` with the rest of the video, and the answer overwrites `yt_raw_videos.payload`; a past upload's late reading asks for its counts alone and touches no payload. `itgraph_bot` reads the column already: `video_evidence` selects the payload of the alert's video on the bot's own path.
- **How an alert is drawn.** `YoutubeQueue.render` reads, in one session, the video's evidence, the count of the videos folded into the alert and the video's stored summary, and hands them to `render_youtube` (`bot/render.py`): the signal, the video, the summary where one is stored, the link, the fold note where there is one. `_deliver_due` sends an alert alone; `_maybe_digest` packs the held ones through `digest_parts`; `_write_summaries_in` draws an alert again at the moment of its delivery to write a summary into the message that carried it. `message_parts` is the one place a message of several entries is packed: both platforms' digests, the daily summaries, the weekly lists, the second wind.
- **What YouTube says of chapters** ([YouTube Help](https://support.google.com/youtube/answer/9884579)): "Make sure that the first timestamp you list starts with 00:00." "Your video should have at least three timestamps listed in ascending order." "The minimum length for video chapters is 10 seconds." A list in the description overrides the chapters YouTube makes itself. The Data API has no field for chapters: its reference says only that chapters are created "by including formatted timestamps" in the description.
- **Measured**, on the working database (aggregates). Of 176 alerted videos 57 list chapters: a median of 11 lines and 409 characters, a 90th percentile of 29 lines and 971 characters, at most 61 lines and about 3,000; 52 of the 57 fit thirty lines and 48 fit twenty. Of 833 chapter lines 622 give the title after a space, 158 after `-`, 26 after `–` or `—`; 12 open with a bracket; none holds two timestamps. The timestamps are `MM:SS` in 41 lists, `H:MM:SS` in 9, both in 7. Six lists start past `0:00`; two do not ascend; one runs past its video's length. Among all 13,807 videos with three timestamps or more at the head of lines, 98 per cent hold them in one run, 1.7 per cent hold no run of three, 1.3 per cent hold a list and other timestamps elsewhere, and 4.5 per cent of those with a run start past `0:00`. A digest in the base holds one to three alerts.
- **What Telegram says of a message.** Documented: 4,096 UTF-16 units of text. Not documented, reported by bot developers ([Stack Overflow, 2021-08-13](https://stackoverflow.com/questions/68768069/telegram-error-badrequest-entities-too-long-error-when-trying-to-send-long-ma)): a hundred entities are taken and the rest dropped; `Entities_too_long` came at 9,500 characters of a message with its markup. Neither the Bot API server's `Client.cpp` nor TDLib's `fix_formatted_text` checks the count — it is the server's, and the e2e's stand-in for the Bot API enforces none of it.
- **A client's timecode.** TDLib finds `M:SS` and `H:MM:SS` in a text by itself (`find_media_timestamps`, `td/telegram/MessageEntity.cpp`) and makes each a media timestamp; no entity is sent for it. What a client then opens is the client's. Telegram Desktop's lack of it was reported in 2021 and marked fixed in January 2022 ([#7809](https://bugs.telegram.org/c/7809)). What it opens in a message linking two videos was not read in a client's source and not tried on a device.

## Goals / Non-Goals

**Goals:**

- The list is in the message an alert first sends, and in each entry of a digest, with nothing collected, stored or scheduled for it.
- A timestamp opens the video of its entry at its moment, in every client.
- No message comes near a limit of Telegram's that is not documented.

**Non-Goals:**

- Deciding as YouTube does whether a list is chapters.
- Chapters of a video whose author listed none.
- A message already sent gaining a list.
- Anything in the scoring pass, the daily summary's entries, the weekly lists or the top comments.

## Decisions

### 1. What the operator decided (2026-12-13)

Taken in the explore before this change, on «Всё подходит»:

1. **A list is carried whatever its first timestamp.** YouTube takes a list as chapters only from `0:00`; six of the 57 on alerted videos start later, and a tenth of the lists would be lost to that rule.
2. **Each timestamp is a link the bot sends,** not a timecode left for a client to find.
3. **The list follows the link and precedes the note on folded alerts;** it is in an alert sent alone and in each entry of a digest, and in no entry of a daily summary.
4. **Thirty lines, a thousand characters and a title of eighty.**
5. **At most sixty to a message.**

Her request fixed the rest: the list is ready when the alert is first sent, with no new Job and no edit of a message, and comes out of the description.

### 2. The description is the list, read where the message is rendered

`chapters_of(payload)` in `derive/yt_videos.py` — pure, a mapping in and small dataclasses out, as `facts_of` and `counters_of` are. `YtEvidence` carries what it returns, filled in `video_evidence` from the payload that function already selects; `YoutubeQueue.render` hands it to `render_youtube`. No query is added.

*Why not a table of chapters:* what YouTube returned lives only in `yt_raw_*`, and references are derived on read; a chapter list is one more reading of the payload, and every reading is re-runnable from the raw layer. *Why not the site:* the chapters YouTube itself made, and the ones it accepted, are in the page's player response; reading it is a site read — paced, bounded and halting on a bot check, and a Job — for a third of alerted videos that already carry their list in a field that is stored. A reader of the site is a change of its own, if the first weeks miss YouTube's own chapters. *Why not a client's timecode:* a client finds `M:SS` in the text of a message that links a video, so plain timestamps would cost no entity and need no link; but each client decides what one opens, and a digest's message links as many videos as it has entries. A link the bot sends opens the video of its entry at its moment everywhere.

### 3. What a line must open with, and what the list is — **not covered by the requirements**

A **chapter line** opens, after its leading spaces, with a timestamp — `M:SS`, `MM:SS` or `H:MM:SS`, the seconds under sixty — bare or in `[`…`]` or `(`…`)`. What follows is the title: the whitespace after the timestamp, then an optional `-`, `–` or `—`, then the rest with its whitespace collapsed. Nothing after the timestamp is a chapter without a title.

The **list** is the longest run of consecutive chapter lines, of at least three; where two runs are as long, the one that comes first. The chapters are carried in the description's order, not sorted, and none is dropped for the video's length: two lists of 57 do not ascend and one runs long, and a reader is better told what the author wrote.

*Why a run:* YouTube asks for at least three timestamps in ascending order and reads them where the author wrote them, in the description. Of all videos with three at the head of lines, 98 per cent hold them consecutively, 1.7 per cent hold no run of three, and 1.3 per cent hold a list and other timestamps elsewhere — a time inside a line, which a rule of "every line" would carry as a chapter. *Why not `0:00` and ten seconds:* the operator's first decision; a chapter shorter than ten seconds is the author's to write. *Why the timestamp as written:* `0:00` and `00:00` are the author's choice and the reader's cue; the link carries the seconds.

### 4. The message — the list after the link

```
👁 Просмотры — заметно выше обычного (z 4.2)
<b>Название видео</b> — Канал · опубликовано 5 ч 00 мин назад

📝 <i>Саммари…</i>

https://www.youtube.com/watch?v=<id>

🕐 Таймкоды
<a href="https://www.youtube.com/watch?v=<id>&amp;t=0">00:00</a> Вступление
<a href="https://www.youtube.com/watch?v=<id>&amp;t=376">06:16</a> Гость выпуска
…и ещё 12 таймкодов

📶 Вместе с ним выше нормы ещё 2 видео канала — …
```

One line a chapter: the timestamp, a link to `watch?v=<id>&t=<seconds>`, a space, the title escaped as a title is. The list's heading is «🕐 Таймкоды», as the operator's example had it; a line without a title is its timestamp alone.

*Why after the link:* three things hold there whatever the list holds. The link is the first address of the text, so the preview is the video's — a digest's is the first entry's, as now. `_fit` drops a too-long message's lines from its end, and the link keeps its place out of a cut's reach (Decision 5). And the operator's example had it so. *Why before the fold note:* the list is about the video, the note about the alert; the note is the message's last line, as it is now. *Why a heading and a last line that count:* a reader is told what the lines are, and told when they are not all.

### 5. The cut — thirty lines, a thousand characters, a title of eighty — the numbers the operator's; how the thousand is counted and what yields, decided by her at apply on 2026-12-13

The list is cut at `CHAPTER_LINES` thirty and at `CHAPTER_CHARS` a thousand, the heading and the last line counted in; a title is cut at `CHAPTER_TITLE` eighty with «…». What goes is the end of the list. The last line of a cut list is «…и ещё N таймкод», declined as Russian declines it.

**A thousand is counted as the reader sees the list** — its timestamps and its titles, without the links' markup. And **the list yields to the room the message has.** An alert is held under `ENTRY_LIMIT` with the markup counted in, as every message is, and a timestamp's link is about 70 units of markup a line, 120 with a title of ordinary length. So the list is cut further, from its end, to what fits beside the rest of the message, and its last line counts those chapters too. The fold note stays the message's last line.

*Why counted as the reader sees it:* the numbers were measured on the descriptions, where a line is a timestamp and a title. Counted with the markup, a line would be at least 70 units, thirteen bare timestamps would fill the thousand, "thirty" could never be reached, and the median list — eleven lines — would be cut. *Why the list yields and not the summary:* this design first counted a list at 1,002 units of a message, which forgot the markup. With it a list is up to about 3,000, and beside a summary at its bound and a fold note the alert would pass `ENTRY_LIMIT` and be given up from its end by `_fit` — the fold note and the list's last line first. A list has a last line that says what it left out; a summary cut has «…». The operator chose it at apply on 2026-12-13, over the summary's yielding and over counting the list with the markup. *What it costs:* the room cuts only beside a long summary. With one at `SUMMARY_CHARS` and a fold note, about twenty lines stay where the titles are of ordinary length, fifteen where they are long and the video's line at its longest, twenty-six where the titles are bare; with no summary the thousand is what cuts, never the room. The measure errs long: Telegram counts a message after its entities are parsed, and would have taken the whole list. *Why both bounds:* thirty lines alone let thirty titles of eighty take about 2,800 units; a thousand alone let a list of sixty short chapters go on for a page. Together they carry about nine lists in ten whole. *Why the link is never cut:* the list leaves the rest of the message at most about 60 units of signal, 340 of video and channel, 1,510 of summary, 45 of link and 132 of fold note, and takes only what is left under `ENTRY_LIMIT`. `SUMMARY_CHARS`' comment, which said the rest of a message is about 1,100 at most, comes to name the list and say that the list is what gives way.

### 6. Sixty entities to a message, counted where parts are packed — the number the operator's, what is counted **not covered by the requirements**

`message_parts` starts a new part when the next entry would take the part past `ENTITIES_PER_MESSAGE`, sixty. An entry's entities are counted from its text: each bold and each italic span, each link the bot writes, and each bare address, which Telegram makes a link of by itself. An alert alone does not pass through `message_parts`, and needs no budget of its own: thirty timestamps, a bold, an italic and a link are 33.

*Why entities and not the timestamps alone:* the operator was offered a bound on links, and a count of timestamps bounds nothing. Every entry brings its own link and its bold: a digest's entry is at least about 130 units, so a message of 4,096 holds thirty of them — sixty entities of their own before a single timestamp, a bold and a link each — and sixty timestamps on top: a hundred and twenty. What a bound has to hold is the sum. *Why sixty:* under the reported hundred with forty to spare — which is also the room for what Telegram finds by itself in a title or a summary, a hashtag or an address, that no count of ours sees — and at about fifty characters a link, a part's markup comes to about 7,100 with its text, under the 9,500 reported. *Why `message_parts`:* the one place every message of several entries is packed, so the rule is stated once and binds both platforms' digests, the daily summaries, the weekly lists and the second wind alike; only an alert with chapters comes near it.

*What reaches it* — measured at apply, with the markup as `units` counts it: a part of entries such as the base holds stays under sixty by its length alone. An entry with a title, a channel and an age is about 170 units, so the 4,096 take twenty-three of them, forty-six entities; two alerts of thirty timestamps are about 6,200 units, and the length divides them. The bound binds where thirty-one entries under about 126 units fit one message — a one-letter title, no stored channel, no publication time. The operator kept it on 2026-12-13, as decided, and its proof is a test of that case; the scenario "Two long lists in one digest" arrives as two parts by the length.

### 7. A message redrawn for a summary carries the list — **not covered by the requirements**

`_write_summaries_in` draws the alert again as `YoutubeQueue.render` returns it at the moment of delivery — with the description as it is stored then. A list that was there when the message went is drawn as it was; one added since is drawn too, beside the summary; one the author took away since is gone. The spec's "beside the summary's lines the message reads as it was sent" already yields to a fold recorded since, and a list is read the same way. The alternative — storing what a message carried to draw the rest from it — is what "An Alert Copies Nothing Of What It Shows" refuses.

### 8. What stays

- The collectors: nothing is asked of YouTube that is not asked now. The privacy page's four parts are the same four.
- The scoring pass and the alert's row: a list is not stored, and `yt_alerts` has no column more.
- The schema, the bot's grants and the restore: no revision, and `neutralise.sql` and `readback.sql` change in nothing.
- The daily summary's entries, the weekly lists' and the second wind's: their renderers take no list. The top comments are not an alert.
- Telegram's alerts: a post has no chapters.
- `_deliver_due`, `_maybe_digest` and the bot's line: the list is a renderer's and a packer's matter.

### 9. What the documents say

`src/itgraph/README.md`, under Alerts and bot: one sentence — an alert carries the chapter list of its video's description after its link, each timestamp a link to its moment, cut at thirty lines or a thousand characters, and no message of the bot's carries more than sixty entities. The docstrings of `derive/yt_videos.py` (a fourth reading of a payload), `db/yt_alerts.py`, `bot/render.py` (`_fit`, `SUMMARY_CHARS`, `message_parts`) and `bot/queues.py`. `AGENTS.md` needs nothing: the list is derived on read, as its invariants say.

## Risks / Trade-offs

- **[YouTube's own chapters are not reached]** → a video with chapters YouTube made and no list in the description carries none. The reader of the site is a change of its own; the operator's task reads the first weeks for how missed they are.
- **[A list added after the message was sent]** → the message does not gain it, unless it is redrawn for a summary. How often an author adds one late was not measured: the payloads are replaced and keep no history.
- **[Times that are not chapters]** → a run of three lines must open with a timestamp; a schedule in a stream's description can. The heading names the lines «Таймкоды» and the author wrote them; the risk is a wrong label, not a wrong link.
- **[A digest grows]** → an entry is up to about a thousand units longer as the reader sees it, about 3,000 with the links' markup; a part is split by length and by entities, and says «Продолжение», as now.
- **[Telegram's limits are reported, not documented]** → sixty is under the reported hundred with room, and an alert alone at 33. A message Telegram refuses counts failed attempts and is tried again, as any part is; the operator's task reads the bot's line for one that never goes.
- **[A timestamp reads as a link]** → link-coloured, not the timecode a client draws; and it opens the video of its entry at its moment in every client, which a client's own timecode is not promised to.
- **[The end of a long list is hidden]** → the last line says how many are left out, and the description has them all.

## Migration Plan

1. Deploy to the test environment first, then to production: the image and nothing else.
2. Read it working: an alert about a video that lists chapters carries «🕐 Таймкоды» after its link. On a real device a timestamp opens the video at its moment, and the preview is still the video's. A digest of two long lists arrives as two messages. The bot's line counts no part failing.
3. Rollback: the previous tag. Nothing is stored, and nothing reaches back.
4. Alerts sent before the release are not touched. One is drawn again only for a summary, and then carries the list its description has at that moment.

## Open Questions

- How missed are YouTube's own chapters where the author listed none? Read in the first weeks against what the video's page shows; a reader of the site is a change of its own if they are.
- Does sixty to a message split digests that would better go whole? Read in the same weeks from the parts sent.

## The Operator's Decisions

Taken on 2026-12-13, in the explore before this change, on «Всё подходит»:

1. **A list is carried whatever its first timestamp.**
2. **Each timestamp is a link the bot sends**, not a timecode a client finds.
3. **The list follows the link, before the note on folded alerts.** In an alert sent alone and in each entry of a digest; in no entry of a daily summary, no weekly list and no second wind.
4. **Thirty lines, a thousand characters, a title of eighty.**
5. **At most sixty to a message.**

Her request fixed the rest: the list is ready in the message an alert first sends, with no new Job and no edit of a message; and it comes out of the description.

Taken on 2026-12-13, at apply, on two questions the design had left open — the first found while implementing, the thousand having been counted as if a link's markup took no room (Decisions 5 and 6):

6. **A thousand is counted as the reader sees the list,** without the links' markup, and the list yields to the room the message has — not the summary.
7. **The bound of sixty is proven by a test** of thirty-one short entries, which the length alone would keep in one message. The e2e's digest is divided by the length, and its block claims nothing about the bound.

## Not Covered By The Requirements

Made while designing, and while applying; each is for the operator to confirm:

- A chapter line opens with `M:SS`, `MM:SS` or `H:MM:SS`, bare or bracketed, after its leading spaces; the title follows a space and an optional `-`, `–` or `—`. A dash written straight after the timestamp, `0:00-Intro`, separates too; a title written straight after it, `0:00Intro`, makes no chapter line.
- The list is the longest run of consecutive chapter lines, of at least three; ties go to the first.
- The chapters are carried in the description's order, whatever the video's length; a line that is a timestamp alone is a chapter without a title; the timestamp is shown as written, without its bracket.
- What is cut is the end of the list; the last line is «…и ещё N таймкод», declined; the heading and the last line are counted in the thousand.
- The list is cut to the room the message has under `ENTRY_LIMIT`, after its own two bounds, and only where the rest of the message is long (Decision 5).
- The bound on a message counts bold, italics, written links and bare addresses alike, not the timestamps alone; it is applied in `message_parts`, and a part's header is counted with its entries; the forty left are Telegram's own findings'.
- A message redrawn for a summary carries the chapters listed since it was sent, and loses those taken away.
- The names: `chapters_of`, `Chapter`, `YtEvidence.chapters`, `CHAPTER_LINES`, `CHAPTER_CHARS`, `CHAPTER_TITLE`, `ENTITIES_PER_MESSAGE`.
- The weekly lists' entries and the second wind's carry no list, as their requirements list what an entry shows.
