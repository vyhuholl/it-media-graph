# Design

## Context

See proposal.md — Why. What shapes the approach, read in the code, on the working database and at the source on 2026-12-07:

- **Two workloads, and one token.** The summaries pass is an hourly Job of its own, with the summaries provider's key and no Telegram credential; the bot's token is wired into the `bot` workload alone. The bot polls every `alert_poll_seconds` (60), and its pass already ends with an edit of a sent message: `_put_top_comments_buttons` in `bot/app.py`, after the direct sends and the digest, puts the top-comments button under an alert's message through `Sender.edit_keyboard`.
- **What an alert's message is made of.** `YoutubeQueue.render` reads a claimed alert's shape — `YtPendingAlert`: id, kind, video, reading, band, score, expectation, moment raised — then the video's evidence and its stored summary in one session, and hands them to `render_youtube`. `now` feeds one thing there: the video's age. `delivered_between` already returns delivered alerts in that shape.
- **How a summary is stored.** `store_summary` writes one row a video, over what it holds, with `summarized_at` — the moment of this summary, replaced when the video is summarized again because its track was replaced, its English track arrived or another model was configured.
- **Measured** (aggregates). One of 157 delivered alerts carried its summary at sending. About four YouTube alerts a day are sent on their own and 1.6 go by digest; of 44 delivered in the 8 days to 2026-12-07, 13 were a digest's. Three alerts were due an edit that day, their messages 4 to 20 days old; at least twenty more become due as the pass reaches their videos. Of 251 stored summaries none held a link or a line break; the longest is 1,058 characters, against `SUMMARY_CHARS`' 1,500.
- **The source**, read the same day — core.telegram.org, tdlib/telegram-bot-api `5df614c9` and tdlib/td `d18edaa2`:
  - `editMessageText` documents its 48-hour limit for business messages not sent by the bot; none for a bot's own message.
  - With no `reply_markup` argument the Bot API server passes a null keyboard and the request leaves the field out: the keyboard already under the message is not touched.
  - With neither `link_preview_options` nor the legacy flag, `process_input_message_text` leaves the URL empty outside secret chats and `get_input_media_web_page` returns nothing: the request asks for neither a new preview nor the removal of one.
  - What the server then does is not in the open source.
- **The bot's grants on `yt_alerts`.** Its `UPDATE` is a list of columns, as every revision from `9bd22bfcc8b8` kept it; `42739126aec3` added `message_id` and the button's mark to it. The reader selects the table whole; the exporter's own list names other columns.
- **The bot's grant on `yt_video_summaries`.** Its `SELECT` is a list of columns too: `b73148982163` made it of `video_id` and `text`, what an alert quotes, and nothing of the table is the bot's besides. The moment a summary was stored is not on it.
- **The restore.** `neutralise.sql` clears `message_id` on both queues, and `readback.sql` fails while one remains.

## Goals / Non-Goals

**Goals:**

- An alert sent on its own carries its video's summary once one is stored, whatever was stored when it went.
- The edit sends nothing and changes nothing else on the message: not the age, not the button, not the preview.
- One edit for an alert; a failure neither loses it nor turns into a loop.
- One revision, and the bot's rights widen by two columns: one to write, one to read.

**Non-Goals:**

- A digest's part, an entry of a daily summary, a weekly list or the second wind.
- A summary made again.
- Telegram's queue: a post has no summary.
- Anything in the summaries pass, in the renderer's wording or in `SUMMARY_CHARS`.

## Decisions

### 1. What the operator decided (2026-12-07)

- **The edit is silent.** No message is sent; a summary stored after the alert is written into the alert's own message.
- **A digest is not edited.**
- **A summary made again is not written in.** An alert's message is edited for a summary once.
- **An alert sent before this change is edited as a later one is.**

The message, before and after:

```
... (z 4.2)
<b>A video's title</b> — A channel · опубликовано 4 ч 08 мин назад

https://www.youtube.com/watch?v=fakeVid0001
```

```
... (z 4.2)
<b>A video's title</b> — A channel · опубликовано 4 ч 08 мин назад

📝 <i>A fake summary of a fake video, as a model wrote it.</i>

https://www.youtube.com/watch?v=fakeVid0001
```

### 2. The bot's poll writes it in; the summaries pass is untouched

A pass beside the button's in `deliver_once` — per destination, on every poll — takes the alerts sent on their own that are due, edits each message's text and marks each alert as it goes. The summary's row is the event: a summary is written into a message within a minute of being stored.

*Why not at the moment of storing.* The summaries Job holds no bot token, by the rule that each workload holds only its own secrets. Making the edit there would put the token into a workload that reaches a model provider, add a second process that talks to Telegram, and make a refusal from Telegram a failure inside a summaries run — which has five ways to end already and a halt of its own.

*Cost.* An edit trails its summary by up to one poll, and by a bot's downtime; the poll is the correctness mechanism here as for a send.

### 3. "Carried none" is two moments and no mark — **not covered by the requirements**

An alert is due when it was sent on its own, keeps its message id, carries no mark, and its video has a summary whose `summarized_at` is later than the alert's `delivered_at`. The statement joins the alerts to `yt_video_summaries` by video, is filtered by the alert's recorded route so that each topic takes its own, and returns each alert in the shape the renderer reads, with the message's id and the moment of delivery.

*What the statement needs of the role.* It reads `summarized_at`, which the bot's role may not: the same revision adds the column to the role's list (Decision 6).

*Why the moments.* The render reads the summary just before the send and `delivered_at` is written just after, so a summary older than `delivered_at` was in the message when it went, and an alert sent with its summary is never due. Nothing is written at send for the sake of the pass.

*The window.* A summary stored between an alert's rendering and its `delivered_at` — about a second, the send's own length — reads as carried and is never written in. It takes the summary of that one video to land in that one second.

*Rejected:* recording on the alert which summary the message quoted, written in the delivery's own statement — a third column on the queue, a change to `render` and to `delivered`, for that window.

### 4. The text is the alert as it was sent, with the summary — **not covered by the requirements**

The pass hands the alert to `YoutubeQueue.render` with `now` set to the alert's `delivered_at`, and edits the message with what it returns. One function draws an alert and its edit: the same wording, the same place for the summary, the same bound in `SUMMARY_CHARS` and the same `_fit`.

*Why the delivery's moment and not the pass's.* `now` feeds the video's age alone. At the delivery's moment the age is what the message said when it went — to the minute, so it may read a minute longer where the send fell on a boundary. At the pass's it would be recounted: an alert that told of a four-hour-old video would come to say the video is five days old.

*What else may differ from the message as sent.* A fold recorded after its head was sent is counted now, so the note on folded videos may appear with the summary; so may a title or a channel renamed since. Each is something the alert would say of the video had it been sent at that moment with what is stored now.

*Rejected:* keeping the sent text on the alert — "An Alert Copies Nothing Of What It Shows" forbids it, and it would be a column of four kilobytes a row; reading the message back from Telegram and inserting into it — the Bot API gives a bot no way to read a message.

*A render that returns nothing.* As a send's: logged, counted failed, the alert left due. An alert whose video is gone takes its row with the video, so this is not a state the queue can hold.

### 5. The edit asks for the text alone

`Sender` gains `edit_text(destination, message_id, text)` and returns what `edit_keyboard` returns. `BotSender` calls `editMessageText` with the text and the HTML parse mode, names no keyboard and no preview options, and reads Telegram's descriptions where `edit_keyboard` reads them — once, for both.

*Why nothing else is named.* By the source in Context, an edit that names neither leaves the keyboard and the preview as they are. So the top-comments button put under the same message stays, on whichever side of the other the two edits fall; and the keyboard's own edit never touched the text.

*The Bot carries no defaults.* `build_bot` sets none, and aiogram sends what a default would have supplied only where one is set; the tests of the call assert that the request names neither field.

*If a real device shows otherwise.* The server's side is not open. The operator's check after the release reads the preview and the button on an edited message; were either to go, the edit would name the keyboard of an alert marked `comments_button_at`, and a preview option naming the video's link — both one line in `BotSender`, neither built for a case the source says does not occur.

### 6. The mark, its grants, and what a failure means — **not covered by the requirements**

`summary_added_at` on `yt_alerts`: when the alert's message was edited for a summary, or given up for a message the chat no longer holds. One revision adds the nullable column, grants the bot `UPDATE` on it, and adds `summarized_at` to the bot's `SELECT` on `yt_video_summaries`; the downgrade revokes first, then drops, as `42739126aec3` does. Null for every alert, and never cleared: a summary made again finds the mark and is not written in.

- *Why `yt_alerts` alone.* A post has no summary, so Telegram's queue has nothing to record; the queues' method returns nothing there, as `exclude` does.
- *Why a new column.* `comments_button_at` records another fact; one column for two would make each pass read and write the other's state.
- *The reader and the exporter.* The reader selects the table whole and takes the column with it. The exporter's grant is a list of its own, which this revision leaves alone.
- *Why the read is granted by a column.* As `b73148982163` granted the two before it: a row carries the summary's vector and its tokens beside its text, and the bot has no use for them.

Failures as the button's: **put**, **already there** ("message is not modified") and **gone** ("message to edit not found", "message can't be edited") all mark; gone is counted once among the alerts given up, in the counter the button's pass already keeps. Anything else raises, is logged with the alert's id, counted failed, and leaves the alert due for the next pass, holding back no other. At most `BATCH` a pass for a topic, the oldest delivery first.

### 7. A digest is not edited, and why

A digest's part is packed to the 4,096 limit by `digest_parts`; an entry with a summary is longer by up to 1,500 characters as Telegram counts them. The edited part would not fit, and a message cannot be split by an edit. A digest's part rebuilt without the entries that no longer fit would drop alerts it was sent with.

*What a digest's alert has.* Its entry as it was sent, and `itgraph yt summarize <link>` printing the video's summary on demand.

### 8. What stays

- `neutralise.sql` and `readback.sql`: a copy's alerts hold no message ids, so none is due an edit, and the read-back fails while one remains. Their wording changes in nothing; the spec's does.
- The renderers, `SUMMARY_CHARS`, the summaries pass, the digest, the day summary's entries, the weekly lists and the second wind.
- `Edit`'s three outcomes, shared by the two edits.
- The site's three pages: an alert carries a summary where one has been made.

## Risks / Trade-offs

- [The server drops the preview or the keyboard on a text edit — its side is not open.] → The operator reads an edited message on a real device after the release; the two lines that would answer it are named in Decision 5.
- [No documented limit on a bot's own message's age, and no first-hand account of a text edit days later.] → The messages are 4 to 20 days old in the first day's data; a refusal is counted in the bot's line — gone, or failed and tried again — never silent.
- [An edited message shows as edited.] → The only trace of a silent edit, seen where the message already stood.
- [A digest's alert never carries its late summary: 13 of the 44 YouTube alerts of the last 8 days.] → By the operator's decision, on a limit of the digest's own; a summary remains a command away.
- [The backlog after the release.] → Three alerts on the day of writing and a trickle after it, at most ten to a pass for a topic.
- [A summary stored inside the one-second window.] → Never written in, and not detectable afterwards; accepted for its size (Decision 3).
- [The note on folded videos or a renamed title appears with the summary.] → What the alert would say of the video at its own moment; stated in Decision 4.
- [The summary replaced later is the better one.] → The message keeps the first, by the operator's decision.
- [A rollback.] → The previous tag; the column stays and nothing reads it. No rename this time, so no revision has to go down first.
- [A copy restored with production's message ids.] → Cleared by the restore as before; the read-back fails while one remains.

## Migration Plan

1. The release carries one revision: a nullable column and two grants. The deploy changes the image and nothing else.
2. From the bot's first pass after the release, an alert sent on its own whose video's summary is stored later is edited as the summary arrives — the three of the first day at that first pass, then each as it comes.
3. Read it working: the bot's line counts the summaries written in and says nothing given up for a message that is there; on a real device an alert days old carries «📝» and its text, with its button and its preview.
4. Rollback is the previous tag. The revision may stay, or go down by the guard's rules.

## Open Questions

- How many alerts are edited in the first weeks, and how old the oldest message: `summary_added_at` against `delivered_at`, counted on the working database after some weeks.
- Whether a digest's alert should have its summary some other way, its part being unable to grow. A change of its own if so.

## Not covered by the requirements

Chosen in this design, not by the operator:

- The edit made by the bot's poll and not where the summary is stored (Decision 2).
- "Carried none" read from `summarized_at` against `delivered_at`; the one-second window (Decision 3).
- The text rendered at the delivery's moment, so the age is as sent and a later fold may appear; a render that returns nothing is left due (Decision 4).
- The edit names no keyboard and no preview options; what would be answered on a real device if either were lost (Decision 5).
- The name `summary_added_at`; a mark on YouTube's queue alone, never cleared; the two grants by a column, as the lists they join were kept; the bot's line keeping one count of alerts given up; at most ten edits a pass for a topic, the oldest delivery first (Decision 6).
- Why a digest is not edited is the design's to explain; that it is not is the operator's decision (Decision 7).
- The words of the bot's line for the summaries written in.
