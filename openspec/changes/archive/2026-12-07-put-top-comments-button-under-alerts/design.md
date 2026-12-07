# Design

## Context

See proposal.md for why. What shapes the approach:

- **The pass exists and sends the wrong thing.** `_deliver_top_comments` in `bot/app.py` runs per destination after the digest, takes at most `BATCH` due posts or videos from `db/followups.py`, and sends a message under the alert it picks — of a post's alerts the newest sent on its own, else the newest carried by a digest — then marks `comments_sent_at` on that alert.
- **Every alert delivered since 2026-12-02 carries the id of its message,** a digest's part included; `Sender.send` returns it and `mark_delivered` writes it in the statement that writes `delivered_at`.
- **The sender and the dispatcher are the two aiogram seams.** `Sender.send` takes a `keyboard` for a rising offer's card, `markup()` turns a `Keyboard` into what Telegram takes, and `build_dispatcher` registers the two review handlers behind a filter on the configured chats' ids, by the data's prefix (`^rv:`, `^yv:`); who pressed is never read.
- **Sizes, measured** (aggregates). An alert is always sent before its post's or video's top is stored: on Telegram the scoring window is 9.5 hours and the first reading at 48 — of 1,050 alerts delivered, the oldest post at raising was 9.0 hours old and none had a top; on YouTube 2 of 156 did, both carried by a digest. So the message the pass edits is about two days old on Telegram and from hours to seven days old on YouTube. In the 7.6 days to 2026-12-07 the pass sent 28 messages on Telegram (26 under alerts of their own, 2 under digests) and 7 on YouTube (3 and 4): 35, of which 29 would have been buttons.
- **The Bot API** (read on core.telegram.org and in tdlib/telegram-bot-api): `editMessageReplyMarkup` edits the reply markup of a message by chat and message id, and its 48-hour note is for business messages not sent by the bot — no limit is documented on a bot's own message; "message is not modified" means the content is already as asked and nothing more is to be done; a `CallbackQuery` carries the message its button is on when the bot sent it; `answerCallbackQuery` has to be called for every query and takes 0–200 characters; `callback_data` is 1–64 bytes.
- **aiogram 3.30:** `Message.reply()` answers in that message's topic as a reply to it; a refusal of an edit is a `TelegramBadRequest` carrying Telegram's description.
- **The bot's role** reads both queues, the two schedules and the two raw comments tables, and writes `message_id` and `comments_sent_at` on either queue — on `yt_alerts` by a list of columns.
- **The e2e stand-in** (`deploy/ansible/e2e_telegram.py`) records every call's method and fields, answers any method but four with `{"ok": true, "result": true}`, and hands out any update queued through `/control/enqueue`.

## Goals / Non-Goals

**Goals:**

- No message is sent without a press.
- The button is under every alert sent on its own whose post or video has a top — once, whatever happens to the bot.
- A press writes nothing: the press path has no state of its own.
- The bot's role widens by nothing; one revision, a rename.

**Non-Goals:**

- A button under a digest; anything done at the second reading.
- Any button but this one under an alert; `/status` saying anything of buttons.
- Removing `message_id`: a copy must still forget it, and it is what the pass edits by.

## Decisions

### Decision 1: The pass alone puts the button

The pass — after the digest, per destination, on every poll — takes the alerts sent on their own that carry a message id, are about a post or video with a top and carry no mark; edits each message's keyboard; and marks each alert as it goes.

An alert sent when its top is already stored is taken by the same pass in the same `deliver_once`, which runs after the direct sends. So the send path is untouched: it asks nothing of the comments and attaches nothing, and one statement writes the mark.

*Why one path.* The alternative — asking at every direct send whether the top is there and attaching the keyboard in that `sendMessage` — is a second path and a second writer of the mark, for a case that has not occurred once in 1,050 Telegram and 156 YouTube alerts delivered. The button arrives with the send instead of milliseconds after it, and nothing else differs.

*Why every alert of the post, not the newest.* A button is not a message: two under two alerts about one post are not noise, and each message then stands by itself. It also takes the `DISTINCT ON` out of the statement.

### Decision 2: What has a top, and the statement

A post or video has a top when its newest reading stored at least one comment: the second pair of the schedule's columns where `second_read_at` is set, else the first — as the loaders of `db/tg_comments.py` and `db/yt_comments.py` read them. The button promises what a press will show, and a press shows the newest reading's top.

*Why not `first_stored > 0`, as the follow-up asked.* A thread the second reading found empty has nothing to show, and one whose first reading stored nothing and whose second stored some has something.

One statement per queue, driven by the alerts and landing on the schedule row by primary key: `delivery` is direct, `message_id` is kept, the post or video has a top, and no mark on the alert itself — a `NOT EXISTS` over the post's alerts is no longer needed. YouTube's is filtered by the alert's recorded route, so each topic takes its own. One row per alert, the oldest reading first, at most the pass's number.

### Decision 3: The edit and what Telegram's answers mean

`Sender` gains `edit_keyboard(destination, message_id, keyboard)` and loses nothing else; it returns what Telegram said:

- **Put.** The call succeeded.
- **Already there.** Telegram answered "message is not modified": the keyboard is the one asked for. It happens when two bots edit one message, or when a bot died between an edit and its mark; it counts as put.
- **Gone.** "message to edit not found" or "message can't be edited": the chat no longer holds the message, or will not edit it. The button cannot be put, so the alert is marked and never tried again, logged once and counted in the bot's line as given up. To retry would be a warning a minute, for ever.

Any other failure raises, and the pass treats it as it treats a send's: logged with the alert's id, counted failed, the alert left due for the next pass, holding back no other. The descriptions are read in `BotSender`, the one class that knows aiogram, and named once there; the loop above stays testable without it.

*Why by the description.* The Bot API answers 400 with words and nothing else. *The cost:* an undocumented refusal — an age limit nobody wrote down — reads as gone: the button is never put and the line says how many were given up. Loud in the count, silent in the chat, and no loop.

### Decision 4: The button and its data

One button, «👄 Топ комментариев», alone on its row; no other goes under an alert. Its data is `tg:<alert id>` on Telegram and `yt:<alert id>` on YouTube — the platforms' prefixes, as the tables and the commands carry them — matched by `^tg:\d+$` and `^yt:\d+$` beside the review buttons' patterns.

*Why the alert, not the post.* Its row names the post or video and everything the message needs; and a video YouTube no longer returns takes its alerts with it, so a press about nothing finds no row.

The message edited is in the destination the alert went to: Telegram's topic, and for YouTube the topic of its recorded route.

### Decision 5: The press

A handler in `build_dispatcher` beside the two review handlers and under the same filter on the configured chats: a press in any other chat is dropped before a handler runs.

It reads the platform and the alert id from the data, loads the top through the queue — the same method the follow-up rendered by, keyed by the alert now — and sends the message as a reply to the message the button is on, with `Message.reply`: into that message's topic, as a reply to it, the preview off. It then writes nothing and changes nothing on the button: a later press sends the top as it is then.

The callback is answered once, in every case — Telegram keeps a progress bar on the button until it is: with nothing where the message went, and with a short notice where nothing could be shown, where the message could not be sent, or where the message the button is on is no longer accessible to the bot, there being then no topic and no message to answer.

No quiet hours, no cap, no digest, no day summary: a press is the operator's own act, and its message is not an alert's. A send that fails is said in the notice and not retried — the operator presses again.

*Alternative:* sending through `Sender.send` with its reply parameter. Rejected: `Sender` is the delivery loop's seam, and a press is answered where aiogram's message is at hand, as `/status` is. The reply parameter of `send` goes with the follow-up that asked for it.

### Decision 6: The mark is renamed, and nothing else moves

`comments_sent_at` becomes `comments_button_at` on both queues, by one revision that renames the column and does nothing else. The values stay: an alert already answered by a follow-up message is one whose button is not put — the message with its top already stands under it, and there is no data revision.

*Why rename.* The old name says a message was sent at that moment; after this change none is. *The cost:* a rollback is the revision down first, the previous image reading the column by its old name.

*The grants.* The column-level `UPDATE` on `yt_alerts` names the column, and Postgres keeps a column's privileges through a rename; the role test asserts that it still takes the two and no other.

*Found while applying: a test that ran the code on the older schema.* `tests/test_alert_summary_role.py` stops its database at the revision before the summaries' and there quoted a video through production code. At head the model names `comments_button_at`, which that schema does not have, so the queue's own statements can no longer run there. The refusal the test pins — the bot may not read a summary — is now shown by a raw statement on the same table, as the queues' role test shows its own.

### Decision 7: What stays

- The renderers of the message and their packing, `render_tg_top_comments` and `render_yt_top_comments`, and their tests: a press sends what the follow-up sent.
- The grants of `42739126aec3`: the bot reads what it shows and writes nothing in it.
- `neutralise.sql` and `readback.sql`: with the ids of a copy cleared, no alert of it is due a button, and a copy's bot never edits a message of another chat. Their wording changes in nothing; the spec's does.
- `message_id` is written for every alert delivered, a digest's part included: one fact about a delivery, by one statement. The pass reads it for alerts sent on their own alone.

## Risks / Trade-offs

- [Nothing tells the operator a top has arrived.] → Chosen with the variant: the button is there when the alert is read again, and `itgraph comments` remains.
- [No documented limit, and no first-hand account either, on editing a message days old.] → A refusal reads as gone: counted in the bot's line, logged once an alert, never a loop. The first reading after the release is the operator's, on a real device.
- [The alert's message is deleted before its reading.] → Given up and counted; the top stays a command away.
- [Telegram changes the words of its refusals.] → An unknown description is a failure like any other: retried each pass, counted in the line — loud, not silent.
- [A press sends the same top as often as it is pressed.] → Only the operator's hand is in the chat, and nothing is recorded by decision.
- [Two bots put one button.] → The second's edit is "not modified"; both mark; nothing shows.
- [A rollback is two steps.] → The revision down — a rename back, nothing lost — then the previous tag; `db/guard.py` refuses a downgrade off a `_test` name unless the override is given deliberately.
- [A copy restored with production's message ids.] → Cleared by the restore as before; the read-back fails while one remains.

## Migration Plan

1. The release carries one revision: the rename. The deploy changes the image and nothing else.
2. From the bot's first pass after it no follow-up message is sent again. Alerts sent on their own with a top and no mark get their button at that first pass — the few whose follow-up was waiting — and each reading gets its button as it lands.
3. Read it working: the bot's line counts the buttons put and those given up; an alert two days old carries the button; a press answers under it, and the button is still there.
4. Rollback is the revision down, then the previous tag.

## Not covered by the requirements

Chosen in this design, not by the operator:

- The button put by the pass alone, also where the top is there when the alert is sent; the send path untouched (Decision 1).
- "Has a top" is the newest reading's count (Decision 2).
- Three outcomes of an edit; the descriptions read; an alert given up is marked, counted in the bot's line and logged once (Decision 3).
- The data `tg:<alert id>` and `yt:<alert id>`, and their patterns (Decision 4).
- A press answered with `Message.reply`; an inaccessible message and a failed send are the notice, and neither is retried (Decision 5).
- The name `comments_button_at`; the values stay and no alert already answered gets a button (Decision 6).
- At most ten edits a pass per destination, the oldest reading first — as the follow-up's.
- The notice's wording. A top that fails to load is answered as one that is not there, and logged; only a send that fails has a notice of its own.
- The bot's line's words for the two counts: `, N top-comments button(s)` and `, N given up`.
- The names in code: "follow-up" leaves with what it named; `db/followups.py` becomes `db/alert_buttons.py` and its tests are renamed after it.

## Open Questions

- Whether the operator wants to be told that a top has arrived at all. A change of its own if so.
- Whether a digest deserves a button of its own, labelled by its channel — which the one-to-three-word rule on a button's text would have to make room for.
