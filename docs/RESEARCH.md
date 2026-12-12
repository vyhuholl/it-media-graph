# Design notes & measurements

Empirical measurements, calibration sweeps, and rejected alternatives behind Telegram and YouTube collection, virality scoring, and weekly lists. Current contracts live in [`openspec/specs/`](../openspec/specs/) and [`src/itgraph/README.md`](../src/itgraph/README.md); this file records the numbers those choices were priced from.

---

## Telegram: scoring and alerts

### Current model

- **Score a level against a growth curve, never a ratio:**
  ```text
  expected(age) = channel_reference × factor × curve(age, kind, metric)
  z             = log(actual / expected) / spread
  ```
  `factor` is `1` when using the channel's own 8-hour reference (newest 20 posts within 90 days, ≥10 posts, excluding quiet hours) and scales mature 28–120d medians to 8h when falling back on quiet channels.
- **Comments use negative-binomial counts**, not log-ratios, because ~44–52% of comment readings are zero. Expected count uses the 20 newest 8h counts (zeros kept) scaled by a ratio-of-sums curve, with `ChannelKind`-specific dispersion; minimum `10` comments to alert.
- **One shared threshold (`z 3.7`) across all four metrics**, one alert per post (highest z), `60s` burst/album collapse, and `6h` same-channel event folding.
- **Cascade alerts (`≥2` unaffiliated families)** stay secondary to virality spikes: cascades are clean but too sparse on their own.

### Measurements & calibration history

**Why per-channel growth curves were replaced by a shared curve (July 2026).**  
The median seed channel publishes `0.53` posts/day — getting ~30 posts at a given post age would take ~57 days per channel. Instead, a shared `curve(age, kind, metric)` was fitted across all channels over 353 posts tracked ≥8h (from 211k collected messages):

```text
               15m   30m    1h    2h    4h    8h
  views        17%   22%   33%   50%   76%   96%
  reactions    27%   33%   47%   67%   85%   98%
  forwards     35%   45%   56%   73%   89%  100%
  comments     40%   40%   76%   85%  100%  100%
```

Three findings shaped the model:
1. **Each metric needs its own curve** (at 1h, posts have 33% of views vs 56% of forwards).
2. **`forwards / views` is not age-free early:** it runs ~`0.0146` at 15m vs `0.0078` at 8h (nearly double), because forwards front-load inside the alerting window. Scoring a ratio against a mature baseline over-alerts young posts.
3. **Curves split by `ChannelKind`:** aggregators, personal channels, and media behave alike, while `vacancies` accumulate slower (52% of views at 4h vs 72–81%).

Early mature-median join constants (`factor` to convert 30d median to 8h, and `spread` of `log(actual/expected)`):

```text
  metric      channels  posts  factor  spread
  views          465     586    0.44    0.38
  reactions      436     424    0.68    0.75
  forwards       454     562    0.63    0.77
  comments       304     184    1.00    1.01
```

**Three baseline fixes on 137k readings (August 2026).**
- *Age-dependent spread:* spread ran `1.18` at 15m vs `0.98` at 8h, so spread is fitted per age band (with per-metric fallback for thin bands).
- *Upper bound on mature medians:* an open-ended `≥28d` window gave a median post age of 183d (90p 332d, max 8y), creating per-channel bias from `+1.87` to `−4.48 z` (5% biased past the alert threshold). Bounding to `28–120d` cut 95p bias from `3.23` to `2.30` (`382` scorable channels vs `465`; post minimum lowered `30 → 20`).
- *Contiguous age bands:* six narrow polling windows covered only 273 minutes of a 49-hour horizon, dropping 84% of readings and missing 840 of 3,459 posts (scoring 80–88% of midday posts vs 42% of 03:00 posts). Contiguous bands fixed the coverage gap; threshold was re-priced `3.0 → 3.3` (~6 alerts/day).

**Switching to each channel's own 8h reference (October 2026).**  
Because the raw layer kept initial fetches and `watch` polled at age 0, frozen `28–120d` medians never refreshed and left 72 of 229 channels >`1 z` off zero out-of-sample. Once `watch` accumulated 80 days of 8h readings, using the newest 20 posts within 90 days reduced per-channel bias MAD from `0.81` to `0.15` (only 3 channels >`1 z`; mature medians remain fallback only, accounting for 2 of 196 alerts in 2 weeks). Spreads tightened (personal 8h views `0.395 → 0.183`, aggregator `0.230 → 0.178`), so the threshold was re-priced:

```text
  z      3.3   3.5   3.7   3.9   4.1   4.3   4.5   4.9   5.5
  /day  10.3   9.0   7.8   7.1   6.2   5.3   4.9   4.2   3.5   (vs 8.0 from frozen medians at 3.3)
```

**Comment alerts via negative binomial (2026-11-07, 30 days of production readings).**  
Across 309/550 seeds with open comments (210 scorable, 52% zero readings; earlier 2,301-post check showed 44.2% zeros vs 0.0% for views):

```text
  model                                 past z 3.7    alerts/day (z 3.7, ≥10 comments)
  log-ratio                               0.027%          0.1
  shifted log, log((obs+3)/(exp+3))       6.1%            9.0 (barely decays with z)
  negative binomial (moments)             1.5%            6.0
  negative binomial (likelihood)          0.33%           1.3   (normal tail = 0.011%)
```

Likelihood dispersions per kind: `aggregator 2.45`, `community 2.68`, `company 5.39`, `event 16.8`, `media 1.12`, `personal 1.58`, `vacancies 12.9`. Replayed over 16 days with daily baseline refreshes at `z 3.7`, minimum `10` comments adds `0.75` alerts/day (`1.06` at min `5`, `1.19` with no floor, `1.38` at `z 3.3`; median expected `0.9` vs observed `24`, only 3/39 crossings from channels expecting ≥10). Among the top 20 spikes in 30 days, 17 were genuine reactions, 2 giveaways/contact exchanges, and 1 deleted — no giveaway filter was added.

**Event folding & spread sample floor (2-month run).**  
81 of 196 spike alerts over 14 days arrived in same-channel series (one channel receiving `+400…+1500` views across every post generated 66 alerts). Scoring against sibling posts was rejected because additive injections still inflate young posts' log-ratios. Instead:
- **6h fold window:** widest intra-event gap was 5.5h; separate events were 12–24h apart.
- **60s burst/album collapse:** inter-message gaps merge into background post rates around 1 minute.
- **100-post minimum per band spread:** 20 posts biased 5p spread to `0.52` of full estimate (`0.78` at 100 posts). Combined, daily alerts dropped `14.0 → 8.1/day` with no series spam.

**Telegram baseline alert volume (28 days to 2026-11-11, Moscow time):**
- Heads raised: mean `10.1`/day, median `8`, p90 `21`, max `28` (`9.6` direct, `0.5` digest; `126/271` between 16–20h vs `3/271` between 02–07h).
- Feedback buttons received `1` verdict out of `813` alerts since 2026-08-08 and were removed.

**Cascades & polling mechanics.**
- Distinct unaffiliated families per post (30–60d dense window): 1 family = ~`19`/day (noise), 2 = ~`1.1`, 3 = ~`0.35`, 4+ = once in 2 months.
- Polling snapshots at `15, 30, 60, 120, 240, 480, 1440, 2880` min (plus late readings since 2026-11-16) cost **3–4k `messages.getHistory` calls/day** (~1 every 20–25s). Missed samples are dropped (`age = observed_at - published_at`). Uses a Postgres `due_at` queue with one sequential worker — Redis/`arq` and concurrency were rejected as redundant and ban-risky.

---

## YouTube: collection, quota, and scoring

Started 2026-10-25 to build a 500+ English IT channel inventory (+ Russian IT channels) with near-zero external spend. Seeded manually via resolved handles (LLM suggestions contained dead/invented names, so invalid handles fail upfront).

### Retention & site-reading boundaries

- **Retention (2026-11-11):** Data API payloads (`yt_raw_*`) stay until YouTube stops returning the object; statistics readings are append-only; lookups/featured lists/search runs stay valid for `youtube_answers_fresh_days` (`30`). Video descriptions are parsed on read rather than persisted.
- **Data API auth:** API key directly from the host IP (no account/OAuth/session).
- **Subtitles (`add-youtube-subtitles`, 2026-11-29) & channel links:** captions and channel-page links are absent from Data API v3, and YouTube bot-checked host IPs on two probes a week apart. `yt-dlp` via an isolated proxy (`itgraph-proxy-youtube`, without JS runtime/account) fetched tracks in `4` requests/video (out of 7 default `yt-dlp` requests); plain XML is ~17× smaller than `json3` (~20 bytes/char); generated tracks were available at 31h and 13m alike.

### Quota & discovery cost

Main project bucket is `10,000` units/day (resets midnight PT; `channels.list`, `playlistItems.list`, `videos.list`, `channelSections.list`, `commentThreads.list` = 1 unit/call including errors), plus a separate `100` calls/day bucket for `search.list` (`1` unit/call). Reserved internally as: `1,000` (10%) safety margin, `4,000` watch reserve (raised from `3,000` on 2026-12-02), `5,000` general pool, and `90` search pool.

**Why `channels.list` triggers `playlistItems.list`:**  
Polling `playlistItems.list` (1 unit/channel, unbatched) every 15m across 500 channels would cost `48,000` units/day. Instead, `yt watch` polls `channels.list` (50/unit) and calls `playlistItems.list` only when `videoCount` changes or once every 24h (`⌈N/50⌉·96 + U·N + N` units/day). *(Note: after restoring to the server without `yt_raw_*`, 655 first-seen videos were tagged `count` instead of initial sync.)*

**Quota measurements as the seed count grew:**

| Date | Seeds | Daily `yt watch` spend | Notes & upload rates |
|---|---|---|---|
| 2026-10-26..11-01 | 105 | ~490 (`288` discovery, `113` lists, `91` readings) | `0.22` uploads/ch/day (pub) / `0.28` (new); median `2` in 4w, `37` idle; general pool ~`1`/day |
| 2026-11-01 | 175 | ~700 | `0.40`/day (`0.33` EN, `0.58` RU; `47` idle); 1y walk `4.5` u/seed (EN mix) vs `9.1` u/seed (TG-derived RU); general ~`90`/day projected at 500 |
| 2026-11-06 | 694 | 2,190–2,290 (76% of 3k) | general pool ~`5`/day |
| 2026-12-02 | 894 | 2,760–2,925 (92–97.5% of 3k) | ~3 u/channel/day (`1,728` discovery, ~`1,000` daily checks); reserve raised to `4,000` (~`1,250` seed headroom), general `5,000` vs ~`3,500` spent (incl. `3,000` comments cap); 90% reserve alert replaced by `pool_spent` / deferred-pass alerts |

**Rejected discovery & quota alternatives:**
- **RSS (`feeds/videos.xml`):** non-API, intermittently failing since Dec 2025.
- **WebSub:** blocked by host firewall.
- **`activities.list` / `search.list`:** 1 unit/channel or separate 100/day bucket.
- **Undocumented `UU...` playlist derivation:** relies on undocumented ID prefix behavior.
- **`videos.batchGetStats` (separate 10k bucket since 2026-06-03):** returns no titles, no `channelId`, no `liveStreamingDetails`, undocumented batch size, and no `fields` parameter; saved as an option only if main quota tightens.

### Mention graph, probes, and discovery queues

- **Separate `yt_` / `tg_` tables:** `tg_id` (`bigint`) is a PK/FK across ~12 tables (`tg_alerts` → `tg_raw_messages`), whereas YouTube IDs are strings (`UC…`, 11-char video IDs). Shared code lives in `scoring/`, `schedule.py`, and the bot loop; Telegram tables gained `tg_` prefixes on 2026-11-16 (`rename-telegram-tables`).
- **Featured channels (`channelSections.list`, 2026-11-01):** API returns lowercase types (`multiplechannels`, `recentuploads`) and `channelsectiontypeundefined` (5/8 sections on a test seed) rather than camelCase docs. Types are ignored; `contentDetails.channels` is read directly.
- **`brandPartner` (`videos.list`, 2026-07-07) — rejected:** stores Creator Initiated Brand Partner Access (ad sponsorship grants), not content references, and an empty answer cannot confirm API-key visibility.
- **Description & link density measurements:**
  - *At 95 seeds (8,155 descriptions, 2026-11-01):* `1,062` handle links (`~20%` self, `84` other seeds, `762` to `84` external handles); `87%` of channel-ID links were self-subscribe links; of `1,387` distinct video links, `530` were stored (`516` self, `14` other seeds); no unknown target had >`2` seeds. Bare `@` mentions were `2,045` in `709` descriptions, mostly X handles (`X` linked in `30%` of descriptions) — so bare `@` resolves only against the closed inventory (`0.6%` hit vs `28%` for handle links at 95 seeds; rose to `4.5%` vs `41%` at 175 seeds, `8 → 46` hits).
  - *At 175 seeds (20,604 descriptions, 2026-11-01):* `5,264` shortened links in `2,392` descriptions (`11.6%`: `bit.ly` `1,903` / `4.8%`, `amzn.to` `1,613`, `goo.gle` `833`, `ow.ly` `331`, `clck.ru` `328`, `jb.gg` `90`) — left unexpanded to avoid third-party tracking hits and privacy-policy expansion.
  - *Telegram backlinks:* `3,996` `t.me` links from `42` YouTube seeds at 175 seeds (up from `251` from `4` at 95).

**Rounds to 500 English seeds (started at 123 EN, 377 remaining on 2026-11-01):**

| Queue | Threshold / order | First measured yield |
|---|---|---|
| Telegram (`4a`) | ≥2 distinct families | 70 seeds / 100 (`22` EN of `43` EN candidates) |
| mentions | ≥2 seeds, then 1 | — |
| featured | ≥1 seed | — |
| search | YouTube relevance order | — |

Projected `750–1,250` candidates (`8–13` rounds) at `0.3–0.5` EN yield. Backfill sizing: `22k` videos / `30 MB` at 175 seeds, ~`64k` / `90 MB` at 500 (up to ~`100k` for faster-uploading mixes); revisit depth at `1,000` seeds or `150k` videos. Backfill walks switched to hourly on 2026-11-17 (`walk-new-seeds`).

### Virality scoring & weekly lists

**Measurements (2026-11-11, from readings since 2026-11-01 + 1y backfill):**
- **Upload cadence & batches:** `134` EN/day, `43` RU/day over 28d (`40%` EN and `32%` RU idle over 90d; top 10 RU channels = `46%` of RU videos). `14%` of consecutive uploads follow within `1m`, `65%` within `1d` (conference talks).
- **Format split (`≤180s` = short-form):** `28%` ≤60s, `17%` 61–180s, `47%` longer, `8%` broadcasts. At 1 day old within the same channel, `61–180s` videos behave like `≤60s` (`0.73` and `0.76` of long-form median), so short-form includes everything `≤180s` (`#shorts` tags only 1/8 of short videos and is ignored). Broadcasts/premieres are skipped. Since 2025-03-31 (Shorts) and 2026-08-24 (all formats), YouTube counts views immediately on play/autoplay/hover, so post-Aug-2026 curves absorb this uniformly.
- **Early view lag & slow saturation:** `10%` of videos report `0` views at 1h, `25%` show no change at 2h, then views jump `×3.5` from 2h→4h (vs likes `×1.5`) — nothing is scored before `3h`. Views still grow at 7d (`1.70×` 1d views for long-form, `1.59×` for short-form).
- **Comments & missing counters:** `46.5%` of 1d long-form videos have `0` comments (`2.7%` lack likes, `5.4%` lack comments). ~`95%` of 1m comments arrive by day 14, so `add-top-comments` (2026-11-29) reads comments twice, at `7d` and `28d`.

**Current YouTube scoring & schedule design:**
- **Readings:** discovery + `1, 2, 4, 8, 12, 18, 24, 36h` and `2, 3, 4, 5, 7, 10, 14, 21, 28d` (29d horizon), then 25d refreshes for 1y + late readings daily `≤120d` and weekly `>120d` (`add-late-readings`).
- **Scoring:** short-form and long-form scored separately on views, likes, and negative-binomial comments (`min 10`), across bands from `3h` to `8.5d` (alerts `3h–7d`), with `24h` same-channel folding (no burst collapse).
- **Reference:** 20 newest format videos at 1d old (`≥10`, `≤180d`), falling back to settled videos (`29–120d`, covering `84%`/`79%` EN/RU long-form and `89%`/`97%` short-form; initial settled baseline seeded via a one-off `1,715`-unit refresh on 2026-11-11).
- **Threshold calibration (2026-11-12 replay of Nov 2–12 with `--late-settled`, 221/669 channels scored, 193 settled-only):**

```text
  z      2.6    2.8    3.0    3.3    3.7    4.1    4.5    5.0
  en     4.5    3.5    2.8    2.1    1.2    0.8    0.6    0.3
  ru     0.7    0.5    0.4    0.2    0.1    0.1    0      0
  held   45/49  36/39  30/31  20/21  10/10  5/5    3/3    1/1
```

Picked `z 3.0` (`2.8` EN/day against target `2–5/day`, `30/31` still ≥2× norm after 3+ days). At earlier provisional `3.3` on settled-only channels, crossings were `10–30×` norm.

**Alerts & weekly list calibration:**
- **Alert routing (`route-alerts-by-platform`, 2026-11-11):** single forum chat with `en`/`ru` topics (`other` excluded, checked at send time), `10/day` cap per topic, multi-part digests, held-alert tracking, and one-time in-place text edits for late summaries (`write-summaries-into-sent-alerts`, 2026-12-07; Bot API allows edits past 48h where deletion stops).
- **Weekly list replay (2026-11-12 over Nov 5–11):**

```text
  z        1.5    2.0    2.5    3.0
  en       129     81     49     27
  ru        20     11      6      4
  faded    10%     7%     6%     3%
```

Picked `z 2.0`, max `10` channels/language/week (Mon–Mon MSK, sent Mon 10:00), scoring each reading against the baseline run active when taken.

### Implementation sequence (historical)

| # | Change | Summary |
|---|---|---|
| 1 | `add-youtube-inventory` | API client, quota ledger, `yt_channels` / `yt_raw_channels`, import, TSV review, refresh |
| 2 | `add-youtube-snapshots` | 15m `yt watch` loop (`channels.list` count trigger + daily sweep, readings 1h–28d) |
| 3 | `add-youtube-backfill` | 1y upload walk, order checks, past-upload refresh & initial readings |
| 4 | `add-youtube-mention-graph` | On-read description/title references & inventory-gated `@handle` matching |
| 4a | `add-youtube-candidates-from-telegram` | Ranked YouTube links from Telegram seeds → review queue |
| 5 | `add-youtube-discovery` | Mentions, featured (`channelSections`), and `search.list` queues + per-bucket ledger exhaustion |
| 6 | `route-alerts-by-platform` | `yt_alerts`, forum topics by language, per-topic caps/digests, bot role grants, feedback removal |
| 7 | `add-youtube-virality-scoring` | Measured YouTube curves/spreads/threshold, format split, 24h fold, platform-blind `scoring/` |
| 8 | `add-youtube-weekly-list` | Per-language weekly lists, baseline-run history, bot delivery, restore trial hooks |

---

## X (Twitter): why it waits

X provides reposts, quotes, mentions, and replies directly, but has no viable free read path:
- **Official API:** pay-per-use at `$0.005`/post read (deduped within UTC day, 3M/month cap). For 500 accounts at ~2 posts/day (excluding replies): ~`$1.8k` for 1y history + `$300–500/month` polling.
- **Grey resellers (~`$0.15`/1k tweets):** resold scraping without clear SLAs.
- **Free account-pool scrapers (`twscrape`, `Twikit`):** break frequently, violate ToS, and rely on account-rotation specifically forbidden by this project's safety rules.

Deferred pending budget approval or scope decision (e.g., whether Bluesky — free, unauthenticated read API with reposts/quotes — covers part of the English tech scene).
