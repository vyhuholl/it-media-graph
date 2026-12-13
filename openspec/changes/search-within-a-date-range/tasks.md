# Tasks

Tasks marked **(operator)** reach a server, Telegram or the test environment, and are the operator's. The agent sends no request to Telegram, runs no collector, scoring pass or CronJob, and points nothing at the production database.

Rules for every task:

- Every task that changes code ends on a green `make validate`.
- No file under `deploy/` changes, so `make test-e2e` is not run: its blocks run no search, and the role's inputs, the console's ceiling and its comment stay as they are.
- Fixtures are synthetic: fake ids are spelled as obviously fake, and no real channel, video or title is used. Logs name ids only.
- No value from the production database enters a file, an artifact or a commit. Aggregates only.
- A scenario is asserted once, at the command, as `design.md`'s Decision 3 says; no test is added below it.

## 1. The Search Takes Days

- [ ] 1.1 In `embed/search.py`: `search` takes `since` and `until`, aware instants — the first inclusive, the second exclusive, either `None` where the range is open. After a source's kinds are scored, the keys of its texts published within the instants are read once from its raw table, each half of the statement left out where the range is open, and the scored rows outside them are dropped before the best are chosen; Telegram's keys only where Telegram is searched, YouTube's only where YouTube is, its three kinds by the one set of videos. With no range nothing is read and nothing dropped. The module's docstring says what the memory now holds (design.md, Decisions 2–4). Verify `tests/test_embed_search.py` passes unchanged, since it is the path without days.
- [ ] 1.2 In `cli.py`: `search` takes `-d`/`--days`, an integer with `min=0` on its declaration; `--start` and `--end`, strings read by `_day` as a date or a moment and taken as the moment's date in UTC; and the hidden `--now`, which fixes today by its UTC date. The days become the instants of Decision 2, and the command's docstring and the options' help say what they are (design.md, Decisions 5 and 8). Verify in `tests/test_embed_cli.py`, through the command with the model faked, a test per scenario of "A Search Takes The Days To Search Within" (text-embeddings) — "The last few days", "Today alone", "A first day", "A last day", "A first and a last day", "A video outside the days" — and of "A Day Is UTC's" — "Today by the UTC date", "A day's edges" — and of "A Day Is Given As A Date Or As A Moment" — "A moment near midnight in another zone", "A moment naming no zone": each with `--now` where today is read, each asserting the link of the text that ranks and the absence of the link of the one that does not. The docstring of `tests/test_embed_cli.py`, which says the commands own only their wiring, says that `search` now owns the reading of days.
- [ ] 1.3 The refusals of Decision 5, in its order and with its messages, and the line of Decision 6 for days with nothing in them. Verify in `tests/test_embed_cli.py` a test per scenario: "Nothing published in the days" — `nothing embedded on 2026-11-13`, `nothing embedded between 2026-11-07 and 2026-11-13`, `nothing embedded from 2026-11-01` and `nothing embedded up to 2026-11-01`, each an exact line and exit code 0; "Both forms", "A negative count", "A last day before the first", "Neither a date nor a moment" — each the exit code of a refused option and its sentence — and that a first day later than today is that empty range and not an error; and that "nothing to search yet" prints what it did where no days are given.
- [ ] 1.4 `make validate` is green with everything above.

## 2. Documents

- [ ] 2.1 `src/itgraph/README.md`: the `search` line of "Text embeddings" takes the two forms, and the paragraph after it says that days narrow what is ranked to the texts published within them, by UTC date (design.md, Decision 8). Verify nothing in the document contradicts a spec, and `make validate` is green.

## 3. Integration

- [ ] 3.1 The role, the restore's files and `deploy/ansible/e2e.sh` are untouched — `git diff --stat` names nothing under `deploy/` — and `make validate` is green with everything above.

## 4. The Operator's

- [ ] 4.1 Read the "Not Covered By The Requirements" list of `design.md` — above all three: a moment naming no zone of its own is UTC's; the search still reads every vector and takes about 1.5 s longer within days; the search takes the range as instants, for the bot's readers in other zones. — The word to commit and apply.
- [ ] 4.2 Tag the release; deploy to the test environment, then to production.
- [ ] 4.3 Through the console: `itgraph search "<query>" --days 7` lists only lines dated within the last eight days; `--start`, `--end` and a moment with an offset answer as the scenarios say; `--days 0` during the day shows how much of today the embedding job has reached. Verify each is seen, and bring the time a run takes beside one without days to `design.md`'s first open question.
- [ ] 4.4 Bring `README.ru.md` in step, and archive this change.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
