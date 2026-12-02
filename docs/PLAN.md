# Project plan

## What the analytics must answer

Everything below exists to serve three questions. When a design decision is unclear, this is what to check it against.

**Who talks to whom.** Not just volume — *variety*. A channel that reposts forty different people is a connector; a channel that reposts the same two hundred times is an echo. These are opposite roles and a raw count cannot tell them apart. The mirror question is who gets reposted, by how many distinct sources, and from which corners.

**What travels.** Which individual posts get picked up, how far, and how fast. This is post-level, not channel-level, and it is the layer the realtime product sits on: what is being reposted, viewed, reacted to or discussed unusually heavily *right now*.

**How the crowd divides.** Clusters by connection, but also by subject matter, depth and dryness — a channel posting three-line jokes and one posting essays with code sit in different worlds even when they repost each other constantly.

A summary layer over the first two — what is circulating this week and how people are reacting to it — is the point at which this stops being a dataset and becomes something worth reading. It is a bonus, not a prerequisite.

## Core principle

Keep **collection** and **analysis** strictly separate. The collector writes raw JSON to the raw layer and does nothing else; all logic lives in re-runnable transformations on top. Parsing will change (new entities, new metrics), and re-fetching Telegram history is expensive and risky for the account.

The corollary is worth stating separately: **anything derivable can be deferred for free**, and anything not collected costs a re-fetch to recover. Be greedy when collecting, lazy when deriving.

## Collection (Telegram)

- **MTProto userbot only** (Telethon). The Bot API cannot read other people's channels or their history.
- **Account strategy.** Dumping the operator's own subscriptions and early experiments run on the main account: reading your own dialog list is what every official client does on startup, so the risk is effectively zero, and an aged account carries high trust with anti-spam. Mass backfill runs on a second number, which first gets a couple of weeks of ordinary use from a phone — a fresh SIM pulling hundreds of channels from a VPS on day two is the most recognizable bot pattern there is.
- **Never join channels.** Public channels are read by username (`get_entity` + `iter_messages`). Mass joining is the single strongest ban trigger. Set realistic `device_model` / `system_version` / `app_version` on the client.
- **The address must be shared with people — which is not the same as residential**, and this line originally said the wrong thing. Telegram is blocked here, so every connection to this account has always gone through a commercial VPN, whose exit is a datacenter address; on that footing it walked 211 thousand messages in eleven days and hit three rate limits, all of them `ResolveUsernameRequest` against its daily quota. Zero on `messages.getHistory`, which ran thousands of times. So a datacenter address is not itself the problem. What would stand out is an address nothing human ever comes from — a rented machine's own IP, used by one collector and nothing else. A VPN exit shared with a large number of ordinary users is what the account already has and what a move to a VPS has to preserve. Prefer a stable exit to a rotating one: changing address on every connection is stranger than changing region occasionally. On the server this is met inside the collection namespace: every MTProto connection goes through a proxy whose only exit is the same VPN server the laptop used — so the move changes nothing about the address Telegram sees — and a proxy that cannot be reached stops the command rather than falling back to the server's own address (`src/itgraph/README.md`, "Proxy").
- What to extract from `Message`:
  - `fwd_from.from_id` — **this is the repost graph**, the main asset of the project. This slice alone already produces a result.
  - `fwd_from.channel_post` — the id of the *original* message. Without it the graph knows that A reposted B but not *what* it reposted, and "which posts travel" is unanswerable. Present in every payload already stored.
  - `entities`: `MessageEntityMention` (@channel), `MessageEntityTextUrl`/`Url` → `t.me/...` — the mention graph.
  - `reactions.results`, `views`, `forwards` — metrics. Note that `forwards` counts every forward anywhere, including into private chats, so it measures reach beyond the observed graph. The two numbers answer different questions and both are worth keeping.
  - `replies.channel_id` — id of the linked discussion group.
- **Comments** (`add-top-comments`, 2026-11-29): a post's thread is read whole through the discussion chat — `GetDiscussionMessageRequest` on the post, then pages of `getReplies` — and every comment is stored as text with its date, its reactions and the id of the comment it answers, and nothing about who wrote it. All of them, not a top: the top is worked out from what was read, a share of the post's own comment count clamped, ordered by reactions and then the older comment, so a group without reactions yields its earliest. Each post is read twice, 48 hours and 7 days after publication — measured, 96% of a post's comments at a month are there by 48 hours and 99.5% by the week — and never again. The loop reads them when no channel is due; a chat that refuses is recorded and never asked again, and nothing is ever joined. The commenter-overlap graph these could once have fed remains a later phase, and would need hashed identities to start. Since `reply-to-alerts-with-top-comments` (2026-11-29) the bot shows the top where the operator reads about the post, on either platform: once an alerted post's or video's first reading is in, one message with its top comments, replied to the message that carried the alert — it cannot ride on the alert itself, which always arrives before anything has been read.
- Treat FloodWait as normal, not as an error: exponential backoff, a persistent per-channel `offset_id` cursor so a backfill is resumable.
- **Not every request is priced the same, and the difference decides the shape of the tooling.** `messages.getHistory` is cheap: it rate-limits per burst, and a wait is measured in seconds. Two others carry a *per-day* quota, where waiting does not help because the limit counts calls rather than measuring their rate:
  - `contacts.resolveUsername` — the tightest of them, empirically a couple of hundred a day, and it has no batch form. Telethon's own `get_entity` docstring warns that flood waits start "around 50 usernames in a short period". `itgraph resolve` and `itgraph add` spend it, and since `tg-rising-candidates` the poll loop too, for the head of the rising ranking alone and within a cap of ten resolutions in a rolling day that every command's resolutions count against. A `ResolveUsernameRequest` recorded under any other command is a regression, and under `watch` it is one past the cap.
  - `channels.getFullChannel` — rationed too, and what `itgraph metadata` spends. Descriptions and linked chats change on the order of months, so it runs about monthly rather than alongside every walk.
  A history walk spends neither: its peer comes out of the session file's entity cache, and a channel the cache cannot supply is skipped rather than resolved. That is why the daily quota bounds how fast *new* channels enter the graph, not how much history can be collected. A poll spends neither for the same reason and with more at stake — a leak there would spend the day's quota every day rather than once. The loop's one quota-bearing request is its capped turn at resolution, read from a journal of every resolution so that the operator's runs spend its share.
- **One process holds the session.** Once collection includes something that runs continuously, this stops being obvious and starts needing enforcing: two processes on one session file is a corrupted file and possibly a revoked authorization. Every networked command takes an exclusive lease before connecting and refuses when it is held, so a backfill started next to a running loop declines instead of racing it.

## Storage

PostgreSQL, nothing exotic. `tg_raw_messages(channel_id, msg_id, payload jsonb, fetched_at)` plus normalized tables `tg_channels / tg_edges(src, dst, type, ts)`. Separately, **snapshots** `tg_message_metrics(msg_id, ts, views, forwards, reactions jsonb)` — without them there is no spike detection and no retrospective analysis.

The snapshot layer grows faster than its shape suggests, and the reason is worth knowing before someone budgets for it. A poll reads *every* live post of a channel, and the channel's due time is the earliest over them — so a post is sampled whenever any of its neighbours is due, not only at its own scheduled offsets. Measured: 2.6 readings per post on a channel with one live post, 15.6 on one with a dozen. That is ~38 thousand rows a day, ~14 million a year, against the 2 million a naive reading of the schedule predicts. It costs no extra requests, only rows — a few gigabytes a year, which Postgres does not notice, but it is 6× the arithmetic anyone would do from the schedule alone.

Edges carry both endpoints at message granularity: the referencing message and, for forwards, the referenced one. Channel-level aggregates are then a `GROUP BY` away, while the reverse — recovering post-level detail from channel-level rows — is not.

No graph database. At the scale of a few thousand channels, Postgres plus an in-memory export to `networkx`/`igraph` covers everything.

## Expanding the seed set — the interesting part

Three automatic sources of candidates:

1. **Snowball over forwards.** Any channel appearing in `fwd_from` is a candidate. The cleanest signal: people repost their own crowd.
2. **`channels.getChannelRecommendations`** — Telegram itself returns "similar channels". This is effectively a ready-made embedding of the community, computed from the behaviour of millions of users. Underrated; use it.
3. **Commenter overlap** (later, once comments exist): a bipartite user↔channel graph, projected onto channel↔channel. Must be TF-IDF weighted, otherwise it drowns in people who comment everywhere.

**Candidate scoring**: how many *distinct* seed channels referenced it × the authority of the referrers (PageRank over the current graph) × recency. Not a plain mention count — otherwise one hyperactive channel drags in all its junk.

PageRank is only meaningful where both endpoints of an edge have measured outgoing links. Channels discovered by reference have none until their own history is collected, so authority must be computed over the collected subgraph, never over the full one.

**A new seed's history arrives on its own** (`walk-new-seeds`, 2026-11-17). The poll loop walks every seed whose walk is not complete, a page at a time when no poll is due, back to the date the first inventory was walked to (2025-07-24), under the same ceiling of 2,000 messages. So a channel marked a seed from the command line, or approved later in the bot, has its outgoing edges within minutes, without the collection being stopped for `itgraph backfill`. A walk that could not run waits an hour, and two series and an alert say when a seed has waited a day.

**Rising candidates** (`tg-rising-candidates`, 2026-11-17). The scoring above, narrowed to what the data supports today: a channel in `candidate` or `maybe`, or a name the seeds mention that no channel answers to yet, is rising when seeds of at least two distinct families referred to it within the last fourteen days, its own family not counting. Ranked by those families, then fewer families before the window first — the newer — and worked out on reading, never stored. Authority waits until the list shows families are not enough. `itgraph rising` prints the channels with a username and counts the rest; a pending name is never printed. The poll loop resolves the head of the ranking — one resolution at most every twenty minutes, none while a wait on resolution holds — under a cap of ten resolutions in a rolling day shared with `resolve` and `add`, read from a journal of resolutions that names nothing. Choosing from the ranking and reviewing it in the bot is the next change.

**Review in the bot** (`tg-rising-review`, 2026-11-17). Every day at 11:00 Moscow time the five highest-ranked rising channels with a username, never offered before, go to the Telegram alert chat as cards: the channel, its families in the window and before, and links to the seed posts that referred to it. Each is reviewed with the buttons `itgraph mark` has in flags — seed with a kind, maybe, reject with a reason. The bot records the decision in the offer alone; the detection job applies it within 15 minutes, unless the channel was reviewed some other way first, and a seed is then walked by the poll loop. A channel is offered once; nothing pressed leaves it a candidate.

**YouTube's rising flow** (`yt-rising-candidates`, 2026-11-18). The same idea, YouTube's own sources, in two rankings worked out on reading and never stored. The link ranking: a channel with no record that at least two distinct families — Telegram's for Telegram posts, YouTube's for references and new features, the platforms never colliding — referred to within the same fourteen-day window and two-family threshold, evidence dated by its content (a post's or a video's publication time, an appearance by its reading). The chart ranking: every channel of the day's regional `mostPopular` reading, category 28, that the inventory does not hold, in chart order — all of them, no "took off" filter. The chart is read once a day at the head of the refresh and stored as append-only readings; featured lists became a history of readings, so an appearance is read from the two newest; the lookups run unattended daily under settings, keeping the link ranking's evidence complete. `itgraph yt rising` prints the ranking — ids, numbers and dates only. Choosing from it and reviewing in the bot is the next change. **The chart half is gone** (2026-11-21): the regional readings brought noise, not rising channels, and the search was removed whole.

**YouTube's rising review** (`yt-rising-review`, 2026-11-19). Every day at 11:00, beside Telegram's own job, three link-ranked channels and three of each region's chart — a channel both rankings hold taken by the links — never offered before, go to the YouTube chat's topics as cards. The selection creates each channel's `candidate` record itself, ranked from collected data alone and so needing no key, which is why it runs in the test environment too; where a key is configured, its one call of its own buys the offered channels' payloads with the day (2026-11-21, one unit) so the day-one card is titled, and the chart reading has carried each video's title since the same date — where there is no key, or the buy failed, the night refresh fetches the payload and until then the card links by id and marks the language unknown. Cards route by language — a chart offer's region, a link offer's payload once it exists, unknown into the English topic marked — outside quiet hours, uncapped. Reviewing is the buttons `itgraph yt mark` has in flags, with the language asked only when nothing tells it; a decision reaches the inventory within fifteen minutes, and a seed marked that way is walked within the hour. A channel is offered once; the overflow waits for the next day, which re-ranks. Three series watch the selection, as Telegram's do. The chart's half of the selection went with the chart source on 2026-11-21; the link ranking's remains.

## Channel roles

Volume and variety are different measurements, and the first question the analytics must answer depends on separating them.

For outgoing links, count distinct targets and the spread across them, not the number of edges. A channel forwarding forty different people is doing something structurally different from one forwarding the same two hundred times, and an entropy-style measure over the target distribution separates them where a count does not.

For incoming links, the same asymmetry: reposted by many distinct sources versus reposted often by one patron. The second is a relationship, not influence.

Both need the reciprocity check — mutual forwarding is a peer relationship, one-directional forwarding is an audience relationship — and both should be computed separately over recent and older windows, since roles drift.

## Clustering

The crowd divides along more than one axis, and the axes disagree. Three feature spaces, clustered independently:

- **Structural** — the weighted directed forward graph, edge weights decaying exponentially over time. Leiden (`igraph`/`leidenalg`), not Louvain.
- **Interaction** — commenter overlap, once comments exist.
- **Semantic** — embeddings of recent posts (`multilingual-e5`), giving subject matter rather than connection.

Where they diverge is the substantive result: a channel everyone reposts but nobody discusses is a different kind of node; a cluster tight by links but scattered by topic is a social circle rather than a subject area.

**Depth and dryness** are a separate axis and need no ML at all. Median post length, sentence length, code-block presence, link and term density, emoji rate, how much of a post is quoted versus original — cheap aggregates over messages already stored, and they separate the essay channels from the meme channels far more sharply than embeddings do. Compute them first and see how much of the intuition they already capture.

Visualization: start with a plain GEXF export into Gephi by hand. A custom view (sigma.js/cosmograph) only once it is clear what is worth looking at.

## Detecting strong reactions

Absolute numbers are useless — a 500k channel and a 3k channel are not comparable. What is needed is a **z-score against what a post of that age normally reaches on that channel**.

**"That channel's own history at the same post age" turns out to be unreachable, and this is the plan's most consequential correction.** The median seed channel publishes 0.53 posts a day. A median worth dividing by needs on the order of thirty posts, which is fifty-seven days *per channel* — and the channels that would take longest are most of the inventory. Waiting does not fix it; nothing does.

What replaces it is a decomposition. A **shared growth curve** — what fraction of its value a metric has reached at age *t* — estimated over all channels at once, multiplied by the **channel's own mature baseline**, which the 211 thousand already-collected messages supply today. Curves need posts, not posts-per-channel, so they are affordable where per-channel baselines are not.

Measured over 353 posts tracked for at least eight hours, as a fraction of the eight-hour value:

```
                 15m   30m    1h    2h    4h    8h
  views          17%   22%   33%   50%   76%   96%
  reactions      27%   33%   47%   67%   85%   98%
  forwards       35%   45%   56%   73%   89%  100%
  comments       40%   40%   76%   85%  100%  100%
```

Three things follow, and two of them contradict what this section used to say.

**Each metric needs its own curve.** At one hour a post has a third of its views and over half its forwards. One curve applied to four metrics would be wrong for three.

**Forwards are not the slowest to accumulate — early on they are among the fastest.** That claim held against *maturity*, over weeks; inside the window an alert actually uses, forwards front-load relative to views. The direct consequence: `forwards / views` is **not** age-free early. Measured, it runs about 0.0146 at fifteen minutes against 0.0078 at eight hours — nearly double. Scoring a young post's forward rate against a mature baseline therefore *over*-alerts, which is the dangerous direction: false alarms are what destroy trust in an alert bot, and this was assumed to err the safe way round.

**The curve varies by channel kind, and only there.** Aggregators, personal channels and media cluster together; vacancy feeds are visibly slower (52% of views at four hours against 72–81%), which fits — a job feed is read when someone is looking for work, not when it is posted. So the curve is per `ChannelKind`: enough data per kind, and `kind` is already hand-reviewed in the inventory.

Four independent signals, and they mean different things: views (reach), reactions (approval), forwards (endorsement strong enough to republish), comments (disagreement as often as interest). Comment spikes are the ones most likely to be a fight. Track each against its own baseline rather than collapsing them into one score.

**So the thing scored is a level, never a ratio.** A ratio of two metrics looks age-free and is not — that is what the forwards measurement above shows — and scoring one against a mature baseline corrects for age twice, in opposite directions. Each metric is compared to its own curve instead, so age is corrected exactly once:

```
  expected(age) = channel's mature median × factor × curve(age, kind, metric)
  z             = log(actual / expected) / spread
```

The remaining three numbers were measured rather than assumed, and none of them turned out to be shareable between metrics:

```
  metric      channels  posts  factor  spread
  views          465     586    0.44    0.38
  reactions      436     424    0.68    0.75
  forwards       454     562    0.63    0.77
  comments       304     184    1.00    1.01
```

The `factor` is the join between a curve normalised to eight hours and a median computed over thirty days; the `spread` is the dispersion of `log(actual/expected)`, which is what makes the score a z rather than a multiple. Hardcoding views' 0.38 across all four would have fired reaction alerts at half the intended distance into the tail — which is why the spread is stored beside each baseline rather than written into the code.

**Two corrections, measured five days later on 137 thousand readings.**

*The spread is not flat across ages*, which this section originally assumed. It runs 1.18 at fifteen minutes against 0.98 at eight hours, so one figure per metric made the threshold stricter at some points of a post's life than at others without saying so. It is now fitted per age band, with the per-metric figure kept as the fallback for a band too thin to measure its own.

*The channel median needs an upper bound as well as a lower one.* With only "at least 28 days old", the median contributing post was 183 days old, the 90th percentile 332, the oldest eight years — so a channel that had grown was scored against the channel it used to be. Measured, per-channel bias ran from +1.87 to −4.48 z, with 5% of channels biased by more than the alert threshold itself. Bounding the window to 28–120 days cuts the 95th percentile of that bias from 3.23 to 2.30, at the cost of the channels too quiet to fill it: 382 scorable rather than 465. The post minimum drops from 30 to 20 to pay part of that back, and the two are one decision rather than two settings.

The age bands themselves were the larger error. Six narrow windows around the collection offsets covered 273 minutes of a 49-hour horizon, so 84% of readings were discarded and 840 of 3 459 posts were never scored at all — and not at random: 80–88% of posts published at midday got scored against 42% of those published at 03:00. They are now contiguous from ten minutes to the end of the alerting window.

Correcting all three rescaled the score underneath the threshold, so **the threshold was re-priced on the same week: 3.3, not 3.0**, which reproduces the same volume of about six alerts a day. Fixing the reference and re-tuning the threshold in one step would have made it impossible to say which did what, so the order was fix, measure, then price.

**Comments are measured but do not alert, and the reason is now structural rather than statistical.** Re-measured on twelve times the data — 2 301 posts against 184 — the median z moved only from −0.74 to −0.64 and the spread not at all, from 1.10 to 1.11. More collection will not fix it, because the problem is the instrument:

```
  share of readings that are exactly zero
    comments   44.2%
    views       0.0%
```

A log-ratio against a median cannot describe a counter that is zero in nearly half its observations. The baseline is computed anyway, so the measurement keeps accumulating; what enabling comments actually needs is a different model — whether a post drew any discussion at all, scored separately from how much.

**Comments alert since `add-comment-alerts`, scored as counts — measured on 2026-11-07 over 30 days of production readings.** 309 of 550 seed channels have comments open, 210 enough recent posts for a reference, and 52% of comment readings are zero. The same 30 days, the same posts, folded per channel:

```
  model, offline                              readings past z 3.7    messages a day at z 3.7, ≥ 10 comments
  log-ratio, as before                              0.027%                  0.1
  shifted log, log((obs + 3) / (exp + 3))           6.1%                    9.0, barely falling with z
  negative binomial, dispersion by moments          1.5%                    6.0
  negative binomial, dispersion by likelihood       0.33%                   1.3
  (a normal tail at 3.7 is 0.011%)
```

The expectation is the mean of the channel's newest twenty eight-hour counts with the zeros kept — a median of a counter that is zero half the time is zero for half the channels — scaled by a curve fitted as a ratio of sums, again keeping the zeros. The count is negative binomial with that mean and a dispersion per channel kind (aggregator 2.45, community 2.68, company 5.39, event 16.8, media 1.12, personal 1.58, vacancies 12.9), and the score is the z with the same upper tail, so it shares the threshold and the one-post-one-alert ranking with the other three. The shifted log fails for the reason the log-ratio does: residuals at zero have no spread to measure. The moment estimator trimmed the very tail the dispersion describes.

The shared z 3.7 with a minimum of ten comments adds about 0.7 messages a day. That is the code as built, replayed over the last 16 days with baselines refreshed each day in order: 0.75, against 1.06 at a minimum of five, 1.19 with none, and 1.38 at a threshold of its own of z 3.3. The 1.3 above is a scratch script's, which put every part of an album into the channel's mean and fitted on the days it scored; counted like the code over the same days, it gives 1.00. Under the one or two a day first asked for, the operator kept z 3.7 and ten rather than give comments a threshold of their own: the first production week is read before the minimum moves. Twenty would drop discussions of seventeen to nineteen comments the operator read and found real. Of the twenty strongest in the 30 days, two were a giveaway and a contact exchange, one had been deleted and seventeen were natural reactions to news, so there is no giveaway filter. What it alerts on is a channel where comments are rare: the expectation at the crossing has a median of 0.9 and the count of 24, and 3 of 39 crossings came from channels expecting ten or more. A big discussion channel's triple is ordinary for it, and its views and reactions alerts still see those posts.

One threshold across all metrics, because dividing by each metric's own spread is exactly what makes a z comparable, and tuning a threshold back per metric would undo it. One band rather than several: against the frozen medians, between z 3 and z 4 the volume fell only from nine a day to six (August, at z 3.0), so a second band would say almost nothing about six of the nine posts that already alerted. The threshold is 3.7; what it costs and buys is the sweep below.

**The unit of an alert is an event, not a post — measured once the bot had run for two months.** 81 of 196 spike alerts over 14 days arrived in same-channel series: when a whole channel's audience grows at once — an ad, a broadcast, bought views — every post younger than the scoring window crosses together, and the scorer, which relates no post to its siblings, told one event as N. One channel received a near-identical injection of +400…+1500 views on every post of the day, most evenings, and produced 66 of those messages. Scoring each post against its siblings was priced and rejected: the injection is additive, so a young post's log-ratio still stands out of its elders'. What replaced it is folding: a channel's first spike heads the event and every spike of that channel within six hours of it is recorded but told only as a count in the head's message. Six hours is measured — the widest gap inside one event was 5.5 h, and everything 12–24 h apart was a separate event. Two amplifiers went with it. A post published as several messages under a minute apart (text, then each video) is scored once, as an album is; the density of inter-message gaps reaches the background rate of separate posts at about a minute. And a band's own spread now needs 100 distinct posts, not only 20 readings: a spread from few posts is biased low — 0.52 of the full estimate at the 5th percentile for 20 posts, 0.78 for 100 — and one such band gave a broadcast day 13 alerts at ×1.4 of normal. Together: 14.0 messages a day to 8.1, and no series.

**"Unreachable" was true of July, not of the problem — and the decomposition that replaced it had quietly stopped working.** The mature median selects posts *read* at 28–120 days of age; the raw layer keeps the first fetch and the watch loop fetches at age zero, so after the backfill no post ever qualified again, and every weekly refresh produced the same medians. Rolling out of sample over 28 days, 72 of 229 channels sat more than 1 z off zero — growth on one side, and on the other channels whose posts keep accruing for weeks, which the kind-wide factor misdescribes and which no fresh median would have fixed. By October the watch loop had 80 days of eight-hour readings, and the channel's own history at the same post age was simply there to be measured: the median eight-hour value of its newest twenty posts within 90 days, refreshed daily, puts the per-channel bias MAD at 0.15 against 0.81, with three channels beyond 1 z. A window of days lagged a fast-growing channel by half the window; counting posts follows it. The decomposition stays as the fallback for channels too quiet to fill twenty posts, and is counted as such — over two weeks they produced 2 of 196 alerts. Taking per-channel bias out of the residual narrowed the spreads (personal views at eight hours 0.395 → 0.183, aggregator 0.230 → 0.178), so the threshold was re-priced on the same fortnight, as before:

```
  messages a day after folding, each post against the reference its day's refresh would have stored
  z      3.3   3.5   3.7   3.9   4.1   4.3   4.5   4.9   5.5
  /day  10.3   9.0   7.8   7.1   6.2   5.3   4.9   4.2   3.5      (8.0 from the frozen medians at 3.3)
```

3.7 keeps the volume; what fills it changes — channels the stale median had biased upward drop out, and posts that really jumped on their own channel take their place.

This requires polling recent posts. As built and measured: samples at 15, 30, 60, 120, 240, 480, 1440 and 2880 minutes after publication, then no poll of its own — "then never again" until 2026-11-16, when the posts past the horizon that a poll's window already holds began to be read at late ages (see "Late growth" below); a per-channel due time; and a single sequential worker behind a Postgres queue — NATS would be overkill here. The whole inventory costs **3–4 thousand `messages.getHistory` calls a day**, roughly one request every 20–25 seconds, which is gentler than the backfill that preceded it. One request serves both jobs: a history window returns new posts *and* current counters for everything still live, so cost is per channel per cycle rather than per post.

**Collection and judgement are separate phases, and the split is a schedule decision rather than a taste one.** The baselines above are of the form "what this channel's posts normally have at age *t*", and they cannot be computed, borrowed or backfilled — they accumulate in wall-clock time. So the snapshot loop went first and alone (`itgraph watch`), and everything that scores those snapshots can be written afterwards, at any point, as a pass with no deadline of its own. The interim payoff is real: the offline analytics stop being restricted to posts that were already mature when they were read.

The corollary is a rule any scoring pass has to obey. Samples are irregular by design — quiet hours, suspend and rate limits all cost readings, and a missed one is dropped rather than taken late — so **a snapshot's age is `observed_at` minus the publication date, never which sample in the schedule it was meant to be.**

The queue is taken from the suggestion above; `arq` is not. It is a Redis job queue, and adding Redis to schedule a single sequential worker contradicts the Postgres-only rule for no gain — the whole dispatch is one indexed `due_at` query. Concurrency is the one thing this must not have anyway: Telegram's limits are per account, so parallel workers reach the same ceiling faster and look worse doing it.

**Measured, once the graph existed: the cascade signal is real and thin.** Counting distinct unaffiliated families carrying one post, over the densely collected last 30 and 60 days — one family is ~19 events a day and is noise; two is ~1.1; three is ~0.35; four or more happened once in two months. There is almost no band between noise and silence. So "what is being reposted right now" is a genuine signal and not, on its own, a product — which is why post-level *virality* rather than post-level *travel* is what carries the realtime claim above, and why the delivery machinery was built before the scoring that will fill it rather than alongside.

Alert delivery: a dedicated aiogram bot, in its own process, reading an alert table. That interface is the seam that lets the bot move to a different machine later without the collector following it — the collector's connection is the one with something to lose, and the Bot API's is not.

## Digests

Once post-level virality exists, a periodic summary of what circulated and how it was received is the first output a person would read rather than query. This is where an LLM earns its place: input is a handful of top posts plus a sample of the discussion, output is a few paragraphs. The sample exists since `add-top-comments`: every post and video now carries its top comments as stored text — `itgraph comments` prints one — and a digest reads them from the database rather than asking any platform for them.

Two constraints decide when this becomes feasible. It needs an API budget — a chat subscription is not a batch inference plan — so it stays small and periodic rather than continuous. And summarizing comments means sending user-written text to a third party, which the legal note below governs: strip identifiers first, summarize the discussion rather than the people.

## Out of scope, deliberately

Repost activity across the wider chat ecosystem — beyond the channels collected here — is better bought than built. Established Telegram analytics services already index it, and a first approximation from one of them costs a subscription rather than an engineering phase. Revisit only if their coverage of this particular crowd turns out to be poor.

## Plan for 2–3 months

| Weeks | What | Artifact |
|---|---|---|
| 1–2 | Collector + schema + backfill of seed channels | Forward graph v0 |
| 3–4 | Candidates | 300–500 channels |
| 5–6 | Clustering + role metrics + visualization | **First useful result** |
| 7 | Metric snapshots: the poll loop, the time series it writes | Baselines start accruing |
| 8 | Alert delivery + repost cascades — the one signal needing no warm-up | A bot that speaks ~once a day |
| 9 | Post-level virality: growth curves, scoring, replay | Notifications with volume |
| 10–11 | Comments (the heavy phase) | Commenter graph |
| 12 | Buffer + digests + YouTube Data API | — |

Delivery shipped a week before the scoring that fills it, and deliberately: the cascade signal needs no warm-up but produces about one alert a day, so the machinery that is unpleasant to debug in production — deduplication, caps, the digest, retries — got exercised on a trickle while the growth curves accrued. The cost is a fortnight of a quiet bot, which is cheaper than debugging delivery and thresholds at the same time on data that does not exist yet.

Comments sit after the alert bot rather than before it. They are the heaviest phase, the first to carry personal data at scale, and the questions they answer are partly covered by external analytics in the meantime — whereas post-level virality reuses history already collected and produces a working product on its own.

Platform order after that: **YouTube → Threads → Instagram**, not the reverse. YouTube has a proper official API. Instagram and Threads are close to shut for third-party analysis — either grey scrapers that break constantly, or nothing. Assume Instagram may simply not be feasible at reasonable effort. X sits outside this order for a different reason: it is priced rather than closed (see "X, and why it waits" below).

## YouTube

The task as received on 2026-10-25: do for English-language IT YouTube and X what this project did for Russian-language IT Telegram — an inventory of 500+ channels or accounts each, and alerts on what is being watched, liked or discussed unusually heavily right now, delivered to a Telegram chat separate from the Telegram one. The small Russian-language IT YouTube and X come along as a by-product. YouTube goes first; X waits, for reasons of money rather than engineering. Spending is meant to be as close to zero as possible, and that one constraint decided the order.

The seed set is assembled by hand, about a hundred channels from outside suggestions, because the operator's own subscriptions — the source of the Telegram seed — contain no English-language IT YouTube. A hand-assembled list from a language model carries renamed, dead and invented handles, so every entry is resolved through the API before it is stored, and what does not resolve is refused before anything else is spent.

### Retention

**Decided on 2026-11-11: nothing YouTube returns is removed for its age.** Channel and video payloads, readings, lookups, featured lists, search runs and their results stay until YouTube stops returning the object; the latest fetch replaces a payload, and a reading is appended and never updated. Full dumps carry every YouTube table — the readings are a time series nothing can fetch again — and a restore closes undelivered YouTube alerts as it does Telegram's. What decides when to ask YouTube again is `youtube_answers_fresh_days` (30 by default): a lookup, a featured list or a search run older than that is not read, and the question is asked anew.

What is read out of a description — which channels a video mentions — is worked out from the stored payloads whenever it is asked for and never stored, so it always reflects the description it came from.

### What carries over, and what does not

**Collection is the Data API v3 with an API key, and nothing in the Telegram account-safety section applies.** No user account, no session file, no lease against one, no shared-exit requirement. The laptop's always-on VPN covered reachability; from the server the Data API is reached direct, from the host's own address — nothing about it needs hiding. The API key is a secret on the same footing as the api hash.

**Subtitles are the exception (`add-youtube-subtitles`, 2026-11-29), and the exception is the site's, not the API's.** The Data API does not return a caption track, and the site gates its player by the caller's address: the host's own addresses drew "Sign in to confirm you're not a bot" on two probes a week apart, while a run of yt-dlp from the operator's VPN exit returned the track of three seed videos with no token, no account and no JavaScript runtime — where requests of our own to the same endpoints were refused, which is why the engine is yt-dlp and not a client of this project's. So the pass leaves by a second proxy beside the collector's, a config of its own, and is the only workload that reaches the site; the Data API stays on the host's address. Measured on the way: the engine's defaults cost seven requests a video, of which a subtitle needs four (the page, two player answers, the track); the track as json3 is about 20 bytes to a character and as its plain XML about seventeen times smaller; the three seed videos probed had a generated track and no other; and a generated track was there at 31 hours as at thirteen months. Nothing on the site paces the reading, so the pass paces itself — a gap, a daily ceiling that starts at 0, a monthly budget — and the first bot check halts it until a person resumes it. AGENTS.md's Architecture invariants hold the rules; `src/itgraph/README.md`, "Subtitles", the rest.

**The budget is quota, not rate.** 10,000 units a day per project. `channels.list`, `playlistItems.list` and `videos.list` cost one unit per page of up to 50, an invalid request included. `search.list` does not draw on the 10,000 at all: it has a bucket of its own, 100 calls a day at one unit each — this paragraph used to say 100 units a call, which the quota documentation contradicted when checked on 2026-10-25. Quota resets at midnight Pacific time, so `quotaExceeded` means stop until the reset — waiting and retrying is the one response that cannot work, the same shape as Telegram's per-day quotas. Every networked command spends from one ledger, and the poll loop has a share the others cannot eat: as built, a 10% margin against the console's own count and 4,000 units held for the loop, leaving 5,000 for everything else. A pool follows from the command, and neither borrows from the other. Measured on 105 seeds from 26 October to 1 November 2026: the poll loop spends about 490 units a day (288 on `channels.list` — three calls a pass once there are more than 100 seeds — about 113 on listings and about 91 on readings), and the general pool about one. The upload rate is 0.22 a channel a day by publication date over 28 days, 0.28 by the loop's new videos a day — not the 0.5–1.5 the next paragraph assumed — with a median of two uploads in four weeks and 37 seeds publishing none. Priced from that, a year of history is about 430 units for 100 channels and 2,140 for 500, once (740 and 3,680 at twice the rate), and keeping it fresh 6–12 and 30–60 units a day. That leaves headroom everywhere except search, which is the scarce resource and belongs to discovery alone.

**Re-measured at 694 seeds, 2026-11-06.** The poll loop spends 2,190–2,290 of its 3,000 units a day, 76% of them, and the general pool about five, so the run to 850 seeds predicted below is the one number here to keep an eye on. `itgraph_youtube_quota_spent_units` now says it without asking.

**Re-measured at 894 seeds, 2026-12-02, and the reserve raised to 4,000.** The poll loop spends 2,760–2,925 units a day — 92–97.5% of the 3,000 — and about 3 units a channel a day: discovery (`channels.list`, eighteen calls a pass) is 1,728 of it and the daily checks about 1,000. No pass has ended on a spent pool and none has put work off, but nothing is to spare, and the shared monitoring's alert at 90% of the reserve has fired every day since the 175 seeds of 18 November while saying nothing. It is replaced by alerts on what would be lost — passes ended `pool_spent`, and passes that put work off (`alert-on-youtube-poll-quota`). The reserve of 4,000 holds to about 1,250 channels, and leaves the general pool 5,000 against the 3,500 it spends, the comments' own ceiling of 3,000 among them.

**Re-measured at 175 seeds, 2026-11-01.** The upload rate is 0.40 a channel a day over 28 days — 0.33 for the English seeds, 0.58 for the Russian ones from Telegram — and 47 seeds published nothing. A year's walk cost 4.5 units a seed for the original 105 and 9.1 for the 70 from Telegram, which upload more; so "430 for 100" holds only for the first mix. Priced from that, the poll loop comes to about 700 units a day now and 1,600–1,850 at 500 seeds, and its 3,000 run out at about 850. The general pool spends about 90 a day at 500 outside rounds: past uploads about 50, featured lists about 20, lookups about 20.

Search is charged to Google's own bucket, and the ledger knows it since change 5: a pool of its own, 100 calls less the same 10% margin, and `quotaExceeded` ends the day for the bucket that drew it — the main one, which the general pool and the poll loop share, or search's — so a spent search bucket cannot stop the poll loop. How Google reports a spent search bucket is undocumented; an answer other than `quotaExceeded` stops the search with an error and marks nothing.

**The poll loop's cost is discovery, not readings — and this paragraph used to price only the readings.** "About a thousand live videos every 15 minutes is about 2 thousand a day" is right for the snapshots (fifty videos of any channels to a unit) and silent on finding the videos. `playlistItems.list` is a unit per channel per call with no batch form, so listing every channel's uploads every 15 minutes is 9,600 units a day for 100 channels and 48,000 for 500 — the whole quota several times over. What change 2 built instead: every pass asks for every seed through `channels.list`, fifty to a unit, and lists a channel's uploads only when its public video count has moved — plus once a day whatever the count says, because the count is a trigger rather than the truth (an upload and a deletion in one interval cancel out, and how fast it moves is undocumented). That is ⌈N/50⌉·96 + U·N + N units a day, with U uploads per channel per day: 342–442 for 100 channels and 1,710–2,210 for 500 at U = 0.5–1.5, and 1,830–2,500 for 500 with the readings. Measured, 105 seeds cost about 490 a day with the readings, so 500 come to about 1,700, and the reserve was set at 3,000 — moved to 4,000 on 2026-12-02, above. Which path found each video is recorded, so how often the count misses is measured rather than assumed — except that a restore reset it while dumps carried no `yt_raw_*` rows and did carry `yt_channel_polls`: after the move to the server every channel's stored count was missing, and its first listing there was recorded as a moved count (655 videos in all), and the per-path history from before the move was lost with the videos it lived on. Labelling a listing after a restore as `count` is a fix of its own, outside change 3. Rejected on the way: RSS `feeds/videos.xml` (not the API, and intermittently failing since December 2025), WebSub (documented, but it needs a callback the host's firewall does not admit), `activities.list` (a unit per channel like `playlistItems`), `search.list` (discovery's 100 calls), and deriving the uploads playlist id from the channel id (works, and is undocumented).

**Quota is granular now.** Since 2026-06-01 `videos.insert` and `search.list` have buckets of their own, and since 2026-06-03 `videos.batchGetStats` — statistics, publication time and duration for a list of ids, a unit a call — has one too, 10,000 a day. It would move the poll loop's readings off the main bucket and return no titles at all; it is not used yet, because it is new, its id limit is undocumented, it is not on the site, and the ledger would need exhaustion per bucket rather than per day. Checked on 2026-11-01, it also returns no channel id and no `liveStreamingDetails` — so a reassigned video goes unseen and a stream's age cannot be counted from its start — and its reference lists no `fields` parameter. It saves nothing for past uploads either: the refresh calls `videos.list` for the payload anyway, and the counters come in the same unit. The main bucket is not tight; this is the option if it becomes so.

**Separate tables, not a platform column.** `tg_id bigint` is a primary or foreign key in about a dozen tables, `tg_alerts` among them (it references `tg_raw_messages`), and YouTube ids are strings — `UC…` for a channel, eleven characters for a video. Generalizing means migrating the working database under a live bot to gain nothing. What is shared is code, and only the pure part: `scoring/`, `schedule.py`, the bot's claim–send–mark loop. YouTube tables carry a `yt_` prefix, and since `rename-telegram-tables` (2026-11-16) Telegram's carry `tg_`, as do the enum types only Telegram uses; collection lives in `src/itgraph/yt/`, as Telegram's does in `tg/`.

**The graph is thin, and the product is the alert.** YouTube has no repost. What references remain: `@handles` and channel links in descriptions, and links to another channel's video — a post-level edge, the nearest thing to a forward. Featured channels come through `channelSections`. There is no counterpart to `channels.getChannelRecommendations`.

**Featured channels, probed on 2026-11-01.** One `channelSections.list` on a seed whose page shows a featured shelf: eight sections, the shelf's two channels — the two the page shows. The types came back lowercase (`multiplechannels`, `recentuploads`) where the reference writes `multipleChannels`, and five of the eight as `channelsectiontypeundefined`, which the reference does not list. Decided by the operator: the type is not read at all, and any section's `contentDetails.channels` is the featured list — what the reference says that field holds. Change 5 reads them with the refresh, a unit a seed, and takes them as channel-level references of the graph. So the snowball will be slower than Telegram's and reaching 500 will take more review by hand, and "who talks to whom" will be answered thinly. "What travels" is answered at full strength.

`brandPartner`, a part of `videos.list` since 2026-07-07, was described here as a reference from a video to a channel. Checked on 2026-11-01, it is not one: it holds "details about the brand partner linked to the video for Creator Initiated Brand Partner Access (CI BPA)" — the creator lets an advertiser see the video's statistics and run it as a partnership ad — and returns that partner's channel id. It answers "who sponsors whom", none of the three questions above, and whether an API key receives it at all is undocumented. Not read; a one-unit probe belongs to change 5's explore, and reading it would add a field to `docs/privacy.html`.

**Measured on 2026-11-01, the thinness is real.** Over 8,155 descriptions of 95 seeds:
- handle links (`youtube.com/@…`) are the main form — 1,062 links, a fifth of them to the channel itself, 84 to other seeds, 762 to 84 handles outside the inventory;
- channel-id links are 87% the channel's own subscribe links;
- of 1,387 distinct linked videos, 530 are stored and 516 of those are the channel's own; 14 lead to another seed's;
- no unknown target is named by more than two seeds.

**So the first source of candidates is Telegram, not YouTube.** The same crowd's Telegram seeds link YouTube constantly, and their history is already collected. Change 4a ranks the YouTube channels they link by distinct seed families — the unit "Expanding the seed set" argues for — and adds the top hundred for review, before change 5 turns to YouTube's own references. The ranking leans Russian-language, as the seeds do; each run's hundred is reviewed before the next, and the next run brings the next hundred.

Bare `@handle` mentions are YouTube's own feature, chosen from a list in titles and descriptions, and this crowd writes them often — 2,045 in 709 descriptions. They name a handle in the inventory 5–47 times less often than a link does, though: most are the same people's accounts elsewhere, X being linked from 30% of descriptions. So a bare mention counts only when the inventory carries the handle; the closed set grows with each review, and the share is re-measured once it has.

**Three signals, not four.** Views, likes and comments; there is no forward. Each gets its own curve, as on Telegram, and the curves are measured, not borrowed: YouTube views accrue over days rather than the eight hours a Telegram post takes. As built in change 2, a video is read at discovery and then at 1, 2, 4, 8, 12, 18, 24 and 36 hours and 2, 3, 4, 5, 7, 10, 14, 21 and 28 days, with a 29-day horizon; past it, the refresh of past uploads reads it again every 25 days for a year — and, since `add-late-readings`, takes its counts alone daily up to 120 days and weekly after (see "Late growth" below). Checking those choices against the data is change 7's. Shorts are a separate population — since 2025-03-31 their `viewCount` counts every play and replay with no minimum watch time — and the API has no flag that says a video is a Short, only heuristics. The undocumented `UUSH`/`UULF` playlists and requests to `/shorts/` are not used; format classification is change 7's. The poll loop collects every format and records none. Since 2026-08-24 the API reference says the same of every format: long-form, live and Shorts count a view "the moment a video begins to play", autoplay and hover included. So Shorts no longer differ by how a view is counted, only by how they are watched — and every view count is inflated by autoplay, which a curve measured on data after that date absorbs and one borrowed from before it would not. Streams and premieres have their own notion of when a video started.

**The channel's own reference takes months, not weeks.** At one to three uploads a week, twenty of a channel's own videos at the same age take months of watching to collect. Hence the order below: the poll loop goes second, before the history walk, because it is the only part whose value accrues in wall-clock time, and the decomposition fallback carries scoring for longer than it did on Telegram.

**The history walk is built ahead of its readers and switched on with the first of them.** Change 3 walks each seed's uploads back a year. Nothing walked unattended and nothing kept past uploads fresh until `youtube_backfill_enabled` was turned on — which change 4, the history's first reader, did. From then the year rolls forward without walking again: the poll loop feeds it at the front and `yt refresh` keeps it; since 2026-11-11 the walk and every refresh of a past upload also take a reading, which gives change 7 a mature reading of every past upload and a measured curve past 28 days. Which window counts as mature on YouTube is change 7's to measure — Telegram's 28–120 days were fixed against a channel's growth, and YouTube views keep accruing for months, so [29; 90] and [29; 120] are the candidates; the year's depth covers both, and is a setting. Priced for 500 at change 5: 22 thousand videos and 30 MB at 175 seeds, about 64 thousand and 90 MB at 500, nearer 100 thousand if the mix leans to the faster-uploading seeds. The depth is revisited at 1,000 seeds or 150 thousand stored videos. Since `walk-new-seeds` (2026-11-17) the unattended walk runs hourly rather than daily, so a new seed is walked within the hour of being marked; a run with nothing to walk makes no request.

### Alerts

The same bot, a separate chat per platform. YouTube gets its own queue table, `yt_alerts` — the existing `tg_alerts` table references Telegram's `tg_raw_messages`, and an alert about a post nothing collected should stay unrepresentable — and its own chat beside `alert_chat_id`.

**Decided by the operator on 2026-11-11, built by `route-alerts-by-platform`:**

- **One forum chat for YouTube, a topic per language,** English and Russian; the readers of both are the same people. Topics are made by hand and named to the role; the bot is no administrator.
- **The topic is the channel's language at the moment of sending,** so a relabelled channel's alert follows the label, and one whose channel stopped being a seed is still delivered.
- **Channels labelled `other` get no alerts.** An alert whose channel turned `other` while it waited is closed as excluded, counted and not sent. For change 7: `other` channels are not scored at all. Collection, the history walk and the mention graph keep reading them.
- **A YouTube alert lives as long as the reading it was scored on,** and so with its video's data. It copies nothing YouTube said. Its message names YouTube with a link to the video, dates YouTube's counts and itgraph's score separately, and states that the score is itgraph's.
- **A sent message stays as sent.** Nothing is deleted or edited later. The Bot API could not do the first anyway: a bot deletes a message only within 48 hours of sending it.
- **Each destination keeps its own account** — cap, quiet hours, digest — with YouTube's two topics set alike, cap 10 a day.
- **No feedback buttons.** In three months one verdict was given, a test on the first day. Thresholds were argued from alerts read offline.

What it was decided on: Telegram's alerts over the 28 days to 2026-11-11, Moscow time, as aggregates.

```
  heads raised a day           mean 10.1, median 8, p90 21, max 28
  sent directly                9.6 a day; the cap of 20 reached on a burst day
  into the digest              0.5 a day — 11 of 13 over the cap, 2 from quiet hours
  by hour                      16–20 h hold 126 of 271; 02–07 h hold 3, the collector being asleep then
  verdicts                     1 of 813 since 2026-08-08
```

At 500 English and 169 Russian seeds, the upload rates above give about 165 and 98 videos a day. At Telegram's share of about 1.7% of posts, that is about 3 and 1.7 alerts a day. Change 7's replay prices the real volume. YouTube is polled around the clock, so unlike Telegram it will raise alerts at night: at Moscow's quiet hours, much of the English topic will arrive in the 09:00 digest.

Two defects of the delivery loop were fixed on the way:

- **A digest longer than Telegram's 4,096 characters failed forever,** and kept every held alert undelivered. Digests now go in parts.
- **Ten alerts held overnight blocked every direct send until the digest.** Held alerts are now marked, and are no longer claimed for direct sending.

### Scoring

Change 7 scores a video as Telegram scores a post — `expected = reference × factor × curve(age)`, views and likes as log-ratios over their spread, comments as negative-binomial counts — under numbers measured on YouTube. Measured on 2026-11-11, from readings since 2026-11-01 alone (the move to the server restored the YouTube tables empty, dumps then carrying no YouTube rows) and the history walk's payloads, which held no counters:

- **The upload rate is lower than assumed:** 134 videos a day in English and 43 in Russian over 28 days, not 165 and 98; 40% of the English seeds and 32% of the Russian published nothing in 90 days, and the ten busiest Russian channels publish 46% of the Russian videos.
- **Uploads come in batches:** of one channel's consecutive uploads over 90 days, 14% follow the last by under a minute and 65% by under a day — conference channels publish talks together.
- **Formats:** 28% of uploads run 60 s or less, 17% 61–180 s, 47% longer, 8% are broadcasts. Within one channel at a day old, 61–180 s videos read like the 60-second ones (0.73 and 0.76 of the long-form median), not like long-form, so short-form is everything up to 180 s; `#shorts` marks one short video in eight and is not read.
- **The first hours of the view counter lag:** zero views on a tenth of videos at one hour, no movement between readings on a quarter at two, then ×3.5 from two hours to four against likes' ×1.5. Nothing is scored before three hours.
- **Views still grow at a week:** at seven days long-form videos hold 1.70 of their day's views, Shorts 1.59 — no saturation like Telegram's at eight hours.
- **Comments:** zero on 46.5% of long-form videos at a day old; likes absent on 2.7%, comments on 5.4%.

What was decided on it (the explore of 2026-11-11, the operator's answers in `add-youtube-virality-scoring`'s proposal):

- **Short-form and long-form are scored apart,** each with its own references, curves and spreads; streams and premieres are not scored, and are counted.
- **The reference is a channel's own newest videos at a day old** — 20 of them, at least 10, none older than 180 days — and otherwise its settled videos, one reading each, the latest at 29–120 days (the earliest since `add-late-readings`, whose daily readings would otherwise age it), at least 10, times its kind's factor. [29; 120] covers 84% and 79% of the last 90 days' long-form uploads in English and Russian, 89% and 97% of the short-form. Comments take no settled fallback, as on Telegram.
- **Bands from three hours to eight and a half days,** one scheduled reading in each; alerts raised from 3 hours to 7 days of age.
- **A channel's spikes within 24 hours are one event,** not six hours: readings are hours to days apart. No burst collapse — a batch of talks is distinct videos, which folding already makes one message.
- **One threshold for both languages,** YouTube's own, priced by a replay that refits the baselines for each day it scores; 3.7 until then is provisional. The target is about 2–5 messages a day in English and 1–2 in Russian.
- **Settled readings were made at once** by a one-off refresh of every past upload on 2026-11-11 (1,715 units), rather than waiting for the refresh cycle; the next comes 25 days later.

**The threshold, priced on 2026-11-12** by a replay of 2026-11-02 to 12 with settled readings taken after each day (`--late-settled`): 221 of 669 channels scored, 193 of them on their settled videos alone. Messages a day after folding, and what became of the crossings old enough to tell — still at least twice their norm at three days or more, or not:

```
  z      2.6    2.8    3.0    3.3    3.7    4.1    4.5    5.0
  en     4.5    3.5    2.8    2.1    1.2    0.8    0.6    0.3
  ru     0.7    0.5    0.4    0.2    0.1    0.1    0      0
  held   45/49  36/39  30/31  20/21  10/10  5/5    3/3    1/1
```

3.0: inside the 2–5 a day asked for in English, and almost nothing that crossed faded. Russian stays under its 1–2 at any threshold worth having: few Russian channels are scored yet, which more data mends. At 3.3 a crossing was mostly ten to thirty times its channel's norm, because most channels are measured against their settled videos and the spreads are wide; as channels move to references of their own the spreads narrow and the same video scores higher, so the threshold is re-priced at calibration, as Telegram's was. Comments crossed at no minimum tried — they are scored only on channels with a reference of their own — so their minimum stays Telegram's ten. One channel's crossings fell mostly within six hours of each other or more than two days apart, which the day-long fold window separates.

### The weekly list

Change 8 answers "what took off" a second way: once a week, per language, the channels whose videos of the week did best against their own. An alert says "now", and a topic's history cannot be read back as a week; at the alerts' threshold the Russian topic gets three or four channels a week, too few to see what the week was about. Measured on 2026-11-12 by a replay of 5–11 November in the test environment, events a week after folding, and of the crossings old enough to tell, how many had faded:

```
  z        1.5    2.0    2.5    3.0
  en       129     81     49     27
  ru        20     11      6      4
  faded    10%     7%     6%     3%
```

What was decided (the explore of 2026-11-12, the operator's answer in `add-youtube-weekly-list`'s proposal): the week is a calendar week of publication, Monday to Monday in Moscow, and the list goes on the Monday after at 10:00; ten channels per language above z 2.0, one entry per channel — its best video, Shorts and long-form together — and how many more of its videos reached the floor; a shorter list rather than one padded below the floor, and a week with nothing above it said rather than left silent. Each reading is scored against the baseline run that was newest when it was taken, which is what the live pass scored it against; the runs are kept for that. The list goes to the alerts' topics, outside the cap and the digest, after quiet hours, without a link preview, and each entry shows what an alert shows — YouTube's counts with the time they were read, beside itgraph's score — because the site promises the score is always shown next to them.

### Order of changes

| # | Change | What it delivers |
|---|---|---|
| 1 | `add-youtube-inventory` | API client, quota ledger, `yt_channels` and `yt_raw_channels`, import, review by file from the operator's machine over SSH, the refresh |
| 2 | `add-youtube-snapshots` | The poll loop: uploads noticed by video count with a daily check, readings from an hour to 28 days, a fifteen-minute timer |
| 3 | `add-youtube-backfill` | A year of uploads per seed, the listing's order checked rather than trusted; kept fresh by the refresh and walked daily once switched on, with change 4; a reading on every walk and refresh of a past upload, the mature baseline the fallback needs |
| 4 | `add-youtube-mention-graph` | Title and description references → edges and pending targets, worked out on reading and never stored; bare mentions against the inventory only; no network; the history walk switched on |
| 4a | `add-youtube-candidates-from-telegram` | The Telegram seeds' own YouTube links → candidates: links read from posts already collected, the channels behind linked videos and handles looked up for their id alone, ranked by distinct families on reading, the top hundred added for review; nothing joined stored |
| 5 | `add-youtube-discovery` | Three review queues of YouTube's own beside Telegram's: the seeds' references looked up and ranked by distinct seeds, their featured lists read with the refresh, and search with the operator's queries in a bucket of its own; the ledger's exhaustion per bucket; the round to 500 English seeds as a runbook |
| 6 | `route-alerts-by-platform` | The YouTube alert queue, gone with its video's reading; a forum chat for YouTube with a topic per language, `other` excluded; each destination's own cap, quiet hours and digest; rendering; the bot role's grants; digests in parts, held alerts marked, the feedback buttons removed |
| 7 | `add-youtube-virality-scoring` | Curves, spreads and threshold measured on YouTube data, short-form and long-form apart, broadcasts left out; a channel's own reference at a day old or its settled videos; a day's spikes of a channel one event; the replay refitting day by day; `scoring/` made platform-blind, Telegram's answers pinned by a record; two passes in every environment; a series of each platform's baseline runs |
| 8 | `add-youtube-weekly-list` | The weekly list per language: a calendar week by publication, each reading against the run in force when taken, one entry per channel above z 2.0, ten at most; stored without what YouTube said, sent by the bot in parts to the alerts' topics; a pass in every environment, closed by the restore and tried by preview; a series per language of the newest list computed and delivered |

**Left to change 5's explore by change 4, and how each closed (2026-11-01, measured at 175 seeds):**
- **`brandPartner`: not read, and not probed.** It is a sponsorship grant, not a reference, and answers none of the three questions. A probe could not have settled whether an API key receives it: an empty answer reads the same as "this video has none", and no video is known to carry one.
- **Shortened links: not expanded.** 5,264 of them in 2,392 of 20,604 descriptions (11.6%): `bit.ly` 1,903, `amzn.to` 1,613, `goo.gle` 833, `ow.ly` 331, `clck.ru` 328, `jb.gg` 90. The parser's count and a regex's agree; change 4's "15% of descriptions" for `bit.ly` came from a looser pattern, and it is 4.8%. Affiliate, Google's own and sponsor links alone are about half. An expansion is a request to a third party, most likely counted as a click on the creator's link, and the privacy page would have to name every shortener.
- **Bare mentions: the rule stands.** Counting own channels, a bare `@` now names the inventory in 4.5% of cases against 41% for a handle link (0.6% and 28% at 95 seeds); the closed set grows with the inventory as intended — 8 hits became 46. Re-measured once the inventory reaches 300 records.

And the thread with no change of its own: Telegram links in descriptions are now 3,996 from 42 seeds, against 251 from 4 — the channels found through Telegram link back to it. Finding Telegram channels through YouTube data is still a purpose the site does not state, so they stay counted and never read.

### Rounds to 500 English seeds

Decided by the operator on 2026-11-01: the 500 counts English seeds only. 123 at the start of change 5; 377 to go. A round is about a hundred candidates in one review file, mixed from the four queues by what the last round yielded:

| Queue | Bound | First measured yield |
|---|---|---|
| Telegram (4a) | ≥ 2 families | 70 seeds of 100, 22 of them English (of 43 English candidates) |
| mentions | ≥ 2 seeds, then 1 | — |
| featured | ≥ 1 seed | — |
| search | YouTube's order | — (both search types compared in the first round) |

Telegram's ranking thins after its top, so at its English yield the rest adds a few dozen English seeds; the English 500 rests on YouTube's own queues, search above all. At an English yield of 0.3–0.5 across them: 750–1,250 candidates, 8–13 rounds. After each round, `discovered_via × status × lang` is recorded here as aggregates.

The critical path is 1 → 2 → weeks of snapshots → 7; changes 3–5, 4a among them, fill that wait, and 6 fits anywhere before 7. Calibration follows scoring as its own change, as `calibrate-virality-scoring` did. Comments were the last platform-wide exclusion to fall (`add-top-comments`, 2026-11-29): a video's comment threads are read with the daily refresh, twice, at 7 and 28 days — measured, ~95% of a video's comments at a month are there by day 14 — the first page of threads in YouTube's own relevance order, under a ceiling of its own in the general pool.

### X, and why it waits

X has the graph YouTube lacks — retweets, quotes, mentions and replies are a direct counterpart of forwards — and no free way to read it.

- **The official API** is pay-per-use: $0.005 per post read, a post read twice inside one UTC day charged once, capped at 3 million post reads a month. Estimated for 500 accounts at about two posts a day each, replies excluded: about $1.8 thousand for a year of history, and $300–500 a month to poll.
- **Resellers** quote about $0.15 per thousand tweets, which is cheap and grey: they resell scraping, and the prices come from reviews rather than their own pages.
- **The free route** is an account-pool scraper (twscrape, Twikit). Against X's terms, the accounts get banned, it reportedly breaks every few weeks — and a pool of accounts *is* the switching of accounts to escape a limit that this project rules out on Telegram. Rejected.

So X waits for a budget decision, or for a different reading of "Twitter". A good part of English-language tech moved to Bluesky, whose API is free, needs no authentication for reading, and has reposts and quotes. Whether the task means X specifically is a question for the manager.

## Late growth

**The task, received on 2026-11-16:** catch what took off long after it was published, on both platforms, above all on YouTube. Neither collector could see it. A Telegram post was read until 48 hours and never again. A YouTube video was read until 28 days, then every 25 days, so a late jump either reached no reading or was averaged into one 25-day step.

**Measured on 2026-11-16 on the production database, as aggregates:**

- **A Telegram post still moves at the horizon.** Views between 24 h and 48 h grow by a median ×1.12, p90 ×1.28, p99 ×1.58 (8,040 posts over two weeks). Forwards and reactions grow by ×1.04 at the median and about ×1.2 at p90.
- **14% of reposts by other channels arrive after 49 h** (4,139 over 120 days): 9.3% at 49 h–7 d, 3.1% at 7–30 d and 1.7% later. A post's second distinct family comes after 49 h in 21% of cases, but only 180 posts in 120 days had a second family at all. So the cascade signal stays thin late, as it is early.
- **The Telegram poll window already held old posts' counters, and dropped them.** At the median seed's 0.40 posts a day, a window spans about 17 days of posts. It spans at least 7 days for 73% of seeds, at least 30 for 37%, and under 3 for 9%.
- **YouTube videos speed up again inside the loop's four weeks.** In two weeks, 22 of about 2,400 videos read past day 4 at least tripled their daily views over the previous interval, at 200 a day or more. The median start was day 12, and the median gain +50% of everything gained before (p90 ×6.4). 16 of the 22 ran three minutes or less. From day 7 to day 14, long-form views grew by a median ×1.075 (p99 ×2.0) and short-form by ×1.03 (p99 ×2.4).
- **Past 29 days nothing could be measured.** No video had two readings past that age.
- **Quota was not the constraint.** The general pool spent 5 of its 6,000 units a day.

**What other people do.** Outlier tools (vidIQ, 1of10, ViewStats) rank a video against its channel's usual views, and watch view velocity and whether it is accelerating. Yu, Xie and Sanner (ICWSM 2015, about 172 thousand videos over two years) found that videos go through several popularity phases, not one curve.

**Decided by the operator on 2026-11-16, as three changes:**

| | Change | What it delivers |
|---|---|---|
| A | `add-late-readings` | Collection alone, because a late reading is a time series nothing can fetch again. Telegram keeps the counters its window already brings, at 3, 4, 5, 7, 10, 14, 21 and 30 days, up to 35, with no request added or changed. YouTube's refresh ends by reading past uploads' counts alone, daily to 120 days and weekly to a year: about 400 units and 20 thousand rows a day. The settled reference takes a video's earliest reading in its window, so daily readings do not age it. Telegram's fits leave out readings past the horizon. Each refresh run is recorded, with a series. |
| B | `add-telegram-weekly-list` | Telegram's weekly list, in the shape of YouTube's (change 8): a calendar week by publication, on the Monday after at 10:00, to Telegram's alert chat. Each reading is scored against the baseline run in force when it was taken, as the live pass read posts; ten channels at the alerts' own threshold, one entry each — its best post, and how many more reached the threshold; an entry shows what an alert shows. The week's arithmetic and the ranking are shared with YouTube's list, which does not change. |
| C | `add-second-wind` | A "second wind" section in both weekly lists: an older post or video judged by what it gained over the week against its channel's norm, not by its level — at day 60, +50% in a week moves a level's z by a fraction. Shorts are left out of the judging, and still collected. Built before A's readings could price it, so it runs in the shadow until calibrated on them (below). |

Telegram's late coverage follows the posting rate. A channel publishing more than about three posts a day keeps a post in its window for under three days, so C has to say which channels it can judge.

**B, measured on 2026-11-16 over the five weeks from 2026-10-12, as aggregates.** At the alerts' threshold, z 3.7, 29 to 41 channels a week had a post cross it, so a list of ten is full every week; YouTube's floor of 2.0 was there to fill a thin Russian list, a reason Telegram does not have. Telegram's bands end at 9.5 hours, so a list scored as the live pass scores is the best of the week's alerts by construction. Views carried a channel's best in 136 of 177 channel-weeks, reactions in 27, forwards in 9 and comments in 5. Each of the five tens held ten distinct author families, so one entry per channel needs no family rule. Telegram's baseline runs were already kept — 37 completed since 2026-08-06 — so past weeks could be previewed at once, with no migration for them.

**C, measured on 2026-11-16, as aggregates**, on the only late growth that could be measured then: YouTube videos 7 to 28 days old, read by the poll loop, over the weeks of 2 and 9 November.

- **A multiple of the channel's norm alone lists slow-burn channels.** A long-form video's weekly gain reached its channel's day-old views for 15 of 189 videos, all 15 from 4 channels with a day-old median of about 46 views, whose old videos gain from search every week.
- **Acceleration separates a second wind from that.** A video's views a day this week over its own last week's: a median of 0.48 for long-form (p90 1.03), so ordinary decay halves the pace. 6 of 505 long-form videos sped up threefold or more; 14 of 478 short-form.
- **Acceleration alone is noise.** Those six gained a median of 30 views, 6% of what they had; one gained over 1,000.
- **Inside 28 days the section is nearly empty.** No video yet had two readings past 29 days, and 17 Telegram posts had two late readings.

**The model, decided on 2026-11-16** (`add-second-wind`'s decision record). An item published before the previous week — Telegram's up to its 35-day horizon, YouTube's long-form up to the walk's year — takes three readings, each the last at or before the previous week's start, this week's start and its end. Its pace is its views a day between the last two, at least two days apart; it qualifies when that pace is at least `A` times the week before's (or there was no growth then), **and** a week at it is at least `M` times its channel's norm — the views a new post reaches at 8 hours, a new long-form video at a day, from the newest baseline run. Views only; falling views never qualify. One entry per channel, by the share of the norm, five at most. Telegram's entry has no counts, as its list's; YouTube's dates the views of its two readings beside itgraph's two multiples.

**The shadow.** `A = 3` and `M = 0.5` are placeholders. Every list computes and stores its section with the thresholds and the switch's state at computing, and `--preview` prints it; the bot sends it only with a list computed while that platform's switch was on, so a list stays as it was computed. Both switches start off. Telegram's section can only judge posts its poll's window still holds, so it favours quiet channels; the calibration reads which channels it lists.

**The calibration.** The list of 30 November is the first whose week has late readings on both sides. From it, two or three weeks of reading: the section's numbers computed in SQL over production's readings at a grid of `A` and `M`, through the reader, as aggregates, and both previews run in the test environment with the thresholds set through its environment. Then a release sets each platform's thresholds and switches it on — never a role input.

## Where it runs

On a namespace of a shared k3s server, as the requirements in `docs/INFRASTRUCTURE.md` ask, deployed by an Ansible role in this repository at a pinned release (`deploy/runbook.md`). What the review of 2026-11-06 kept, and why, is in the archive of `adopt-infrastructure-requirements`.

The shape follows from one fact: the collector cannot be tried anywhere but production. A test environment has its own credentials, and the same account from another address is what this plan names as a ban trigger. So everything else is tried on a restored copy, and the collector's own code is touched as little as possible: the series the monitoring reads come from what the database records, through a process of their own, rather than from counters in `tg/watch.py`.

## Legal note, briefly

Commenter IDs and handles are personal data (152-FZ, and GDPR for any non-Russian scope). Store hashes, do not publish aggregates about individuals, stay at the channel level. **Made true of the raw layer by `remove-person-ids-from-raw-layer` (2026-11-07).** Measured on 2026-11-06, verbatim payloads named people in 109,480 of 274,486 posts — 62,167 distinct users among a post's latest commenters, 6,341 among its top paid reactors, besides signatures, authors and forwards from users — unhashed, in production and in every full dump, and nothing read them. Now the collector removes what names a person before storing a payload (`without_people` in `tg/payload.py`); the revision `fb31bd0b6656` removes it once from what was stored before, when first deployed; the full dumps holding it are pruned about four weeks after that; and a restored copy that still names someone fails its read-back. Channels stay wherever they appear. A comments phase that needs commenter identities brings its own hashing. Also, scraping is against Telegram's ToS — the account ban risk is the operator's own.