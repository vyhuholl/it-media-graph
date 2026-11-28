# Tasks

Tasks marked **(operator)** reach a server, Telegram, YouTube or the test environment, and are the operator's. The agent sends no request to Telegram or YouTube, runs no collector, refresh or CronJob, and points nothing at the production database.

Rules for every task:

- Every task that changes code ends on a green `make validate`. Every task that changes the role also ends on a green `make test-e2e`.
- Migrations are verified on a scratch database whose name ends in `_test`.
- Fixtures are synthetic: fake ids are spelled as obviously fake, and no real channel, video, title, comment or count is used. Logs name ids only.
- No value from the production database enters a file, an artifact or a commit. Aggregates only.
- The Telegram fakes answer only what this change asks for, and nothing in them is a real payload.

## 1. Schema

- [ ] 1.1 One revision creates `tg_comment_threads`, `tg_raw_comments`, `tg_unreadable_chats`, `yt_raw_comment_threads` and `yt_comment_reads` as design.md, Decision 1 describes, every key cascading from its raw row, and adds `comments_due` and `comments_read` to `yt_refresh_runs`, defaulting to 0 as `late_due` does. Verify on a `_test` database: upgrade, downgrade, upgrade; autogenerate reports nothing; removing a post removes its thread row and its comments, removing a video its threads and its reads, removing a channel its refusal row.
- [ ] 1.2 The models of the five tables, read by the reader role without a grant of its own. Verify: `tests/test_schema_names.py` passes, the revision and the models naming the same things; the reader-role test selects from each new table.

## 2. What names a person, on both platforms

- [ ] 2.1 Telegram comment cases in `tests/people_cases.py`: a comment by a user answering a user's comment, with recent repliers, a paid reactor and a signature, and a channel among them, through `without_people`. Verify: the scenario "A Telegram comment" (personal-data) and "A comment answering another" (top-comments) in `tests/test_people.py` — the users gone, the text, the date, the reactions and `reply_to.reply_to_msg_id` kept, the channel kept; `tests/test_people_derived.py` shows the top worked out the same from a cleared payload (the scenario "The top of a thread").
- [ ] 2.2 The YouTube rule, one function in `yt/comments.py`: `by_video_owner` set on every comment from the two channel ids, then the four author fields made null wherever they sit; a thread that names nobody comes back equal. Verify: unit tests over a synthetic thread fixture, `tests/fixtures/yt_comment_threads.json`, for the scenarios of "A YouTube Comment's Author Names A Person" and of "A Reply By The Video's Author Is Marked", an author's reply at the deepest level of nesting included.
- [ ] 2.3 The restore's read-back: `readback.sql` gains `tg_raw_comments` and `yt_raw_comment_threads` among its payload tables and a YouTube author among its kinds of person. Verify in `tests/test_neutralise.py`: every comment case fails the read-back as received and passes it once cleared; each type and field alone fails it; a stored YouTube thread naming an author fails it, naming the table; "Each statement is needed" still holds with the new entry removed in turn; a test holds the read-back's author fields to the rule of 2.2.
- [ ] 2.4 Docs: the docstring of `tg/payload.py` says a comment passes through the rule as a post does. Verify: it names comments; `make validate` green.

## 3. Settings

- [ ] 3.1 `config.py` gains `comments_first_age_hours` (48), `comments_second_age_days` (7), `youtube_comments_first_age_days` (7), `youtube_comments_second_age_days` (28), `comments_backfill_enabled` (off), `comments_backfill_daily_requests` (2,000), `youtube_comments_daily_units` (3,000), `comments_share` (0.25), `comments_floor` (10) and `comments_cap` (50), validated: each second age past its first, the share above 0 and at most 1, the floor at or above 1 and at or below the cap, the cap at most 100. Verify in `tests/test_config.py`: the defaults, and a test per refused value.

## 4. Telegram: the schedule

- [ ] 4.1 `db/comments.py`: a post seen with comments joins `tg_comment_threads` (an upsert, the newest count winning), the backfill's seeding page, the due post (design.md, Decisions 2 and 3), a read recorded on the state row together with its comments in one transaction, a refusal recorded in `tg_unreadable_chats`. Verify with tests on a `_test` database and synthetic rows: due at 48 hours and not before, due again at 7 days and never after, a reading at or after 7 days counting for both; a 60-day-old post not due while the backfill is off and due while it is on, the 20-day-old post before the 60-day-old; a refused channel's posts never due; a post attempted under an hour ago not due.
- [ ] 4.2 `tg/watch.poll_channel` upserts into the schedule, in the poll's own transaction, for each reading whose comment count is above zero. Verify in `tests/test_poll.py`: a poll of a channel with a commented post leaves a row with the publication time and the count; a later poll with a larger count raises it; readings at zero leave no row; the request the poll makes is unchanged, limit and offset alike, and `PollOutcome` is as before.

## 5. Telegram: the read

- [ ] 5.1 `tests/fakes.py`: the fake client answers `GetDiscussionMessageRequest` with a root message and its chat, and `GetRepliesRequest` with a page of a thread keyed by channel and post, honouring `offset_id` and `limit`; and it can refuse a channel, time out, flood once or answer empty. Verify in the fakes' tests: a 250-comment thread is three pages, the offsets asked for being 0 and then the lowest id of each page.
- [ ] 5.2 `tg/comments.py`: `read_thread` — the channel's peer from the session alone, a gap and `waiting_out_floods` with the recorder around each of the two requests (design.md, Decisions 4 and 5), every comment through `encode_payload`, the state row and the comment rows in one transaction under one `read_at`, each failure as Decision 5 says. Verify with the fake: the scenario "A Telegram Thread Is Read Whole", "A thread that is empty", "A chat that refuses", "A failure that is not a refusal"; a post gone recorded as storing nothing; a short rate limit slept off and recorded; a long one returned as a halt with nothing stored; a peer the session does not hold leaving the post due; no request but the two ever made, and none to join or subscribe.
- [ ] 5.3 The idle turn in `tg/watch.py`: after the walk's turn and before the rising one, one due thread when no channel is due; counts in `WatchStats` and its line; a halt postponing the whole schedule; a concluded read counting as progress; the backfill's daily limit honoured. Verify in a new `tests/test_comments_loop.py`, driven as `tests/test_awaiting_walk.py` is: the scenarios "A due channel and a due thread", "Nothing due but a thread", "A long rate limit on a thread", the modified "An empty queue costs no requests" and "An empty queue and a thread to read" (metric-snapshots); no more threads read in a day than the backfill's limit; `tests/test_awaiting_walk.py` and the rising tests stay green and unedited.
- [ ] 5.4 Docs: `src/itgraph/README.md` — in the loop's section, the comments turn, its two ages, the backfill switch and the line's new counts; the docstring of `tg/watch.py` names the third turn. Verify: the README names the settings and their defaults, and no production value appears.

## 6. YouTube: the step

- [ ] 6.1 `COSTS` gains `commentThreads.list` at a unit; `yt/comments.py` gains the request (design.md, Decision 7) and `read_video_comments`, with a video gone, `commentsDisabled` and an exhausted or spent pool each handled as that decision says; `docs/privacy.html` gains the entry for a video's comments. Verify: the request names exactly the parts and fields, `order=relevance`, `maxResults` equal to `comments_cap` and `textFormat=plainText`; one call a video whatever the answer; a test on the pattern of `test_every_field_named_is_on_the_privacy_page` holds the comment fields to that entry; the scenarios "A video with more threads than a page", "A video with fewer threads than the cap", "A thread with replies" and "A video gone".
- [ ] 6.2 `db/yt_comments.py`: the due videos (design.md, Decision 3), a video's threads replaced by a read and those no longer returned removed, the read recorded; `db/yt_quota.py` gains the units a method has booked this quota day. Verify with tests on a `_test` database: due at 7 days and not before, due again at 28 days and never after; not due without comments, and not due past the horizon while the backfill is off; newest first; a second read replaces a thread's likes and removes a thread no longer returned, one row each; the units booked include a failed attempt's.
- [ ] 6.3 `yt/refresh.py`: `_read_comments` after the late readings, stopping at `youtube_comments_daily_units` as the ledger measures it, each video committed before the next; `RefreshSummary` and `record_run` carry `comments_due` and `comments_read`. Verify: the scenarios "The refresh ends with the comments", "The ceiling is reached" — the rest due the next day — and "The comments in the record" — 180 due, 130 read; every request booked to the general pool under the `refresh` command and none to the watch pool.
- [ ] 6.4 Docs: `src/itgraph/README.md` — the refresh's comments step, the ceiling and the record's two counts; the help text of `yt refresh`. Verify: the README names the settings and their defaults.

## 7. The top and its reader

- [ ] 7.1 `derive/comments.py`, pure: the worked-out number and the two orders (design.md, Decision 9). Verify: the scenarios "A short thread", "A middle-sized thread", "A long thread", "A group without reactions", "Equal reactions" and "A video".
- [ ] 7.2 `db/comments.py` loads a post's or a video's newest reading, and `itgraph comments <link or id> [--limit N]` prints it (design.md, Decision 9), reaching nothing beyond the database. Verify in `tests/test_comments_cli.py`: the scenarios "A post by link", "A video by id", "Nothing read" and "A limit", a `t.me/c/…` link among them; the command books no unit and takes no lease; `uv run itgraph comments --help`.
- [ ] 7.3 Docs: `src/itgraph/README.md` — the command; `docs/PLAN.md` — a paragraph under Telegram's collection and one under YouTube's saying what is now collected, that the commenter graph remains a later phase, and the ages the readings were measured at; its digest section names the stored comments as its "sample of the discussion". Verify: nothing in either contradicts a spec; `make validate` green.

## 8. Deploy and the privacy page

- [ ] 8.1 The role gains `itgraph_comments_backfill_enabled`, off by default, reaching the pods as `COMMENTS_BACKFILL_ENABLED`. Verify: `tests/test_deploy_role.py` covers it on and off; `make test-e2e` green.
- [ ] 8.2 Bring `docs/privacy.html` up to date, so that it describes what the parser really reads and keeps. Beyond the entry of 6.1: every sentence is checked against the code, the specs and `config.py`, and where they disagree with one another the task stops and asks. At least — comments of both platforms, on Telegram the text, the date, the reactions and the id of the comment answered and nothing about who wrote it, on YouTube that an author's name, avatar and channel are never asked for; the "day's most popular videos" entry, no longer read, removed; "itgraph does not read comments" replaced; the retention sentences brought to what the code does with YouTube data and readings, backups included. Verify: the test of 6.1 passes against the page; `make validate` green; the operator reads the page once.

## 9. Integration

- [ ] 9.1 `make validate` and `make test-e2e` are green with everything above.
- [ ] 9.2 **(operator)** Deploy to the test environment: the restore's read-back passes on a copy holding the comment tables; `itgraph comments` on a few posts answers that nothing has been read. Verify: the deploy's own checks pass.
- [ ] 9.3 **(operator)** Deploy to production and read its first days: the loop's line and the refresh's record against `tg_unreadable_chats` and `yt_comment_reads`; `itgraph comments` on a few alerted posts; a thread's stored count against the count Telegram shows for it. Verify: they agree, and the share of refused chats is known.
- [ ] 9.4 **(operator)** Switch the backfill on, Telegram first, once 9.3 agrees. Verify: the counts rise by no more than the daily limits, and no rate limit is recorded.

## Workflow follow-up

- A release is tagged once the bot button's change is done too, and the operator deploys it, the test environment first (`deploy/runbook.md`).
- Archive this change after the project's review requirements are satisfied.
