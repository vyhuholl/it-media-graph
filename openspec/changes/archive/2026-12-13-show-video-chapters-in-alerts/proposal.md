# Proposal

## Why

A YouTube alert says that a video is doing unusually well and links it; what the reader then wants is what is in the video and where. About a third of the videos that raise alerts carry a chapter list in their description — on the working database on 2026-12-13, 57 of 176 alerted videos, a median of eleven timestamps — and the alert shows none of it. The description is stored already: `videos.list` is asked for it on every reading and an alert reads the payload when it is sent. The Data API has no field for chapters of its own.

## What Changes

- **An alert carries the chapter list of its video's description.** Where the stored description of a video lists chapters — three or more consecutive lines that open with a timestamp — the message carries the list after its link to the video: under «🕐 Таймкоды», a timestamp and its chapter's title to a line. Each timestamp is a link to that moment of the video.
- **Read where the message is rendered, stored nowhere.** As the title, the channel and the summary are: the list is taken from the stored description at the moment of sending, so it is in the message an alert first sends. No collection, no table, no revision, no grant, no Job and no edit of a message.
- **In an alert sent alone and in each entry of a digest,** where the summary is carried. Not in a daily summary's entries, a weekly list, the second wind or the top comments.
- **Whatever its first timestamp.** YouTube accepts a list as chapters only where the first is `0:00`; six of the 57 lists met on alerted videos start later and are carried all the same.
- **Bounded.** At most thirty lines and a thousand characters an alert, counted as the reader sees the list; a chapter's title at most eighty; and what the message has room for beside the rest of it, so that the fold note stays its last line. Past any of them the list is cut and its last line says how many more the video lists.
- **No message carries more than sixty entities** — links and styled spans, as Telegram counts them. An alert alone stays within it by its bounds; a message of several entries is split so that each of its parts does.
- **Not in this change:** chapters YouTube generated itself where the author listed none, which the site alone gives; a timestamp written inside a line rather than at its start; a list added to the description after the message was sent, which the message does not gain unless it is redrawn for a summary; Telegram's alerts, a post having no chapters.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `youtube-alerts`: two requirements are added — an alert carries the chapter list of its video's description where it lists one, where in the message; and how the list is cut.
- `alert-delivery`: one requirement is added — no message carries more than sixty entities, so that no part of a digest is one Telegram refuses.

## Impact

- **Code**: a pure reader of the payload beside `facts_of` in `derive/yt_videos.py`; `YtEvidence` in `db/yt_alerts.py` carries the list, from the payload it already selects; `render_youtube` and `message_parts` in `bot/render.py`; `YoutubeQueue.render` hands the list over. The collectors, the scoring pass, the summary edit's pass, the bot's database role and the restore change in nothing.
- **Schema**: none. `yt_raw_videos.payload` already holds the description and `itgraph_bot` already reads the column.
- **Deploy**: the image and nothing else — no setting, role input, secret, outbound label or workload. A rollback is the previous tag.
- **Telegram**: its limits on a message's entities are not documented; bot developers report that a hundred are taken and the rest dropped, and `Entities_too_long` somewhere past nine thousand characters of text with its markup. No message comes near them: an alert alone carries at most 33 entities and a part of a digest at most sixty. The e2e's stand-in for the Bot API enforces none of it; the bound holds by construction and is counted in tests.
- **Volume**, read on the working database on 2026-12-13 (aggregates): 57 of 176 alerted videos list chapters — a median of 11 lines and 409 characters, a 90th percentile of 29 lines and 971 characters, at most 61 lines and about 3,000. Thirty lines and a thousand characters carry about nine lists in ten whole. The digests in the base hold one to three alerts.
- **Documents**: `src/itgraph/README.md` (Alerts and bot); the docstrings of `derive/yt_videos.py`, `db/yt_alerts.py` and `bot/render.py`.

## Assumptions

Her request fixed the rest: the list is ready in the message an alert first sends, with no new Job and no edit of a message. Decided by the operator on 2026-12-13, in the explore before this change: a list is carried whatever its first timestamp; each timestamp is a link the bot sends and not a timecode a client finds in the text; the list follows the link and precedes the note on folded alerts; thirty lines, a thousand characters and a title of eighty; at most sixty to a message.

**Not covered by the requirements.** Chosen in `design.md`, to be read there: what a line must open with to be a chapter's; that the longest run of such lines is the list; how a list is cut and what its last line says; that the bound on a message counts styled spans and bare links as well as timestamps; that a message redrawn for a summary carries the chapters listed since it was sent. Decided by the operator at apply on 2026-12-13, on two the design had left open: the thousand is counted as the reader sees the list, and the list yields to the room the message has; the bound of sixty is proven by a test of thirty-one short entries.
