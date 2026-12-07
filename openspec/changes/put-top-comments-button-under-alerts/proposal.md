# Proposal

## Why

Since `reply-to-alerts-with-top-comments` the bot sends a message with the top comments under every alerted post or video as soon as its comments are read — about 4.6 messages a day at the rates of the last week, as many as Telegram's own alerts — and the operator reads them as noise: by then the alert has been read, and the top is wanted at hand when it is wanted, not announced when it arrives.

## What Changes

- **The top comments move under a button.** Under the message of every alert sent on its own about a post or video, one button — «👄 Топ комментариев» — is put once a reading of its comments has stored some. It is put by editing that message's keyboard: no message is sent, nothing arrives in the chat, and nothing is counted. Where the top is already stored when the alert is sent, the button is put in the pass that sent it.
- **A press sends the top.** One message with the top of the thread, as `itgraph comments` prints it and stored nowhere — as a reply to the message the button is on, into the topic that message is in, whatever the hour. The button stays: a later press sends the top as it is then, the newest reading's. A press with nothing to show is answered by a short notice and sends no message.
- **A digest carries no button.** An alert carried by a digest gets none; `itgraph comments` remains the way to those.
- **An alert's message the chat no longer holds is given up.** A button is put under a message at most once; an edit that fails for any other reason is tried again and holds back no other alert's.
- **The mark is renamed.** `comments_sent_at` on both queues, which recorded a message sent, becomes `comments_button_at`, which records a button put. One revision, a rename and nothing else.
- **Removed:** the follow-up message and the pass that sent it; the reply under a digest's part; the rule that of several alerts about a post the newest is answered; the reply parameter of the bot's send.
- **Not in this change:** a button under a digest; anything about how comments are read or how the top is worked out; `itgraph comments`; any button but this one under an alert.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `alert-comment-followups`: rewritten around the button. Five requirements on the message that followed an alert are removed; eight are added — when the button is put and under which alerts, that it is put once, that putting it sends nothing, what a press sends and where, that a press counts nowhere, and a press with nothing to show. The four on the message's text stay as they are.
- `alert-delivery`: "Alerts Carry No Buttons" — an alert sent on its own carries the one button once its top comments are stored, a digest none; "The Bot Writes Only Delivery State And Offer Decisions" — the alert's mark is the moment the button was put.
- `database-backups`: "A Restored Copy Clears Alert Message Ids And Open Decisions" — the ids are cleared so that no button is put under a message of another chat; the statements and the read-back do not change.

## Impact

- **Code**: the bot's pass edits a message's keyboard instead of sending; the sender gains that call and loses its reply parameter; a new handler for the press beside the review buttons; the due statement of each queue takes every alert sent on its own and no digest's. The renderers of the message, the collectors, the refresh and `itgraph comments` are untouched.
- **Schema**: one revision renaming a column on `tg_alerts` and `yt_alerts`; the bot's column-listed `UPDATE` on `yt_alerts` follows the column. The downgrade renames it back.
- **The restore**: `neutralise.sql` and `readback.sql` change in nothing.
- **Deploy**: the image and nothing else — no new setting, role input, secret, outbound label or workload. A rollback is the revision down and then the previous tag: the previous image reads the column by its old name.
- **Volume**, at the rates of the last week (aggregates): about four silent edits a day where about 4.6 messages went — 29 buttons in place of 35 messages; the six of a digest get none.
- **Documents**: `src/itgraph/README.md` (the Alerts section: the paragraph on buttons and the one on the follow-up; "Bot database role"), `docs/PLAN.md` (its rule that a sent message is never edited), the docstrings of the bot and the models.

## Assumptions

Decided by the operator on 2026-12-07, in the explore before this change: the button is put by editing the alert's message when the reading lands, not only where the top is there at send — which on Telegram it never is, the scoring window being 9.5 hours and the first reading at 48; a digest carries no button. Confirmed by the operator as well: the button stays after a press and a press records nothing; every alert sent on its own about a post gets its own button; the edit and a press happen whatever the hour; an alert whose message was deleted is given up; a press with nothing to show is a notice; the mark is renamed; the capability keeps its name.

**Not covered by the requirements.** Chosen in `design.md`, to be read there: the button put by the pass alone, also where the top is there at send; what data the button carries; how a message the chat no longer holds is told from an outage; that an alert already answered by a follow-up message gets no button; at most ten edits a pass; the notice's wording.
