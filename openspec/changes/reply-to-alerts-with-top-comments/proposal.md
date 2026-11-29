# Proposal

## Why

Since `add-top-comments` every post and video that has comments carries its top comments as stored text, and the only way to read them is `itgraph comments` on a command line — away from where the operator meets the post, which is the bot's alert about it. They cannot ride on that alert: an alert always outruns the first reading (Telegram: the alert within hours of publication, the reading at 48 hours; YouTube: the alert from three hours to seven days, the reading on day seven), so when the alert is sent there is nothing to show.

## What Changes

- **A follow-up to an alert with the post's or video's top comments.** When the first comments reading of a post or video an alert was delivered about stores at least one comment, the bot sends one message with its top comments — the top `itgraph comments` prints, worked out the same way and stored nowhere. The message replies to the message that carried the alert. One follow-up per post or video: the second reading sends nothing.
- **An alert carried by a digest counts.** It is answered under the digest's part that carried it. A post or video with an alert sent on its own is answered under the newest of those instead. A folded alert, an alert never sent and one sent before this change get none.
- **The bot records which message carried an alert.** Both alert queues gain the id of the message an alert was delivered by, written as the alert is marked delivered — its own message, or the digest's part.
- **The message.** «Топ комментариев», the channel or the video's title and channel, and the link to the post or video; then each comment in the top's order with its reaction count — likes on YouTube — and its text in italics. A count of zero shows no count. A comment without text is a link to the comment. No link in the message shows a preview. A top too long for one message goes as one message: as many comments, whole and in order, as fit, and a last line saying how many were left out.
- **Not an alert.** The follow-up waits out its destination's quiet hours, counts towards no daily cap, is held for no digest and appears in no daily summary. It goes to the topic its alert went to.
- **The bot reads the comments tables and nothing more of them;** a restored copy forgets every recorded message id, so no follow-up of the dump leaves a copy.
- **Not in this change:** a follow-up on the second reading; a digest over comments (PLAN.md's); anything about how comments are read or how the top is worked out; `itgraph comments`.

## Capabilities

### New Capabilities

- `alert-comment-followups`: the message that answers an alert with the top comments of the post or video it is about — when it is sent, which message it answers and where, what it says, and what it never counts as.

### Modified Capabilities

- `alert-delivery`: the bot's writes gain, on either alert queue, the id of the message that carried an alert and the moment its top comments were sent; the comments of either platform stay outside what it may write.
- `database-backups`: a restored copy has every recorded message id cleared before its bot starts, and the read-back fails while one remains.

## Impact

- **Code**: the bot's sender returns the message id and takes the message to reply to; delivery records it on both queues, digests included; a new pass in the bot's poll, fed per platform by one query over the alerts and the comments schedule; the message's rendering, with its packing. Collectors, the refresh, the top's rule and `itgraph comments` are untouched.
- **Schema**: one Alembic migration — `message_id` and `comments_sent_at` on `tg_alerts` and `yt_alerts`, `SELECT` on the four comments tables for the bot's role, and the two columns in its column-listed `UPDATE` on `yt_alerts`. The downgrade drops the columns and revokes.
- **The restore**: `neutralise.sql` clears the message ids of both queues; `readback.sql` fails while one remains.
- **Deploy**: the image and nothing else — no new setting, role input, secret, outbound label or workload.
- **Volume**, at the alert rates of the last four weeks (aggregates): about 3.5 follow-ups a day on Telegram, as readings land between 07:00 and 21:00; about 4 a day on YouTube, in two batches — when quiet hours end for the alerts sent on their own, and after the digest for the rest. On YouTube three follow-ups of five answer a digest.
- **Documents**: `src/itgraph/README.md` (the Alerts and the bot-role sections), `docs/PLAN.md` (its comments paragraph).

## Assumptions

Decided by the operator on 2026-11-29, in the explore before this change: alerts carried by a digest are answered; the first reading alone; of two alerts sent on their own the later is answered; one message for a top that outgrows it; a zero count shows nothing; no replies and no author's mark on YouTube; not an alert for the quiet hours and the cap; a deleted alert still gets its message. Confirmed by the operator as well: a post or video with an alert of its own and one in a digest is answered under the alert of its own; there is no minimum of comments — a post with one has its one shown.

**Not covered by the requirements.** Chosen in `design.md`, to be read there: the moment a post was answered kept on the alert answered rather than in a table of the bot's own; a comment that alone is longer than a message is cut at its end; a comment without text where no link to it exists is left out; what a failed send costs; the order the due follow-ups are sent in.
