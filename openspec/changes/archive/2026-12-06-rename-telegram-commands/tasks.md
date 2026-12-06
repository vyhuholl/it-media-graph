# Tasks

Tasks marked **(operator)** reach a server or the test environment, and are the operator's. The agent runs no collector and no CronJob, sends no request to Telegram or YouTube, and points nothing at the production database.

Rules for every task:

- Every group ends on a green `make validate` (hooks through `prek`). Group 2 is 29 moves in three tasks: a module and the imports that reach it change together, so the suite is green at the group's end, not between its tasks. Group 4 also ends on a green `make test-e2e`.
- No migration. Nothing in the database changes, and no revision is written or edited.
- Text is changed where it names a command, a module, a test, a CronJob or a variable that this change renames, never by a blind replace: `add`, `mark`, `channels`, `score` and `weekly` are also the names of YouTube's commands under `yt`, of database roles and of English sentences.
- Old names are not kept as aliases, compatibility shims or comments that explain where a name went.
- Fixtures stay synthetic. No value from the production database enters a file, an artifact or a commit.
- No test is removed, skipped or loosened to make the rename pass. The number of collected tests does not fall.

## 1. The command line

- [x] 1.1 `src/itgraph/cli.py`: `tg_app` is declared and added to `app` as `tg`, before `yt` is; the 19 Telegram commands take `@tg_app.command()` with their functions, signatures and bodies unchanged; the root's help and the comment above `yt_app` say what the help now shows (design.md, Decision 1). Verify: `uv run itgraph --help` lists the seven root commands and the two groups and nothing else; `uv run itgraph tg --help` lists the 19; `uv run itgraph add` and each of the other eighteen old root names is refused as no such command; `uv run itgraph -v tg channels --backfill --help` parses.
- [x] 1.2 The six strings that tell the operator what to run next name the new path: `itgraph tg derive` (`alerts/run.py`, `tg/resolve.py`), `itgraph tg metadata` (`affiliation/run.py`, `tg/backfill.py`, twice), `itgraph tg login` (`tg/client.py`), `itgraph tg watch` (`db/session_lease.py`). Verify: the tests that read each message back assert the new path, and a grep for a backticked root command over `src/` finds none outside the revisions.
- [x] 1.3 The tests' command invocations: about 160 gain `tg` (`tests/test_cli.py`, `tests/test_offer_cli.py`, `tests/test_rising_cli.py`); the ten YouTube invocations in `tests/test_cli.py` (`yt score`, `yt weekly`, `yt baselines`) move to their `test_yt_*` files. Verify: `make test` green, with the count of collected tests not lower than before.
- [x] 1.4 The documents that name a command: the root `README.md` and `README.ru.md`, `src/itgraph/README.md` and `README.ru.md`, `deploy/runbook.md`, the usage lines of `scripts/on-host.sh`. Verify: every documented `uv run itgraph …` and `scripts/on-host.sh …` line parses against the command's `--help`; a grep for the nineteen names in their root position over these files finds none.
- [x] 1.5 `make validate`. Verify: green, and the count of collected tests is the one to compare every later group against.

## 2. The modules

- [x] 2.1 The 21 file renames of design.md, Decision 2 with `git mv` — 15 in `db/`, 3 in `derive/`, 3 in `scoring/` — and every import that reaches them, in `src/`, `tests/` and `notebooks/`.
- [x] 2.2 `affiliation/` and `alerts/` move under `tg/`, `bot/review.py` becomes `bot/tg_review.py`, with every import that reaches them; `tg/__init__.py`'s docstring covers what the package then holds.
- [x] 2.3 The docstrings and comments that cite a moved module's old path, in `src/` and `tests/` (`bot/handlers.py`'s mention of `bot/review.py`, the test docstrings that name `db/followups.py`'s neighbours, and the others the sweep finds). Verify for 2.1–2.3: `make validate` green at the group's end, `mypy` resolving every import, and no file left under an old path.

## 3. The tests' names

- [x] 3.1 The 44 files of design.md, Decision 3 take `tg` after `test_`; `test_bot.py` and `test_bot_review.py` become `test_bot_tg.py` and `test_bot_tg_review.py`; each file is confirmed by what it imports and asserts, and one that exercises both platforms keeps its name. Verify: `make test` green with the same count; no file that imports Telegram's modules alone is left without `tg` in its name.
- [x] 3.2 The ten that change spelling and the seven of YouTube's that take their mark, with the three helpers (`fakes.py` → `tgfakes.py`, `people_cases.py` → `tg_people_cases.py`, `subtitles_seed.py` → `yt_subtitles_seed.py`) and every import of them; the docstrings that name a renamed file follow it. Verify: `make validate` green with the same count.

## 4. The role

- [x] 4.1 `deploy/ansible/itgraph/vars/main.yml`: the three CronJobs are named `itgraph-tg-baselines`, `itgraph-tg-weekly`, `itgraph-tg-offer`; every job's arguments name the new commands (`[tg, watch]`, `[tg, baselines]`, `[tg, score]`, `[tg, weekly]`, `[tg, offer]`, and `itgraph tg derive && itgraph tg alerts`); `itgraph-detect`'s containers are `tg-alerts`, `tg-score`, `reviews`; the three old names join `__itgraph_retired`; the comments that cite a command follow. Verify: `tests/test_deploy_role.py` asserts the names, the arguments, the containers and the retired list, and its assertions on the old ones are replaced in the same commit.
- [x] 4.2 The public variables of design.md, Decision 5, in `defaults/main.yml`, `meta/argument_specs.yml`, `vars/main.yml`, `tasks/`, and the synthetic `deploy/ansible/inputs/{a,b,e2e}.yml`. Verify: the role's tests pass on the synthetic inputs; `make ansible-lint` green.
- [x] 4.3 The internal facts, by the rule: what is Telegram's alone takes `tg`, what is YouTube's takes `yt`, the spelling `youtube` leaves; each remaining one is classified by what it reads. Verify: a grep for `__itgraph_youtube`, `__itgraph_.*_youtube\b` and the unmarked Telegram names over the role finds nothing but what the task writes down as shared.
- [x] 4.4 `tasks/inputs.yml` refuses the run when a retired variable name is defined, over a literal list, and its message names the old name and the new. Verify: a role test defines an old name in its inputs and reads the refusal and the two names back; the same inputs under the new name pass.
- [x] 4.5 What the role and the scripts say: `tasks/session_gate.yml`'s message names `itgraph tg login`; the pod `tasks/collector_spec.yml` starts runs `[tg, watch, --cycles, 1]`; the `Dockerfile`'s comment names `itgraph tg watch`; `deploy/runbook.md` names the three CronJobs, the two containers and the variables, and says that a rollback begins with deleting the three `itgraph-tg-*` CronJobs by hand; the READMEs' and `AGENTS.md`'s mentions of a renamed CronJob or variable follow (`itgraph_telegram_collection: false` among them). Verify: a grep for the old names over `deploy/`, `scripts/`, the READMEs and `AGENTS.md` finds nothing but the retired list and e2e's history.
- [x] 4.6 `deploy/ansible/e2e.sh`: the Jobs it starts come from `itgraph-tg-offer` and `itgraph-tg-weekly`, and the one built from the latter's template runs `tg weekly`; what it runs through `scripts/on-host.sh` is `tg channels`; `itgraph-detect`'s containers read `tg-alerts,tg-score,reviews`; a CronJob under each old name is applied before the role runs and is gone after it. Verify: `make test-e2e` green, with the old names reported gone.
- [x] 4.7 `make validate` and `make test-e2e`. Verify: both green, and the count of collected tests not lower than at 1.5.

## 5. Integration

- [x] 5.1 The sweep of design.md, Decision 8 over `src/`, `tests/`, `deploy/`, `scripts/`, `docs/`, the four READMEs, the runbook and `openspec/specs/`: a command in its root position, a moved module's path, an old test's name, an old CronJob, an old variable. Verify: its output is the exceptions the decision names — the archive, the applied revisions' docstrings, `docs/PLAN.md`, e2e's list of what an older role left — and nothing else.
- [x] 5.2 `openspec validate rename-telegram-commands --strict`, `make validate`, `make test-e2e`. Verify: all green; the six delta specs carry the sixteen blocks with a command's name changed and nothing else.

## 6. The server's repository

The list is design.md, Decision 6; the operator confirms it against the repository itself before committing.

- [x] 6.1 **(operator)** Committed to its `main`, not pushed: the monitoring role's texts — the alert about a seed waiting for its history's walk names `itgraph tg channels --backfill` and `itgraph tg resolve`; the annotations name `itgraph-tg-baselines` and `itgraph-tg-weekly`; the subtitles alert names `itgraph_yt_subtitles_daily_videos`; the role's README follows — and the verify role's two lists, its README and its test name `cronjob/itgraph-tg-baselines` and `cronjob/itgraph-tg-weekly`. No expression changes. Verify: the repository's own tests pass; its rules still pass their `promtool` tests.
- [x] 6.2 **(operator)** The inventories in that repository set the variables by their new names, as Decision 5's tables give them. Verify: the role's run in the test environment passes `tasks/inputs.yml`.

## 7. Operator steps

- [x] 7.1 **(operator)** The production inventory on the controller, by hand: every variable of Decision 5's tables that it sets. Verify: the role's run does not refuse on an old name.
- [x] 7.2 **(operator)** A release tag; the pin moved and deployed in the test environment, then in production. Verify in each: `kubectl -n itgraph get cronjob` shows `itgraph-tg-baselines`, `itgraph-tg-weekly` and `itgraph-tg-offer`, and none of `itgraph-baselines`, `itgraph-weekly`, `itgraph-offer`; `itgraph-detect`'s next run succeeds, read by `kubectl -n itgraph logs` on its Job's `tg-alerts`, `tg-score` and `reviews` containers; the next runs of `itgraph-tg-offer` and `itgraph-tg-weekly` succeed.
- [x] 7.3 **(operator)** The server's repository: pushed; its rules deployed in the test environment, then in production from the controller. Verify: the next alert's text, should one fire, names the new command; no rule changed its expression.
- [x] 7.4 **(operator)** `src/itgraph/README.ru.md` and the root `README.ru.md`: a read-through of the passages 1.4 changed.

## Not covered by the requirements

The operator's decisions: the commands and their groups (`tg derive` and `tg alerts` among them); the modules, the test files, the CronJobs and the role's variables in scope; the applied revisions left alone; the test files renamed; nothing done about `search` beside `yt search` or `apply-reviews` beside `yt review-apply`; no new rule in AGENTS.md.

This design's choices, for the operator to confirm or correct before apply:

1. The scheme of Decision 2 — `tg_` in a file's name, `tg/` for a package, class and function names unchanged — and the list of what stays because both platforms import it.
2. Decision 3 in full: the rule for test files, the first-cut list, the nine changes of spelling, and the six of YouTube's files that take their mark.
3. The CronJob names `itgraph-tg-*`, and the containers `tg-alerts` and `tg-score` of `itgraph-detect`.
4. The spelling `tg` and `yt` for the role's variables, public and internal — which renames variables that already carry a mark — and the renaming of YouTube's four spellings to one; Secrets, environment variables and metric series keeping their spelled names.
5. The refusal of an old variable name in `tasks/inputs.yml`.
6. The help texts of the root and of `tg`.
7. Left out, each as a change of its own or never: the Deployments `itgraph-watch` and `itgraph-proxy`; the fields of `Settings`; the names of OpenSpec capabilities; `docs/PLAN.md`'s one mention.

## Workflow follow-up

- Archive the change after the operator's steps 7.2 and 7.3, with the other repository's commit in.
- Verify the archived result: the six main specs name `itgraph tg …` and no root command.
