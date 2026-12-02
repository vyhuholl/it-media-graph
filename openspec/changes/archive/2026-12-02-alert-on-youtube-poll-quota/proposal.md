# Proposal

## Why

Lookout's `ItgraphYoutubeQuotaHigh` fires every day at about 10:30 Moscow time, clears at 11:00 and says nothing. It reports the watch pool above 90% of its reserve, and since 2026-11-18 the pool has ended every quota day at 92–97.5% of it: the reserve of 3,000 was sized for 500 channels, the poll loop now watches 894 and spends 2,760–2,925 a day, and the threshold never moved with the inventory. In its whole history no pass has ended `pool_spent`, YouTube has never declared a day over, and the loop has put nothing off. What would matter — the loop standing idle, or late with its checks — has no series and no alert.

## What Changes

- **Two series from `yt_watch_passes`**, for the current quota day: the passes by outcome, and the passes that put off daily checks or the readings of videos older than a week. Each is worked out at scrape time, as the rest are.
- **The reserve goes from 3,000 to 4,000** (`youtube_watch_reserve`), and the general pool's cap from 6,000 to 5,000: the loop holds to about 1,250 channels instead of about 940, and the general pool keeps 1,500 over the 3,500 it spends.
- **In the server's repository**: `ItgraphYoutubeQuotaHigh` is removed; `ItgraphYoutubePoolSpent` fires at two passes ended `pool_spent` in the quota day, and `ItgraphYoutubeWatchDeferring` at eight passes that put work off; a panel carries both series.
- **Documents follow**: the spec, the README, the plan.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `collection-monitoring`: the served series gain the poll loop's passes by outcome and its passes that put work off, both by quota day.

## Impact

- **Code**: `metrics/series.py` — two series read off `yt_watch_passes`, which the exporter's role already reads whole; `config.py` — the reserve's default and its comment; their tests.
- **Schema**: none.
- **The caps at the deploy**: the watch pool's rises at once; the general pool's falls by 1,000, to 5,000. It spends 3,500, of which the comments' own ceiling is 3,000.
- **The server's repository**: one rule removed, two added, the role's README in its two places and a dashboard panel. The series reach it with the release; a rule on a series nothing serves yet stays inactive, so either order deploys.
- **Dependencies**: none.

## Assumptions

**The operator's decisions, 2026-12-02:** a reserve of 4,000; eight passes that put work off as the threshold; the level alert removed rather than re-based.

**Not covered by the requirements.** Chosen here, to be settled in `design.md`:

- Two passes ended `pool_spent` — half an hour — as the spent alert's threshold: one is the quarter of an hour before the reset.
- A pass counts as putting work off when it deferred a daily check or a reading of a video older than a week; one ahead of pace with nothing due to defer does not.
- The quota day's passes are those that started in it.
- The general pool's cap follows from the reserve by the standing formula; the comments' ceiling of 3,000 is not changed here.
