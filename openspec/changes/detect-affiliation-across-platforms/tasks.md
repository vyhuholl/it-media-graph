# Tasks

## 1. The Reader

- [x] 1.1 Refuse an e-mail in `_TEXT_MENTION` (`design.md` Decision 1): a lookbehind for the local part and a lookahead for the domain's dot; verify a test that a description ending with a contact e-mail at a host whose name a channel carries as its username proposes no pair — "An e-mail address is no mention" of the `channel-affiliation` delta — and that a mention mid-sentence still does.
- [x] 1.2 Rename `src/itgraph/derive/references.py` to `tg_references.py` and `tests/test_references.py` to `tests/test_tg_references.py`, the four modules and three test files that import them following; verify `grep -rnE "derive\.references|derive import references|test_references" src tests` finds nothing and `make validate` is green, the commit holding the rename and nothing else.

## 2. The Signals

- [x] 2.1 Create `src/itgraph/affiliation/` with `signals.py` and `detect.py`: the description link in both directions, the same handle and the same title as Decision 2 states; verify a test per scenario of "Description Link Signal", "Same Handle Signal" and "Same Title Signal" in the delta, an e-mail and a bare `@name` in YouTube text among them.
- [x] 2.2 The shared token over usernames against handles and titles against titles, its carriers counted on each platform apart; verify a test per scenario of "Shared Token Signal".
- [x] 2.3 The links signal over `own_seed_posts` and `name_links` — the posts, the days, the share, one pair per family and channel with the member holding the most links as its Telegram side; verify a test per scenario of "A Family's Posts Link The Channel".
- [x] 2.4 The videos signal over the stored videos' `t.me` links, a link to a channel's discussion chat counting for the channel; verify a test per scenario of "A Channel's Videos Link The Telegram Channel".
- [x] 2.5 `Thresholds` and `Weights` with the defaults of Decision 3, their validation, and the six signals merged into ranked candidates; verify a test per scenario of "Candidates Are Ranked By Combined Evidence", "Thresholds And Weights Are Parameters" and "Detection Never Records A Family", and that a parameter outside its range fails by name before anything is loaded.

## 3. Schema And Grants

- [x] 3.1 Add one Alembic revision creating `affiliation_runs`, `affiliation_candidates` and `affiliation_offers` with the four enum types and the checks of Decisions 4 and 8; verify it goes up, `alembic check` reports no drift, and one step down and up again on a scratch database whose name ends in `_test`.
- [x] 3.2 In the same revision create `channel_families` and redefine `tg_channel_families` and `yt_channel_families` as its projections (Decision 5), `db/views.py` carrying the three statements; verify a test that a family of one platform keeps its keys and that a chain across the platforms joins two channels of one platform, and that the downgrade gives the two views their first definitions back.
- [x] 3.3 Add `affiliation` to `yt_discovery_source` in the revision's autocommit block and to `YtDiscoverySource` with its docstring (Decision 10); verify a record is created under it and `alembic check` is clean.
- [x] 3.4 Grant the bot `SELECT` on the offers table and on `channel_families`, `SELECT` by column on the candidates, and `UPDATE` by column on the offers — the deliveries, the channel a review is for, and each decision with its moment; verify the role test runs each of the cross offers' statements as the bot and fails when a column is left out of a grant.

## 4. Loading, Storing, Reporting

- [x] 4.1 Write `db/affiliation.py` — `load_inventory`, `record_run`, `upsert_candidates`, `remove_unproposed`, `list_candidates`, `shown_pending`, `count_shown_pending`, `reject_all`, `one_family`, `unified_family_keys`, `confirm_affiliation`, `reject_affiliation`, `withdraw_affiliation`; verify a test per scenario of "A Hidden Pair No Longer Proposed Is Removed", "Candidate Evidence Is Stored" and "A Pair May Name A Channel The Inventory Does Not Hold", and that a row naming a channel outside the inventory holds its id alone.
- [x] 4.2 Write `run.py`: the run over what is loaded, writing the candidates and the run and nothing else; verify a test per scenario of "Detection Reads Only Collected Data" and "Logs Name Ids Only", the latter with logging at debug level over descriptions, usernames, titles and videos.
- [ ] 4.3 Add `--source cross` to `itgraph affiliates` with the options of Decision 3 through the merge's mapping of an option to the sources that read it, and the coverage lines of "Signal Coverage Is Reported"; verify a test per scenario of "The Report", "Signal Coverage Is Reported" and "One Report Command With A Source" in the `affiliation-commands` delta, and that `--source tg --min-videos` fails naming the option.

## 5. One Family

- [x] 5.1 Read both sides' families in `db/yt_rising.py` from `channel_families` (Decision 7) and correct the docstring of `derive/yt_rising.py`; verify a new test for "A family across platforms is one family", that the tests whose fixtures hold a Telegram seed and a YouTube seed with no pair between them still count two, and a test per scenario of "One Family Across Both Platforms" in the delta.
- [x] 5.2 Leave the views' other readers as they are (Decision 6); verify the tests of both platforms' families, rising rankings, rising offers and listings by family are green with no change, and a test for "A chain across the platforms" in each platform's "Family Shape".

## 6. The Offers And The Bot

- [x] 6.1 Write `db/affiliation_offers.py` in the image of the two (Decision 8): the raising, the cards claimed and marked, a press recorded, the decisions and the reviews applied; verify a test per scenario of "A Confirmed Cross Pair Creates The Missing Record" — a confirmed pair creates the record as a `candidate` under `affiliation`, a rejected one nothing — and of "A Pair Is Offered Once" and "A Pair Reviewed Elsewhere Is Not Sent" over a cross pair.
- [ ] 6.2 Add `run_cross` and `apply_cross` to `derive/affiliation_offers.py` — detect, buy a payload for the channels with a record and none stored, raise in the same transaction, the pairs applied before the reviews — and `--source cross` to `offer-families`; verify a test per scenario of "A YouTube Side The Inventory Does Not Hold" and "A Missing YouTube Channel Is Reviewed On The Pair's Card", that with no key no request is made, and that the run's output names no channel.
- [x] 6.3 Add the renderer and the keyboards of a cross card to `bot/family.py` as "The Cards" drafts, with `CROSS_PAIR`, `CROSS_TG_REVIEW` and `CROSS_YT_REVIEW`; verify a test per scenario of "A Cross Card Says What It Joins" and "A Cross Pair's Card Goes To Telegram's Topic".
- [x] 6.4 Add `_CROSS_FAMILIES` to `bot/app.py`, `_families_of` returning a tuple, and the two handlers of `bot/handlers.py` taking which of the three offers a press is on (Decision 9); verify a test per scenario of "A Card Decides The Pair", "A Decision Is Final In The Bot", "A Card That Lost Its Question Says So" and "A Withdrawn Pair Is Offered Again" over a cross pair, and that the Telegram destination sends Telegram's cards and then the cross ones.
- [ ] 6.5 Take a statement across the platforms in `itgraph family` (Decision 12): a pair, a group with every pair among its channels, `--reject` and `--withdraw` of two, `--reject-all` over the three lists in one prompt and one transaction; verify a test per scenario of "Channels Of Both Platforms In One Statement", "Bulk Rejection Covers Every Platform" and "A Pair Across Platforms Joins Families", and that a YouTube channel the inventory does not hold is refused with nothing written.

## 7. What Holds The Data

- [x] 7.1 Add `affiliation_candidates` to `INVENTORY_TABLES`; verify a test that the inventory dump carries it.
- [x] 7.2 Add the third table's statements to `files/neutralise.sql` and `files/readback.sql` (Decision 13); verify a test per scenario of "A Restored Copy Clears Alert Message Ids And Open Decisions" in the `database-backups` delta, and that the test removing each statement in turn covers every new one.

## 8. Documents And The Rehearsal

- [ ] 8.1 Document in `src/itgraph/README.md` the pairs across the platforms, `--source cross`, the record a confirmation creates and the one family over both views, and correct the runbook's paragraph on a run that raises nothing for the `cross:` line; verify each documented command runs as written, and leave `README.ru.md` to the operator's translation.
- [ ] 8.2 Extend the e2e families block with a cross pair — raised, one card to Telegram's topic, «Да» creating the record and sending the review card under it; verify `make test-e2e` shows the block's cards, the cross one among them, rehearsing the block alone on a kept cluster first.

## 9. Integration

- [x] 9.1 Run `make validate`; verify it is green.
- [ ] 9.2 Run `make test-e2e`; verify it is green, both platforms' blocks unchanged and the cross pair's card sent.

## 10. The Operator's

- [ ] 10.1 Read the wording: "The Cards" and the prompts in `design.md`, and the "Not Covered By The Requirements" lists of `proposal.md` and `design.md`.
- [ ] 10.2 Commit; tag the release that carries `merge-affiliation-commands` and this change; deploy to the test environment and run `itgraph offer-families` by hand there, reading the `cross:` line.
- [ ] 10.3 Deploy to production and read the first run's backlog.
- [ ] 10.4 Bring `README.ru.md` in step.
- [ ] 10.5 Archive `merge-affiliation-commands` first and this change after it.

## Workflow follow-up

- This change is applied after `merge-affiliation-commands`. Its `affiliation-commands` delta MODIFIES requirements that reach the main specs only when that change is archived: `openspec validate` reports it as an INFO until then, and an archive would refuse. Archive that change first, or `openspec sync` its deltas into the main specs.
- The e-mail fix (1.1) and the rename (1.2) are commits of their own at the start of the apply.
