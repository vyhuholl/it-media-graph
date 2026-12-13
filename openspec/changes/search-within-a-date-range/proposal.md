# Proposal

## Why

`itgraph search` ranks every text ever embedded and cannot be asked about the recent ones alone. On the working database on 2026-12-13, under the configured model, that is 247,603 posts, 70,809 videos, 4,227 summaries and 580,318 subtitle chunks; the last week holds 6,005 of 348,336 posts and 1,807 of 71,185 videos. What was posted about a release, an outage or a conference these days is ranked against years of older texts by meaning alone, and nothing narrows it to the days it happened in.

## What Changes

- **`itgraph search` takes the days to search within**, in one of two forms:
  - `-d N` / `--days N` — today and the N days before it. `--days 1` is yesterday and today, `--days 0` today alone; N is never negative.
  - `--start DAY` and `--end DAY` — the first and the last day, each of them optional, both inclusive. A first day alone is from that day on; a last day alone is up to it.
- **A day is UTC's**, which is the date a result prints already. The operator's decision of 2026-12-13: the search is to go into the bot for readers in any zone, and the day is tied to none of them.
- **A day is given as a date or as a moment**, taken as the day it falls in: `2026-11-13`, `2026-11-13T15:30:00`, `2026-11-13T15:30:00+03:00`.
- **Only the texts published within the days are ranked** — a post by its date, a video by its publication, by whichever of its three vectors it is found. Given no days, every text is ranked, as now.
- **An impossible range is refused** before anything is ranked, each refusal saying what is wrong: the two forms together, a last day before the first, a negative count, a value that is neither a date nor a moment.
- **Days with nothing embedded in them** are said so, and the command exits cleanly. "Nothing to search yet" stays what a search without days says on a database with nothing embedded.
- **Not in this change:** a search in the bot; a day in a reader's own zone; an index on a post's date; anything collected or stored.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `text-embeddings`: four requirements are added to search — the days it takes and what it ranks within them; that a day is UTC's; that a day is given as a date or as a moment; that an impossible range is refused.

## Impact

- **Code**: `embed/search.py` — after the scoring, the texts published within the days are kept and the rest dropped; `cli.py` — `search`'s three options, the days read from them and the line for days with nothing in them.
- **Tests**: `tests/test_embed_cli.py`, a test per scenario at the command; `tests/test_embed_search.py` is unchanged and keeps proving the path without days.
- **Schema**: none. A date is read from the raw layer, where a result line already reads it, and copied nowhere.
- **Deploy**: the image and nothing else — no setting, role input, secret, outbound label or workload. The console's ceiling stays: a search still reads every vector, as it does without days.
- **Time**, read on the working database on 2026-12-13: a search within days takes about 1.5 s longer than one without. The posts' dates cost 1.2–1.5 s to read whatever the days and the videos' 0.2 s; every vector, read whole as now, 0.7 s.
- **Documents**: `src/itgraph/README.md` (the `search` line); the command's docstring.

## Assumptions

Her request fixed the form: `-d`/`--days` counting back from today, 0 today alone and never negative; `--start` and `--end` inclusive and rounded to a day; the two forms mutually exclusive; a meaningful error for every bad argument. Decided by the operator on 2026-12-13, in the explore before this change: a day is UTC's, and `--start` and `--end` take a moment as well as a date.

**Not covered by the requirements.** Shown to the operator in that explore and not objected to; each is for her to confirm, and each is chosen in `design.md`: that a moment naming no zone of its own is UTC's; that a first day later than today is an empty range and not an error; what the line for days with nothing in them says; that the days narrow the ranking after the scoring and not at the reading; that the search takes the range as instants and the command counts the days; that the hidden `--now` fixes today.
