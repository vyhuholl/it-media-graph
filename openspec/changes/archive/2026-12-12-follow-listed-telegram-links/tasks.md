# Tasks

## 1. The Schema

- [x] 1.1 Add to `db/models.py` and to one Alembic revision: `tg_pending_link_sources` (`username` a foreign key to `tg_pending_mentions` with `ON DELETE CASCADE`, `yt_channel_id`, the two a primary key); the value `youtube_link` of `tg_discovery_source`, in an autocommit block; `affiliation_candidates.youtube_link_place`, a nullable enum of `description`, `listed` and `both`, with the bot's grant on the column; `yt_channel_link_failures` (`channel_id` a foreign key to `yt_channels` with `ON DELETE CASCADE`, `attempts`, `last_attempt_at`, `last_error`) (`design.md` Decisions 2, 4, 5 and 8); the two tables are taken through the owner's default privileges and no other role is granted anything but the bot's column. Verify the revision goes up, `alembic check` reports no drift, and one step down and up again on a scratch database whose name ends in `_test`.
- [x] 1.2 Make `truncate_derived` in `db/tg_edges.py` name `tg_pending_link_sources`, and nothing else change; verify a test that a rebuild empties it and leaves every other table it must not touch.

## 2. The Names Are Parked

- [x] 2.1 Write in `db/tg_edges.py` the statement that parks the names a link yields — the pending rows `ON CONFLICT DO NOTHING`, then the link sources — and `linked_names_to_resolve`, the names with a link source, never tried, that name no channel the inventory holds; verify a test per scenario of "A Link A YouTube Channel Wrote Is Followed" that names the statement's writing: a listed link, a description's, a link to a channel the inventory holds, a rejected channel's, a link that names no username, a second run, a rebuild.
- [x] 2.2 Make `derive_graph` in `derive/tg_edges.py` read the two places after the messages — the readings of `yt_raw_channel_links` and the stored descriptions of `yt_raw_channels` — for the YouTube channels with status `seed` or `candidate`, each address by `parse_tme_link`, and count in its line the names the links newly parked (Decision 1); verify the reader's own run parks nothing, and that the derivation runs with no Telegram client.
- [x] 2.3 Make `pending_mentions_to_resolve` order a name with a link source first, the earliest parked among them (Decision 3); verify a test per scenario of "A Linked Name Goes Ahead Of The Mentioned".
- [x] 2.4 Make `resolve_pending` in `tg/resolve.py` create the record under `DiscoverySource.YOUTUBE_LINK` where the name has a link source and under `MENTION` where it has none (Decision 4); verify a test per scenario of "A Resolved Link Makes A Candidate", of "A Bot Or A Person Behind The Name Is Not A Channel" and of "A Link Costs One Lookup And Nothing Else", the last with a client that counts its calls.

## 3. The Loop's Turn

- [x] 3.1 Make `resolve_rising_once` in `tg/rising.py` take a linked name before the rising head and after a pair's channel, under the gap and the cap, with its name out of the log; verify a test per scenario of "A Linked Name Resolves Ahead Of The Rising Head" in the `telegram-rising-candidates` delta.

## 4. The Signal And The Card

- [x] 4.1 Load the listed links into the inventory in `db/affiliation.py` — `yt_links`, a channel id to the links its reading holds, an empty reading left out; verify a test that the inventory carries what the table holds and no more.
- [x] 4.2 Make `description_links` in `affiliation/signals.py` take the listed links beside the descriptions, one set of targets a channel, the same strength (Decision 5); make `affiliation/detect.py` store `youtube_link_place`; verify a test per scenario of the modified "Description Link Signal".
- [x] 4.3 Word the clause of the link signal in `bot/family.py` by direction and place, as Decision 6's table has it, and grant the card's reading the column; verify a test per scenario of the modified "A Card Names The Pair And Says Why", on a card sent through the e2e's stand-in. **The words are the operator's to review before they ship.**

## 5. The Schedule

- [x] 5.1 Make the reader count a failure for its channel and shelve it at three: in `db/yt_channel_links.py` the statement that counts, the due set without the shelved, the count of the shelved; in `yt/channel_links.py` the count written in a transaction of its own before the run ends failed, `shelved N` in the line, and the print by id of a shelved channel (Decision 8); verify a test per scenario of the modified "A Run Is Bounded By Its Limit", "A Failure Ends The Run And Leaves The Channel Due" and "A Run Reports Counts And Names No Channel", and that the pass's own run is untouched.
- [x] 5.2 Add the job to the role: `itgraph-yt-channel-links` in `__itgraph_yt_cronjobs` among the YouTube jobs, with the labels and the environment of the subtitles' job, `yt channel-links --limit` and the role's limit, no retry, twenty-three hours to start and thirty minutes to run; the inputs `itgraph_yt_channel_links_schedule` and `itgraph_yt_channel_links_limit` in `defaults/main.yml` with their comments (Decision 7); verify the job's row in the table `tests/test_deploy_role.py` holds, and a test per scenario of "The Reader Of Channel Links Runs Daily Where A Key Is Configured".
- [x] 5.3 Reword the e2e's check of the reader — where no key is configured, nothing schedules it — since a test environment has none; verify `make test-e2e` shows it.

## 6. Documents And Validation

- [x] 6.1 Name the schedule and the parking in the documents (Decision 9): `AGENTS.md`'s paragraph on the exit; `src/itgraph/README.md` under "Channel links" and under the Telegram derive; `deploy/runbook.md` — the job, its two inputs, the pace of the first names and the by-hand `tg resolve`; verify each documented command runs as written.
- [x] 6.2 Run `make validate`; verify it is green.
- [x] 6.3 Run `make test-e2e`; verify it is green.

## 7. The Operator's

- [x] 7.1 Read the "Not Covered By The Requirements" list of `design.md` and the card's six clauses. — The word to commit and apply given on 2026-12-11, no choice objected to, and the first names to be resolved by hand once; the planning docs committed on that word.
- [x] 7.2 Tag the release; deploy to the test environment.
- [x] 7.3 Deploy to production. Resolve the names of the readings stored by hand, once: stop the loop, `scripts/on-host.sh --session tg resolve --limit N`, start the loop — the linked names are taken first. On the host, see that `itgraph-yt-channel-links` exists with its schedule and that its first Job ran.
- [x] 7.4 Read the first cards of linked names; bring `README.ru.md` in step; archive this change.
