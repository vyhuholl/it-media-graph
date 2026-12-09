# Tasks

## 1. The Report

- [x] 1.1 Define `AffiliationSource` in `cli.py` above the commands that take it and point `offer-families` at it (`design.md` Decision 1); verify `offer-families`'s tests are green for each of its three sources and that `search` still takes `Source`.
- [x] 1.2 Add `itgraph affiliates` with `--source` and every option of the two old reports as Decision 2 states — no value as the default, the mapping of an option to the sources that read it, the refusal before anything is written, an option's help naming its platform, `--limit` per source, a source's report printed as soon as it is computed — and remove `tg affiliates` and `yt affiliates`; verify a test per scenario of "One Report Command With A Source" and "A Shared Parameter Reaches Both Sources" in `tests/test_affiliation_cli.py`, and that Telegram's report tests in `tests/test_tg_cli.py` and YouTube's in `tests/test_yt_affiliation_cli.py` are green under the new name in the same commit.
- [x] 1.3 Print the ready-to-run line with every channel's platform — `itgraph family tg:@name tg:@name`, and on YouTube the same wrapped as before — as Decision 5 states; verify a test per scenario of "The Printed Confirmation Names Each Channel's Platform", the third with a name both inventories hold, and the two assertions on the old strings changed with the line.

## 2. The Family Command

- [x] 2.1 Add `itgraph family` with the options of both old commands and its result lines carrying the platform, and remove `tg family` and `yt family`; verify a test per scenario of "One Family Command", and that the two platforms' decision tests are green under the new name in the same commit.
- [x] 2.2 Name a channel with its platform as Decision 3 states — the prefix, a bare word resolved through both platforms' own `find_channel`, the refusal with both spellings where two carry it, the platform's own message where a prefixed name is not held — with the option checks before any session opens; verify a test per scenario of "A Channel Is Named With Its Platform".
- [x] 2.3 Refuse a statement naming channels of two platforms, writing nothing; verify a test per scenario of "Channels Of Both Platforms In One Statement".
- [x] 2.4 Make `--reject-all` one statement over both platforms as Decision 4 states — both counts, one prompt, one transaction, a line per platform, the note to both; verify a test per scenario of "Bulk Rejection Covers Every Platform", and that a refusal of the second platform's statement leaves the first's pairs pending.

## 3. What Names The Commands

- [x] 3.1 Correct the docstrings of `apply-reviews` and `offer-families`, of `derive/affiliation_offers.py`, and the comment in `db/models.py` (Decision 6); verify `grep -rnE "(tg|yt) (affiliates|family)\b" src tests deploy scripts` returns only the dated records that Decision 6 leaves.
- [x] 3.2 Rewrite `src/itgraph/README.md`'s affiliated-channels block and the runbook's paragraph on a run that raises nothing; verify each documented command runs as written, and leave `README.ru.md` to the operator's translation.

## 4. Integration

- [x] 4.1 Run `make validate`; verify it is green.
- [x] 4.2 Run `make test-e2e`; verify the families block still raises its three pairs and sends three cards — its job runs `offer-families`, which changed its enum and nothing else.

## 5. The Operator's

- [x] 5.1 Read the wording: the three messages and the prompt in `design.md` Decisions 2–4, and the "Not Covered By The Requirements" lists of `proposal.md` and `design.md`.
- [x] 5.2 Commit; tag the release that carries this change and `detect-affiliation-across-platforms` together; deploy to the test environment, then production.
- [x] 5.3 Bring `README.ru.md`'s affiliated-channels block in step.
- [x] 5.4 Archive this change first and `detect-affiliation-across-platforms` after it: that change's deltas build on `affiliation-commands`, which this one creates.

## Workflow follow-up

- `detect-affiliation-across-platforms` is applied after this one and before either is archived. Its deltas MODIFY requirements of `affiliation-commands`, which reach the main specs only when this change is archived: where its `openspec validate` cannot find them before that, `openspec sync` this change's deltas into the main specs first.
