# Design

## Context

See proposal.md — Why. What the ledger and the pass rows said on 2026-12-02, and this design builds on:

- **Where a day's units go** (the quota day of 1 December, 2,894): `channels.list` 1,728 — eighteen calls a pass, ninety-six passes, the price of watching 894 channels; `playlistItems.list` 1,044 — about a check a channel a day, and the counts that moved; `videos.list` 122. About 3 units a channel a day.
- **What a spent reserve does.** `book` refuses, the pass ends `pool_spent`, and every pass until the reset ends the same way at its first request that does not fit: meanwhile no new video is listed or read. None has.
- **What pacing does.** While the day's spending is ahead of an even spread of the reserve plus a tenth of it, a pass lists no channel for its daily check and reads no video older than a week, and counts what it put off in its row: `deferred_checks`, `deferred_readings`. Both were 0 on every pass of the last sixteen days. At the present shape of spending pacing binds from about 3,300 units a day; the pool itself runs out from about 1,360 channels, when discovery and the counts that moved alone pass 3,000.
- **The pass row is already the exporter's**, whole (`b7d2e4f19a30`), and `ix_yt_watch_passes_started_at` indexes the column a day is read by.
- **In the server's repository**: `ItgraphYoutubeNotPassing` (critical) fires when no pass has completed for an hour and a quarter, and `ItgraphYoutubeQuotaExhausted` (warning) on YouTube's own `quotaExceeded`. Neither says a spent reserve before the hour, and nothing says a deferral.
- **The general pool** spent 3,504 on the same day: the comments 3,000, their own ceiling, with 33,807 videos due; everything else about 500. Its cap is the daily quota less the margin less the reserve.

## Goals / Non-Goals

**Goals:**

- An alert that is silent while the loop does its day's work, and speaks when it stood idle or put work off.
- A reserve that holds the loop at about 1,250 channels without a deferral.
- The series that say it, from what the pass rows already hold.

**Non-Goals:**

- A level alert on the pool's share. The quota panel keeps drawing it.
- Changing the comments' ceiling, the margin, or how the loop paces itself.
- An alert on `exhausted` passes: `ItgraphYoutubeQuotaExhausted` is that.

## Decisions

### Decision 1: The series count the quota day's passes

`itgraph_youtube_watch_passes{outcome}` — the passes that started in the current quota day, by outcome, and 0 for an outcome with none. `itgraph_youtube_watch_deferred_passes` — those of them that deferred a daily check or a reading of a video older than a week.

**Why by outcome, and not the spent alone.** One series answers for every outcome, and says 0 where there was none, so a rule never reads an absent series.

**Why passes, and not the items put off.** A pass ahead of pace counts the same overdue check again every fifteen minutes, so a day's `deferred_checks` is channel-passes, not channels. A pass is a quarter of an hour, and a count of quarters is what a person decides on.

**Why a pass that put something off, and not one ahead of pace.** The row has no pace flag; what a pass deferred is what it records. One ahead of pace with nothing due deferred nothing, and nothing was lost.

**Why by `started_at`.** A pass books against the quota day it starts in, as the ledger does, and lasts seconds, so none straddles a reset.

### Decision 2: Two rules, each on its consequence

In the server's repository, both `warning`, and neither with a `for`: a count that only rises within a day needs no hold.

- `ItgraphYoutubePoolSpent`: `itgraph_youtube_watch_passes{outcome="pool_spent"} >= 2`.
- `ItgraphYoutubeWatchDeferring`: `itgraph_youtube_watch_deferred_passes >= 8`.

**Why two.** They say different things: an idle loop loses the end of the day outright, and a deferring one still finds every video, only later. One rule with an `or` would have a reader tell them apart from a number.

**Why two passes.** One is the quarter of an hour before the reset — the last pass of a day that only just does not fit — and is not worth a message. Two are half an hour in which no video was listed or read. An hour and a quarter is `ItgraphYoutubeNotPassing`'s, critical: the warning goes before it, as a warning should.

**Why eight.** The operator's decision of 2026-12-02: eight deferring passes make a daily check up to two hours late, and bound a video the count missed at twenty-six hours instead of twenty-four. Under eight is the loop's own margin on a day of heavy uploads.

**Why not a level alert re-based**, at 95%, say. The share a day ends at moves with the inventory and with the day's uploads; a new line would be met again at the next batch of seeds, and says a share rather than what was lost.

**The messages.** Lookout's are plain text under HTML:

> **ItgraphYoutubePoolSpent** — *Summary:* Цикл опроса YouTube в it-media-graph простаивает: резерв квоты кончился. *Description:* `{{ $value }}` проходов по 15 минут сегодня прошли впустую: новые видео не ищутся и не читаются. До полуночи по тихоокеанскому времени каждый проход будет заканчиваться так же. Если завтра повторится, поднимите youtube_watch_reserve; расход по пулам — на дашборде «itgraph».

> **ItgraphYoutubeWatchDeferring** — *Summary:* Циклу опроса YouTube в it-media-graph не хватает резерва: он откладывает работу. *Description:* `{{ $value }}` проходов за сегодня шли с опережением темпа и отложили ежедневные проверки каналов и чтения видео старше недели: на столько же пятнадцатиминуток может опоздать проверка канала, и видео, которого не заметил счётчик, ищется позже суток. Поднимите youtube_watch_reserve; расход по пулам — на дашборде «itgraph».

### Decision 3: The reserve is 4,000

The default of `youtube_watch_reserve`: the role passes none, so the default is what runs. The loop holds without a deferral to about 1,250 channels, and the general pool's cap becomes 5,000 — it spends 3,500, and the comments' ceiling may rise to about 4,500 within it.

**Why 4,000, and not 3,500 or 4,500.** The operator's decision of 2026-12-02: the same headroom for the loop and for the general pool, about 1.4 times what each spends, and room for the comments' ceiling at 4,500 should their queue be made to go faster.

**Why not a role input.** A setting that the project's own measurement sets lives with the code, and lands in the release that carries the series which say it ran out — a change to a project's configuration goes with the code that needs it.

### Decision 4: The documents

`src/itgraph/README.md`: the quota table — the reserve and the general pool — the paragraph that prices the loop at 500 channels, and the two rows of the series table. `config.py`: the reserve's comment. `docs/PLAN.md`: the re-measurement at 894 seeds and the reserve's new size, dated, as the paragraphs above it are. `src/itgraph/README.ru.md` is the operator's translation, and follows as one. In the server's repository: the rules, the role's README in its two places, and a panel.

## Risks / Trade-offs

- [Once the inventory passes what the reserve holds, a deferring day repeats every day] → That is the message's meaning: the reserve is an operator's input, and the threshold is hers — eight passes on 2026-12-02, where a daily check two hours late is still tolerable.
- [A day of heavy uploads runs ahead of pace once] → Eight passes is two hours of a day; a burst says itself once and clears at the reset.
- [A restore brings the day's passes into a test environment] → They count until its next quota day turns, as the quota panel's share does, and the rules read them where the job exists, as their neighbours do.
- [The general pool's cap falls by 1,000] → It spends 3,500. The comments' own ceiling holds them at 3,000 until it is raised, to at most about 4,500.
- [Two more aggregates a scrape] → Both read the rows of one day, ninety-six, through the index on `started_at`.

## Migration Plan

1. A release tag; the pin moved and deployed in the test environment, then in production. The caps change at once: `itgraph_youtube_quota_cap_units{pool="watch"}` reads 4,000 and `{pool="general"}` 5,000, and the two series are served.
2. The server's repository: `make infra` in the test environment, then in production from the controller. From then the level alert is gone, and the two rules read the series.

Either order deploys: a rule on a series nothing serves yet stays inactive.

**Rolling back** is the pin of the release before, and the rules of the commit before.

## Not covered by the requirements

As proposal.md lists them.

## Open Questions

1. **Is eight the right line for deferring?** Read at the first inventory past what 4,000 holds: how many passes a day defer, and whether the lateness of the daily checks shows in the videos the count missed. Changes no requirement: the threshold is one number in the rule.
