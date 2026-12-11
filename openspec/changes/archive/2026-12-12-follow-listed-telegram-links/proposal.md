# Proposal

## Why

The reader of channel links read its first 53 channels on 2026-12-11, by hand, on the working database. Ten list no links. Seven list a link to Telegram. Of those seven, three link to a channel the inventory holds — and each of the three pairs was a confirmed family already, found by the name signals or by the videos — and five link, by eight links, to usernames the inventory holds under no name: three conferences' channels with their chats, another channel, and a bot. On the same 53 channels the descriptions alone find one link to a channel the inventory holds.

So the list is worth little as a proof of a pair with what the inventory already holds, and a good deal as a way to find the Telegram channels the inventory lacks — each arriving with its YouTube side already in the inventory. Today such a link leads nowhere: the reader stores the page and stops, and the description signal counts a link that names no channel of the inventory and proposes nothing. Seventeen stored descriptions link to a Telegram channel the inventory does not hold, and are dropped the same way.

The operator's decisions of 2026-12-11, on that reading:

- a link to a Telegram channel or chat the inventory does not hold makes a candidate at once;
- the reader runs on a schedule, daily, beside the command by hand;
- a link in a description takes the same route as a listed one;
- a channel is read once: the set of its links rarely changes.

## What Changes

- **A link a YouTube channel wrote is followed.** A `t.me` link — among the links its page lists or in its stored description — that names by a username a channel the inventory does not hold is parked by the derivation ahead of the queue of mentioned names, resolved by the collector's turn at resolution, and enters the inventory as a candidate under a discovery source of its own. A bot or a person behind the name is refused, as a resolution refuses one. The card that follows decides the pair and the candidate together, as cards do.
- **The link signal reads the listed links.** The cross-platform signal that reads a description's links reads a YouTube channel's listed links beside its description, with the same strength; the evidence says where the link was, and so does the card.
- **The reader runs daily where a key is configured,** bounded by a limit of the role's. A page that fails three runs in a row is shelved, so one channel of an unseen shape cannot hold every later run.
- **Not here:** a channel read a second time; a Telegram channel proposed as a pair's side without a record, since a pair names it by its id; invite links and bare ids followed; graphs and alerts of the reader's own.

## Capabilities

### New Capabilities

- `telegram-link-candidates`: the Telegram channels that YouTube channels of the inventory link to, in the links their pages list or in their descriptions — the name parked ahead of the mentioned, resolved once, and entered as a candidate for review.

### Modified Capabilities

- `telegram-rising-candidates`: a linked name is resolved by the poll loop ahead of the rising head, after a pair's channel.
- `cross-platform-affiliation`: "Description Link Signal" reads a YouTube channel's listed links beside its description.
- `affiliation-offers`: "A Card Names The Pair And Says Why" says where the YouTube channel's link was.
- `youtube-channel-links`: "Not Scheduled" is removed — the schedule is the deploy's to state; the channels due leave out a shelved one; a failure counted three times shelves its channel; the line counts the shelved.
- `collection-deploy`: the reader's job, daily where a key is configured.

## Impact

- **Code:** the derivation in `derive/tg_edges.py` parks the names and `db/tg_edges.py` orders them; `tg/resolve.py` creates the candidate under the link's source; `tg/rising.py` gives a linked name its turn. `affiliation/signals.py` and `affiliation/detect.py` read the listed links; `bot/family.py` words the clause. `yt/channel_links.py` and `db/yt_channel_links.py` shelve a channel whose page keeps failing. The role gains the job, in `deploy/ansible/itgraph`.
- **Schema:** one revision — the table `tg_pending_link_sources`, the value `youtube_link` of `tg_discovery_source`, the column `listed_link` of `affiliation_candidates` with the bot's grant on it, and the table `yt_channel_link_failures`.
- **Tests:** the derivation on stored readings and descriptions, the queue's order, the loop's turn, the signal over the listed links, the card's clause, the shelving, the role's job; the e2e's check of the reader is reworded.
- **Deployment:** a CronJob, `itgraph-yt-channel-links`, and two inputs of the role, its schedule and its limit. It exists only where a YouTube key is configured, as the subtitles' job does; a test environment has none, so the job is first seen in production.
- **The first names:** the collector resolves at most `resolution_cap` names in 24 hours, ten by default, twenty minutes apart. The names the stored readings yield are resolved at that pace, ahead of the rest, or at once by `itgraph tg resolve` by hand, which takes them first.
- **Docs:** `AGENTS.md`, `src/itgraph/README.md`, `deploy/runbook.md`.
- **The restore:** `tg_pending_link_sources` holds usernames that YouTube pages published and YouTube channel ids, as `tg_pending_mentions` holds usernames that posts did; `yt_channel_link_failures` holds a channel id, a count and the reader's own error. Nothing a person is named by is stored: a name that resolves to a person is refused and its answer is kept nowhere. Nothing is neutralised and the read-back needs no entry.
