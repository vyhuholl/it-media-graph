# Design

## Context

See `proposal.md` for why and for the operator's decisions. What shapes the how:

- **Both directions of the link are already read.** A Telegram seed's own posts and the YouTube channels they name are streamed by `own_seed_posts` (`db/yt_telegram_links.py`) as `Post(channel, family, posted_at, links)` and named by `name_links` (`derive/tg_youtube.py`) through the inventory, stored payloads and the lookups in date — a seed that is not a chat, a post the channel wrote itself, a family as the unit. YouTube text is read by `derive/yt_references.py`, whose `_AT` refuses an e-mail and whose Telegram links are counted and not followed; Telegram text by `derive/references.py`, whose `_TEXT_MENTION` does not refuse one.
- **The token rule is one module.** `derive/affiliation_tokens.py` holds `read_name`, `title_tokens`, `username_tokens` and `shared_token_pairs(names, max_channels, min_coverage, excluding)`; both platforms' signals call it, each over its own inventory.
- **Each platform's detection is three files**: pure signals merged by `detect.py`, loaded and stored by `db/*_affiliation.py` (`upsert_candidates`, `record_run`, `remove_unproposed`, `list_candidates`), run by `run.py`. A candidate's evidence is one nullable column per signal.
- **A family is a recursive view per platform** (`db/views.py`): the connected components of the confirmed pairs, keyed by the smallest id of the family. Read by `family_keys` of both platforms, by `families_subquery`, by `one_family` in both offers modules and by `load_inventory`; the role metrics subtract a family's internal edges through `COALESCE(family_key, id)`. On the working database today 55 Telegram families hold two or more channels (167 channels) and 57 YouTube families do (169).
- **YouTube rising builds its own keys**: `db/yt_rising.py` writes `tg:{family}` for a post's family and `yt:{family}` for a video's, so that a family of one platform never collides with one of the other — and counts as a different family.
- **Offers are two tables and two modules of the same shape** (`db/tg_affiliation_offers.py`, `db/yt_affiliation_offers.py`: raising, the cards claimed and marked, a press recorded, the decisions applied). The bot's pass is written once over `_Families` (`bot/app.py`), one instance per platform; the handlers (`bot/handlers.py`) and the keyboards (`bot/family.py`) take `youtube: bool`. A review sits on the offer's row: a shown pair holds at most one channel that is not a seed.
- **A YouTube channel's name lives only in its channel payload**, which needs a record: `yt_raw_channels` has a foreign key to `yt_channels`. A stored video carries no channel title — of 69 820 stored videos, each `snippet` holds `channelId`, `description`, `publishedAt` and `title` — and every stored video belongs to a channel the inventory holds. A channel outside it is known by an id, through `yt_raw_lookups(kind, value, channel_id, fetched_at)`.
- **`create_channels`** (`db/yt_channels.py`) creates records for ids the inventory does not hold, under a discovery source, and leaves an existing record exactly as it is. `YtDiscoverySource` is "only what something produces": each value is written by its own command alone, so `discovered_via` by status is the yield of each source.
- **Measured on the working database (aggregates, 2026-12-09):** 153 pairs at the rules below — 101 between two seeds, 37 with a Telegram candidate on a side, 9 naming a channel the inventory does not hold, all nine through the links signal; 3 684 of 9 579 own seed posts linking YouTube name no channel; forwarded posts are 11 % of the posts linking YouTube and are not read.

## Goals / Non-Goals

**Goals:**

- A pair across the platforms is proposed, offered, decided and applied by the same machinery as a pair on one platform, with nothing true of a family that one platform's reader cannot see.
- Nothing changes for a family that stays on one platform: same keys, same cards, same rankings.
- Detection reads what is stored and nothing else, as both platforms' do.

**Non-Goals:**

- Reading a forwarded post, or a preview's text, for the links signal.
- Buying a payload for, or creating a record of, a channel a pair only names.
- Making the three offers one module.
- Any request from the detection itself.

## Decisions

### 1. The reader's fault and its name, in a commit before the rest

`_TEXT_MENTION` in `derive/references.py` gains a lookbehind that refuses the local part of an e-mail and a lookahead that refuses the dot of a domain — `name@example.com` is no more a mention of `example` than YouTube's reader finds it — and the file is renamed `derive/tg_references.py` with `tests/test_references.py` to `tests/test_tg_references.py`, the four modules and three test files that import it following. A test gives a description ending with a contact e-mail at a host whose name a channel carries as its username and asserts that no pair is formed.

*Why first and alone:* the fault is in a reader every description signal reads, and the cross signals will read it too; a commit of its own keeps a behaviour change out of a rename's diff.

### 2. Six signals, pure functions over what is loaded

A new package `src/itgraph/affiliation/` — what belongs to neither platform alone — with `signals.py` of six pure functions and `detect.py` merging them, in the image of `tg/affiliation/` and `yt/affiliation/`. `db/affiliation.py` loads and stores; `run.py` runs. What is loaded: each platform's channels with username or handle, title and description, a chat and its parent, the Telegram families; the posts of the seeds that are not chats, named; the stored videos whose title or description carries `t.me` or `telegram.`, read for their links through the same `parse_tme_link` the Telegram reader uses.

- **Description link.** Each Telegram description through YouTube's own grammar, `yt_references.read_text` and `name_links`, so that a link affiliation reads is the link rising reads; each YouTube description for `t.me` links only, a username resolved against the inventory and a `t.me/c/<id>` link by its id. One direction is 0.5, both 1.
- **Same handle.** A Telegram username and a YouTube handle equal, lowercased. Strength 1.
- **Same title.** Titles equal after the title rule's first steps — lowercased, split on whitespace, each word stripped at its edges — joined again. Strength 1.
- **Shared token.** `shared_token_pairs` once over the usernames against the handles and once over the titles against the titles, in one field, gated by coverage as on both platforms. The carriers are counted on each platform apart, and a token over the cap on either is not read: a brand with two channels here and two there is an author, not a subject. Strength as the platforms' signal gives it.
- **Links.** Over `own_seed_posts` and `name_links`: for each Telegram family and YouTube channel, the posts that name it, the distinct days, and the share of the family's named links; a pair when all three are met. One pair per family and channel, its Telegram side the member with the most links. Strength is the share.
- **Videos.** For each stored video, every `t.me` link; a username standing for a discussion chat counts for its parent. A pair at `min_videos` and above. Strength 1: a channel either says it in video after video or does not.

A chat is no carrier of the handle, title or token signal, as it is of the token signal on Telegram, and is still proposed by its description.

*Why the platforms' readers and functions:* a link that rising reads and a link that affiliation reads must be the same link, or the two will disagree about a channel's evidence; and one tokenizer is what `gate-the-shared-token-by-salience` bought. *Alternative — a reader of its own for the YouTube side, `@name` included:* a bare name in YouTube text is a YouTube handle (`youtube-mention-graph`), and one pair is all it would cost.

### 3. The score, the thresholds and the weights

The score is the weighted sum of the signals that fired. Defaults: description 1.0, same handle 1.0, same title 1.0, token 0.6, links 0.8, videos 0.8. Thresholds: the token's three as the platforms' defaults, 10 posts, 10 days, a share of 0.7, 5 videos. Every one is a run's parameter and is reported by it, as on the platforms; a share or coverage outside the range a share can take and a non-positive minimum are refused by name before anything is loaded.

The options of `itgraph affiliates --source cross`: `--min-token-length`, `--max-token-channels`, `--min-token-coverage` and `--weight-token` are the names both platforms' reports already read; `--min-link-posts`, `--min-link-days`, `--min-link-share`, `--min-videos`, `--weight-description`, `--weight-same-handle`, `--weight-title`, `--weight-links`, `--weight-videos` are its own.

*Why `--weight-same-handle` and not `--weight-handle`:* the latter is Telegram's named-handle signal's weight, another signal with the same name; under `all` one option would set two unrelated weights.

### 4. What is stored

`affiliation_runs`, as the platforms' runs tables: every threshold and weight the run used. `affiliation_candidates`: `tg_channel_id` with a foreign key to `tg_channels` that cascades, `yt_channel_id` with the id's shape checked and no foreign key, the score and the run; one nullable column per signal — the description's direction, two flags for the names, the token with its field, its shared count, its coverage and its carriers on each platform, the links' posts, days and share, the videos' count and how many came through a chat; the decision with its origin, when it was decided and the operator's note, as the platforms' tables. Four enum types of no platform: `affiliation_decision`, `affiliation_origin`, `affiliation_description_direction`, `affiliation_token_field`.

*Why two columns and not platform-blind pairs:* the operator's choice of 2026-12-09 — a foreign key and plain joins now; a third platform reshapes a small table then.

### 5. One view over three tables

`channel_families(platform, channel_id, family_key)` is the transitive closure of the confirmed pairs of all three tables, every key `tg:<id>` or `yt:<id>`:

```sql
CREATE VIEW channel_families AS
WITH RECURSIVE edges(channel_id, reached) AS (
    SELECT 'tg:' || tg_channel_id::text, 'yt:' || yt_channel_id
      FROM affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'yt:' || yt_channel_id, 'tg:' || tg_channel_id::text
      FROM affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'tg:' || channel_a::text, 'tg:' || channel_b::text
      FROM tg_affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'tg:' || channel_b::text, 'tg:' || channel_a::text
      FROM tg_affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'yt:' || channel_a, 'yt:' || channel_b
      FROM yt_affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'yt:' || channel_b, 'yt:' || channel_a
      FROM yt_affiliation_candidates WHERE decision = 'confirmed'
),
reach AS (
    SELECT channel_id, reached FROM edges
    UNION
    SELECT r.channel_id, e.reached FROM reach r JOIN edges e ON e.channel_id = r.reached
)
SELECT split_part(channel_id, ':', 1) AS platform,
       substr(channel_id, 4) AS channel_id,
       LEAST(MIN(reached COLLATE "C"), channel_id COLLATE "C") AS family_key
  FROM reach
 GROUP BY channel_id;
```

`tg_channel_families` and `yt_channel_families` are redefined with `CREATE OR REPLACE VIEW` as its projections — each platform's members of a family, keyed by the smallest id among them on that platform, `bigint` on Telegram and text collated `"C"` on YouTube, the columns they have today. The smallest id is a window over the family, so that every row stays a channel's own:

```sql
CREATE OR REPLACE VIEW tg_channel_families AS
SELECT channel_id::bigint AS channel_id,
       MIN(channel_id::bigint) OVER (PARTITION BY family_key) AS family_key
  FROM channel_families WHERE platform = 'tg';
```

`UNION`, never `UNION ALL`, as today: the pairs of a family contain cycles. `db/views.py` carries the three statements for `create_all`, and the revision its own copy.

*Why projections and not a new key in every reader:* the two views are read by `family_keys` and `families_subquery` of both platforms, and through them by both platforms' rising rankings and rising offers, Telegram's alerts, the stream of links to YouTube, the listings by family, the offers' and the detectors' own "already one family" rule and the role metrics; with the projections each of them sees a cross-platform family and none changes. A family of one platform keeps the key it has today, since its smallest id on that platform is unchanged. *Trade-off:* a Telegram channel whose only confirmed pairs are across the platforms gets a row keyed by itself, where today it has none — which `COALESCE(family_key, tg_id)` reads exactly as no row.

### 6. What the readers of a family see

Nothing changes in `family_keys` and `families_subquery` of either platform and in anything that calls them: `one_family` in both offers modules and in `load_inventory` — so a pair on one platform whose channels are one family through the other is not shown and not raised — the role metrics, `itgraph tg channels --family`, both rising rankings' keys, and Telegram's rising ranking itself, whose candidates and evidence are all Telegram's and whose family keys still partition exactly as the unified family does.

New in `db/affiliation.py`: `unified_family_keys(session)`, read from `channel_families`, and `one_family(tg_channel_id, yt_channel_id)` for the cross offers and the cross list.

### 7. YouTube rising reads the one family; Telegram rising stays

`db/yt_rising.py` reads both sides' families from `channel_families` and builds each referrer's key from it — the unified key, or the channel's own `tg:<id>` / `yt:<id>` where it is in none — in `_telegram_evidence`, `_video_evidence` and `_two_newest_readings`. `derive/yt_rising.py` is pure and takes keys as it does; its docstring, which says a family of one platform and one of the other count as two, is corrected. The tests whose fixtures hold a Telegram seed and a YouTube seed with no pair between them still hold — they are two families — and a new one gives them a confirmed pair and counts one.

*Why the unified key and not a prefix of a platform's key:* two projections of one family give it two labels, `tg:12` and `yt:UC…`; only the unified key says they are one.

### 8. The offers: a third table and a third module

`affiliation_offers` mirrors the two: the pair with its score, the card's delivery, the decision and its application, the checks that fail closed, the partial unique index that holds a pair to one live offer. The review sits on the row in **two nullable groups**, `review_tg_channel_id` with its delivery, decision, kind and reason, and `review_yt_channel_id` with its delivery, decision, kind, language and reason; a check holds at most one group started, each to its own side, and each to a confirmed pair. `db/affiliation_offers.py` is a third module in the image of the two, function for function.

*Why two groups:* the channel a confirmed pair reviews may be of either platform, and its kinds and reasons are that platform's types. *Why not one column group with both platforms' types nullable:* it would be the two groups under one name, with a check for which columns go together. *Why a third module and not one for the three:* the two differ exactly where a third differs too — what a side waits for, which topic, which review buttons — and a generic one would parametrize all of it over tables that are not the same shape. *Trade-off:* the lifecycle of a claim, a mark and a record now lives three times; the pass that calls it is written once, over `_Families`.

### 9. The bot: a third offers in the pass and in the press

`_CROSS_FAMILIES` is a third `_Families`, and `_families_of(destination)` returns a tuple: Telegram's destination takes Telegram's offers and then the pairs across the platforms', YouTube's as before. The cards are drawn by `bot/family.py`'s third renderer ("The Cards"), the keyboards' and the two handlers' `youtube: bool` becomes which of the three offers a press is on, and a third prefix, `CROSS_PAIR` with `CROSS_TG_REVIEW` and `CROSS_YT_REVIEW`, routes a press. `derive/affiliation_offers.py` gains `run_cross` — detect, buy what the raising needs titled, raise in the same transaction as the stored payloads — and `apply_cross`, pairs before reviews.

*Where the cards go:* the Telegram destination alone. A pair across the platforms always has a Telegram channel, and the operator asked for the Telegram chat.

### 10. What a confirmation creates

`confirm_affiliation` of `db/affiliation.py` runs in the caller's transaction: for a confirmed pair whose YouTube channel has no record, `create_channels` first, then the pair. The record is a `candidate` — the status detection gives a channel it has not reviewed — under `YtDiscoverySource.AFFILIATION`, a value the revision adds: "a channel a confirmed pair across the platforms named, written when the pair's confirmation creates its record". A rejection creates nothing. In `apply-reviews` the pairs are applied before the reviews, so the review pressed under such a pair finds the record.

*Why a value of its own and not `telegram`:* `discovered_via` by status is read as the yield of each source, and a channel its family named is not what the ranking of Telegram links found.

### 11. A YouTube side the inventory does not hold

Nothing names it but its id: no record, so no payload and no title; no stored video, since videos are fetched for the inventory's channels. Its card names it by its id, linked to the channel, and waits for nothing. The raising's `payload_less` buys for the channels **with a record and no payload**, as YouTube's does; nothing is bought for one without.

*Alternative — buy one at the raising:* a payload needs a record to hang on, and creating one is what a confirmation is for. *Alternative — show the handle the posts linked it by:* it is in `yt_raw_lookups`, which the bot's role does not read, and a grant more for a name on nine cards in a hundred and fifty is refused.

### 12. The commands

- `itgraph affiliates --source cross`; under `all` Telegram's report, YouTube's and the cross one. `itgraph offer-families --source cross`, and `all` covers it; its line says `cross: N pair(s) proposed, M raised for the bot`.
- `itgraph family tg:@a yt:@b` confirms, `--reject` and `--withdraw` take the two; a group naming channels of both platforms records every pair among them, each in the table of its platforms, in one transaction. A YouTube channel the inventory does not hold is refused as unknown.
- `itgraph family --reject-all` asks the three counts in one prompt and rejects the three lists in one transaction.

### 13. The restore and the inventory dump

`affiliation_candidates` joins `INVENTORY_TABLES`. `files/neutralise.sql` gains for the third table what the other two have — the operator's notes nulled, undelivered cards and reviews marked, message ids cleared, unapplied decisions settled — and `files/readback.sql` the check for each; their tests, which remove each statement in turn, take the new ones.

## The Cards

Drafts, for the operator's wording review. A pair across the platforms:

```
🌳 Возможно, семья: @fake_a и «Fake Podcast»

Склеит: семью @fake_a (3 канала в Telegram) и семью «Fake Podcast» (2 канала на YouTube).

В описании @fake_a есть ссылка на YouTube-канал. Семья @fake_a ссылается на канал в 12 постах за 11 дней.
```

- A side in no family: «@fake_a (1 канал в Telegram)»; one already joined across the platforms: «(3 канала в Telegram, 1 на YouTube)». Two channels alone: «Склеит: @fake_a и «Fake Podcast» — пока по одному.»
- The clauses: «В описании @fake_a есть ссылка на YouTube-канал.» · «В описании YouTube-канала есть ссылка на @fake_a.» · «Одинаковый юзернейм: @fake_a.» · «Одинаковое название.» · «Общее слово в названиях: fakey, большая часть обоих.» · «Семья @fake_a ссылается на канал в 12 постах за 11 дней, все её ссылок на YouTube.» · «Канал ссылается на @fake_a в 5 видео, 2 из них — на чат.»
- A channel the inventory does not hold: «UCfakeChannel0000000000b», linked. The review card under a confirmed pair is the one a candidate gets today, with YouTube's buttons.

## Risks / Trade-offs

- **[The first run raises the whole backlog]** → the operator's decision of 2026-12-09: about 150 cards at capture time go whole; `--reject-all` retires the shown ones in one statement, and a rejected pair is never proposed again.
- **[A channel that links many Telegram channels in its videos — a directory]** → one pair for each it names, at five videos; each is refused once.
- **[A pair confirmed by mistake joins two families on both platforms]** → `itgraph family --withdraw tg:@a yt:@b` parts them where nothing else joins them, and the cards whose pairs lost their question say «Уже в одной семье».
- **[A lookup gone stale unnames a channel]** → the links signal proposes the pair no more; a hidden pending pair goes by the platforms' rule, a shown one stays the operator's.
- **[Three offers modules]** → the lifecycle is three times written; `_Families` keeps the pass and the pressing once.
- **[The bot's role reads more]** → `SELECT` on the offers table and on `channel_families`, the candidates by column; writes only the deliveries and the decisions. A role test runs each statement as the bot, as the near-miss of 2026-12-07 taught.
- **[The views recurse over three tables]** → 689 confirmed pairs today, 172 on Telegram and 517 on YouTube; a view computed on each read, as today.
- **[A record born of a confirmation has no payload]** → the platform's own signals read nothing of it until one is stored, as for any channel without a payload; a review that makes it a seed brings it into the watch.
- **[Rollback]** → the revision down restores the two views' own definitions and drops the third table and its pairs; taken after a dump, as every downgrade is.

## Migration Plan

1. The release carries `merge-affiliation-commands` and this change; applied in that order. Deploy the test environment; the role runs the revision.
2. On the copy: `itgraph offer-families` by hand from its CronJob; read the `cross:` line and the cards.
3. Production: the first run raises the backlog, about 150 cards at capture time.
4. Rollback: the previous tag, after `alembic downgrade` of the one revision on a scratch database first, as `db/guard.py` insists.

## Not Covered By The Requirements

The proposal's two lists, and these made while designing:

- `src/itgraph/affiliation/` as the package, its three files, and `db/affiliation.py` beside `db/affiliation_offers.py`.
- The names of the four enum types, of the evidence columns and of the options; `--weight-same-handle`.
- The token's strength and the description's 0.5 and 1 as the platforms give them; links the share, videos 1.
- A channel without a record is named by its id alone; the handle the posts wrote for it is not looked up.
- `yt_discovery_source`'s value is `affiliation`.
- The cross report comes last under `all`.
- The videos signal reads a video's title and its description.
