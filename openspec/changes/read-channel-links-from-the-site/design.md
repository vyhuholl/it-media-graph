# Design

## Context

See `proposal.md` for why. What shapes the how — read on 2026-12-11 unless dated:

- **The list is on the «about» view of the channel's page and nowhere the project reaches otherwise.** The `channel` resource of the Data API has no field for it. One GET of `/channel/<id>/about` returns about 1.9 MB of page whose initial data (`ytInitialData`) holds the list: one `channelExternalLinkViewModel` a link, with `title.content` and `link.content`. The address comes without a scheme and without a redirect wrapper (`telegram.me/…`, `habr.com/…`) — the form `parse_tme_link` already reads. The entries are found by their key wherever they sit; today that is under `onResponseReceivedEndpoints[].showEngagementPanelEndpoint…aboutChannelRenderer`.
- **The page says whose it is twice.** Its canonical link is `https://www.youtube.com/channel/<id>`, and `metadata.channelMetadataRenderer.externalId` holds the same id.
- **A channel that is not there is answered with a page too.** Of 200, about 1 MB, whose initial data carries an error alert — «This channel does not exist.» — and no channel: measured on 2026-12-11 on an id no channel has. Not a 404.
- **The pass's engine, initialized, is what gets the real page.** yt-dlp 2026.11.23, the `YoutubeTab` extractor's `_download_webpage`: one request, counted by the director hook `build_engine` counts through. The pass reaches an extractor through `extract_info`, which initializes it itself; the reader initializes the one it asks by hand, the same way: `_real_initialize` calls `_initialize_pref` (the `PREF` cookie, `hl=en` and `tz=UTC`) and `_initialize_consent` (`SOCS=CAI`). Without it the same address answered the consent interstitial — 581 KB, no list. Measured from one address, the operator's, which the consent wall covers; what the exit's address answers is learned by the first run there.
- **What the reader takes as it is:** `build_engine(logger, spent)` with `proxy_url()` and its `NoRoute` refusal (`yt/subtitles.py`), `count_bytes` behind it, `classify` for what the engine raises — `Failure`, `Halt` of `BotCheck`, `Refusal` — the gap `youtube_subtitles_gap_seconds`, and in `db/yt_subtitles.py` `open_halt`, `resume`, `record_run` and `bytes_in_last_month`.
- **What reads `yt_subtitle_runs`:** `open_halt` (any halted row not resumed), and the exporter's `itgraph_youtube_subtitles_last_run_timestamp_seconds{outcome}` and `itgraph_youtube_subtitles_halted`, both off the newest row. A run of the reader recorded there as complete or failed would be read as the pass's own, and a reader's complete run would tell the alert "not completing" that the pass had completed.
- **Where it can run.** The exit, the console variant `subtitles` and the schedule exist only where a YouTube key is configured; a test environment has none, by rule. That variant reaches the working database alone.
- **A Telegram link is already read one way.** `parse_tme_link` (`derive/tg_references.py`) reads `t.me`, `telegram.me` and `telegram.dog`, by username or by `t.me/c/<id>`, and refuses an invite and the service paths. The description signal resolves a username against the Telegram inventory, lowercased (`affiliation/signals.py::description_links`).
- **The stock:** 1 152 stored channels, 36 with a `t.me` link in the description. At 1.9 MB a page all of them are about 2.2 GB once — under one per cent of the month's 250 GB.

## Goals / Non-Goals

**Goals:**

- The measurement: of the channels read, how many carry a link to Telegram only in the list.
- A reading stored as YouTube said it, for a signal to read later.
- The exit's rules holding for the second reader without a second copy of them.

**Non-Goals:**

- A schedule, a refresh, a runs table of the reader's own, ceilings of its own, a signal, graphs and alerts.
- Resolving a username the inventory does not hold.
- Any link but Telegram's as a signal: the list is stored whole, and what reads it later is the signal's to say.

## Decisions

### 1. The pass's engine, initialized, and nothing of the project's own on the wire

`engine.get_info_extractor("YoutubeTab")`, `initialize()`, then `_download_webpage(address, channel_id)`, in a thread as the pass calls the engine. The page is one request; nothing else is asked of YouTube. The download is the extractor's own, without the engine's `extract_info` around it: what it raises is an error the engine does not mark expected, keeping the network error as its cause — the pass's `classify` reads that cause — and YouTube's bot check, which comes as a page, is read by its phrase as the pass reads the engine's error for one. The reader is the second caller of the exit and changes nothing in how the exit is reached.

*Why:* the consent cookie is the engine's to state, as it is for the pass; a client of the project's own would set it by hand and keep a second handshake current while YouTube changes the first. *Alternative — an `httpx` client through the proxy, as the tracks are fetched:* the track request follows the engine's own work on a page the engine has already opened; here the page is the work.

### 2. One request a channel, and a page is the channel's when it says so

The address is `https://www.youtube.com/channel/<id>/about?hl=en`. A page past 16 MiB is not read as a channel's. The initial data is read as the channel's page only where `metadata.channelMetadataRenderer.externalId` is the id asked for; any other answer — the consent wall, a page of another channel, a body with no initial data — is a `Failure` naming the channel. A page carrying an error alert and no channel of the id asked for is a `Refusal` with the alert's text, as Context says YouTube answers a channel that is gone. A page that is the channel's and carries no entry under the key is a reading of no links.

*Why:* a list read off a page that is not the channel's would be stored under the channel for good, and a refusal stored for a page of another shape would never be asked for again. *Alternative — trust the address alone:* what the consent wall showed is that the address answers with a page that is not the channel's.

### 3. The table

`yt_raw_channel_links`, one row a channel:

| column | type | note |
| --- | --- | --- |
| `channel_id` | text, primary key | foreign key to `yt_channels`, `ON DELETE CASCADE`: a channel that leaves the inventory takes its reading |
| `links` | `jsonb`, nullable | `[{"title": str, "address": str}, …]` in the page's order, `[]` where the channel lists none |
| `refused` | `text`, nullable | YouTube's reason, where it would not serve the page |
| `bytes` | `bigint`, not null | what the page transferred |
| `fetched_at` | `timestamptz`, not null | |

with the check `num_nonnulls(links, refused) = 1`. The address is stored as the page gave it, without a scheme.

*Why a check and not a nullable list:* a refusal and an empty list are both "no links", and only the first says never to ask again. *Why no run id:* the reader has no runs table (Decision 6).

### 4. A channel read is not read again; `--limit` is required; seeds first

Due are the channels of the inventory with no row. Seeds come before the rest, by id among each. The command with neither an id nor `--limit` exits non-zero before any request. The id asked for is printed from what is stored and reaches nothing beyond the database.

*Why no way to read again:* a refresh is what the measurement decides, and a reading found wrong is a fault to fix — by a statement of the owner's from a console pod, named in the fix — not a mode to carry. *Why the limit is required:* every run states its bound; the whole stock in one command should be a decision, not a default. *Why by id:* ids are not ordered by anything about a channel, so the first runs are an unbiased slice of the seeds.

### 5. Refusals are recorded; three in a row halt the exit

A refusal is a page carrying an error alert and no channel of the id asked for — what YouTube answers a channel that is gone with, as Context says — kept with the alert's text; and a 404 beside, read by its status wherever the engine's wrappers carry one. It is stored with YouTube's reason and the run goes on. The third in a row raises a halt of the reader's own, the pass's `RefusedChannels` in substance, naming the three.

*Why three:* the pass's rule for videos. Every page is another channel's, so two refusals may be two channels gone, and what YouTube refuses whatever the channel is a route or a page that has changed; at three a person looks. *Alternative — carry on to the limit:* a changed page answered with a refusal for every channel would mark the whole limit gone, for good.

### 6. The halt is the pass's record; the reader's other runs leave no row

A bot check, a 429, a 403 and three refusals end the run as the pass's end: through `record_run`, a row of `yt_subtitle_runs` with the outcome `halted`, no videos, the run's requests and bytes, and an error beginning «channel links: ». Its `bytes` are what its readings do not hold — the answer that ended the run — since each reading holds its own. While `open_halt` finds a row, the reader makes no request and records nothing. A complete or failed run of the reader is the line it printed, and nothing else.

*Why there:* it is the one table the pass and the exporter read for the halt, and the verdict is on the exit's address, which both share. *Why nothing else there:* Context — a reader's row would be read as a run of the pass.

### 7. The ledger is the readings, and one budget for the exit

`bytes_in_last_month` sums the runs of the pass and the readings of the reader. The reader checks it before each request, as the pass does before each video, and stops with the pass's note. A page that fails is in no ledger: one page at most a run, since a failure ends the run.

*Why on the setting of the subtitles:* AGENTS.md puts every request to the site under a monthly ceiling of traffic, and two settings for one exit would let each be met while the exit passes both. *Alternative — a runs table of the reader's own as the ledger:* exact for a failed page too, and a table for the schedule's needs written before the measurement says there is one.

### 8. The count is a pure function over what the run read

For each reading of the run, over the links it holds:

- **telegram** — at least one link whose host is one of `parse_tme_link`'s.
- **known** — at least one such link that names a channel of the inventory, by username or by id, read as the description signal reads one.
- **new** — of the known, a named channel that the channel's own stored description does not name. A channel with no stored payload is one whose description names nothing.
- **unknown** — at least one such link whose first segment passes the username's grammar and names no channel of the inventory.
- **invites** — at least one such link whose first segment begins with `+`.

The line: `due N, read N, linked N, telegram N, known N, new N, unknown N, invites N, requests N, bytes N, complete|halted|failed`. A channel counts once in each count it earns; the pairs are the signal's to count.

*Why over the run's readings and not the table:* the second run's line says what the second run found.

### 9. Logs carry ids and counts

The reader's own records name a channel by its id and say how many links its page held. The engine logs through the logger the pass gives it, at debug level, of an address that carries the id alone.

### 10. The measurement runs on the working database

The reading of Context: only where a key is configured is there an exit, and the console variant `subtitles` reaches the working database alone. What the measurement writes is one table that nothing else reads, and a halt met there reaches the pass at once. The readings stay for the signal, where the measurement finds one.

*Alternative — on a copy:* offered first, and it does not hold. A test environment has no route to the site; a copy on the collection host would be a Job edited by hand, and a halt recorded in a copy stops nothing in production — the pass would keep asking an exit that had just said "bot".

### 11. What the documents say

AGENTS.md's paragraph on the exit names the second reader: the links a channel lists are read from the site the same way, by hand and bounded by a limit, through the same exit; both share the month's budget and the one halt. `src/itgraph/README.md` documents the reader under "Subtitles"; `deploy/runbook.md` the two commands under "Manual commands".

## Risks / Trade-offs

- **[The list moves on the page]** → a page that is the channel's and carries no entry is stored as no links, for good. Caught by the first runs: three channels read, then one of them printed by id and compared with its page by eye, before any run of fifty.
- **[A channel YouTube closes otherwise]** → a private or a terminated channel is expected to answer the same alert of another text, which is not verified. A page of a shape not yet seen is a failure that names the channel and ends the run; the first runs show it, and it is classified then.
- **[The exit's address answers the consent wall]** → the page is not the channel's: a failure naming the channel, nothing stored, and Decision 1 is revisited with the exit's answer in hand.
- **[A halt met by the reader stops the subtitles]** → by design: one address, one verdict. The reader runs by hand, by day, and the halt's alert says so at once.
- **[The exit's traffic grows]** → 1.9 MB a page, bounded by a limit a person sets and by the shared budget.
- **[The count is of channels, not of pairs]** → a channel listing two new links counts once. Enough to decide whether a signal is worth writing.
- **[The slice is of the seeds]** → what holds of the first seeds read may not hold of the candidates; the limit is the operator's to raise past them.

## Migration Plan

1. The revision creates the table; `alembic check` is clean. Deploy to the test environment first: there the reader exits non-zero naming the setting, having made no request — the e2e's check.
2. In production, by hand: `scripts/on-host.sh --subtitles yt channel-links --limit 3`, then `scripts/on-host.sh --subtitles yt channel-links <id>` for one of the three, compared with the channel's page by eye.
3. Then `--limit 50` a run, each line read. A halt met is resumed by `yt subtitles --resume` once a person has looked at the newest row of `yt_subtitle_runs`.
4. Rollback: the previous tag. The table can stay; dropping it is `alembic downgrade` of the one revision on a scratch database first, as `db/guard.py` insists.

## The Operator's Decisions

Read with the change and taken on 2026-12-11, when the operator gave the word to apply it:

1. **The cookie wording.** The delta to "Nothing Is Presented As A Person" states the engine's two cookies: a correction of a spec to behaviour that already runs. Taken; the delta goes in with the rest.
2. **The measurement on the working database.** Decision 10 corrects what was offered first — a copy — and says why. Taken: no way of reaching a copy is built.

## Not Covered By The Requirements

Made while designing, and confirmed by the operator on 2026-12-11 with the two decisions above:

- `--limit` is required rather than defaulted.
- Three pages refused in a row halt the exit, as three videos do.
- A channel read is not read again; there is no `--again`.
- The reader's bytes are in the subtitles' budget; a runs table of its own waits for a schedule.
- The count named `unknown` — a username the inventory does not hold.
- The page ceiling of 16 MiB; the error prefix «channel links: »; the names of the counts in the line.
- Seeds before the rest, by id among each.
- The reader is `itgraph yt channel-links`; the table is `yt_raw_channel_links`.
