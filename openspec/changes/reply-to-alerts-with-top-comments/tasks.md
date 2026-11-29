# Tasks

Tasks marked **(operator)** reach a server, Telegram, YouTube or the test environment, and are the operator's. The agent sends no request to Telegram or YouTube, runs no collector, refresh or CronJob, and points nothing at the production database.

Rules for every task:

- Every task that changes code ends on a green `make validate`. Every task that changes the role, the restore's files or `deploy/ansible/e2e.sh` also ends on a green `make test-e2e`.
- Migrations are verified on a scratch database whose name ends in `_test`.
- Fixtures are synthetic: fake ids are spelled as obviously fake, and no real channel, video, title, comment or count is used. Logs name ids only.
- No value from the production database enters a file, an artifact or a commit. Aggregates only.

## 1. Schema

- [ ] 1.1 One revision adds `message_id` and `comments_sent_at`, both null, to `tg_alerts` and to `yt_alerts`; grants `SELECT` on `tg_comment_threads`, `tg_raw_comments`, `yt_comment_reads` and `yt_raw_comment_threads` to `itgraph_bot`; adds the two columns to the bot's column-listed `UPDATE` on `yt_alerts`. The models `Alert` and `YtAlert` carry both. Verify on a `_test` database: upgrade, downgrade, upgrade; autogenerate reports nothing; `tests/test_schema_names.py` passes; the reader role selects both columns of either queue.
- [ ] 1.2 The role's bounds, in a new `tests/test_followups_role.py` on the pattern of `tests/test_offers_role.py`: as `itgraph_bot`, a `SELECT` from each of the four comments tables succeeds and an `INSERT`, an `UPDATE` and a `DELETE` on each are refused; `message_id` and `comments_sent_at` are writable on either queue and, on `yt_alerts`, a column outside the list is not; the revision goes down and up again. Verify: the scenarios "The bot cannot write a comment", "The bot records the message that carried an alert" and "The bot's credentials cannot write collection tables" (alert-delivery) each fail with the grant they pin removed.
- [ ] 1.3 The restore: `files/neutralise.sql` sets `message_id` to null on both queues; `files/readback.sql` gains a check for each queue's remaining ids. Verify in `tests/test_neutralise.py`: a copy holding an id on either queue fails the read-back as received, naming the queue, and passes once neutralised; "Each statement is needed" holds with each new statement removed in turn; neutralising twice changes nothing more; what the pass keeps, it keeps still.

## 2. The bot remembers the message

- [ ] 2.1 `Sender.send` takes `reply_to` and returns the id of the message sent; `BotSender` passes `reply_parameters` with that message and `allow_sending_without_reply` true when it is given, and none when it is not; `mark_delivered` of either queue takes `message_id` as a required argument and writes it beside `delivered_at`, and the digest passes its part's id for every alert the part carried; `settle_folds` writes none. Verify in `tests/test_bot.py` and `tests/test_bot_youtube.py`, their recorders returning a distinct id per send: after a direct send the alert's row holds the id of its message; after a digest every alert of a part holds that part's id and no other; a fold keeps none. Verify in `tests/test_bot_handlers.py`, on the pattern of "alerts are sent without buttons to their topic": a send with `reply_to` carries `reply_parameters` naming it with `allow_sending_without_reply` set, a send without it carries none, and the send's return value is the id the API gave.

## 3. The message

- [ ] 3.1 `bot/render.py`, pure: the message of design.md, Decision 7, and its packing of Decision 8, from what `load_post_comments` and `load_video_comments` return. Verify in a new `tests/test_top_comments_render.py`: the scenarios "A Telegram post", "A YouTube video" and "A channel without a username", "A comment without reactions", "A comment without text", "A comment with markup in its text" and "A thread with replies", and "Fifty comments" and "One comment longer than a message" (alert-comment-followups) — the count in italics nowhere and the text in italics everywhere it is shown; a textless comment's link in each platform's form, and such a comment left out and counted where the channel has no username; fifty long comments packed whole within `MESSAGE_LIMIT` as `units` counts it, the last line saying how many were left out; a top of one comment with no last line.

## 4. The pass

- [ ] 4.1 A new `db/followups.py`: the due statement of each queue (design.md, Decisions 2 and 3), YouTube's by route, and the mark that writes `comments_sent_at` on an alert. Verify on a `_test` database with synthetic rows: due for an alert sent on its own and for one carried by a digest; not for a fold, an undelivered or an excluded alert, or one without a message id; not without a reading, nor with a first reading that stored nothing; of two alerts sent on their own the later is chosen, and of one of its own and a digest's the one of its own; nothing of a post or video is due once any of its alerts is marked; each YouTube topic sees its route alone; the oldest reading first, and no more than the pass's number.
- [ ] 4.2 The queue's due, render and mark in `bot/queues.py`, and `_deliver_top_comments` in `bot/app.py` after the digest, counted in `BotStats` and its line. Verify in a new `tests/test_top_comments_delivery.py` on the pattern of `tests/test_weekly_delivery.py`, through `deliver_once` with a recorder that notes the reply and the preview: the scenarios "A reading arrives for an alerted post", "A reading that stored nothing", "A post that was never alerted about", "A post with one comment", "An alert delivered after the reading", "An alert carried by a digest" — the digest and its follow-up in one pass — "Two alerts sent on their own", "An alert of its own and one in a digest", "A folded alert", "An alert whose message is not recorded", "A later alert about the same post", "The bot restarts", "The send fails", "The cap is reached", "A reading inside quiet hours", "Not in the day summary" and "A video's topic" (alert-comment-followups); the send carries the alert's message id as its reply and shows no preview; no alert is delivered, held or counted because of a follow-up; a render that comes back with no comment marks the post and sends nothing; the stats line says the count.

## 5. Docs

- [ ] 5.1 `src/itgraph/README.md`: under Alerts, the follow-up — when it is sent, what it answers, that it is no alert for the quiet hours and the cap, and that it begins with the alerts sent after the release; under "Bot database role", the four comments tables the role reads and the two columns it writes on either queue. `docs/PLAN.md`: its comments paragraph names the follow-up. The docstring of `bot/app.py` names the pass. Verify: the README names no production value, nothing in either document contradicts a spec, and `make validate` is green.

## 6. Integration

- [ ] 6.1 `deploy/ansible/e2e.sh`: with the bot stopped, a seeded post of a channel with a username, its alert marked delivered with a message id and a reading of a few comments; beside it a post whose alert carries no message id. When the bot starts, the first is answered — one `sendMessage` to the Telegram topic opening with «Топ комментариев», replying to the seeded message id, its preview disabled — and the second is not; the first alert is marked and no second message follows. Verify: `make test-e2e` green, and the block fails with the pass removed.
- [ ] 6.2 `make validate` and `make test-e2e` are green with everything above.
- [ ] 6.3 **(operator)** Deploy to the test environment, then to production, and read the first follow-ups: on Telegram about 48 hours after the first alert sent after the deploy; on YouTube when quiet hours end after the first refresh that reads an alerted video, and after the first digest that carries one. Verify: a message stands as a reply under its alert, in the alert's topic; the bot's line counts them; an alert delivered since carries its `message_id`, and one answered its `comments_sent_at`.
- [ ] 6.4 **(operator)** Read the first weeks against design.md's open questions: how many follow-ups a day, the share answering a digest, the share with one or two comments and the share cut by the message limit, and whether a reply under a digest part reads well in the chat. Verify: each is answered, and whatever it changes is brought as a change of its own.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
