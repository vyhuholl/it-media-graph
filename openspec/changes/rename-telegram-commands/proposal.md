# Proposal

## Why

Telegram came first, so in the command line it is the platform without a mark: `itgraph add`, `itgraph backfill` and `itgraph weekly` are Telegram's, and YouTube's sit under `itgraph yt`. The operator wrote the rule down first (AGENTS.md, `07a46ae`): a platform is a peer, never the unprefixed default — `tg` and `yt` for what belongs to one platform alone, no prefix for what belongs to neither. The tables already follow it (`rename-telegram-tables`). The same asymmetry repeats below the commands: in the names of Python modules (`db/channels.py` beside `db/yt_channels.py`), of test files (`test_cli.py` beside `test_yt_cli.py`), of CronJobs (`itgraph-weekly` beside `itgraph-yt-weekly`) and of the role's variables (`itgraph_weekly_schedule` beside `itgraph_yt_weekly_schedule`).

The operator decided on 2026-12-04 to remove all of it in one change, while each rename is still mechanical: a third platform, or an entity merged across the two, would multiply the confusion instead.

## What Changes

- **BREAKING — 19 Telegram commands move under `itgraph tg`:** `add`, `alerts`, `backfill`, `baselines`, `channels`, `derive`, `dump-dialogs`, `affiliates`, `family`, `login`, `mark`, `metadata`, `offer`, `resolve`, `rising`, `score`, `watch`, `watch-status`, `weekly`. The root keeps the seven commands that belong to neither platform alone — `apply-reviews`, `backup`, `bot`, `comments`, `embed`, `metrics`, `search` — and the two groups, `tg` and `yt`. The 28 commands under `yt` do not change. **The old names are removed, with no aliases.**
- **Python modules that belong to Telegram alone take `tg`, as YouTube's take `yt`:** 15 files in `db/` and 3 each in `derive/` and `scoring/` get a `tg_` prefix; the packages `affiliation/` and `alerts/` move under `tg/`, as YouTube's affiliation sits under `yt/`; `bot/review.py` becomes `bot/tg_review.py`. Class and function names do not change. What both platforms share keeps its name.
- **Test files follow the code they exercise:** a file that tests Telegram's code alone is `test_tg_<subject>.py`, as YouTube's are `test_yt_<subject>.py`; the two spellings already in use (`test_telegram_weekly_*.py`, `test_second_wind_telegram.py` and their `youtube` twins) become `tg` and `yt`. A file that tests both platforms keeps its name.
- **Three CronJobs are renamed:** `itgraph-baselines`, `itgraph-weekly` and `itgraph-offer` become `itgraph-tg-baselines`, `itgraph-tg-weekly` and `itgraph-tg-offer`, and every job's arguments name the new commands. The role deletes the three old CronJobs by name in the same run that creates the new ones. The two Telegram containers of `itgraph-detect` are named `tg-alerts` and `tg-score` beside `reviews`.
- **BREAKING for inventories — the role's variables carry one spelling, `tg` and `yt`:** the Telegram variables without a mark (`itgraph_session_path`, `itgraph_quiet_from_hour`, `itgraph_baselines_schedule`…) and the ones spelled out (`itgraph_telegram_api_id`…) become `itgraph_tg_*`; YouTube's four spellings (`itgraph_youtube_*`, `itgraph_proxy_outbound_youtube`, `itgraph_subtitles_*`, `itgraph_yt_*`) become `itgraph_yt_*`. The role's internal variables follow. **The role refuses to run while an old name is defined**, since Ansible does not: an inventory still setting `itgraph_subtitles_daily_videos` would silently hand the subtitles pass its default, zero.
- **Everything that names a command, a module, a job or a variable by text:** the six sentences a command prints to tell the operator what to run next, the docstrings across `src/`, the root help, the role's tasks and comments, `scripts/on-host.sh`'s usage, the `Dockerfile`'s comment, `deploy/ansible/e2e.sh`, the tests, the two READMEs in each language, the runbook.
- **The server's repository, in a commit of its own:** the alert texts that cite `itgraph channels --backfill` and `itgraph resolve`, the four annotations and the README that name the three CronJobs, the verify role's pins and their test, and the variables its inventories set.
- **No migration.** Nothing in the database changes.

**Not in this change** — each is the operator's to name as a change of its own, or to leave:

- The Deployments `itgraph-watch` and `itgraph-proxy`, their Services, PVCs and Secrets. The session's volume hangs off `itgraph-watch`: renaming it is a rollout with the collector attached, not a rename.
- The names of metric series (`itgraph_telegram_*`, `itgraph_youtube_*`): spelled out, and already symmetric.
- Environment variables and the fields of `Settings` (`alert_spike_z` beside `youtube_alert_spike_z`): the ConfigMap's checksum restarts every long-running workload, the collector included.
- The names of OpenSpec capabilities (`telegram-weekly-list` beside `youtube-weekly-list`): symmetric, and renaming them rewrites the archive.
- Class and function names, as in the table rename.
- The docstrings of migration revisions already applied. They are dated records; the table rename left them too.
- `search` beside `yt search`, and `apply-reviews` beside `yt review-apply`: the operator has read both and does not consider either a problem.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `channel-inventory`: four requirements name `itgraph dump-dialogs`, `itgraph mark`, `itgraph channels` and `itgraph add`.
- `forward-graph`: "Reference Resolution" names `itgraph resolve`.
- `message-backfill`: two requirements name `itgraph add` and `itgraph backfill`.
- `telegram-rising-candidates`: three requirements name `itgraph resolve`, `itgraph rising` and `itgraph add`.
- `telegram-rising-review`: four requirements name `itgraph mark`; one of them is named after it.
- `telegram-weekly-list`: two requirements name `itgraph weekly`.

In every one of them the change is the command's name and nothing else.

## Impact

- **Code:** `src/itgraph/cli.py` — a `tg` sub-application, 19 decorators, the root's help text; 27 module moves under `src/itgraph/` and the imports that reach them; six operator-facing strings; docstrings across `src/`.
- **Tests:** about 160 command invocations gain `tg`; about 45 test files and two helpers are renamed, and every import that names a moved module.
- **Deploy:** `deploy/ansible/itgraph/` — `vars/main.yml` (the job arguments, three CronJob names, two container names, the retired list, the variables), `defaults/main.yml`, `meta/argument_specs.yml`, `tasks/inputs.yml` (the refusal of old names) and the comments that cite commands; `deploy/ansible/inputs/`; `deploy/ansible/e2e.sh`; `scripts/on-host.sh`; `Dockerfile`.
- **For the operator:** every note, alias and reflex that names a Telegram command; the inventories on the controller, which the role refuses until their variables carry the new names; a rollback to the previous release, which does not know the three new CronJobs (design.md, Decision 4).
- **The server's repository:** one role's alert texts, another role's pins, their tests, the inventories' variables (design.md, Decision 6).
- **Untouched:** the database, both collectors' behaviour, the bot's behaviour, every workload's name but three CronJobs, every metric.
