# Proposal

## Why

The repair of 2026-12-02 restored the video's own track, and the count taken after it shows what one track in the video's own language leaves: 327 Russian videos hold the English dub's captions without the Russian original, 232 hold the Russian original with no English, 35 hold a track in a language nobody here reads — and YouTube dubs about six Russian videos in ten, so the rest have no English at all. What the community discusses matters to this project, not the language it discusses it in, and embeddings and search want one corpus. So the operator decided that every video keeps an English track — its own, its dub's captions, or a translation of its captions — and that a Russian video keeps the Russian original beside it.

## What Changes

- **An English track for every video.** Its own where the video speaks English. Where YouTube dubbed it into English, the dub's own captions. Where neither, YouTube's translation of the video's own captions, asked of their address with `tlang=en` — what a viewer's auto-translate shows. This reverses the rule of the first release and of the repair: a translation is kept where nothing better is had.
- **The Russian original beside it, where the video is Russian** — the channel's language Russian, or the original audio's — and never a translation into Russian: a video that speaks English keeps no Russian track, whatever its channel's language.
- **Nothing else.** No track in another language is stored.
- **Of two English tracks, the dub's captions win** over a translation, where YouTube offers both.
- **A later reading fills a missing track and replaces a stored one only with a better kind** — written by hand, the original's generated, a dub's captions, a translation.
- **An empty answer to a translation is no English**, recorded and gone past, not a failure that ends the run.
- **BREAKING for the schema: two tracks a video.** `yt_raw_subtitles` gains the track's language — English or Russian — in its key, and `kind` gains a dub's captions and a translation.
- **One revision.** It adds the kinds — committed before they are written, in an autocommit block, since `upgrade head` runs its revisions in one transaction here and Postgres refuses a new enum value until the transaction that added it has committed. It deletes every track in another language with its video's readings; marks as a dub's captions the English tracks the old pass recorded as generated on Russian-channel videos; and deletes the readings of every stored video that lacks a track the new rule asks for, so that the pass reads it again. That last count is taken at the upgrade: 595 on the evening of 2026-12-02, growing while the pass runs.
- **Documents follow**: the spec, the retention spec, the README, the runbook and the invariant in AGENTS.md.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `youtube-subtitles`: which tracks are kept — English for every video, the Russian original for a Russian one, nothing else; what a later reading fills and replaces; an empty answer to a translation; what a video costs; what the read-back prints.
- `youtube-data-retention`: a video's subtitle tracks, and what a row holds.

## Impact

- **Code**: the choice of tracks in `yt/subtitles.py` — the dub's captions, and a translation's address built on the original's own; the pass in `yt/subtitles_pass.py`, which fetches up to two tracks and stores each by its language; `db/yt_subtitles.py`, which stores and reads by language; the read-back in `cli.py`; the models.
- **Schema**: one Alembic revision — the kinds in an autocommit block, then the key, the rows and the readings.
- **The pass's cost**: one request more for a video that is not in English; the page, which is most of a video's 1.9 MB, is unchanged. The ceilings, the budget, the halt and the readings' ages stay as they are.
- **The engine**: unchanged — no flag and no dependency. A translation's address is the original's own with one parameter more.
- **The pass's results in production**: the stored videos that lack a track are read again at the deploy — 595 at half past seven on 2026-12-02, about 1.1 GB at that count. Nearly all lie inside the horizon, so they are read before the backfill's stock.

## Assumptions

**Not covered by the requirements.** Chosen here rather than by the operator, to be settled in `design.md`:

- A translation is asked of the original's generated track where the video has one, and of its track written by hand only where it has none: the listing names the former's translation and says nothing of the latter's.
- The operator chose no probe, so a translation's answer is assumed to come as every track's does, in the plain XML. The first run by hand after the deploy is where that is first seen.
- The revision leaves the readings of a video recorded as unplayable, so that a skip by hand stays.
- A rollback goes with the ceiling at 0: the pass of the release before cannot write to the new table.
- The revision marks dub captions by inference, and a wrong mark heals itself: where a video speaks English on a Russian channel, the re-read replaces the mislabelled track with the original's own.
