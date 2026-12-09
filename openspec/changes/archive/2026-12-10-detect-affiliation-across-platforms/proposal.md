# Proposal

## Why

A family today ends at its platform. On 2026-12-03 the bot offered «📈 Растёт» a YouTube channel that belongs to a Telegram family: its card counted that family among the two referring to it, because nothing in the system knows that the family's Telegram channels and this YouTube channel are one author. Affiliation is detected, offered and confirmed inside each platform (`channel-affiliation`, `youtube-affiliation`, `affiliation-offers`); across the platforms nothing proposes a pair, and YouTube's rising ranking counts a family of one platform and a family of the other as two (`youtube-rising-candidates`). The operator asked on 2026-12-09 for the same semi-automatic loop across the platforms: signals propose pairs, she confirms or rejects on a card, and a confirmed pair is a family with everything that follows.

Measured on the working database at capture time (aggregates): 153 pairs would be proposed — 101 between two seeds, 37 with a Telegram candidate on a side, 9 naming a YouTube channel the inventory does not hold — over 123 Telegram families and 111 YouTube channels. On their own: a description link 28, the same handle 31, the same title 38, a shared token 48, a family's posts linking the channel 47, a channel's videos linking the Telegram side 89. Of 16 YouTube rising offers sent by then, 3 went to a channel that is a Telegram family's own.

## What Changes

- **Two faults of the Telegram reader go first, each in a commit of its own.** `derive/references.py` reads the domain of a contact e-mail as a handle — `name@example.com` proposes `@example`; on the working database 37 of 65 raw description pairs were that, and one made by it was confirmed on 2026-07-30 (rejected by the operator the day it was found). An e-mail is no longer a mention. The file is renamed `derive/tg_references.py`: it reads Telegram alone and sits beside `yt_references.py`, as the naming rule says.
- **A third table of pairs, across the platforms:** `affiliation_candidates` — a Telegram channel and a YouTube one with the signals' evidence, the score and the decision — and `affiliation_runs` for the runs that measured them. No prefix, by the naming rule: the table belongs to neither platform. The YouTube side has no foreign key, since a pair may name a channel the inventory does not hold.
- **Six signals over the stored data.** A description link in either direction — on YouTube a `t.me` link; the same handle; the same title; a shared token, its carriers counted on each platform apart; a Telegram family's own posts linking the YouTube channel — 10 posts on 10 distinct days and 70 % of the family's named YouTube links; and a YouTube channel's videos linking the Telegram channel or its discussion chat — 5 videos. Any one proposes a pair; the weights rank.
- **One family across the platforms.** A new view `channel_families` is the transitive closure of the confirmed pairs of all three tables, keyed `tg:<id>` and `yt:<id>`; `tg_channel_families` and `yt_channel_families` become its projections with their columns unchanged, so every reader, metric and detector sees the same families and none of them changes.
- **YouTube rising counts one family once.** A Telegram seed and a YouTube seed of one family referring to the same channel are one family.
- **The unattended detection offers pairs across the platforms too:** `itgraph offer-families --source cross`; the card goes to Telegram's topic and says whom the confirmation joins; «Да» and «Нет» decide as on the other cards; a candidate's card goes under it; `itgraph apply-reviews` applies both. A confirmation whose YouTube channel the inventory does not hold creates that channel's record as a `candidate`, and the card under the pair's reviews it.
- **The commands of `merge-affiliation-commands` take `cross`:** `itgraph affiliates --source cross` prints the report, `itgraph family tg:@name yt:@name` records a decision for a pair across the platforms, a group naming channels of both platforms records every pair among them, and `--reject-all` covers the third list.
- **A Telegram link in YouTube text may be read by name for this detection** — the operator's decision of 2026-12-09. The mention graph still counts such a link and never turns it into a reference.
- `affiliation_candidates` joins the inventory dump; the restore neutralises the third offers table as it does the other two.

Not in scope: a third platform; either platform's own signals; the dormant YouTube candidate queue (`itgraph yt tg-candidates`), which reads the same links for another question — rising asks who else linked lately, affiliation asks who always links; a podcast's hosts, which the operator decides on each card.

## Capabilities

### New Capabilities

- `cross-platform-affiliation`: a pair of a Telegram channel and a YouTube one — the signals, what is stored, the report, what a confirmation creates, and how the family command states a pair across the platforms.

### Modified Capabilities

- `affiliation-offers`: where a cross pair's card goes and what it says; a YouTube side the inventory does not hold; what a confirmation and the card under it create.
- `affiliation-commands`: `--source cross`, a statement naming channels of both platforms, the bulk rejection over the third list.
- `channel-affiliation`: "Description Reference Signal" — an e-mail is no mention; "Family Shape" — the chain may cross the platforms.
- `youtube-affiliation`: "Family Shape" — the same.
- `youtube-rising-candidates`: "Families Across Both Platforms" — one family across the platforms.
- `youtube-mention-graph`: "Forms Counted, Never Followed" — the name of a Telegram link may be read for affiliation across the platforms.
- `database-backups`: "A Restored Copy Clears Alert Message Ids And Open Decisions" — the third offers table.

## Impact

- **Code**: a new package `src/itgraph/affiliation/` (`signals.py`, `detect.py`, `run.py`); `db/affiliation.py`, `db/affiliation_offers.py`; `derive/affiliation_offers.py` gains the cross run and its applying; `db/views.py`; `db/yt_rising.py`; `db/backup.py`; `bot/family.py`, `bot/app.py`, `bot/handlers.py` take a third offers; `cli.py`; `derive/references.py` is renamed `derive/tg_references.py`.
- **Schema**: one Alembic revision — `affiliation_runs`, `affiliation_candidates`, `affiliation_offers`, four enum types of no platform, the `channel_families` view and the two views redefined, one value of `yt_discovery_source`, the bot's grants by column; the reader takes the tables through its default privileges.
- **Tests and deploy**: `files/neutralise.sql` and `files/readback.sql` gain the third table's statements with their tests; the e2e families block gains a cross pair; `src/itgraph/README.md` and the runbook.
- **For the operator**: the first run raises the whole backlog — about 150 cards at capture time, which she decided go whole — and a rollback drops the revision.

## Decisions Of The Operator (2026-12-09)

- "Often" is 10 posts on 10 distinct days and at least 70 % of a family's named YouTube links, and the reverse direction is in at 5 videos; the first run's backlog goes whole.
- A pair may name a YouTube channel the inventory does not hold, and a confirmation creates its record.
- The card goes to the Telegram chat, since the pair always has a Telegram channel, and shows whom it joins with whom: she decides on each card whether a podcast joins its main host or all of them.
- The e-mail fault is fixed in this change, and `derive/references.py` is renamed `derive/tg_references.py` in it; the table is `affiliation_candidates` with two columns of its own, `tg_channel_id` and `yt_channel_id`; two changes, released together, this one applied after `merge-affiliation-commands`.
- A Telegram link in YouTube text may be read by name for this detection, the spec amended to say so; the comment in `yt_references.py` that gave the old reason is gone by her hand, and the archived changes keep theirs.
- The dormant YouTube candidate queue is left as it is.

## Not Covered By The Requirements

Readings made while exploring, which she has not confirmed:

- A pending pair holds no rising card: only a confirmed pair makes a family.
- `--reject-all` keeps its contract of the shown pending pairs on the third list too, hidden ones staying.
- The hand `itgraph family` refuses a YouTube channel the inventory does not hold, as it refuses any unknown channel; only a proposed pair's confirmation creates a record.
- On the YouTube side a `t.me` link is read and a bare `@name` is not — there it is a YouTube handle.

Choices made while capturing, for the operator to confirm or veto:

- The names and defaults of the six weights and seven thresholds; the token's cap is applied on each platform apart.
- One pair per family and channel on the links signal, its Telegram side the member with the most links; a video's link to a channel's discussion chat counts for the channel.
- A confirmation's record is a `candidate` under a discovery source of its own, so that `discovered_via` by status stays the yield of each source.
- `channel_families` and its two projections; the Telegram rising ranking stays on the Telegram projection, which the cross pairs leave true.
- The third offers table keeps a review in two column groups, one per platform, at most one of them filled.
- A third offers module in the image of the two, not one module for the three.
