# Tasks

Tasks marked **(operator)** reach a server, Telegram or the test environment, and are the operator's. The agent sends no request to Telegram, runs no collector, refresh, summaries pass or CronJob, and points nothing at the production database.

Rules for every task:

- Every task that changes code ends on a green `make validate`. Every task that changes the role, the restore's files or `deploy/ansible/e2e.sh` also ends on a green `make test-e2e`.
- Migrations are verified on a scratch database whose name ends in `_test`.
- Fixtures are synthetic: fake ids are spelled as obviously fake, and no real channel, video, title, summary or count is used. Logs name ids only.
- No value from the production database enters a file, an artifact or a commit. Aggregates only.

## 1. Schema

- [x] 1.1 One revision adds `summary_added_at` to `yt_alerts` — nullable, and nothing else — and grants `itgraph_bot` `UPDATE` on that column alone and `SELECT` on `summarized_at` of `yt_video_summaries` alone, which the due statement reads; the downgrade revokes both first, then drops, as `42739126aec3` does. `YtAlert` follows, and its docstring and `db/yt_alerts.py`'s say what the column keeps. Verify on a `_test` database: upgrade, downgrade, upgrade; autogenerate reports nothing; `tests/test_schema_names.py` passes; the column is null on every row after the upgrade; `neutralise.sql` and `readback.sql` change in nothing and `tests/test_neutralise.py` is green.
- [x] 1.2 A role test of its own for the revision, on the pattern of `tests/test_alert_summary_role.py`: under `itgraph_bot` the queue's due statement finds an alert whose summary was stored after it was sent, a write naming the new column succeeds, a write naming it with a column outside the list is refused, and the reader selects the column. Verify: the scenario "The bot can record what it is for" (alert-delivery) fails with the write's grant removed, and the due statement with the read's; the revision goes down and up again and both grants go with it; `tests/test_alert_summary_role.py` refuses one column fewer; `make validate` is green.

## 2. Which alerts are due an edit

- [x] 2.1 In `db/yt_alerts.py`: the due statement of design.md, Decision 3 — sent on its own, its message id kept, no mark, a summary of its video stored after the delivery; by the alert's recorded route; each alert in the shape the renderer reads, with the message's id and the moment of delivery — and the mark that writes `summary_added_at`. `tests/test_alert_summaries_db.py`. Verify on a `_test` database with synthetic rows: due for an alert sent on its own whose video's summary is stored after the delivery; not for one carried by a digest, a fold, an excluded alert, one without a message id, one marked, one whose summary was stored before the delivery — it carried it — and one whose video has no summary; a marked alert is not due again when the video is summarized again; two alerts of their own are both due; each topic sees its route alone; the oldest delivery first, and no more than asked.

## 3. The bot writes it in

- [x] 3.1 `Sender` gains `edit_text`, returning what `edit_keyboard` returns; `BotSender` calls `editMessageText` with the chat, the message id, the text and the HTML parse mode, names no keyboard and no preview options, and reads Telegram's three descriptions where `edit_keyboard` reads them — once, for both edits. Verify in `tests/test_bot_handlers.py`: an edit carries the chat, the message id, the text and the parse mode, and names neither `reply_markup` nor a field of a link preview; each of the three descriptions is its outcome, and another is raised; the keyboard's own edit still carries no text.
- [x] 3.2 The pass in `bot/app.py`, beside the button's: whatever the hour, at most `BATCH` for a topic, the oldest delivery first; the message edited with what `YoutubeQueue.render` returns at the alert's `delivered_at`; marked on put, on already-there and on gone; on any other failure logged, counted failed and left due. `BotStats` counts the summaries written in and keeps one count of alerts given up for both passes; its line says both. The queues' method returns nothing for Telegram's queue, as `exclude` does. `tests/test_alert_summaries_delivery.py`. Verify through `deliver_once`, with a recorder that notes every edit and every send: the scenarios "A summary arrives after the alert", "Only the summary is added", "A fold recorded after the alert was sent", "The button and the preview stay", "An alert sent before this change", "Two alerts sent on their own", "Inside quiet hours", "Not in the daily summary", "The summary is made again", "The bot restarts", "The edit fails", "The message was deleted", "An alert carried by a digest", "A folded alert", "An alert whose message is not recorded" and "An alert no topic takes" (youtube-alerts), and "The bot can record what it is for" (alert-delivery); the edited text is the whole message the alert would have sent with its summary, an exact string; the edit names the alert's message in the topic its alert went to; under a message due both, the text's edit names no keyboard and the keyboard's names no text; no path sends a message or changes a cap; the stats line says the counts.

## 4. Docs

- [x] 4.1 `src/itgraph/README.md`: under Alerts, one paragraph beside the button's — a summary stored after an alert was sent on its own is written into its message by an edit that sends nothing; once for an alert; a digest is not edited; what the bot's line counts — and, under "Bot database role", the mark. `docs/PLAN.md`: its rule "A sent message stays as sent" names the second edit and why. The docstrings of `bot/app.py`, `bot/queues.py` and `Edit` say what the pass does. Verify: nothing in either document contradicts a spec; the site's three pages are untouched and still read true; `make validate` is green.

## 5. Integration

- [x] 5.1 `deploy/ansible/e2e.sh`: a block after the button's. With the bot stopped, two videos of a seed channel of the suite's own: the first alerted about by a message the bot remembers, sent on its own two days earlier, with a summary of the video stored since; the second alerted about only by a digest, its summary stored since as well. When the bot starts, the first message is edited — one `editMessageText` to the chat, naming that message id, its text carrying «📝 <i>» and the video's link and naming neither a keyboard nor preview options — and the digest's is not; no `sendMessage` carries the summary; the first alert is marked and the second is not. Verify: `make test-e2e` is green, and the block fails with the pass removed.
- [x] 5.2 `make validate` and `make test-e2e` are green with everything above.
- [x] 5.3 **(operator)** Release with or after v1.1.8, which carries the two changes this one builds on; deploy to the test environment, then to production. Verify: the bot's line counts the summaries written in; on a real device an alert days old carries «📝» and its text, and still its preview and «👄 Топ комментариев»; the line counts nothing given up for a message that is there.
- [x] 5.4 **(operator)** Read the first weeks against design.md's open questions: how many alerts were edited and how old the oldest message was, and whether a digest's alert should have its summary another way. Verify: each is answered, and whatever it changes is brought as a change of its own.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
