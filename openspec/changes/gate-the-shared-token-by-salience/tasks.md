# Tasks

## 1. The Tokens

- [ ] 1.1 Add `affiliation_tokens.py` with `title_tokens` and `username_tokens` as `design.md` Decision 1 states, `_token_char` moved into it; verify a test per scenario of "Title Tokens" and of "Username Tokens" / "Handle Tokens" in the deltas — separators, camel case, an acronym, a digit kept with what precedes it, a possessive, punctuation at the edges and inside a word, a word too short to be a token, a word that is only punctuation — and that a name's letters are counted with the words too short to be tokens.
- [ ] 1.2 Point YouTube's `title_tokens` wrapper at the new tokenizer so that the shared token signal and the corroborated groups read a title through one function; verify the existing tests of the corroborated groups and of "punctuation inside a title does not split a claim" are green or rewritten in the same commit where the scenario they asserted is reversed, and that a test shows both signals agreeing on a title with a hyphenated word.

## 2. The Signal On Telegram

- [ ] 2.1 Add `min_token_coverage` to Telegram's `Thresholds` (default 0.6) and to `validate_parameters`; verify a test that a value outside the range a share can take is refused by name before anything is loaded, and that the default is 0.6.
- [ ] 2.2 Replace `shared_username_tokens` with a signal that reads usernames and titles through the new tokenizers, in one field, gated and scored as Decision 3 states, a channel's own discussion chat left out as Decision 2 states; give the named-handle signal's reading of username parts a function of its own; verify a test per scenario of "Shared Token Signal", "A Token Is Read In One Field", "A Shared Token Is Evidence By Its Coverage Of The Names", "A Discussion Chat Carries No Token" and "A camel-case boundary is not read here" in the Telegram delta, and that a test of a scenario this change reverses is removed or rewritten in the same commit — "a rarer token scores above a commoner one" and "the rarest shared token is the one recorded" among them.
- [ ] 2.3 Carry in Telegram's `Inventory` the username as the platform stores it and the channel's title, the description signal normalizing where it builds its lookup and `load_inventory` reading `linked_to` for the chat rule as it already does; verify a test that a handle parsed from a description still resolves against a stored username with capitals, and one that a channel with no username is paired by its title.
- [ ] 2.4 Add to `Candidate` the token's field, the count of shared tokens and the coverage; verify a test that a pair firing in both fields is recorded once, on the field with more shared tokens, then the higher coverage, and that the recorded token is the best-covered one with ties broken the same way always.

## 3. The Signal On YouTube

- [ ] 3.1 Add `min_token_coverage` to YouTube's `Thresholds` (default 0.6) and to `validate_parameters`; verify a test that a value outside the range a share can take is refused by name before anything is loaded, and that the default is 0.6.
- [ ] 3.2 Replace `shared_title_tokens` with a signal that reads titles and handles in one field, gated and scored as Decision 3 states; verify a test per scenario of "Shared Token Signal", "A Token Is Read In One Field" and "A Shared Token Is Evidence By Its Coverage Of The Names" in the YouTube delta — "A handle is a token source" and "A title against a handle" among them — that "One observation counts once" still holds, and that a test of a scenario this change reverses is removed or rewritten in the same commit — "a handle is not a token source", "the rarest of several shared tokens wins" among them.
- [ ] 3.3 Carry in YouTube's `Inventory` each channel's handle beside the handle-to-channels mapping the reference signal reads; verify a test that a channel whose payload carries a handle is read by it, and one that a channel without a payload produces and receives no candidate on this signal.

## 4. Schema And Grants

- [ ] 4.1 Add one Alembic revision adding to `tg_affiliation_candidates` and `yt_affiliation_candidates` the three columns of `design.md` Decision 5 with the check that ties them to the token, and to `tg_affiliation_runs` and `yt_affiliation_runs` `min_token_coverage`, nullable; verify it goes up, `alembic check` reports no drift, and one step down and up again on a scratch database whose name ends in `_test`.
- [ ] 4.2 In the same revision grant `itgraph_bot` `SELECT` on the three new columns of each candidates table; verify the role test runs a card's statement as the bot and fails when a column is left out of the grant.

## 5. Storing, Removing, Reporting

- [ ] 5.1 Store the new evidence with each proposed pair — the models, `upsert_candidates`, `record_run`, `CandidateRow` of both platforms; verify a test that a proposed pair's row carries the field, the count and the coverage, that a row decided before this change keeps nulls in them, and that a run's row names the minimum coverage it ran under.
- [ ] 5.2 Remove, after the upsert, the pending candidates that are not shown and that the run did not propose (`design.md` Decision 6); verify a test per scenario of "A Hidden Pair No Longer Proposed Is Removed" on both platforms, and that the statement runs under the owner's role and touches no decided row.
- [ ] 5.3 Add `--min-token-coverage` to `itgraph tg affiliates` and `itgraph yt affiliates`, and name the field in the report's evidence column as Decision 7 spells it; verify a test that the option reaches the thresholds and the run's row, that a value outside its range fails naming the parameter and writes nothing, and that the report line reads `token:title:x/2`.
- [ ] 5.4 Correct the module docstrings of both `signals.py` files, of both `detect.py` files and of `db/*_affiliation.py` where they describe the rarity formula, the title-only rule or the handle's parts being one word; verify a reader of those files finds no sentence describing the old rule and every number quoted there is one the change's measurements support.
- [ ] 5.5 Document in `src/itgraph/README.md`'s affiliated-channels sections the two sources of a token, the gate, `--min-token-coverage` and the removal of hidden pairs; verify each documented command runs as written, and leave `README.ru.md` to the operator's translation.

## 6. The Card

- [ ] 6.1 Extend `Evidence` of both offer modules with the three columns and draw the shared token's clauses of `bot/family.py` as "The Cards" drafts; verify a test per clause — a token in the usernames, a token in the titles, two shared tokens in either — the counted words «два», «три», «четыре» and a larger count in digits, and that every other clause of a card is unchanged.
- [ ] 6.2 Run the bot's tests and the offers' tests, the role test included; verify they are green with the new columns granted.

## 7. Integration

- [ ] 7.1 Run `make validate`; verify it is green.
- [ ] 7.2 Run `make test-e2e`; verify the family block still raises exactly its three pairs and sends three cards — its channels' usernames and titles share tokens only below the gate — and that the restore's checks pass.

## 8. The Operator's

- [ ] 8.1 Read the wording: the card's clauses and the report's evidence column in `design.md`, and the "Not Covered By The Requirements" lists of `proposal.md` and `design.md`.
- [ ] 8.2 Commit, tag a release, deploy to the test environment, run `itgraph offer-families` by hand there and read what it removed and raised.
- [ ] 8.3 Deploy to production and read the first cards.
- [ ] 8.4 Archive the change.

## Workflow follow-up

- Archive after 8.1–8.3, with `openspec archive`: the two deltas are applied — each REMOVED requirement goes, the ADDED and MODIFIED ones land in `channel-affiliation` and `youtube-affiliation`.
- Not in this change, for a later one if wanted: an organisation's channels on Telegram, a token carried by many channels there; camel-case boundaries in the named-handle signal.
