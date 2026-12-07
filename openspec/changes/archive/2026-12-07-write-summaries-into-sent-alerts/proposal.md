# Proposal

## Why

Since `trim-youtube-alerts-and-add-summaries` a YouTube alert quotes its video's summary where one is stored when the message is rendered. One almost never is: a track is first read 48 hours after publication and the summaries pass then works through its queue, while an alert goes out within hours of publication. On the working database on 2026-12-07, of 157 delivered alerts one carried its summary at sending. The summary that says whether a video is worth watching arrives after the message that asked, and nothing brings the two together.

## What Changes

- **A summary stored later is written into the alert's message.** Where an alert about a video was sent on its own without a summary and one is stored afterwards, the bot edits that message to carry it — between the video and the link, as an alert sent with a summary carries it. Nothing is sent: the edit waits for no quiet hour, counts towards no cap and appears in no daily summary. The rest of the message stays as it was sent, and the top-comments button under it and the link's preview stay too.
- **The rule reaches back.** An alert sent before this change is edited when its video's summary is stored, as a later one is: what counts is the summary's moment against the delivery's, not a release.
- **Once for an alert.** A summary made again afterwards — the video's track replaced, its English track arriving or another model — is not written in. An edit that fails for any reason but the message being gone is tried again; a message the chat no longer holds is given up.
- **A digest is not edited.** An alert carried by a digest keeps its entry as it was sent: a digest's part is packed to the message limit and cannot grow by an edit. Neither is an alert without a recorded message.
- **The bot records the moment, and reads the summary's.** `yt_alerts` gains `summary_added_at`, the bot's column-listed right to write on that table gains the column, and its column-listed right to read `yt_video_summaries` gains `summarized_at` — how it tells an alert that carried a summary from one that did not. One revision, a nullable column and two grants, and nothing else.
- **Not in this change:** the summaries pass, which stores a summary as before and holds no Telegram credential; anything in a digest, a daily summary, a weekly list or the second wind; Telegram's alerts, a post having no summary.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `youtube-alerts`: what becomes of a summary stored after the alert was sent. Three requirements are added — the edit of an alert sent on its own, once for an alert, and what is never edited — and in "An Alert Carries The Video's Summary Where One Is Stored" the message is the alert alone *when it is sent*.
- `alert-delivery`: "The Bot Writes Only Delivery State And Offer Decisions" — the moment a summary was written into a YouTube alert's message is delivery state, which the bot writes.
- `database-backups`: "A Restored Copy Clears Alert Message Ids And Open Decisions" — the ids are cleared so that no button is put under, and no summary written into, a message of another chat; the statements and the read-back do not change.

## Impact

- **Code**: the bot's poll gains a pass beside the top-comments button's — `bot/app.py`, `bot/queues.py`, a due statement and a mark in `db/yt_alerts.py`, `Sender.edit_text` and its Bot API call in `bot/handlers.py`. The renderers, the summaries pass and the collectors are untouched: the message is drawn by the code that draws an alert.
- **Schema**: one revision — a nullable `summary_added_at` on `yt_alerts`, the bot's `UPDATE` on that table gaining the column, and its `SELECT` on `yt_video_summaries` gaining `summarized_at`. The downgrade revokes both and drops.
- **The restore**: `neutralise.sql` and `readback.sql` change in nothing: a copy's alerts hold no message ids, so none of them is due an edit.
- **Deploy**: the image and nothing else — no setting, role input, secret, outbound label or workload. A rollback is the previous tag.
- **Depends on** `trim-youtube-alerts-and-add-summaries` (`4345a79`, the summary quoted at sending) and `put-top-comments-button-under-alerts` (`c736108`, the edit of a message's keyboard): this change's revision follows theirs, so it is released with or after v1.1.8, which carries both.
- **Volume**, read on the working database on 2026-12-07 (aggregates): about four YouTube alerts a day are sent on their own, and one of 157 delivered carried its summary at sending. Three alerts were due an edit that day and at least twenty more become due as the summaries pass reaches their videos; at most ten are edited in a pass.
- **Documents**: `src/itgraph/README.md` (the Alerts section, beside the button's paragraph; "Bot database role"), `docs/PLAN.md` (its rule that a sent message stays as sent), the docstrings of the bot and of `yt_alerts`. The site's three pages say an alert carries a summary where one has been made, which stays true.

## Assumptions

Decided by the operator on 2026-12-07, in the explore before this change: a digest's message is not edited for a summary; a summary made again is not written in; an alert sent before this change is edited as a later one is. Her request fixed the rest: the edit is silent — no message is sent — and reaches alerts sent on their own.

**Not covered by the requirements.** Chosen in `design.md`, to be read there: that the bot's poll makes the edit and the summaries pass is untouched; how the bot knows a message carried no summary; that the message keeps the age it was sent with; what an edit's failures mean; the name of the mark; what the bot's line says.
