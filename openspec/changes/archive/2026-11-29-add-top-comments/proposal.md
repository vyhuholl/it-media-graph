# Proposal

## Why

The project measures what is *taking off* — spikes, alerts, weekly lists — but cannot say how the audience took it. The most-liked comments under a post or a video show what people agree or disagree with and what hooked them, and PLAN.md's digest section already asks for "a sample of the discussion". The counts are collected — comment counts feed the alerts — and the texts are not. On YouTube they are one official call away for a video; on Telegram, two ordinary requests for any channel that has a discussion chat.

PLAN.md defers comments as "the heavy phase" because *all* of them are ten to a hundred times the posts. The top ones are a bounded slice of that, and they are what this change collects.

## What Changes

- **Two raw tables, each kept the way its platform's raw layer already keeps everything.** Telegram stores every comment it read: a row per comment per read, never updated. YouTube stores a row per thread — its top-level comment with the replies the page carries — overwritten by a later read and removed with its video. A comment is stored with its text, its date and its likes or reactions, as the payload carries them.
- **Everything that has comments is read.** On Telegram, every post that has a thread, in a channel with a discussion chat, public or private: a chat the account cannot read is recorded as unreadable, counted and skipped, and nothing is ever joined. The thread is read whole, and each comment is a unit of its own that keeps the link to the comment it answers; no tree is built. On YouTube, the first page of up to 50 threads in YouTube's relevance order, one unit a video. A reply by the video's author is marked by one boolean, decided from the channel ids before anything else about an author is removed.
- **Each is read twice, then never again.** Telegram at 48 hours and at 7 days after publication; YouTube at 7 and at 28 days. By then nearly all of the comments are there — 99.5% of a Telegram post's by its seventh day, 95% of a YouTube video's by its fourteenth. The poll loop reads Telegram's when no channel is due. The daily YouTube refresh reads YouTube's, from the general pool under a ceiling of its own: the loop's reserve is spent to 2,800–2,925 of its 3,000 units a day and has no room.
- **The top is derived and never stored.** `N = clamp(ceil(k·C), floor, cap)`, with `C` the item's own comment count — on YouTube, its number of threads — and k, floor and cap starting at 0.25, 10 and 50. Telegram's order is reactions, then the older comment, so a group without reactions yields its earliest comments by itself; YouTube's is its own relevance. `itgraph comments` prints a post's or a video's top comments by link or id.
- **Nothing about a commenter is stored.** A Telegram comment passes through the rule that already clears a post. On YouTube the four fields naming an author are removed before a thread is written, and the restore's read-back looks for them as it does for the others.
- **A backfill, off until it is switched on.** The same passes read older posts and videos — Telegram's in the loop's idle moments, YouTube's under the refresh's ceiling. It is neither dear nor quick: 39,659 units on YouTube, thirteen days at 3,000; about 77k requests for Telegram's public chats and about 125k for every linked one, with no daily quota known to bound them.
- **`docs/privacy.html` is rewritten to describe what the parser really reads and keeps.** It promises today that no comments are read. It also still lists the day's most popular videos, which are no longer read, and says data not fetched again within 30 days is deleted and never backed up, which has not held since 2026-11-11.
- **Not in this change:** a bot button showing an alert's top comments — the next change, to be released with this one; embeddings over comments; anything about who commented; the replies of a YouTube thread beyond those its page carries; alerts on comments.

## Capabilities

### New Capabilities

- `top-comments`: what comments are read from each platform and when, what a stored comment holds and never holds, how each raw layer keeps them, and how the top of a thread is worked out from what is stored.

### Modified Capabilities

- `personal-data`: a YouTube comment's author — display name, avatar, channel URL and channel id — is a new kind of what names a person, and the rule that no stored payload names one covers comments on both platforms.
- `youtube-data-retention`: comment threads join what stays until YouTube stops returning it and goes with its video; the refresh ends by reading the comments that are due, and its record counts them.
- `metric-snapshots`: when no channel is due, the loop may read the comments of a post that have fallen due, as it may walk a page of a new seed's history.
- `database-backups`: the restore's read-back fails a copy whose comment payload names a person, on either platform, as it fails one whose posts or channels do.

## Impact

- **Code**: a thread read and a loop turn under `tg/`, a refresh step under `yt/`, a writer in `db/` for each table, the order and the N under `derive/`, one CLI command, the privacy rule extended to YouTube payloads, and the restore's read-back.
- **Schema**: one Alembic migration creating the two tables — Telegram's keyed by post, comment and read time; YouTube's by video and thread, `ON DELETE CASCADE` onto the video — and a record of the discussion chats the account cannot read.
- **Collectors**: the poll loop gains an idle turn and the refresh a step. No new workload, secret or outbound label: the two jobs already hold what the reads need.
- **Database**: about 1.8 KB a comment. Telegram's public history is ≈1.1 GB and ≈0.45 GB a year more, about 1.4 times that if private chats read; YouTube's threads stay under 0.5 GB. Full dumps grow with them.
- **Documents**: `docs/privacy.html`, PLAN.md, where comments stop being wholly "a later phase", and `src/itgraph/README.md`.

## Assumptions

**Not covered by the requirements.** Chosen here rather than by the operator, to be settled in `design.md`:

- `itgraph comments`, a command of its own, as the first reader of the derived top — so that the rule has a caller, and the operator can read a thread before the bot button exists.
- The reads ride the two jobs that already exist — the loop's idle moments and `yt refresh` — rather than a command and a CronJob of their own, as the late readings do.
- The backfill ships inside the change, switched off by default; the operator was ready to leave it out if it proved dear.
- The three numbers of the rule, and the collection cap being the rule's maximum.
- A table recording the discussion chats the account cannot read.
