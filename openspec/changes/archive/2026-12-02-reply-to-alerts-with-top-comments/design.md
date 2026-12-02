# Design

## Context

See proposal.md for why. What shapes the approach:

- **An alert is delivered claim → commit → send → mark**, and the mark writes `delivered_at` and `delivery` — the bot's columns on both queues. `Sender.send` returns nothing today, and the Bot API gives a bot no way to read back what it sent: a reply needs the id of the message as it was sent, or it needs nothing.
- **A reading records itself where it happens**: `tg_comment_threads.first_read_at` and `first_stored`, `yt_comment_reads.first_read_at` and `first_stored`. A reading taken at or past the second age fills both stages at once. `load_post_comments` and `load_video_comments` return the top as `itgraph comments` prints it, from the newest reading alone.
- **The bot's poll already carries what is not an alert** — the digest, the day summary, the weekly lists, the rising cards — each with its own pass in `deliver_once`, none of them capped or digested.
- **The bot's role reads no comments table**, and its `UPDATE` on `yt_alerts` is a list of columns; on `tg_alerts` it is the table's.
- **A YouTube alert records its `route` when it is sent.** Both platforms' destinations are quiet from 02:00 to 07:00 in the operator's zone. Telegram's readings land between 07:00 and 21:00 — the loop has the same quiet hours — and YouTube's at the 05:00 refresh, inside them.
- **The Bot API** (read on core.telegram.org and in aiogram 3.30): `sendMessage` answers with the message's id; `reply_parameters.message_id` answers a message of the same chat; `allow_sending_without_reply` sends without the reply when that message is gone; a `quote` must be an exact substring of the message answered.
- **Sizes, measured** (aggregates). Alerts sent on their own, carried by a digest and folded: 953, 32 and 31 on Telegram; 44, 70 and 58 on YouTube — the 05:00 refresh raises YouTube's inside quiet hours. At the rates of the last four weeks 7.9 posts a day are alerted on Telegram and 3.5 of them have comments; on YouTube 5.1 videos, 4.1 with comments — of those, three carried by a digest for two with an alert of their own. The whole top fits one message for 97% of Telegram's readings and 98% of YouTube's; 36% and 33% of the comments a top shows carry no reactions; a comment without text is 5% of what a Telegram top shows and a tenth of a percent on YouTube; the longest comment a YouTube top shows is 5,677 characters, longer than a message, and on Telegram 2,952. Two Telegram posts and three videos ever had an alert of their own and one in a digest.

## Goals / Non-Goals

**Goals:**

- A follow-up is sent once, under the message that carried the alert it answers, in that alert's topic — or not at all.
- Collection is untouched: the bot learns of a reading from the database alone, and asks no platform for anything.
- The bot's role widens by reads on four tables and by two columns of its own on each queue, and by nothing else.
- A restored copy sends no follow-up of what the dump holds.

**Non-Goals:**

- The second reading; a folded alert; an alert sent before this change.
- A new setting, role input, workload, secret or outbound label.
- `/status` saying anything of follow-ups.

## Decisions

### Decision 1: The alert keeps the id of the message that carried it

`message_id` (null until sent) on `tg_alerts` and `yt_alerts`. `Sender.send` returns the id the Bot API gave; `mark_delivered` takes it as a required argument and writes it in the statement that writes `delivered_at` — for a digest, the part's id for every alert the part carried. `settle_folds` writes none: a fold is never sent.

*Why on the alert.* It is delivery state, on a queue the bot already writes, and it answers "which message told the reader about this" beside `delivered_at`, which says when. Required rather than optional: a delivery that forgot it would lose its follow-up in silence, which is the failure a guard exists to refuse.

*Alternative:* a table of the bot's own keyed by alert. One more join on every pass for a fact that belongs to the row. *Alternative:* searching the chat for the message. The Bot API gives a bot no history of what it sent.

*The grants.* `tg_alerts` is covered by the role's table-wide `UPDATE`; `yt_alerts` gains `message_id` in its list.

### Decision 2: Which alert is answered

Of a post's or video's alerts that were sent — on their own or in a digest — and carry a message id: the newest sent on its own; where there is none, the newest carried by a digest. Newest by `delivered_at`, then `id`. Never a fold, an excluded alert or one still undelivered: none of them has a message.

*Why not simply the newest.* The operator chose to answer digests so that a video alerted only in one is not left without its top; a post with a message of its own (two posts and three videos so far) is better answered under that message, whose first line is the alert's own, than under a digest's.

### Decision 3: One follow-up per post, at a reading that stored something

A post or video is due when a reading of its first stage stored at least one comment, an alert of Decision 2 exists, and no alert of that post or video carries `comments_sent_at`. The moment is written on the alert answered, in a transaction of its own after the send; a post is answered once any of its alerts says so, so a later alert about the same post — a digest's, or a band crossed late — sends no second message.

A reading that stored nothing is never due: there is nothing to say, and the mark would be its only write. A reading found late, which fills both stages, is the first. An alert delivered after the reading — a digest's, or one raised late — is answered in the pass that delivered it, as every other is. What is sent is the top as the loader works it out when the message goes out: the first reading's, unless the second has replaced it before the bot came, which on YouTube it has.

*The query.* One statement per queue, driven by the alerts — a table that grows by about three thousand rows a year on Telegram and a few hundred on YouTube — and landing on the schedule row by primary key: never a scan of the comments. `DISTINCT ON` the post or video with Decision 2's order picks the alert; a `NOT EXISTS` over the post's or video's alerts applies the once. YouTube's is filtered by the destination's route, so each topic takes its own.

### Decision 4: The pass, and what a failure costs

`_deliver_top_comments` in `bot/app.py`, per destination, after the digest — so an alert the digest has just carried is answered in the same pass. It returns at once inside the destination's quiet hours, as the weekly lists do. It takes at most `BATCH` due posts, the oldest reading first, and for each: renders, sends, marks. `BotStats` counts them and its line says so.

A send that fails is logged with the alert's id, counted in `stats.failed`, and the pass goes on to the next post: the order of follow-ups carries no meaning, unlike a list's, so one post's failure must not hold another's. It stays due and is tried on the next pass, with no bound on the attempts — nothing is held back by it, and the count is in the bot's line. A render that comes back with no comment — a thread emptied by a later reading before the bot came — is marked answered and sends nothing.

*Why per queue, in `bot/queues.py`.* Everything about how a message reaches a chat is the pass's and lives once; which posts are due, what the message says and how the mark is written differ per platform and sit beside the queue's other methods.

### Decision 5: Where and when

To the destination the alert went to: Telegram's topic for a Telegram alert, and for a YouTube alert the topic of its recorded route — not of its channel's language now. Outside quiet hours only; held for no digest; counted towards no cap; absent from the day summary, which lists alerts.

So YouTube's arrive in two batches: when quiet hours end, for the videos whose alert was sent on its own and whose reading the 05:00 refresh took; and after the 09:00 digest, for the rest. Telegram's arrive one by one through the day, a minute or two after each reading.

### Decision 6: The reply

`Sender.send` gains `reply_to`; `BotSender` passes `ReplyParameters(message_id=reply_to, allow_sending_without_reply=True)` and no `quote`. Without the flag, an alert the operator deleted by hand would make every attempt fail for as long as the post stayed due. Without a `quote`, the bar above the message shows the start of the message answered — the alert's own headline for one sent on its own, as on the operator's screenshots; for a digest, its first line. A digest's entry cannot be quoted: its text is not stored, and rendered again it would differ in its ages and counts, and a quote that is not an exact substring fails the send. No preview: `preview=False`.

### Decision 7: The message

```
👄 <b>Топ комментариев</b> к посту {channel}
https://t.me/{username}/{post}

{count}👍 <i>{text}</i>

{count}👍 <i>{text}</i>
```

- The channel as an alert names it: its title, else `@username`, else «канал». A video: «к видео {title} — {channel}», with «видео без названия» where there is no title and the channel only where it is stored, as the alert reads them.
- The link to the post where the channel has a username, and none where it has not — as an alert's. A video always has its link.
- Each comment of the top, in the top's order: its count — every reaction summed on Telegram, the likes on YouTube, grouped as the bot groups a number — then its text in italics. A count of zero shows no count, and the comment begins with its text.
- A comment without text: its count, then the link to the comment and no italics — `https://t.me/{username}/{post}?comment={comment}` on Telegram, `https://www.youtube.com/watch?v={video}&lc={thread}` on YouTube.
- On YouTube the top-level comments alone, in YouTube's order: no reply of a thread and no mark of the video's author.
- Everything taken from a post, a channel or a comment escaped, as every message is.

*Why the count is shown when it is above zero.* In a quarter of Telegram's tops no comment carries a reaction — a group without them — and a `0👍` on every line would say ten times what one line could.

### Decision 8: What fits one message

Comments whole and in order, added while the message with them stays within Telegram's limit, counted as `units` counts it — in UTF-16 code units, with the markup in. The last line's room is reserved while a comment is packed; the line, «…из топа не показано ещё K комментариев», is written when any were left out — a form that reads the same for 1, 22 and 37. The first comment that does not fit whole is cut at its end with an ellipsis, and the ones after it are left out: a YouTube comment may be 10,000 characters, and one in the stored readings is longer than a message.

*A comment without text where no link exists* — a channel without a username — is left out and counted with the rest.

*Alternative:* several parts, each comment whole, as a digest goes. Rejected: a follow-up is one answer under one message, and its later parts would stand in the topic as messages of their own.

### Decision 9: The grants, and what a restore forgets

`GRANT SELECT` on `tg_comment_threads`, `tg_raw_comments`, `yt_comment_reads` and `yt_raw_comment_threads` to the bot's role, and `UPDATE (message_id, comments_sent_at)` added to its list on `yt_alerts`. The comments stay outside what it may write, as the raw layer is.

`neutralise.sql` sets `message_id` to null on both queues: an id names a message of the chat it was sent to, and a copy's chat is another chat — without it a copy's bot would answer every alerted post the dump holds a reading for. `readback.sql` fails while an id remains on either queue, and `tests/test_neutralise.py` removes each new statement in turn and expects that read-back to fail. Nothing is neutralised in `comments_sent_at`: with the ids gone, no follow-up of the copy is due.

## Risks / Trade-offs

- [About eight follow-ups a day at today's alert rates, as many messages as the alerts on Telegram and twice YouTube's own.] → They are spread by the readings on Telegram and come in two batches on YouTube; the operator reads the first weeks, and a minimum of comments or own alerts alone is each one requirement's change.
- [A follow-up that fails on every pass — a rendering bug — is tried each minute.] → Logged with the alert's id and counted in the bot's line; it holds back no other post. It is not in `/status`.
- [The bar above a follow-up to a digest shows the digest's first line, not the alert's.] → Accepted by the operator with the decision to answer digests; the bar still leads to the message that carried the alert.
- [Two bots send the same follow-up.] → As they would send the same alert: at-least-once, the guarantee of every send here.
- [The bot's role reads comment text.] → A stored comment names nobody, and the read-back fails a copy whose does; the README says the role bounds writes, not reads.
- [A thread emptied between its reading and its sending.] → Renders to no comment; marked answered, nothing sent.
- [The reply target is in another chat — the chat setting changed, or a copy.] → The send goes through without the reply; the restore clears the ids of a copy.

## Migration Plan

1. Merge; the release carries one migration: two null columns on each queue and the grants. Nothing is rewritten. The downgrade drops the columns and revokes.
2. The deploy changes the image and nothing else. From the bot's first send after it, an alert carries its message id; follow-ups begin with the readings of posts and videos alerted from then — on Telegram about 48 hours after the first such alert, on YouTube with the first refresh that reads an alerted video past its seventh day.
3. Read it working: the bot's line counts the follow-ups; a message stands as a reply under its alert, in the alert's topic; an alert delivered since carries its `message_id`, and one answered its `comments_sent_at`.
4. Rollback is a redeploy of the previous tag: the columns stay and are read by nothing.

## Not covered by the requirements

Chosen in this design, not by the operator:

- The moment a post was answered kept on the alert answered, not in a table of the bot's own (Decisions 1 and 3).
- A comment alone longer than the room left is cut at its end with an ellipsis, and gets no link to its rest (Decision 8).
- A comment without text where no link to it exists is left out and counted (Decision 8).
- A failed send is tried on every pass with no bound, holds nothing back and is not in `/status`; a render to no comment is marked answered (Decision 4).
- At most ten follow-ups a pass per destination, the oldest reading first (Decision 4).
- The pass runs right after the digest, in the same pass (Decisions 4 and 5).
- The wording of the last line (Decision 8).

## Open Questions

- Whether about eight follow-ups a day is the right amount: read over the first weeks. A minimum of comments, or own alerts alone, would each change one requirement.
- Whether YouTube's second reading should be told too — a quarter of a video's comments arrive after its seventh day: the same.
- Whether a reply under a digest part reads well enough in the chat; if not, a plain message into the topic for those alerts is a change to the spec.
