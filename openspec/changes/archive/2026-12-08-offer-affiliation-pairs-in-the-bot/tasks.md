# Tasks

## 1. Schema And Grants

- [x] 1.1 Add one Alembic revision creating `tg_affiliation_offers` and `yt_affiliation_offers` with the columns, checks and the partial unique index of `design.md` Decision 2; verify it goes up, `alembic check` reports no drift, one step down and up again on a scratch database whose name ends in `_test`.
- [x] 1.2 In the same revision grant `itgraph_bot` `SELECT` on the two tables, `UPDATE` on their delivery and decision columns, and `SELECT` on the columns a card reads (the candidates' pair, score, evidence and decision; the channels' identity columns and `lang`; the two families views; the channel payloads), and write a role test that runs every statement the bot's path makes as `itgraph_bot` and one that sets a candidate's decision; verify the role test passes and fails when a column is left out of the grant.
- [x] 1.3 Add `offer-families` to `YtCommand` (the revision's `autocommit_block`) and to the general pool in `db/yt_quota.py`; verify a test books a request under it through the ledger and the journal row names the command.

## 2. The Unattended Detection And The Raising

- [x] 2.1 Add `itgraph offer-families` with `--source <tg|yt|all>` (default `all`) in `cli.py`, running each platform's `run_detection` on the documented defaults and printing one line of counts per platform; verify with tests that the output names no channel, that it stores what the hand command stores with no parameters, and that it takes no session and makes no YouTube request without a key.
- [x] 2.2 Make the shown-pending predicate importable where `--reject-all` states it, and add the raising — one `INSERT … SELECT … ON CONFLICT DO NOTHING` per platform, less the pairs already in one family and the pairs with a live offer; verify a test per scenario of "A Pair Is Offered Once" in `affiliation-offers`.
- [x] 2.3 Buy the payloads of the payload-less channels of the pairs a run raised through `by_ids`, fifty to a call, under `offer-families`, before the pairs are readable by the bot; verify with the fake API that one request buys them and is booked under the command, that no key means no request, and that a refused buy still raises the pairs.
- [x] 2.4 Have `withdraw_affiliation` of both platforms mark the pair's live offer withdrawn; verify a test withdraws a confirmed pair and the next run raises it again, the earlier row staying.
- [x] 2.5 Document the command in `src/itgraph/README.md`'s affiliated-channels sections of both platforms; verify each documented command runs as written.

## 3. The Poll Loop's Turn

- [x] 3.1 In `resolve_rising_once` resolve, after `_may_resolve` and before the rising head, a channel of a live unsent offer with `resolved_at IS NULL AND resolve_attempts = 0`, the strongest pair first, through `resolve_channel`; verify tests for "Ahead of the head" and "The cap holds it" of `telegram-rising-candidates`, that polls and walks are still asked for first, that a failed resolution is not tried again, and that the log names the channel by its id.
- [x] 3.2 Run the watch loop's own tests; verify they are green and the loop's resolution counter counts the turn.

## 4. The Cards And Their Buttons

- [x] 4.1 Write the pair card's renderer for each platform — the heading, both channels linked by username or title and otherwise by id, one sentence of the clauses of `design.md`'s table — and the candidate's card; verify a test per scenario of "A Card Names The Pair And Says Why", a test per clause, and that angle brackets and an ampersand in a title come out escaped.
- [x] 4.2 Build the buttons of the four prefixes (`tf`, `yf`, `tr`, `yr`) from the rising review's own builders and parse them back; verify tests that each label and second step equals the rising card's, that a press's data stays within 64 bytes, and that a parser refuses another prefix's data.

## 5. The Bot's Pass

- [x] 5.1 Write the reads and writes of the two offer tables — claiming what is due in order of score, per topic on YouTube; marking sent, failed and closed; the state a press reads; recording a decision on either card; the decided pairs and reviews not yet applied; verify a test per scenario of "An Unresolved Channel Is Resolved Before The Card", "A Pair Reviewed Elsewhere Is Not Sent" and the two topic scenarios.
- [x] 5.2 Add `_deliver_family_cards` after the rising cards in `deliver_once` and `reply_to` on `Sender.send`; verify tests that forty raised pairs are sent whatever the alert cap, that nothing goes in quiet hours, that a refused card is tried again and the ones before it are not sent twice, that the order is by score, that no preview is asked for, and that the bot's line counts the cards.
- [x] 5.3 Add `_close_family_cards` and `Sender.close_card` (one edit: the text drawn again with its line, and no keyboard); verify tests for the three lines, that the edit is made in quiet hours, that a gone message is marked and not asked for again, and that a decided card is never touched.
- [x] 5.4 Add the four handlers under the chat filter, reading never who pressed; verify tests through the dispatcher that «✅ Да» and «❌ Нет» each record once and edit the card to its line without buttons, that a second press answers «уже размечено», that a withdrawn offer's buttons answer so, that «Да» on a pair with a `candidate` sends the review card at once as a reply in the same topic and a refused send is counted, and that the review's buttons decide as the rising handlers do, languages included.
- [x] 5.5 Extend the module docstring of `bot/app.py` and `bot/handlers.py` with the cards; verify a reader of those files finds the new passes named where the rising cards are.

## 6. The Decisions Reach The Inventory

- [x] 6.1 Add the apply step of both platforms to `itgraph apply-reviews`, before the reviews: each decided pair not yet applied under its candidate row's lock, through `confirm_affiliation` or `reject_affiliation`, then each review through the rule a rising decision already uses; verify tests for every scenario of the two "Within Fifteen Minutes" requirements, and that the command's lines count both.
- [x] 6.2 Document in `src/itgraph/README.md` where the bot's section says when a decision reaches the inventory; verify the documented command runs as written.

## 7. Deploy, The Restore, The Documents

- [x] 7.1 Add CronJob `itgraph-offer-families` to the role (`itgraph_offer_families_schedule` defaulting to `9-59/15 * * * *`, the database's URL always, the YouTube key and the internet label only where a key is configured) and to every list of jobs the role's checks keep; verify `make ansible-lint` is green and the rendered manifest of the test inventory holds no secret but the database's URL.
- [x] 7.2 Extend `neutralise.sql` (close an undelivered card of either kind, clear a recorded message id of either, close a decision of either unapplied) and `readback.sql` with a check per statement; verify the tests that remove each statement in turn fail the read-back, and `make test-e2e` passes the restore's checks on the cluster.
- [x] 7.3 Describe the cards in `src/itgraph/README.md` where the bot's work is described, and the bot's role in its database-role section; verify both sections name what the code does and no more.
- [x] 7.4 Add the job to the table in `deploy/runbook.md` with a paragraph on reading a run that raises nothing and a decision that does not land; verify the job's name and schedule match the role.
- [x] 7.5 Run `make validate`; verify it is green.

## 8. End To End

- [x] 8.1 Add a block to `deploy/ansible/e2e.sh`: three pairs of one group seeded with a seed on a side, the job run by hand from its CronJob, three cards recorded by the stand-in, «✅ Да» queued on the first, its edit, the candidate's card as a reply in the topic, «🌱 В сиды» and a kind queued, `apply-reviews` run by hand, the family and the seed read from the database, and the other two cards closed; verify the block's assertions pass on the recorded calls and fail on a replay with the pass switched off and with each of the asserted calls altered.
- [x] 8.2 Run `make test-e2e`; verify it is green.

## 9. The Operator's

- [x] 9.1 Read the clauses and the two cards' wording in `design.md` and correct the words.
- [x] 9.2 Commit, tag a release, deploy to the test environment, read the first cards there, then deploy to production.
- [x] 9.3 Give the new job its rules in the infrastructure repository, as the other jobs have theirs.
- [x] 9.4 Read the first cards in production: the first run raises every pair awaiting review with a seed on a side.
- [x] 9.5 Archive the change.

## Workflow follow-up

- Archive after 9.1–9.4, with `openspec archive`: the main spec `affiliation-offers` is created and the four deltas applied.
- Not in this change, for a later one if wanted: exporter series for the oldest undelivered card and the oldest unapplied decision of each platform, as the rising offers have — they would change `collection-monitoring`.
