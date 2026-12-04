# Design

## Context

See proposal.md — Why. What shapes the approach:

- **The command line is one module.** `src/itgraph/cli.py` holds the root `app`, the `yt_app` sub-application with 28 commands and 26 commands on the root, 19 of them Telegram's. `yt_app` is the pattern already proven: about 180 test invocations go through it.
- **The commands are named far outside `cli.py`.** Six strings a command prints to say what to run next; docstrings across `src/`; the role's job arguments (`deploy/ansible/itgraph/vars/main.yml`) and two comments; the message the role refuses a missing session with; `scripts/on-host.sh`'s usage; the `Dockerfile`'s comment; 16 requirement blocks in six specs; four READMEs and the runbook.
- **Python's layout repeats the asymmetry.** YouTube's code is `yt/*`, `db/yt_*`, `derive/yt_*`, `scoring/yt_*`; Telegram's is `tg/*` for collection and, for everything derived from it, the unprefixed file in the same directory: `db/channels.py` beside `db/yt_channels.py`.
- **The role has three spellings and no mark.** CronJobs are short (`itgraph-yt-weekly`); Secrets, metric series and environment variables are spelled out (`itgraph-telegram`, `itgraph_telegram_last_poll_timestamp_seconds`, `TELEGRAM_SESSION`) and symmetric; the role's variables are mixed — `itgraph_telegram_collection`, `itgraph_youtube_api_key`, `itgraph_proxy_outbound_youtube`, `itgraph_subtitles_daily_videos`, nine `itgraph_yt_*_schedule` — and Telegram's are unmarked: `itgraph_weekly_schedule`, `itgraph_session_path`, `itgraph_quiet_from_hour`.
- **The role already deletes by name and tolerates a deleted schedule.** `tasks/deploy.yml` applies the schedules, then deletes every object in `__itgraph_retired` by name, and only then resumes; `tasks/resume.yml` treats a `NotFound` as nothing to put back.
- **Ansible does not fail on a variable nobody reads.** An inventory may set `itgraph_subtitles_daily_videos` under its old name for ever, and the role would hand the pass the default, `0`, which stops the reading.
- **No migration.** Nothing in the database is named here; `db/guard.py`'s scratch-database rule is not involved.

## Goals / Non-Goals

**Goals:**

- After the change, a name with no platform mark belongs to neither platform, in the command line, the modules, the test files, the CronJobs and the role's variables.
- Every rename is mechanical: `git mv`, an import, a decorator, a string. No behaviour changes, and the suite's collected count does not fall.
- The deploy that carries the change leaves no old CronJob beside a new one, and the role refuses an inventory that still speaks the old names.

**Non-Goals:**

- Splitting `cli.py`, or filing YouTube's four top-level modules (`yt_entries.py`, `yt_quota.py`, `yt_review.py`, `yt_schedule.py`) under `yt/`. Neither is an asymmetry between the platforms.
- A compatibility alias of any kind, or a deprecation period.
- Class and function names.

## Decisions

### Decision 1 — The commands: a `tg` sub-application, and the old names removed

`tg_app = typer.Typer(no_args_is_help=True, …)`, added to `app` as `tg` before `yt` is, so the root's help ends with the two groups in order. The 19 command functions keep their names, signatures and bodies; only the decorator changes, from `@app.command()` to `@tg_app.command()`. The root's callback, `_run` and `_report_halt` are untouched.

The root keeps `apply-reviews`, `backup`, `bot`, `comments`, `embed`, `metrics`, `search`. Each is read once against its body before the move: `apply-reviews` applies both platforms' decisions, `comments` takes a post's link or a video's, `embed` embeds both, the rest read what the database records for both.

- **No aliases.** AGENTS.md: a change that makes something unreachable removes it in the same commit. An alias would keep every old name alive in the help, the shell completion and the operator's notes, and the table rename kept no compatibility view either.
- **`--verbose` stays the root callback's option**, so it goes before the group: `itgraph -v tg backfill`, as `itgraph -v yt watch` does today. Giving each group its own copy would be a behaviour change, not a rename.
- **Texts that state the layout are corrected**: the root's help ("Collect and store the IT-media Telegram graph."), the comment above `yt_app` ("so `itgraph --help` keeps listing Telegram's commands"), and the docstrings that cite a command by its old path.

*Not covered by the requirements:* the help texts. Proposed: the root — "Collect and store the IT-media graph."; `tg` — "Telegram's session, inventory and poll loop.", beside `yt`'s "Inventory and review of YouTube channels, and the poll loop."

### Decision 2 — The modules: `tg_` in a file's name, `tg/` for a package; the names inside unchanged

A file that belongs to Telegram alone takes `tg_` in its file name, as its table does and as YouTube's files take `yt_`; a package that belongs to Telegram alone moves under `tg/`, where YouTube's twin sits under `yt/`. The directory a file lives in does not otherwise change, and no class, function or constant is renamed — as in the table rename, where "Python class names do not change".

| Now | After |
|---|---|
| `db/affiliation.py`, `db/alerts.py`, `db/backfill.py`, `db/baselines.py`, `db/channels.py`, `db/comments.py`, `db/edges.py`, `db/floods.py`, `db/metrics.py`, `db/offers.py`, `db/poll.py`, `db/raw.py`, `db/rising.py`, `db/session_lease.py`, `db/weekly.py` | the same names under `db/tg_` |
| `derive/edges.py`, `derive/offers.py`, `derive/rising.py` | `derive/tg_edges.py`, `derive/tg_offers.py`, `derive/tg_rising.py` |
| `scoring/refresh.py`, `scoring/run.py`, `scoring/weekly.py` | `scoring/tg_refresh.py`, `scoring/tg_run.py`, `scoring/tg_weekly.py` |
| `affiliation/detect.py`, `affiliation/run.py`, `affiliation/signals.py` | `tg/affiliation/detect.py`, `tg/affiliation/run.py`, `tg/affiliation/signals.py` |
| `alerts/cascade.py`, `alerts/run.py` | `tg/alerts/cascade.py`, `tg/alerts/run.py` |
| `bot/review.py` | `bot/tg_review.py` |

27 files in the table, and the two packages' `__init__.py` move with them: 29. `tg/__init__.py`'s docstring ("MTProto collection: fetch raw payloads and store them unchanged") is corrected, since the package then holds two passes over what was collected.

**What stays, because both platforms import it** — decided by the import graph, not by a file's subject:

- `scoring/curves.py`, `score.py`, `fit.py`, `counts.py`, `fold.py`, `weeks.py`: imported by `scoring/yt_refresh.py`, `yt_run.py`, `yt_weekly.py`, `db/yt_baselines.py`, `db/yt_alerts.py`.
- `derive/references.py` (by `derive/tg_youtube.py`, `usernames.py`), `derive/metrics.py` (by `derive/comments.py`, `tg/watch.py`), `derive/comments.py` (by `db/comments.py` and `db/yt_comments.py`).
- `db/models.py`, `db/views.py`, `db/summaries.py`, `db/session.py`, `db/embed.py`, `db/followups.py`, `db/backup.py`, `db/offsite.py`, `db/guard.py`; `schedule.py` (by `yt_schedule.py`, `bot/destinations.py`, `tg/watch.py`); `usernames.py` (by `yt_entries.py`); `config.py`; `cli.py`; `bot/app.py`, `handlers.py`, `render.py`, `queues.py`, `destinations.py`, `status.py`, `summary.py`; `embed/*`, `metrics/*`.

Alternatives:

- *Everything of Telegram's under `tg/`, by layer (`tg/db/channels.py`).* Two layouts for one layer, since YouTube's `yt_` files stay in `db/`; 15 files cross a package boundary; and `tg/` is the collection package.
- *Rename only where a `yt_` twin exists.* Leaves `db/poll.py`, `db/raw.py`, `db/floods.py`, `db/metrics.py`, `db/session_lease.py` unmarked — Telegram the default for exactly the files that have no twin.

*Not covered by the requirements:* the operator asked for the modules and chose to write no rule for them in AGENTS.md; the scheme above is this design's.

### Decision 3 — The tests follow the code they exercise

A test file that exercises one platform's code alone is `test_tg_<subject>.py` or `test_yt_<subject>.py`; one spelling a platform, so `test_telegram_weekly_*.py` and `test_second_wind_telegram.py` become `tg`, and `test_second_wind_youtube.py` and `test_bot_youtube.py` become `yt`, as their twins are. A file that exercises both — the bot, the follow-ups, the weekly lists' shared delivery, the role, the schema — keeps its name. A helper follows the files that import it: `fakes.py` (Telethon's stand-ins) becomes `tgfakes.py`, as `ytfakes.py` is; `people_cases.py` becomes `tg_people_cases.py`.

The first cut, from each file's docstring and imports, confirmed file by file at apply time; a file that turns out to exercise both keeps its name:

- **44 files take `tg` after `test_`:** `affiliation_{db,detect,family,signals}`, `alerts_db`, `awaiting_walk`, `auth`, `backfill`, `baselines`, `cascade`, `channels`, `cli`, `comments_db`, `comments_loop`, `db`, `derive`, `derive_metrics`, `dialogs`, `floods`, `full_channel`, `late_readings_scoring`, `manual`, `metadata`, `metrics_db`, `offer_cli`, `offer_delivery`, `offers_choose`, `offers_role`, `offers_schema`, `pacing`, `payload`, `people`, `people_derived`, `people_migration`, `poll`, `resolve`, `resolutions_role`, `rising_cli`, `rising_load`, `rising_rank`, `scoring_run`, `session_lease`, `walk_page`, `watch`.
- **Two follow the bot's shape, `test_bot_<platform>_<subject>`:** `test_bot.py` → `test_bot_tg.py`, `test_bot_review.py` → `test_bot_tg_review.py`.
- **Ten change spelling:** `test_telegram_weekly{,_db,_delivery,_render,_roles}.py` and `test_telegram_scoring_record.py` → `test_tg_…`; `test_second_wind_telegram.py` → `test_second_wind_tg.py`, `test_second_wind_youtube.py` → `test_second_wind_yt.py`, `test_second_wind_delivery_youtube.py` → `test_second_wind_yt_delivery.py`; `test_bot_youtube.py` → `test_bot_yt.py`.
- **Seven of YouTube's that lack the mark take it:** `test_subtitles_{role,schema,reread_migration,two_tracks_migration}.py`, `test_lookup_runs_role.py`, `test_refresh_runs_role.py`, `test_tg_youtube.py` → `test_yt_…`; the helper `subtitles_seed.py` → `yt_subtitles_seed.py`.

`test_cli.py` holds ten YouTube invocations beside its 144 Telegram ones (`yt score`, `yt weekly`, `yt baselines`): they move to their `test_yt_*` files in the same task as the rename, since a file named for Telegram's command line does not test YouTube's.

### Decision 4 — The CronJobs: `itgraph-tg-*`, and the old three deleted in the same run

`itgraph-baselines`, `itgraph-weekly` and `itgraph-offer` become `itgraph-tg-baselines`, `itgraph-tg-weekly` and `itgraph-tg-offer`; a job's arguments name the new commands (`[tg, weekly]`; `itgraph-detect`'s first container runs `itgraph tg derive && itgraph tg alerts`, its second `[tg, score]`). So do the pods the role starts by hand: the trials (`[tg, baselines]`, `[tg, weekly, --preview]`) and the one the session gate starts to prove the collector's route (`[tg, watch, --cycles, 1]`). The three old names join `__itgraph_retired`.

- **Why the old ones must go in the same run.** A CronJob's Jobs carry the image and arguments of the moment it was created or last applied: left alone, `itgraph-weekly` would keep running the previous release's `itgraph weekly` beside `itgraph-tg-weekly`, and the chat would get each Monday's list twice. The role's order already covers it: the schedules are applied, the retired names are deleted, and only then are the schedules resumed; `resume.yml` treats a deleted one as nothing to put back.
- **Why not leave the names.** They are the asymmetry: `itgraph-weekly` would run `itgraph tg weekly` beside `itgraph-yt-weekly` running `itgraph yt weekly`.
- **Why not spell both platforms out (`itgraph-youtube-*`).** Not an asymmetry, and it would touch five alert expressions in the server's repository for none.

*Not covered by the requirements:* the two Telegram containers of `itgraph-detect`, `alerts` and `score`, become `tg-alerts` and `tg-score`, beside `reviews`, which applies both platforms' decisions. They are named wherever the job is read (`kubectl logs … -c`), nowhere in a rule.

### Decision 5 — The role's variables: one spelling, `tg` and `yt`; and the role refuses an old name

| Now | After |
|---|---|
| `itgraph_telegram_api`, `itgraph_telegram_api_id`, `itgraph_telegram_api_hash`, `itgraph_telegram_collection`, `itgraph_telegram_alert_topic` | `itgraph_tg_api`, `itgraph_tg_api_id`, `itgraph_tg_api_hash`, `itgraph_tg_collection`, `itgraph_tg_alert_topic` |
| `itgraph_session_path`, `itgraph_alert_spike_z` | `itgraph_tg_session_path`, `itgraph_tg_alert_spike_z` |
| `itgraph_baselines_schedule`, `itgraph_weekly_schedule`, `itgraph_offer_schedule` | `itgraph_tg_baselines_schedule`, `itgraph_tg_weekly_schedule`, `itgraph_tg_offer_schedule` |
| `itgraph_proxy_outbound`, `itgraph_proxy_password` | `itgraph_tg_proxy_outbound`, `itgraph_tg_proxy_password` |
| `itgraph_youtube_api_key`, `itgraph_youtube_alert_topic_en`, `itgraph_youtube_alert_topic_ru`, `itgraph_youtube_alert_spike_z`, `itgraph_youtube_backfill_enabled` | `itgraph_yt_api_key`, `itgraph_yt_alert_topic_en`, `itgraph_yt_alert_topic_ru`, `itgraph_yt_alert_spike_z`, `itgraph_yt_backfill_enabled` |
| `itgraph_subtitles_daily_videos`, `itgraph_subtitles_run_videos`, `itgraph_subtitles_monthly_gigabytes`, `itgraph_subtitles_backfill_enabled` | `itgraph_yt_subtitles_daily_videos`, `itgraph_yt_subtitles_run_videos`, `itgraph_yt_subtitles_monthly_gigabytes`, `itgraph_yt_subtitles_backfill_enabled` |
| `itgraph_proxy_outbound_youtube`, `itgraph_proxy_password_youtube` | `itgraph_yt_proxy_outbound`, `itgraph_yt_proxy_password` |

Unchanged, belonging to neither platform: `itgraph_kubectl`, `itgraph_rollout_timeout`, `itgraph_restore_allowed`, the three B2 variables, `itgraph_backup_age_recipient`, `itgraph_db_name`, `itgraph_db_user`, `itgraph_timezone`, `itgraph_comments_backfill_enabled`, `itgraph_detect_schedule`, `itgraph_backup_schedule`, `itgraph_embed_schedule`, the nine `itgraph_yt_*_schedule` — and `itgraph_quiet_from_hour` and `itgraph_quiet_to_hour`: the window the role's own checks wait out, answered once for both platforms' trials.

The internal facts follow the same rule: what is Telegram's alone takes `tg`, what is YouTube's takes `yt`, what is spelled `youtube` loses the spelling. The clear ones: `__itgraph_proxy_host` → `__itgraph_tg_proxy_host`; `__itgraph_watch_{env,labels,log,spec,started}` → `__itgraph_tg_watch_…`; `__itgraph_session_{mount,volume}` → `__itgraph_tg_session_…`; `__itgraph_from_telegram` → `__itgraph_from_tg`; `__itgraph_may_reach_proxy` → `__itgraph_may_reach_tg`; the polls and the channel counts in `tasks/polls.yml` and `tasks/database_state.yml`; the Telegram trials beside the one already marked (`__itgraph_tg_weekly_trial` is there; `__itgraph_baseline_trial`, `__itgraph_runs_*`, `__itgraph_alert_report` and the alert's `__itgraph_trial_*` were not); and on YouTube's side `__itgraph_proxy_host_youtube` → `__itgraph_yt_proxy_host`, `__itgraph_subtitles_keys` → `__itgraph_yt_subtitles_keys`, `__itgraph_cronjobs_walk` → `__itgraph_yt_cronjobs_walk`, `__itgraph_cronjobs_youtube` → `__itgraph_yt_cronjobs`, `__itgraph_has_youtube` → `__itgraph_has_yt`, `__itgraph_{youtube,retired_youtube}_*` → `__itgraph_{yt,retired_yt}_*`, `__itgraph_weekly_trial` and `__itgraph_lists_*` → `__itgraph_yt_…` (they count `yt_weekly_lists`), `__itgraph_from_youtube{,_exit}` → `__itgraph_from_yt{,_exit}`, `__itgraph_may_reach_youtube` → `__itgraph_may_reach_yt`. The rest are classified at apply time by what each reads: a fact derived from a `tg` variable, or naming `itgraph-watch`, takes `tg`; what both platforms' trials share — the quiet window, the retries and the delay — stays.

- **Why `tg` and `yt`, not spelled out.** They are the rule's prefixes; the pair has to match, and YouTube's schedules are `itgraph_yt_*`; and the role's internal names already lean so (`__itgraph_tg_weekly_trial`, `__itgraph_yt_runs_before`). The cost is real: variables spelled out today are renamed too, and every inventory that sets them follows.
- **What keeps its spelled name, and why.** Secrets (`itgraph-telegram`, `itgraph-youtube`, `itgraph-youtube-exit`), environment variables (`TELEGRAM_SESSION`, `YOUTUBE_API_KEY`), metric series, the network labels `itgraph/telegram` and `itgraph/youtube`. Each is already symmetric, and each is an interface something else reads — the application's settings, the shared monitoring — so a rename buys no symmetry and costs a metric's history or a restart.
- **The refusal.** `tasks/inputs.yml` fails the run when any retired name is defined — `itgraph_subtitles_daily_videos is defined` and the others, one assertion over a literal list — and its message names the old one and the new. The rule that an inventory cannot break: what nothing reads, nothing checks, and the default would be silence. A guard fails closed. The test for it defines an old name in the harness's inputs and reads the failure back.
- **Alternative: leave the variables out of the change.** The operator's choice, and the reason this design exists: the asymmetry would outlive the rename that made it visible — `itgraph-tg-weekly` scheduled by `itgraph_weekly_schedule`.

*Not covered by the requirements:* the spelling, the renaming of variables that already carry a mark, and the refusal.

### Decision 6 — The server's repository: one commit, described by what it holds

This repository names no path of the other. What the change reaches there, as read on 2026-12-04:

- **The monitoring role's rules.**
  - The alert about a seed waiting more than a day for its history's walk: its description says `itgraph channels --backfill` and `itgraph resolve <tg_id>`; both take `tg`.
  - The annotations that name `itgraph-baselines` (the baselines alert's "which job", chosen by the `platform` label) and `itgraph-weekly` (the weekly list's computed and not delivered, and the comment above them): the three take `tg`.
  - The alert about the subtitles pass stopped: its description names `itgraph_subtitles_daily_videos`; it becomes `itgraph_yt_subtitles_daily_videos`.
  - The monitoring role's README, the row that names `itgraph-weekly` beside `itgraph-yt-weekly`.
  - No expression changes: the rules key on `itgraph-yt-*` and `deployment="itgraph-watch"`, which keep their names.
- **The verify role**: the two lists of workloads whose image it checks name `cronjob/itgraph-baselines` and `cronjob/itgraph-weekly`; both take `tg`. Its README, where it lists the pins. Its test, which holds the same lists.
- **The inventories**: every variable of Decision 5's tables that an inventory sets. In the repository's own: the test environment's and the production example's (`itgraph_telegram_collection`, `itgraph_telegram_api_id`, `itgraph_telegram_api_hash`, `itgraph_telegram_alert_topic`, `itgraph_proxy_outbound`, `itgraph_proxy_outbound_youtube`, `itgraph_youtube_api_key`, `itgraph_subtitles_daily_videos`) and the derived proxy passwords. The names of the vaulted values are the server's repository's own and may stay.
- **The production inventory on the controller**, which this repository never sees: the same variables, by hand, before the deploy — the role refuses the run until they are renamed.

*Not covered by the requirements:* this list is what a read of the server's repository found; the operator confirms it against the repository itself.

### Decision 7 — What is left as it is

- **The Deployments `itgraph-watch` and `itgraph-proxy`, their Services, PVCs and Secrets.** The session's volume hangs off `itgraph-watch`, and the session is the one asset a mistake cannot restore: renaming it is a rollout with the collector attached — the old Deployment stopped and deleted before the new one starts — and four alert expressions and a dashboard panel key on its name. A change of its own, or never.
- **Metric series, environment variables, the fields of `Settings`, the names of OpenSpec capabilities, network labels.** Symmetric already; each costs history, a restart or a rewritten archive.
- **Migration revisions already applied.** Their docstrings cite `itgraph resolve`, `itgraph derive`, `itgraph add`, `itgraph family`, `itgraph affiliates`; they are dated records, and the table rename left its seven older revisions as they were.

### Decision 8 — The sweep, and what it may leave

After the groups, one sweep over `src/`, `tests/`, `deploy/`, `scripts/`, `docs/`, the READMEs and the runbook for every old name: a command in its root position (`itgraph add`, never `itgraph tg add`), a moved module's path, an old test's name, an old CronJob, an old variable. What it may find, each on purpose and written down in the task:

- the archived changes under `openspec/changes/archive/`;
- the docstrings of the revisions in Decision 7;
- `docs/PLAN.md`, which the operator has set aside as not current;
- the six main specs, until the archive applies the deltas;
- the places whose subject is an old name itself: the retired list and the previous-path manifest e2e takes over from (`cronjob/itgraph-alerts`, `cronjob/itgraph-score`, and the three this change retires, suspended), the refusal list in `tasks/inputs.yml` and its test, the runbook's rollback note, and this change's artifacts;
- the lease's holder label (`itgraph watch`, `itgraph login` in a stored `application_name`), which is built from the name a pass takes the lease under, not from a command's path, and the README's sample of that message.

## Risks / Trade-offs

- [An inventory on the controller still sets an old name, and the role reads a default instead] → the refusal in Decision 5: the run fails and names the variable; nothing starts with a silent default.
- [A rollback to the previous release] → that release's role knows neither `itgraph-tg-*` nor the retirement of the old three: it recreates the old and leaves the new standing, and six jobs fire where three did. The runbook says: a rollback begins with deleting the three `itgraph-tg-*` CronJobs by hand.
- [An old CronJob fires once beside the new one] → the retired list is deleted before any schedule is resumed, and e2e asserts the three old names are gone after the deploy.
- [A module is left behind, or an import still names the old path] → the suite is green only when every import resolves: `mypy` and the tests both fail on a stale path.
- [A test is renamed for the wrong platform] → each file is confirmed at apply time by what it imports and asserts; one that exercises both keeps its name.
- [A string, a docstring or a document still tells the operator to run an old command] → the sweep of Decision 8, with its exceptions written down.
- [`scripts/on-host.sh` run from a checkout ahead of the release, or behind it] → the script passes its arguments to the image the cluster runs: `tg channels` fails on the old image and `channels` on the new. The tag, the test deploy and the production deploy belong to one sitting, as always.
- [The operator's notes, aliases and reflexes name the old commands] → the cost of removing the names, accepted with the decision; `itgraph --help` and `itgraph tg --help` are the reference.

## Migration Plan

No migration. The order of work, each group ending on a green `make validate` and none lowering the suite's collected count:

1. **The command line** — `tg_app`, the 19 decorators, the six strings, the root's help, the comment above `yt_app`, the test invocations.
2. **The modules** — the 29 moves and every import that reaches them, in one group: the suite is green at its end, not between its moves.
3. **The tests' names** — Decision 3, with the imports that name a moved helper.
4. **The role** — Decision 4 and Decision 5: the arguments, the names, the retired list, the variables and the refusal, with the role's tests, `scripts/on-host.sh`, the `Dockerfile`'s comment and `deploy/ansible/e2e.sh`; then `make test-e2e`.
5. **The documents and the sweep** — the four READMEs, the runbook, the docstrings across `src/`, and the sweep of Decision 8.
6. **Integration** — `openspec validate rename-telegram-commands --strict`, `make validate`, `make test-e2e`.

The deploy, the operator's:

1. The controller's inventory renamed by Decision 5's tables — before anything else, since the role refuses the run.
2. A release tag; the test environment first. There: `kubectl -n itgraph get cronjob` shows `itgraph-tg-baselines`, `itgraph-tg-weekly`, `itgraph-tg-offer` and neither of the old three; `itgraph-detect`'s next run succeeds; `itgraph-tg-offer`'s and `itgraph-tg-weekly`'s next runs succeed.
3. Production, with the same three reads.
4. The server's repository: its commit, then its own deployment of the rules — the annotations and the texts change, no expression does.
