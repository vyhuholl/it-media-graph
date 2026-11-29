# Design

## Context

See proposal.md for why. What shapes the approach:

- **The session has one holder.** Every Telegram request comes from the poll loop, which already spends its idle moments — when no channel is due — on a page of a new seed's history (`_walk_once` in `tg/watch.py`) and on one resolution from the rising ranking. Nothing else may touch the session. A comments read is therefore a third idle turn of that loop, on the same terms.
- **The YouTube key lives in the refresh already.** `itgraph yt refresh` runs daily, holds the key, spends from the general pool and ends with the late readings of past uploads (`_late_readings` in `yt/refresh.py`). The watch pool, which the poll loop books everything against, spends 2,800–2,925 of its 3,000 units a day.
- **Each raw layer has one way of keeping things.** Telegram's is immutable: a payload is stored once and readings are appended (`tg_raw_messages`, `tg_message_metrics`). YouTube's is refreshed: a payload is overwritten in place and deleted when YouTube stops returning it, while a statistics reading is appended.
- **What names a person is removed before anything is written** (`without_people` in `tg/payload.py`), and the restore's read-back (`deploy/ansible/itgraph/files/readback.sql`) looks for it by type in every payload table it knows.
- **Telegram's own client already knows the path.** To read a post's comments Telethon calls `messages.getDiscussionMessage` on the post, takes the discussion chat out of the response's `chats`, and pages `messages.getReplies` over the chat (`_get_comment_data` in `telethon/client/messages.py`). `GetRepliesRequest` takes no sort argument: there is no top order on the server's side.
- **Sizes, measured.** Telegram: 38k public threads with 620k comments in all history, 63% of the threads with ten comments or fewer; about 690 new comments a day. YouTube: 39,659 videos with comments, 222 new videos a day, about 130 of them with comments.

## Goals / Non-Goals

**Goals:**

- A read is isolated: one thread's failure costs that thread, never the loop or the refresh.
- Due-ness is cheap: the idle turn asks a small indexed table, never the raw layer.
- Everything about a commenter is gone before the first byte is written, on both platforms, and a restored copy that holds any of it fails its read-back.
- The top is a function of stored rows: changing the rule later moves no data and refetches nothing.

**Non-Goals:**

- No monitoring series, bot button, embedding or alert on comments — each a later change.
- No per-comment identity of any kind, not even hashed: the commenter graph PLAN.md once planned is not this.
- No reply of a YouTube thread beyond those its page carries.

## Decisions

### Decision 1: Five tables, keyed by what they derive from

| Table | A row is | Kept |
|---|---|---|
| `tg_comment_threads` | a post seen with comments: `channel_id`, `msg_id`, `published_at`, `newest_comments`, `last_attempt_at`, `first_read_at`, `first_stored`, `second_read_at`, `second_stored` | updated in place; gone with the post |
| `tg_raw_comments` | a comment as read: `channel_id`, `msg_id`, `comment_id`, `read_at`, `payload` | never updated; gone with the post |
| `tg_unreadable_chats` | a channel whose discussion chat refused: `channel_id`, `refused_at`, `reason` | kept |
| `yt_raw_comment_threads` | a thread: `video_id`, `thread_id`, `position`, `read_at`, `payload` | replaced by a later read; gone with the video |
| `yt_comment_reads` | a video's readings: `video_id`, `first_read_at`, `first_stored`, `first_total`, `second_read_at`, `second_stored`, `second_total` | updated in place; gone with the video |

Every key cascades from the raw row it derives from — `tg_raw_messages` for the first three, `yt_raw_videos` for the last two — so a video or post YouTube or the operator removes takes its comments with it, as it takes its readings and its embedding.

*Why a state row rather than a row per read.* There are exactly two readings, at ages the spec fixes. A row per read would need a second lookup to learn whether a post is due; the state row answers that from one index. The two pairs of columns are the record of each read, a read that stored nothing included.

*Alternative:* per-read rows in the style of `tg_message_metrics`. Rejected because a due query over them is an anti-join over 3.9M readings on every idle tick.

### Decision 2: A post joins the schedule where the loop learns it has comments

`poll_channel` already stores a reading for every live post. In the same transaction it upserts a `tg_comment_threads` row for each reading whose comment count is above zero — the publication time comes from the payload it has just encoded. That is fetching and storing, which is all the loop does (`metric-snapshots`, "The Watch Loop Derives Nothing"): no edge, score or alert is written.

*Why here.* The count is known at this point and nowhere cheaper. Asking the raw layer instead means a scan of 314k payloads, or of the readings, every idle minute, to find a few hundred posts.

*The backfill.* Posts no poll ever saw with comments — the history before the release, and the recent posts of channels too busy for any poll window to reach — have no schedule row. While `comments_backfill_enabled` is on, the idle turn first seeds the schedule from the raw layer: one bounded page of seed posts whose payload's thread header carries a count, of any age, newest first, that have no row yet. One page per turn, so the scan is paid in slices. Only readings of posts past the late horizon count against the day's limit: a younger one is a tracked post's read, which no limit bounds.

### Decision 3: What is due, and in what order

A Telegram post is due when its channel is a seed and not in `tg_unreadable_chats`, `newest_comments` is above zero, it is inside `watch_late_horizon_days` or the backfill is on, its last attempt is an hour old or older, and:

- no first reading and its age has reached `comments_first_age_hours` (48), or
- a first reading and no second, and its age has reached `comments_second_age_days` (7).

Due posts are taken newest first — which is also the backfill's order. A reading taken at or after the second age counts for both, so a post the loop finds late is read once.

A YouTube video is due on the same shape with `youtube_comments_first_age_days` (7) and `youtube_comments_second_age_days` (28), its count being the newest reading's comments, or the payload's `commentCount` where no reading is held. The backfill off, nothing past `youtube_watch_horizon_days` is due; on, every stored video of a seed is, whatever its age. It is the comments switch that decides, on both platforms alike — not the history walk's, which keeps uploads fresh and says nothing about their comments. The refresh asks once a day and takes them newest first until the ceiling.

*Why newest first.* A late reading is worth more than an old one, and a backfill that runs out of patience should have covered the recent past.

### Decision 4: Two requests of our own, each through the flood handling

The idle turn takes the channel's peer from the session alone (`cached_peer`, as a poll does) and then issues, each after a gap and each wrapped in `waiting_out_floods` with the loop's recorder:

1. `GetDiscussionMessageRequest(peer, msg_id)` — the root is the lowest-id message of the answer, the chat the one `Channel` in its `chats` whose id the root's `peer_id` names;
2. pages of `GetRepliesRequest(peer=chat, msg_id=root, offset_id=…, limit=100)`, the first from `offset_id = 0`, each next from the lowest id and its date — the offsets Telethon's own iterator sets — until a page comes back short. A page that does not move past the offset, or a read that passes the count the schedule last saw by more than two pages, ends the read with a warning: the bound is what keeps a misunderstood offset from asking for one thread forever.

*Why not Telethon's `iter_messages(peer, reply_to=post)`.* Its iterator issues its own pages, so a page could not be sent through `waiting_out_floods`: a `FloodWaitError` met mid-thread would surface where `classify` files it as a transient failure — the exact mistake that helper's docstring warns against. Our own requests also hand back the discussion chat, and store the whole thread in one transaction once it is read.

*The chat's peer* is taken from the discussion response and goes into the session with every response's entities (`session.process_entities(result)` after each request). No username is resolved; the daily quota is not touched.

### Decision 5: What each failure costs

Matched by class name, as `classify` does, since Telethon generates its error classes.

- **A refusal** — `ChannelPrivateError`, `ChannelForbiddenError`, `ChatForbiddenError`, `InputChannelPrivateError` — records the channel in `tg_unreadable_chats` with the class as the reason. No post of that channel is asked for again; nothing is joined.
- **A post gone** — `MsgIdInvalidError` — is recorded as a reading that stored nothing, so the post is not asked for again.
- **A transient failure** — a timeout, a server error, a connection error, a peer the session does not hold — sets `last_attempt_at` and leaves the post due: tried again an hour later, as a walk is.
- **A rate limit** is slept off and recorded inside `waiting_out_floods`; one longer than `flood_abort_threshold` returns to the loop as a halt, and `_postpone` slides every poll past it, as for a poll that met it.

The read is stored only once every page is in: one transaction for the state row and every comment row, all under one `read_at`. A thread half read is stored nowhere and stays due.

### Decision 6: The comment is a post, to the privacy rule

A Telegram comment is a `Message`, and goes through `encode_payload` as a post does. What it keeps is what the rule leaves: its text, its date, its reactions, `reply_to.reply_to_msg_id`, and `quote_text` where there is one. What goes is the author's account, the name of the user it answers and any user among recent repliers and reactors. The comment cases join `tests/people_cases.py`.

### Decision 7: One request a video, its author fields never requested

`commentThreads.list` with `part=snippet,replies`, `videoId`, `maxResults=comments_cap`, `order=relevance`, `textFormat=plainText`, and a `fields` naming only what a stored comment holds: each comment's `textDisplay`, `likeCount`, `publishedAt`, `updatedAt`, `parentId`, `channelId` and `authorChannelId`, with `id`, `snippet.totalReplyCount` and `pageInfo.totalResults`. `authorChannelId` is asked for because the author's mark is decided from it; display name, avatar and channel URL are never asked for at all. `COSTS` gains `commentThreads.list` at a unit.

The mark is `by_video_owner`, a key of the project's own in each comment's snippet, true where the comment's `authorChannelId.value` equals its `channelId` — the channel that made the video. Then every comment's four author fields are made null, the video's own channel included, whether or not YouTube sent them. One function does both, and a test holds it to the read-back.

*Why the channel ids.* A channel is not a person by this project's rule and the video's channel is already stored; comparing two channel ids says nothing about anyone else. Keeping the author's fields only where they equal the video's channel was considered and set aside: it stores a display name and an avatar for no gain over one boolean.

*Three answers that are not failures:* 404 removes the video as every other request does; `commentsDisabled` is recorded as a reading that stored nothing; an exhausted or spent pool stops the step as it stops the late readings.

### Decision 8: The step, the ceiling and the record

`_read_comments` runs in `refresh_channels` after `_late_readings`, from the same client and the general pool. Before each video it asks the ledger how many units `commentThreads.list` has booked this quota day, and stops at `youtube_comments_daily_units` (3,000): the ceiling counts what was booked, retries included. What it leaves is due again tomorrow. Each video is committed before the next. `RefreshSummary` and `yt_refresh_runs` gain `comments_due` and `comments_read`, as they carry the late readings' counts.

*Why the ledger and not a count of reads.* Units are what the pool runs out of, and a request that failed after booking spent one.

### Decision 9: The top is three pure functions

`derive/comments.py` holds the rule and nothing else: `top_count(total)` — `clamp(ceil(k·C), floor, cap)` with `comments_share`, `comments_floor` and `comments_cap`; the Telegram order — reactions descending (`_reactions_of`, summed), then `date` ascending, then the comment's id; the YouTube order — `position` ascending. `db/comments.py` loads a post's or a video's newest reading and counts: for Telegram every row at the newest `read_at` and the stage's `stored`; for YouTube every thread row and the newest stage's `total`.

`itgraph comments <link or id> [--limit N]` is their one caller in this change: it reaches nothing beyond the database, prints the channel and date, the count and when it was read, then each comment with its date, its reactions or likes and its text in full; a YouTube thread's replies are indented under it, the author's marked. `--limit` replaces the worked-out number and is bounded by what is stored.

### Decision 10: The read-back learns the new kind

`readback.sql` gains the two payload tables — `tg_raw_comments` and `yt_raw_comment_threads` — in its `payloads` list, and one entry in `people`: a YouTube comment's author, found by its four fields being anything but null. Comments neutralise nothing and act on nobody, so `neutralise.sql` is not touched. `tests/test_neutralise.py` extends as it does for every table: the comment cases fail the read-back as received and pass it once cleared.

### Decision 11: The backfill is one switch, in the role

`comments_backfill_enabled` defaults to off in `config.py`. It is the one new setting the role names, as `itgraph_comments_backfill_enabled`, because it is the one the operator will turn on by hand; the ages, the ceiling, the backfill's daily limit and the rule's three numbers keep their defaults in code until one needs changing. The validators hold `comments_floor` at or below `comments_cap` and `comments_cap` at or below 100, which is the API's page.

## Risks / Trade-offs

- [The server may refuse a non-member in a private discussion group, closing 268 of 439 channels.] → The refusal is one recorded row and no further requests; the first day of readings gives the real coverage, and nothing is reworked if it is the public 167 alone.
- [`messages.getReplies` and `messages.getDiscussionMessage` have not been asked at this rate before.] → One thread per idle moment after a gap, every request through `waiting_out_floods`, a halt that slides the whole schedule, the backfill under `comments_backfill_daily_reads` (2,000), and the method of any wait in `tg_flood_events`.
- [The backfill's seeding scans the raw layer.] → One bounded page a turn, and only while the backfill is on.
- [Storage: ≈1.1 GB for Telegram's public history and ≈0.45 GB a year, about 1.4 times that if private chats read; under 0.5 GB of YouTube threads.] → Bounded by the top-50 threads a video; the full dumps grow with it; the operator sees the size after the first backfill day.
- [`GetRepliesRequest` pagination as understood here could be wrong.] → Pinned by a fake with 250 comments over three pages, and checked on the first production day against the thread's own count before the backfill is switched on.
- [A `fields` name YouTube does not know fails the whole request.] → A saved answer fixture under `tests/fixtures/` pins the names; a failure stops the step and is recorded as a failed refresh, not an empty reading.
- [A group without reactions ranks its comments by age alone.] → Accepted by the operator; the share of such groups is read from the first days, and a reply count from the kept `reply_to` is a free second key if it is large.
- [The first reading is at 48 hours, an alert at two.] → A button pressed early finds nothing; that is the next change's question, and the loader already answers "nothing read" for it.

## Migration Plan

1. Merge; the release tag carries the migration: five tables, two columns on `yt_refresh_runs`. Nothing is rewritten and no payload changes; the downgrade drops the five and the two columns.
2. The deploy changes only the image and one role variable, off by default. The loop and the refresh find nothing due for 48 hours and 7 days respectively, so the first days are quiet by construction.
3. The first readings are read with `itgraph comments` on a few alerted posts; the counts in the loop's line and the refresh's record are compared with `tg_unreadable_chats` and `yt_comment_reads`.
4. The backfill is switched on, Telegram first, when those agree. Rollback is a redeploy of the previous tag: the tables stay and are read by nothing.

## Not covered by the requirements

Chosen in this design, not by the operator:

- The schedule table and the poll's upsert into it (Decisions 1 and 2).
- Our own two requests rather than Telethon's iterator (Decision 4).
- The four refusal classes, the hour before a transient failure is retried, and a post gone recorded as an empty reading (Decision 5).
- `by_video_owner` as a key inside each comment's snippet, and `channelId` as the id the author's mark is compared with (Decision 7).
- The ledger, not a count of reads, as what the ceiling measures (Decision 8).
- `comments_backfill_daily_reads` at 2,000, and the switch as the only setting the role names (Decision 11).
- What `itgraph comments` prints.

## Open Questions

- What share of discussion groups has no reactions on comments: read from the first days, and it changes no spec.
- Whether the refused chats would open with a subscriber's account: not asked here; the account never joins.
