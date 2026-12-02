# Proposal

## Why

The release v0.22.0 made YouTube's translation of a video's own track the English track of every video YouTube has not dubbed. The first translation ever asked for — in production, four minutes after the deploy, at 21:07 on 2026-12-02 — was answered `HTTP 429`, and that answer halted all subtitle collection. YouTube answers so every auto-translated track asked without cookies too soon after the page that names it; it has since July 2025, and the one way found without cookies is a wait of about 60 seconds (yt-dlp issue #13831). Probed the same evening from the operator's VPN exit, with a wait of 65 seconds: `429` again. The operator's rule, set before the probe: a wait that does not help means no translations, and no cookies ever.

## What Changes

- **No translation is asked for, and none kept.** The English track of a video is its own where it speaks English, and the captions of YouTube's English dub where YouTube dubbed it; where neither, the video has no English track. This removes the last tier of `keep-english-and-russian-subtitles`.
- **The Russian original is as it was** — kept beside the English track where the video is Russian.
- **An empty answer is a failure again**, as it is for every track. The exception made for a translation goes with it.
- **No revision.** No translation was ever stored: the only run that asked for one halted before storing anything. The kind `translation` stays in the database's type, which PostgreSQL cannot take a value from, and in the model, which mirrors that type; nothing is written or read as it.
- **The halt rule is as it was.** A 429 still ends the run and halts collection until a person resumes it; what changes is that the pass no longer makes the request that drew one.
- **Documents follow**: the spec, the README, the runbook.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `youtube-subtitles`: which tracks are kept — the English one where YouTube has it, the Russian original beside it, and no translation; what a later reading fills and replaces; what a video costs; an empty answer as a failure.

## Impact

- **Code**: `_english` and `keep` in `yt/subtitles.py` — no translation built or yielded; `fetch_track` without its exception for a translation; the pass in `yt/subtitles_pass.py`; the order of kinds in `db/yt_subtitles.py`; the read-back in `cli.py`; the docstrings that described a translation.
- **Schema**: none.
- **In production**: collection is halted since 21:07 on 2026-12-02 and stays so until this is released and `itgraph yt subtitles --resume` is run. The 232 stored videos that hold a Russian track and no English — put back in the queue by the revision `029cdddf15c6` — are read once more at their turn, at about 1.9 MB each: those YouTube dubbed get the dub's captions, the rest are recorded with their Russian track alone. Of the stock, about four Russian videos in ten have no dub, and they keep no English track.
- **The engine**: unchanged.

## Assumptions

**Not covered by the requirements.** Chosen here rather than by the operator, to be settled in `design.md`:

- `translation` stays a member of `YtSubtitleKind`. The database's type keeps the value, and with `compare_type` on, a model without it would have every autogenerate propose a change PostgreSQL cannot make. Nothing reads it or writes it.
- The video the halted run stopped on is not skipped by hand: with no translation to ask for, it reads like any other.
