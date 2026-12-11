# Proposal

## Why

A YouTube channel's page carries a list of links under «Links» — its Telegram, its chat, its siblings — and the detection across the platforms never sees it. The list is not in the Data API: no field of the `channel` resource holds it, so a channel's stored description does not include it. Of 1 152 stored channels 36 carry a `t.me` link in the text of the description, which is all the description signal reads; a channel checked on 2026-12-11 lists seven links on its page and none of them in its stored description. How many families that list would show is unknown, and learning it means asking YouTube's site for a page — which only the subtitles pass does today, under rules of its own.

## What Changes

- **A reader of a channel's page, by hand.** `itgraph yt channel-links --limit N` asks for the page of each channel it is due, one request a channel, through the engine and the exit the subtitles pass uses, and keeps what the page lists. It is not scheduled, and a limit is required.
- **A raw table.** `yt_raw_channel_links` holds what YouTube said of a channel: each link's title and address, in the page's order — or YouTube's reason, where it would not serve the page — and what the page cost in bytes. A channel read is not read again in this change: reading it again on a schedule is what the measurement decides.
- **A measurement, in one line of counts.** The command says how many channels list links, how many a link to Telegram, how many of those name a channel the inventory holds, how many of those name one the channel's own description does not, how many name a username the inventory does not hold, and how many list an invite link, which names none. It names no channel.
- **A budget and a halt shared.** The bytes a reading transfers are counted in the month's budget of the exit, on the subtitles' setting. A bot check, a 429, a 403 or pages refused in a row met by the reader is recorded where the subtitles pass records its own, and ends collection on the exit for both until `itgraph yt subtitles --resume`; while a halt is open, the reader makes no request.
- **The subtitles' spec says of its engine what is true.** The engine sets itself the consent and preference cookies an unnamed visitor's page sets; the requirement "Nothing Is Presented As A Person" says the pass sends no cookie at all. Its wording is corrected — no behaviour changes.
- `AGENTS.md`'s paragraph on the exit names its second reader.
- **Not here:** a schedule, a signal, graphs and alerts. They follow the measurement, in a change of their own — or, where the list turns out to add little, the reader is removed.

## Capabilities

### New Capabilities

- `youtube-channel-links`: the links a channel lists on its page — read from YouTube's site by hand through the subtitles' engine and exit, stored as YouTube said them, refused without the route, and measured in counts alone.

### Modified Capabilities

- `youtube-subtitles`: "A Monthly Budget Of Traffic" counts the reader's readings; "One Bot Check Ends Collection Until A Person Resumes It" names the second reader of the exit, whose halt ends collection for both; "Nothing Is Presented As A Person" states the two cookies the engine sets itself — a correction of a spec to behaviour that already runs, noticed while this change was designed and written here because the new reader leans on the same engine. The operator took it on 2026-12-11.

## Impact

- **Code:** `yt/channel_links.py` (the page read and parsed) and `db/yt_channel_links.py` (the table's statements) are new; `cli.py` gains the command under `yt`; `bytes_in_last_month` in `db/yt_subtitles.py` counts the readings beside the runs. The reader takes the engine, the route, the gap, the errors and the halt's record from `yt/subtitles.py` and `db/yt_subtitles.py` as they are. A revision creates the table.
- **Tests:** the reader against a saved, made-up page; the command, the counts, the halt and the refusal without a route; the role's e2e gains the refusal.
- **Deployment:** nothing new. The measurement runs on the working database — a test environment has no route to YouTube's site — from the console variant `subtitles`, which already reaches the exit and the database; it needs no key and books no unit.
- **Docs:** `AGENTS.md`, `src/itgraph/README.md`, `deploy/runbook.md`.
- **The restore:** the table holds links of channels and YouTube's refusals, nothing a person is named by; nothing is neutralised and the read-back needs no entry.
