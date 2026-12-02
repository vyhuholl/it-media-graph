# Proposal

## Why

The subtitles pass has run in production since 2026-11-29, and on 2026-12-02 a check of what it stored found more than half of its tracks in a language the video does not speak. A video YouTube dubs automatically has a generated track for every dubbed language, and the pass took the first in the engine's order — Arabic, for most — and dropped the original as a translation. Three more defects came out in the same check: the chat replay of a former live stream is taken for a track, so each such video downloaded the page and ended a run; a run's own reads are counted twice against the daily ceiling; and three refusals in a row, meant for a route that has changed, are reached by a channel's members-only videos and then repeated every hour. New videos, meant to be read at 48 hours, waited behind the backfill's stock. The operator set the ceiling back to 0 until these are mended.

## What Changes

- **The original's track among the dubs.** Within a language, the first entry of the video's own is the track — not the first entry, which on a dubbed video is a translation from another language's track. Where generated tracks come in several languages, the one in the language of the video's original audio is the video's, as the engine names it from the audio tracks; where it names none, the track YouTube marks as the original's.
- **The channel's language decides where nothing else does** — the operator's rule. Where several languages remain and neither mark names the video's, the first track in the channel's language is taken, by hand or generated, where that language is English or Russian: imperfect subtitles are better than none. Where it is not, or no track is in it, the run ends as failed, naming the languages it found.
- **The chat replay of a stream is not a track.** It is neither kept nor asked for; a former live stream with no captions is recorded as having none.
- **A run reads what the day has left.** The ceiling counts a video once.
- **Videos inside the poll loop's horizon are read before the backfill's**, whatever their lengths, so a new video is read at its first age while the backfill runs. Each group keeps the order it had.
- **BREAKING for the operator: `halted` has a second cause.** Three refusals in a row, each of another channel, end the run halted — no later run makes any request until `itgraph yt subtitles --resume` — and the three stay recorded with YouTube's reason. Refusals of fewer channels in a row end nothing. The alert that fires on a halt says so for both causes.
- **A revision reads again what was kept wrong.** Every stored track that was generated and speaks neither English nor Russian — 1,448 on the day of the check, 1,306 of them Arabic and 114 Bengali, all but a few dozen on English channels — is deleted with its video's readings, so the pass reads those videos again with the rules above. Tracks written by hand stay.
- **Documents follow**: the spec, the README, the runbook and the invariant in AGENTS.md.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `youtube-subtitles`: which generated track is the video's where there are several; the channel's language as the last resort; the chat replay left out; a run reading what the day has left; videos inside the horizon before the backfill's; refusals halting collection when three channels are behind them.
- `collection-monitoring`: the halted series and its scenarios say a run stopped on a bot check or on refusals.

## Impact

- **Code**: the engine's seam in `yt/subtitles.py` — what a result's tracks are read as, which one is kept, and what `extract` returns — and the pass in `yt/subtitles_pass.py`; the due list in `db/yt_subtitles.py`, which now carries each video's channel and its language; the docstrings that say what `halted` means.
- **Schema**: one Alembic revision that deletes rows and changes no table. It runs on every database the upgrade reaches and is empty where there is nothing to delete.
- **The pass's results in production**: the 1,448 videos are due again at the deploy; nearly all of them lie inside the horizon, so with the backfill off they are read first — about 1 GB of traffic at three requests a video.
- **The server's repository**: the text of the `ItgraphSubtitlesHalted` rule, to name both causes of a halt. Its series and its expression are unchanged.
- **Dependencies**: none. The engine's version is as pinned.

## Assumptions

**Not covered by the requirements.** Chosen here rather than by the operator, to be settled in `design.md`:

- The operator's «берём первое видео на языке канала» is read as *track*: the first track in the channel's language, a track by hand before a generated one.
- The channel's language is the reviewer's, `yt_channels.lang`; a channel with none is treated as any other than English or Russian.
- The two marks of the original are read from one listing of a dubbed video, on 2026-12-02: the engine gives the original audio's formats the highest language preference, and the original's track address carries YouTube's mark of it, where a dub's carries another. Both are checked in that order.
- The revision deletes by language, as the operator's rule says — the primary subtag of it, so that `en-US` stays — and with each track the readings of its video: a video inside the horizon is read again at its first age and checked at its second, like any other.
- A run halted on refusals records the three as unplayable, with YouTube's reason, and names their ids in its error. There is no command to make a video due again by hand; three videos at most per halt are concerned.
