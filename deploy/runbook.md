# Deployment

The Ansible role `deploy/ansible/itgraph` deploys and updates collection, the bot, and analytics in a k3s namespace. Everything specific to where it runs (host, namespace, addresses, secrets) comes as inputs from the infrastructure repository that owns the host. No addresses, inventory, or vault live here.

Everywhere below, substitute your own `HOST` and `YOU`: host access requires your own account with sudo.

## What runs where

| Object | What it is |
|---|---|
| `itgraph-postgres` | Postgres 16 running as uid 999, read-only root filesystem, data on volume `itgraph-database` |
| `itgraph-postgres-access` | second Service for the same database on a fixed address where the operator's SSH tunnel terminates |
| `itgraph-console` | ConfigMap holding a Job manifest for each `scripts/on-host.sh` mode — `plain`, `session`, `--backups`, where a YouTube key is configured `--subtitles`, and where a summaries key is `--summaries`; `embed` runs from its own CronJob. Operator commands run inside the namespace in the deployed image; each Job is deleted when done |
| `itgraph-watch` | collector, `Recreate`: two pollers on one session are forbidden |
| `itgraph-bot` | bot, also `Recreate`; not connected to the proxy and cannot be |
| `itgraph-proxy` | xray: single SOCKS input and single outbound. No `freedom` outbound and no routing fallback: an unreachable exit drops the connection rather than leaking the host IP |
| `itgraph-proxy-youtube` | only where a YouTube API key is configured: the subtitles pass's own xray, built like the one above from a config of its own, with its own password and label. No pod reaches both proxies |
| `itgraph-metrics` | serves series for shared monitoring on port 9090 from what is already in the database |
| `itgraph-detect` | every 15 minutes: `tg derive`, `tg alerts`, plus `tg score` and `apply-reviews` — the decisions pressed in the bot on rising cards and on possible-family cards, for both platforms |
| `itgraph-offer-families` | every 15 minutes at :09, :24, :39 and :54, seven minutes after `itgraph-detect`: each platform's affiliation detection on its defaults, and every pair awaiting review with a seed on a side raised for the bot as a card. Telegram's pairs need no key, so it runs in every environment; where a YouTube key is set, it buys payloads for the raised pairs' channels that have none in one call (making one external request), while test environments without a key ask nothing. Sessionless. Prints counts only |
| `itgraph-tg-baselines` | once a day |
| `itgraph-embed` | once a day at 04:00: embeds texts from both platforms into vectors for semantic search, a video's summary, and a video's subtitles as chunks. The model ships inside the image, so it downloads nothing and touches only the database — in every environment; the first run on a database backfills, an interrupted run resumes on the next run, and a missed run catches up the same day. The first runs after a release that adds subtitle chunks take hours, not minutes |
| `itgraph-backup` | every four hours: dump intervals decide what is due; a no-op run takes four seconds while a failed upload retries within hours |
| `itgraph-yt-watch`, `itgraph-yt-refresh`, `itgraph-yt-backfill` | only where a YouTube API key is configured |
| `itgraph-yt-lookup` | once a day at 06:00 after `yt refresh`, also only where a key is configured: resolves names referenced in Telegram seed posts and video descriptions — both queues, each within its daily request cap. Prints counts only |
| `itgraph-yt-score` | every 15 minutes, six minutes after `yt watch`: YouTube video scoring. Needs no API key, reads only the database, so it runs in every environment including test |
| `itgraph-yt-baselines` | once a day at 05:30 after `yt refresh`: YouTube baselines. Like scoring, keyless and runs in every environment |
| `itgraph-yt-weekly` | Mondays at 10:00: per-language weekly list for the bot. Keyless and runs in every environment; missed runs catch up for six days |
| `itgraph-tg-weekly` | Mondays at 10:00: Telegram weekly list for the bot. Sessionless and keyless, database-only, runs in every environment; missed runs catch up for six days |
| `itgraph-tg-offer` | daily at 11:00: selects rising Telegram channels for the bot to send as review cards. Sessionless and keyless, database-only, runs in every environment; missed runs catch up the same day. Prints counts only |
| `itgraph-yt-offer` | daily at 11:00 alongside `itgraph-tg-offer`: selects rising YouTube channels referenced by multiple families in the window for the bot to send as cards to YouTube alert topics. Ranks from stored data so it runs in every environment; where a YouTube key is set, fetches payloads for offered channels in one call so day-one cards carry titles (making one external request), while test environments without a key ask nothing. Sessionless; missed runs catch up the same day. Prints counts only |
| `itgraph-yt-subtitles` | hourly at :07, only where a YouTube key is configured: reads the subtitles that are due from YouTube's site, through `itgraph-proxy-youtube` and never the Data API's way. Reads nothing while the day's ceiling is 0, which is the default. Prints counts only |
| `itgraph-yt-channel-links` | once a night at 03:20, only where a YouTube key is configured: reads the pages of the channels with no reading yet — at most `itgraph_yt_channel_links_limit`, 50 — for the links they list, from YouTube's site through `itgraph-proxy-youtube` and never the Data API's way. A channel is read once. Prints counts only |
| `itgraph-yt-summaries` | hourly at :27, only where a summaries key is configured: sends a video's stored track, with its title and description, to the chat model the key's Secret names and stores the answer as the video's summary. Reaches the database and the internet from the host's own address, through neither proxy. Asks nothing while the daily ceiling or the monthly budget is 0, which is the default. Prints counts only |

Each workload receives only its own secrets. Egress is denied except for what the workload needs: for the collector, that is DNS, the database, and the proxy, and nothing else.

The namespace enforces the `restricted` pod security standard; all containers run with a read-only root filesystem.

## Release

A release is a `vX.Y.Z` tag on a commit from `master`. `release.yml` runs tests and role checks, waits for the image `image.yml` built for that commit, tags it with the version by digest without rebuilding, and publishes the role archive with `SHA256SUMS`. Nothing deploys automatically.

```bash
git push origin master
git tag vX.Y.Z && git push origin vX.Y.Z
```

A published release is immutable, so a bad release costs a version number.

A push or a tag that never got its run — an Actions outage takes both at once — is started by hand on the same ref. Both workflows take a manual run, and the ref is all they need:

```bash
gh workflow run image.yml --ref master   # or --ref vX.Y.Z, for the commit it points at
gh workflow run release.yml --ref vX.Y.Z
```

The image comes first: the release gives up on a tagged commit without one, after about ten minutes. A manual run takes the workflow file from that ref, so a tag made before the trigger existed cannot be started by hand.

Before tagging, run `make test-e2e`: the role on a throwaway k3d cluster with full restore verification and legacy-path migration. Requires Docker and k3d, takes about forty minutes, and sits outside `make validate`.

## Deploying

The operator deploys by running the infrastructure repository's main playbook at a pinned release: test environment first, then production, and only after passing test. The role:

1. validates inputs before changing anything;
2. takes a namespace lock: a second run waits while the one holding it is still going; a lock whose run has ended — interrupted, or having lost its host — is taken over at once, and so is one older than two hours, whatever holds it;
3. inspects database state. If channels exist while columns reference nonexistent types, or if state cannot be read, it halts without touching anything;
4. if the database pod changes, the schema lags behind, or the database owner password changed, stops writers: suspends CronJobs, waits for running jobs to end — for at most the first hour of the run — and scales down the collector and bot;
5. applies manifests, checks egress and each proxy's exit, brings up the database, migrates, starts workloads, and watches them settle for a minute;
6. last, applies the `restricted` label and writes the report.

The role never restores data, never writes a Telegram session, and never deletes volumes. Objects removed from templates are deleted by name.

**Rolling back to a release from before the Telegram commands took the `tg` group takes two steps by hand.** That release's role knows neither `itgraph-tg-baselines`, `itgraph-tg-weekly` and `itgraph-tg-offer`, nor the removal of `itgraph-baselines`, `itgraph-weekly` and `itgraph-offer`: run as it is, it recreates the old three and leaves the new three standing, and every list and selection is sent twice. Delete the new three first:

```bash
ssh YOU@HOST 'sudo k3s kubectl -n itgraph delete cronjob itgraph-tg-baselines itgraph-tg-weekly itgraph-tg-offer'
```

And the inventories give the role's variables their old names again for that one deploy — `itgraph_telegram_collection`, `itgraph_youtube_api_key` and the others that release requires: without them its validation refuses the run.

Preview what would change without changing anything: `--check --diff`.

## If a run does not finish

A run interrupted and started again needs nothing by hand. The lock names the run holding it — the playbook's own process, on the machine the playbook runs on — and the next run takes it over as soon as that process has ended, whatever the lock's age. Every schedule a run suspends it marks, `itgraph/suspended-by-run`, and the next run holding the lock puts back what it finds suspended and so marked, whether or not it stops writers itself: it says which it found, and its report ends with `put back: N`. A schedule suspended by hand carries no mark, and stays as it was found.

The role always puts back the CronJobs it suspended. The collector and bot remain stopped until the next run, which brings them back up: the role recognizes its own stop via the `itgraph/stopped-by-run` annotation.

What a release before this one left is cleared by hand: its lock names no run, and is waited for until it is two hours old; its schedules carry no mark, and are left as an operator's would be. The same goes for schedules a run of this release left, once a rollback has put the release before it in its place:

```bash
ssh YOU@HOST 'sudo k3s kubectl -n itgraph delete lease itgraph-deploy'
ssh YOU@HOST 'sudo k3s kubectl -n itgraph get cronjobs'
ssh YOU@HOST 'sudo k3s kubectl -n itgraph patch cronjob NAME --type=merge -p "{\"spec\": {\"suspend\": false}}"
```

If the collector was stopped manually (`scripts/on-host.sh --loop stop`), the role refuses to proceed and says so: finish your command and start it yourself first.

### A job the run cannot outwait

A run that stops writers waits for every running Job until it ends, by itself or at its deadline — the subtitles pass for up to 55 minutes — and never kills one. It never waits past the first hour of its lock: the lock lives two hours, and its second is for the rest of the run. To not wait the hour out, interrupt the run and start it again: the next run takes the lock over at once, and waits for the Job from its own hour. A Job still running then, or one still running past its deadline, stops the run, naming it and how to stop it by hand: nothing is stopped, and the schedules are back as they were. Read what the Job was doing, then wait for it or stop it, and run again:

```bash
ssh YOU@HOST 'sudo k3s kubectl -n itgraph get jobs'
ssh YOU@HOST 'sudo k3s kubectl -n itgraph delete job NAME'
```

A workload given a new template by this run that fails to come up is rolled back to its previous template. A workload that the run merely stopped and restarted is not rolled back: rolling back would send it to a template older than the one that had been running.

### The database did not come up

The run does not roll back the database: a StatefulSet undo leaves a stuck pod in place, and a human needs to read what is wrong first. The run fails and says so, the collector and bot remain stopped, and until the database responds, the next run stops at reading its state. Manually:

```bash
ssh YOU@HOST 'sudo k3s kubectl -n itgraph logs statefulset/itgraph-postgres --tail=50'
ssh YOU@HOST 'sudo k3s kubectl -n itgraph rollout undo statefulset/itgraph-postgres'
ssh YOU@HOST 'sudo k3s kubectl -n itgraph delete pod itgraph-postgres-0'
```

If the namespace already carries the `restricted` label and the previous template does not comply, the pod will be rejected: remove the label first. Data on the volume stays untouched. Once the database responds, re-run the role at the previous pinned release or a fixed one.

## Database over a tunnel

```bash
ssh -N -L 5433:FIXED_ADDRESS:5432 YOU@HOST
```

Then connect to `localhost:5433` like any database, e.g. from DBeaver. The database port is not exposed to the internet.

**Browse the database as `itgraph_reader`.** Its password is the role input `itgraph_reader_postgres_password`, supplied by the infrastructure repository; if empty, the role cannot log in. It reads all tables and can modify nothing. Connect as `itgraph` only when something genuinely needs changing: that is the database owner, and the same rules apply as everywhere — YouTube data never leaves `yt_raw_*`, and the raw layer is immutable.

A reader session starts with guardrails, each for its own reason:

| Guardrail | Why |
|---|---|
| read-only transactions | catches accidental writes and forbids creating temporary tables |
| `work_mem` 16 MB | on November 6, 2026 a read-only query exhausted pod memory, Postgres went through crash recovery, and the collector lost its session |
| 10-minute statement timeout | aborts a query left running on a laptop |
| 5-minute idle-in-transaction timeout | an open transaction holds a lock that a deploy migration waits on, piling every other query behind the migration |
| max 4 connections | prevents a pooled client from exhausting all database connections |

A session can override any setting (`SET …`) without changing permissions: writes still fail with `permission denied`. Do not override them without reason — they protect production from accidents, not from you.

What not to do even as the reader:

- Do not run recursive CTEs, full-table `jsonb_each`/`jsonb_array_elements` expansions, or large sorts and aggregations over large tables (`tg_raw_messages`, `tg_message_metrics`): even reads can OOM the database. Inspect payload shapes on a sample of `TABLESAMPLE BERNOULLI (2)` or smaller, and compute exact counts with `count(*) FILTER (…)` and `jsonb_path_exists` — those stream. Anything heavier belongs in collector quiet hours, 02:00–07:00 Moscow time.
- Do not take advisory locks by hand: the Telegram session lease and YouTube pass locks rely on them, and a stray lock halts the collector.
- An agent inspecting the database with you may print only aggregates from `yt_raw_*` — no titles, descriptions, handles, or links.

When a deploy changes or clears the reader password, it terminates all open reader sessions along with any in-flight query. Reconnect with the new password afterward.

## Manual commands

`scripts/on-host.sh` runs an `itgraph` command inside the namespace in the deployed image with stdin and stdout wired back here. The address comes from `ITGRAPH_SSH`:

```bash
export ITGRAPH_SSH=YOU@HOST
scripts/on-host.sh yt channels
scripts/on-host.sh yt add --from-file - --failures - < seeds.txt > failed.txt
```

Arguments arrive as typed, preserving spaces and quotes, and the exit code matches the command on the host. This is not an SSH tunnel to Postgres: with a tunnel, local code could outpace the host's schema and `DATABASE_URL` would alternate between the working database and local Postgres (`db/guard.py`).

Each command gets its own Job from the `itgraph-console` ConfigMap so two commands do not collide, and the Job is deleted once the command exits. If the connection drops, it finishes or times out on its own and disappears.

A long command is left to its Job instead, and the terminal is free — `embed` (built from its CronJob template with the memory and deadline it needs), a `--resume` of the subtitles pass, or any other command with `--detach` after the variant flag:

```bash
scripts/on-host.sh embed
scripts/on-host.sh --subtitles yt subtitles --resume
scripts/on-host.sh --summaries --detach yt summarize --limit 200
scripts/on-host.sh --detach yt backfill
```

The script returns once the Job has run for twenty seconds without failing, printing what it has said so far, its name, and the commands to follow its logs, read its status, and remove it (or immediately if the Job already ended; failure within those seconds exits 1). Logs stay for a day (until deleted manually for `embed`), merged into one stream, and detached commands read no stdin (`-` alone is refused).

Variant flags wire the credentials and route each workload needs:

- `--session`: mounts the session, Telegram credentials, and collector proxy route, with no direct internet access. Commands needing the session (`resolve`, `backfill`, `metadata`) refuse to run while the collector holds the lease; stop the loop and wait for pod termination first:
  ```bash
  scripts/on-host.sh --loop stop
  scripts/on-host.sh --session tg resolve
  scripts/on-host.sh --loop start
  ```
- `--backups`: mounts the `itgraph-backups` volume.
- `--subtitles`: uses the subtitles proxy route and database, with no Telegram credential; exists only where a YouTube key is configured (e.g., `scripts/on-host.sh --subtitles yt subtitles --limit 3`, or `yt channel-links --limit 3`; reading stored rows like `yt subtitles <id>` or `yt channel-links <channel id>` needs no variant).
- `--summaries`: reaches the summaries provider and database with the provider's key and no Telegram credential; exists only where a summaries key is configured (e.g., `scripts/on-host.sh --summaries yt summarize --limit 3` or `--resume`; reading stored summaries needs no variant).

Jobs live at most four hours: a command that exceeds it is terminated. `backfill` resumes from where it left off when run again.

## Telegram session

**The session is full account access.** No duplicate copy may exist, and it never enters a test environment: the same account used from another address to get around a limit is what escalates it to a ban, while the session lease lives in the database and cannot see across environments.

The role only checks the session: a pod with a read-only volume mount that does not read the file's contents. If the session is missing, the role stops and refuses to start the collector.

Moving the session to another host can only be done manually, and only after stopping the collector where it leaves:

1. `scripts/on-host.sh --loop stop` on the old host.
2. Copy `itgraph.session` from the `itgraph-session` volume to the same place on the new host, owner 3000:3000, mode 0600.
3. Compare `sha256sum` on both sides.
4. Delete all intermediate copies.
5. Run the role on the new host.

**Do not create a new session with `itgraph tg login`.** A fresh session has an empty entity cache: every seed would be skipped for lack of a cached peer, and rebuilding the cache through `resolve` at a couple hundred names per day means three days of halted collection.

## Alert chats

The bot posts into one forum chat across three topics: the Telegram topic — everything that previously went to a separate Telegram chat — and two YouTube topics by channel language: English and Russian. YouTube channels with language `other` receive no alerts.

Setting up the chat:

1. Create a supergroup, enable topics in it, and create three topics: "Telegram", one for English channels, and one for Russian channels. The existing YouTube forum becomes the single chat; a separate Telegram chat is no longer needed.
2. Add the bot as an ordinary member. Do not make it an admin: it has no reason to create, close, or delete topics, and a leaked token would otherwise grant all of those.
3. Send any message in each topic and copy its link: `https://t.me/c/<id>/<topic>/<message>`. Chat ID is `-100<id>`; topic ID is the second number.
4. Pass four inputs to the role: `itgraph_alert_chat_id`, `itgraph_tg_alert_topic`, `itgraph_yt_alert_topic_en`, `itgraph_yt_alert_topic_ru`. The chat and all three topics must be set together and non-zero, or the role refuses to run. Values live only in the inventory on the controller.

Every night at the start of quiet hours (02:00), the bot closes each topic's day with a summary: all alerts delivered directly to that topic over the past day, one entry per alert, ordered by publication time. Empty days pass silently; the summary does not count against the daily cap and does not wait for quiet hours to end.

At startup, the bot queries Telegram for the chat. If it cannot resolve the chat or the chat is not a forum, the bot refuses to start and logs the setting name. Topic existence cannot be checked that way: an alert to a deleted or closed topic fails on send, accumulates attempts, and fires `ItgraphAlertsFailing` with `platform="youtube"`. It never falls back to another topic or General. Fix the topic input and run the role — only the bot updates.

`/status` replies in whichever topic it was asked, and a single answer covers both platforms.

The test environment has its own bot and three-topic chat: restore verifies delivery to each.

## Test environment

`itgraph_tg_collection: false`. The collector is at zero replicas, there is no YouTube key and no off-site backups, and the role refuses to run if given any of them; the sole egress is a `blackhole` proxy that closes every connection. In place of the collector, the role runs one pod with the collector's spec: it must acquire the session lease, log its proxy route, and exit non-zero, all of which is verified. Real MTProto, the session, and the entity cache are not exercised here; production is their first real check.

## Restore

One command, in the test environment, from the infrastructure repository: the latest full dump from `weekly/` or its copy from B2. Pre-migration dumps (`premigration/`) stay on the host and are excluded from rehearsal: rehearsal proves that the weekly tier — the one surviving host loss — comes up cleanly. The role's `restore` entry point starts with the same input checks as deploy, and refuses to run where collection is active or without `itgraph_restore_allowed`.

It stops the bot and schedules, loads the dump, verifies every table's row count against the dump, migrates, neutralises the copy, reads the result back across real rows, brings up the bot, and exercises real writes: a fresh baseline run, a fresh dump, a synthetic alert through the test bot to its chat's Telegram topic, and one synthetic alert about a synthetic video to each YouTube topic. Synthetic videos are deleted at the end along with their alerts. During quiet hours alert delivery cannot be proven, and the report says so. The same happens if quiet hours begin before delivery waiting finishes (up to five minutes each): at 01:55 the probe does not start or raise anything, and the report states when the bot goes quiet. Post-deploy collector poll verification behaves the same way. Quiet hours follow the code's logic: spanning midnight if start > end, and disabled if start == end.

A schema migration run before neutralisation strips people from payloads: dumps taken before that migration still contain them. Neutralisation (`files/neutralise.sql`) removes traces of the operator's subscriptions and notes and closes anything actionable. Verification afterward scans all payloads for people by type. If a dump taken after that migration still holds someone, restore fails: the collector missed a new shape, meaning that person exists in production too. If failure occurs before neutralisation finishes, the database is wiped so nothing remains. A run killed outright skips cleanup: in that case rerun restore to completion.

**What remains:** old values can persist in WAL segments on the test VM until overwritten. Only the same two operators who already have production access can reach them.

YouTube data is included in the copy: full dumps contain every YouTube table. Neutralisation closes unsent YouTube alerts just like Telegram ones, as well as unsent weekly lists on both platforms and their second-wind entries. Unsent rising-channel cards on both platforms are closed too, as are the possible families' cards — on either platform and across the platforms, a pair's and the candidate's under it — with the ids of the messages that carried them cleared, while decisions clicked in production and not yet applied are marked unapplied so they apply in production rather than in the copy. A daily summary marker caught unsent by the dump is closed as sent: production would have closed its own day while the copy stays quiet. Previews of both weekly lists on the copy must print the second-wind section, or restore fails.

### Over production, manually

Only once it is already clear what was lost. The dump streams from a short-lived Job mounting `itgraph-backups` directly into the Postgres pod, leaving no files on the host. Stop all writers first, inspect whichever dump is newer between `weekly/full-LATEST.dump` and `premigration/premigration-LATEST.dump` (after a failed migration, specifically `premigration/` — `weekly/` may be up to a week older), stream it, then bring everything back up and run the role:

```bash
scripts/on-host.sh --loop stop
ssh YOU@HOST 'sudo k3s kubectl -n itgraph scale deploy/itgraph-bot --replicas=0'
ssh YOU@HOST 'for job in $(sudo k3s kubectl -n itgraph get cronjobs -o name); do sudo k3s kubectl -n itgraph patch "$job" --type=merge -p "{\"spec\": {\"suspend\": true}}"; done'

job=$(ssh YOU@HOST "sudo k3s kubectl -n itgraph get configmap itgraph-console -o 'jsonpath={.data.backups\.json}' | sudo k3s kubectl -n itgraph create -f - -o name")
ssh YOU@HOST "sudo k3s kubectl -n itgraph wait --for=condition=Ready pod -l batch.kubernetes.io/job-name=${job#*/} --timeout=180s"
ssh YOU@HOST "sudo k3s kubectl -n itgraph exec $job -c itgraph -- ls -l /backups/weekly/full-LATEST.dump /backups/premigration/premigration-LATEST.dump"
dump=/backups/premigration/premigration-LATEST.dump   # or /backups/weekly/full-LATEST.dump if newer
ssh -T YOU@HOST "sudo k3s kubectl -n itgraph exec $job -c itgraph -- cat $dump | sudo k3s kubectl -n itgraph exec -i statefulset/itgraph-postgres -c postgres -- bash -euo pipefail -c 'rc=0; pg_restore -U itgraph -d itgraph --no-owner --clean --if-exists || rc=\$?; cat >/dev/null; exit \$rc'"
ssh YOU@HOST "sudo k3s kubectl -n itgraph delete $job"

ssh YOU@HOST 'for job in $(sudo k3s kubectl -n itgraph get cronjobs -o name); do sudo k3s kubectl -n itgraph patch "$job" --type=merge -p "{\"spec\": {\"suspend\": false}}"; done'
scripts/on-host.sh --loop start
```

`cat >/dev/null` after `pg_restore` drains trailing pipe bytes so `kubectl exec` does not hang once `pg_restore` exits. Then run the role: it verifies database consistency, migrates if the dump predates the code, starts the bot, and verifies everything settles. Each `LATEST` symlink tracks the newest **verified** dump in its tier.

If restoring a dump older than the Telegram table rename (`e4df494b6fc4`), `--clean` will leave old table names beside `tg_*`; restore into an empty database instead (`dropdb --force itgraph; createdb -O itgraph itgraph; rc=0; pg_restore --exit-on-error --no-owner -d itgraph || rc=\$?; cat >/dev/null; exit \$rc`), then run the role to migrate across the rename.

## Subtitles

The subtitles pass (`src/itgraph/README.md`, "Subtitles") reads a video's caption tracks from YouTube's site — an English track where YouTube has one, and for a Russian video the Russian original beside it, and no translation — where nothing paces it but itself, so the first days are the operator's. AGENTS.md's Architecture invariants hold the rules.

**What the role takes**, beyond the usual:

| input | what | where |
|---|---|---|
| `itgraph_yt_proxy_outbound` | the second proxy's one outbound, a config of its own, and none of the collector's; `protocol: blackhole` exactly where the environment does not collect | vault, `no_log` |
| `itgraph_yt_proxy_password` | the SOCKS password of the second proxy's input; 20 or more letters and digits | vault, `no_log` |
| `itgraph_yt_subtitles_daily_videos` | videos a day the pass may ask for, whatever came of them; **0 by default, and nothing is read at 0** | inventory |
| `itgraph_yt_subtitles_run_videos` | videos one run may read; 150 | inventory |
| `itgraph_yt_subtitles_monthly_gigabytes` | what the pass may transfer in thirty days; 250 | inventory |
| `itgraph_yt_subtitles_backfill_enabled` | videos past the poll loop's horizon are read too; off | inventory |

A test environment has no key: there the second proxy, its Secrets and the job are not rendered, and `itgraph_yt_proxy_outbound` is `blackhole` as the first is. The role refuses anything else before changing anything.

**The first days.**

1. Deploy, test first, then production, with the ceiling at 0. The run checks the second proxy's exit as it checks the first's — the address seen through it must differ from the host's own — and the job then records complete empty runs hourly. Its report should name no restart of the collector or its proxy.
2. Read what a video costs, by hand, before the schedule is trusted: `scripts/on-host.sh --subtitles yt subtitles --limit 3`. The line it prints carries the requests and the bytes of the three. Then what was stored: `scripts/on-host.sh yt subtitles <video id>` — of a Russian video YouTube dubbed, two tracks, the English one first, the dub's captions; of one it did not, the Russian track alone, and no translation is asked for. A video whose listing names a track in English or Russian, or an English dub, and that shows no row is read here, its reading's and the run's error, before anything else is asked. If a bot check halted it, `scripts/on-host.sh --subtitles yt subtitles --resume` is the only way on.
3. Set `itgraph_yt_subtitles_daily_videos` in the inventory — 500 for the first days — and deploy. Nothing restarts: a Job reads the settings each time it starts. Read through the tunnel: refusals and failures in `yt_subtitle_reads`, bytes a video and requests a run in `yt_subtitle_runs`, the size on disk of `yt_raw_subtitles`.
4. Raise the ceiling — 3,000 is what a day of twenty-four runs of 150 can carry, and about 23 days for the 67,000 videos in stock — and switch the backfill on, `itgraph_yt_subtitles_backfill_enabled: true`. The videos the poll loop still tracks are read before the backfill's, whatever their lengths, so a new video keeps its first age while the backfill runs; of the backfill's, the short videos come last — read their yield before proposing to skip them.

**If collection is halted** — `itgraph_youtube_subtitles_halted` is 1 — the pass stopped on one of two things, and the newest row of `yt_subtitle_runs` says which, when and — its error beginning with the video's id — on which video; an error beginning with «channel links: » is a halt the reader of channel links met, and names the channels. Either YouTube answered with its bot check, a 429 or a 403: check the exit's standing before resuming, and change the second proxy's config rather than the collector's if it must be changed. Or videos in a row were refused, each of another channel — what YouTube refuses whatever the channel is the route or the page that has changed, where a channel's own videos it refuses by content: the error names the videos, `yt_subtitle_reads` keeps YouTube's reason for each, and three members-only videos from three channels need nothing but a resume. Both are there so that nothing is asked again until someone has read it: `scripts/on-host.sh --subtitles yt subtitles --resume`. `itgraph_yt_subtitles_daily_videos: 0` stops all reading without a release.

**A video that keeps failing** by the route — a connection, a timeout, a track that cannot be read — ends run after run and is never marked: the run's error begins with the video's id, and `scripts/on-host.sh --subtitles yt subtitles --skip <id>` records it as unplayable by hand, so that no later run asks for it. A video the pass cannot choose a track for is another matter: of its several generated tracks nothing names the video's own, and its channel's language is neither English nor Russian, or no track is in it. The first run to meet it ends `failed`, naming the video and the languages; from the second the video is shelved — the failure is counted, the run's line names it and the run reads on, recorded `complete` — and it is asked again only by the first run 28 days after its last attempt. Such videos are the rows of `yt_subtitle_reads` whose `verdict_failures` is two or more; nothing is marked by either kind of failure, and a skip is the operator's.

**A bump of `yt-dlp`.** The pass counts what it transfers through a private attribute of the engine and classifies what the engine raises; the lock file pins the version, and a bump is checked by hand before the schedule is trusted again: deploy with the ceiling at 0, run `--limit 3`, and read the requests and the bytes of a video against the last ones.

**The infrastructure repository** needs, for this change: the two vaulted inputs; the production inventory's `itgraph_yt_subtitles_daily_videos: 0` at first; the pin at the tag; and for the shared monitoring a panel of `itgraph_youtube_subtitles_last_run_timestamp_seconds` by outcome, with two rules — `itgraph_youtube_subtitles_halted == 1` for five minutes, and `time() - itgraph_youtube_subtitles_last_run_timestamp_seconds{outcome="complete"} > 3 * 3600` scoped to the environment where the job is scheduled (in a test environment the series is 0, as every YouTube series is).

### Channel links

The links a channel lists on its page are read from YouTube's site through the same exit as the subtitles: by the job `itgraph-yt-channel-links` once a night where a YouTube key is configured, and by hand — `scripts/on-host.sh --subtitles yt channel-links --limit N`. The reader needs no key and books no unit, and its readings are in the month's budget of the pass. Its inputs are two: `itgraph_yt_channel_links_schedule` (`20 3 * * *`) and `itgraph_yt_channel_links_limit` (`50`), the most channels a run reads.

1. Three first, by hand: `--limit 3`. The line it prints names no channel. Then `scripts/on-host.sh --subtitles yt channel-links <channel id>` for one of the three, compared with the channel's page by eye. The print reads the database alone, and runs in the variant that holds no key.
2. Then the stock, by hand: `--limit 50` a run, each line read. `known` is how many of the channels read name a Telegram channel the inventory holds, and `new` how many of those the channel's own description does not name. From then on the job reads each night's arrivals; a run missed while the host was off starts when it is back, the same day.
3. A halt the reader met is the pass's: `itgraph_youtube_subtitles_halted` is 1, the newest row of `yt_subtitle_runs` begins with «channel links: » and says why, and `scripts/on-host.sh --subtitles yt subtitles --resume` ends it once someone has read it.

A page that is not the channel's ends the run `failed`, naming the channel, which stays due: read that channel's page by eye before anything else is asked. The third run ended so on one channel shelves it — no run asks for it again, every line counts it under `shelved`, and the print by id says after how many failed runs and what the last one said. To have the channel read again, delete its row as the owner:

```bash
ssh YOU@HOST "sudo k3s kubectl -n itgraph exec -i statefulset/itgraph-postgres -c postgres -- psql -U itgraph -d itgraph -c \"DELETE FROM yt_channel_link_failures WHERE channel_id = 'CHANNEL_ID'\""
```

A channel that is gone is stored with YouTube's reason and is not asked for again.

**The names the links park.** Nothing more is done for a link to lead to a card: within fifteen minutes of a reading the derivation parks every `t.me` link of a YouTube channel in scope that names a username the Telegram inventory does not hold, and a card follows each name resolved — the channel's record as a candidate under `youtube_link`, and its pair with the YouTube channel that linked it. The poll loop resolves ten names a day, twenty minutes apart, ahead of the rising head. The stock is faster by hand, once; the linked names are taken before any mentioned one:

```bash
scripts/on-host.sh --loop stop
scripts/on-host.sh --session tg resolve --limit N
scripts/on-host.sh --loop start
```

How many wait — `N`:

```sql
SELECT count(*) FROM tg_pending_mentions
WHERE attempts = 0 AND username IN (SELECT username FROM tg_pending_link_sources);
```

**Rolling back to a release from before the names were followed** takes one step by hand. That release cannot read a channel recorded under `youtube_link`; before its tag is deployed, put those records under `mention`, as the revision's own downgrade does:

```bash
ssh YOU@HOST "sudo k3s kubectl -n itgraph exec -i statefulset/itgraph-postgres -c postgres -- psql -U itgraph -d itgraph -c \"UPDATE tg_channels SET discovered_via = 'mention' WHERE discovered_via = 'youtube_link'\""
```

## Summaries

The summaries pass (`src/itgraph/README.md`, "Summaries") sends a video's title, its description and the lines of its stored track to a chat model over an OpenAI-compatible API, and stores the answer — a few connected sentences in the track's language — as the video's summary, for the search. **It is the first workload to send what was collected to a party other than Telegram and YouTube**: public titles, descriptions and transcripts, over TLS from the host's own address and through neither proxy. Nothing a person wrote into the database is read for a request. The provider is inputs, so another one is a change of inputs and not of code.

**What the role takes**, beyond the usual:

| input | what | where |
|---|---|---|
| `itgraph_yt_summaries_api_key` | the provider's key; **empty means no summaries job, no Secret of its own and no console variant** | vault, `no_log` |
| `itgraph_yt_summaries_base_url` | the provider's address, over `https://` and with no query; Z.AI's by default | vault |
| `itgraph_yt_summaries_model` | the model, as the provider names it; `glm-4.7-flash` by default | vault |
| `itgraph_yt_summaries_request_extra` | a JSON object added to every request's body; `{"thinking": {"type": "disabled"}}` by default, which turns the default provider's thinking off | vault |
| `itgraph_yt_summaries_daily_videos` | videos a day the pass may ask for, whatever came of them; **0 by default, and nothing is asked at 0** | inventory |
| `itgraph_yt_summaries_run_videos` | videos one run may ask for; 150 | inventory |
| `itgraph_yt_summaries_run_minutes` | minutes a scheduled run may ask for videos from its start; 40. The video in hand is finished and the run records itself complete; its Job ends fifteen minutes later. A run by hand is not bounded by it | inventory |
| `itgraph_yt_summaries_monthly_tokens` | what the pass may spend in thirty days, in input and output tokens; **0 by default, and nothing is asked at 0** | inventory |
| `itgraph_yt_summaries_backfill_enabled` | videos past the poll loop's horizon are summarized too; off | inventory |

The provider's four are the Secret `itgraph-yt-summaries`, read by the summaries job alone and by no other pod; the ceilings are in the ConfigMap and restart nothing, as the subtitles' do. A test environment has no key: there the job and the Secret are not rendered, and the role refuses a key where nothing is collected — which is also what keeps a restored copy from the provider. Every inventory defines the key, empty or not: the input has no default on purpose, so that one missing in production fails the run instead of leaving the pass silently out.

**The first days.**

1. Deploy, test first, then production, with both ceilings at 0 and the backfill off. The job then records complete empty runs hourly, each line ending `the day's ceiling is spent; the month's budget is spent`. Its report should name no restart of any long-running workload.
2. **The pilot**, by hand under the ceilings as they are — a run with `--limit` is bounded by its limit alone: `scripts/on-host.sh --summaries yt summarize --limit 3`. The line it prints carries the videos summarized, the requests and the tokens. Then what was stored: `scripts/on-host.sh yt summarize <video id>` — the summary with the track it was made from, the model and its tokens. The three say what the first requests are for: whether the model's id is right as the provider spells it, whether the provider takes the switch in the extra body (an unknown parameter is a 400 on every request), and whether the answer is prose in the track's language of a sensible length. A wrong id or switch is the run's error, naming the videos, and the three stay refused until `--retry` brings them back.
3. About 200 across the lengths and both languages: `scripts/on-host.sh --summaries --detach yt summarize --limit 200`, followed as the script prints. Read through the tunnel — lengths and languages of the summaries in `yt_video_summaries`, refusals and their reasons in `yt_summary_reads`, the tokens a video and the length of a run in `yt_summary_runs`. Where the pilot says so, the instruction is corrected in a release, and the refused videos are brought back with `--retry`.
4. Set `itgraph_yt_summaries_daily_videos` in the inventory — and the budget, `itgraph_yt_summaries_monthly_tokens`, which is 0 like the ceiling: the stock is about 380 million tokens and the fresh videos about a million a day — and deploy. At 2,400 videos a day the stock of about 67,000 takes about 28 days. The ceiling is not what bounds a day, though: the provider answers one request at a time, 28 to 164 seconds a video on the pass's first day, so an hour holds 15 to 85 videos. A scheduled run ends by its minutes — its line ends `complete; the run's minutes are spent` — and a run by hand needs a `--limit` sized to the pace: `--limit 200` is an hour and a half at the fastest measured. Nothing restarts: a Job reads the settings each time it starts. After some days of clean runs, switch the backfill on, `itgraph_yt_summaries_backfill_enabled: true`.

**If the pass is waiting** — the newest row of `yt_summary_runs` is `rate_limited`, with its `wait_until` ahead — the provider answered a 429, and the schedule asks again by itself once the moment passes. Three answers end a run: a 429 of a code that names a limit; a `Retry-After` later than the retries' three and a half minutes; and the third video in a row whose overload — the code `1305` — outlasted its nine askings-again, twenty seconds apart. One video whose overload outlasts them does not end a run: it stays due, and the run reads on to the next. The row's error names the code that ended it — and the three videos, where three did — beside the provider's message with the key replaced by `[key]` had the provider echoed it. A cap that comes back every day at the same count is the free tier's limit: bring the day's ceiling down to it. A run ended on three overloads in a row is not that cap, and lowering the ceiling does nothing for it: it waited the half-hour for what may have been a moment. How many such rows the first days hold says whether nine retries and three in a row are enough; the count and the pause are two settings of the image, and the row's size a constant of the pass.

**If the pass is halted** — `itgraph_youtube_summaries_halted` is 1 — a 401, a 403 or one of the halting codes ended a run — `1113`, no balance; `1309`, a coding plan expired; `1311`, a plan without the model; `1313`, an account flagged; `1314`, an enterprise package expired; `1315`, a key for enterprise coding alone — and the newest row of `yt_summary_runs` says which, when and — its error beginning with the video's id and naming the code — on which video. Nothing is asked again until someone has read it: a key the provider no longer accepts is replaced in the vault and deployed, and an account flagged or out of balance is settled with the provider. Then, and only then, `scripts/on-host.sh --summaries yt summarize --resume`. `itgraph_yt_summaries_daily_videos: 0` stops all asking without a release.

**A run that fails on refusals** — three in a row — is the pass's own fault, in its request or in what it accepts: its error names the three, and each keeps the provider's reason in `yt_summary_reads`. Correct what the pilot's reading says is wrong — the model, the switch, a release — and bring the three back, one command a video: `scripts/on-host.sh --summaries yt summarize --retry <id>`. **A video refused on its own** — a 400 on that request alone, a track past 600,000 characters, a track with nothing said in it — is left refused: it stays findable by its title and its chunks.

**The infrastructure repository** needs, for this change: the provider's key and settings in the vault — the key is created at the provider's console as a *Standard* key, which spends no coding plan's quota; in the production inventory `itgraph_yt_summaries_daily_videos: 0` and `itgraph_yt_summaries_monthly_tokens: 0` at first, and in the test inventory's the key left empty; the pin at the tag; and for the shared monitoring a panel of `itgraph_youtube_summaries_last_run_timestamp_seconds` by outcome, with two rules — `itgraph_youtube_summaries_halted == 1` for five minutes, and `time() - itgraph_youtube_summaries_last_run_timestamp_seconds{outcome="complete"} > 3 * 3600` for fifteen minutes (a run ended `rate_limited` waits half an hour from its end, which can cover the next hourly run, and the complete after it lands at about the three hours), scoped to the environment where the job is scheduled (in a test environment the series is 0) — and a third for a pass that stays `rate_limited` or `failed` for long, its threshold read from the first weeks.

## Monitoring

`itgraph metrics` serves Prometheus series on port 9090, `GET /metrics` (returning 503 if Postgres is unreachable). It runs as a standalone read-only process so neither the collector nor the bot opens listening ports, computes every series at scrape time from the database, and never contacts Telegram, YouTube, or B2.

| Series | Meaning |
|---|---|
| `itgraph_telegram_last_poll_timestamp_seconds` | when the collector last finished polling a channel |
| `itgraph_telegram_oldest_overdue_seconds` | how overdue the oldest channel in the poll queue is |
| `itgraph_telegram_failing_channels` | how many channels failed their last poll |
| `itgraph_telegram_quiet_hours` | `1` during collector quiet hours when nothing is polled |
| `itgraph_telegram_last_flood_timestamp_seconds` | when the last flood wait was recorded |
| `itgraph_telegram_seeds_awaiting_history` | how many in-scope seeds are awaiting history walk completion |
| `itgraph_telegram_oldest_awaiting_history_seconds` | how long the oldest has waited since being marked seed; `0` if none |
| `itgraph_telegram_resolutions_24h{command}` | resolutions in the last 24h from `tg_resolutions`, by command (`resolve`, `add`, `watch`); `0` when unused; `watch` must stay ≤ `resolution_cap` |
| `itgraph_telegram_rising_offers_computed_timestamp_seconds` | when the daily rising-channel offer selection last ran (empty days included); `0` if never |
| `itgraph_telegram_rising_offers_oldest_undelivered_seconds` | age of the oldest undelivered card since selection; `0` if none |
| `itgraph_telegram_rising_decisions_oldest_unapplied_seconds` | age of the oldest card decision clicked in the bot awaiting application; `0` if none |
| `itgraph_youtube_rising_offers_computed_timestamp_seconds` | when the daily YouTube rising-channel selection last ran (empty days included); `0` if never |
| `itgraph_youtube_rising_offers_oldest_undelivered_seconds` | age of the oldest undelivered YouTube card since selection; `0` if none |
| `itgraph_youtube_rising_decisions_oldest_unapplied_seconds` | age of the oldest YouTube card decision awaiting application; `0` if none |
| `itgraph_youtube_quota_spent_units{pool}` | how many quota units a pool reserved in the current quota day |
| `itgraph_youtube_quota_cap_units{pool}` | the pool's daily quota cap |
| `itgraph_youtube_quota_exhausted{bucket}` | `1` if YouTube marked that quota bucket exhausted for the day |
| `itgraph_youtube_watch_passes{outcome}` | how many `yt watch` passes started in the current quota day and ended `complete`, `pool_spent`, `exhausted` or `failed`; `0` for an outcome with none |
| `itgraph_youtube_watch_deferred_passes` | how many of the current quota day's `yt watch` passes ran ahead of pace and put off daily checks or the readings of videos older than a week; `0` if none |
| `itgraph_youtube_last_complete_pass_timestamp_seconds` | when `yt watch` last completed a full pass |
| `itgraph_youtube_last_complete_refresh_timestamp_seconds` | when `yt refresh` last completed in full including late readings (quota-halted excluded); `0` if never |
| `itgraph_youtube_subtitles_last_run_timestamp_seconds{outcome}` | when the newest `yt subtitles` run that ended `complete`, `halted` or `failed` ended; `0` if never. A schedule still fires while halted, so this and the series below show whether anything is read |
| `itgraph_youtube_subtitles_halted` | `1` while the newest `yt subtitles` run stopped — on YouTube's bot check, a 429 or a 403, or on videos refused in a row from three channels — and nobody has run `yt subtitles --resume`; else `0` |
| `itgraph_youtube_summaries_last_run_timestamp_seconds{outcome}` | when the newest `yt summarize` run that ended `complete`, `rate_limited`, `halted` or `failed` ended; `0` if never. `0` where no summaries key is configured |
| `itgraph_youtube_summaries_halted` | `1` while the newest `yt summarize` run stopped — on a key the provider refused, a 403, or a halting account/plan code — and nobody has run `yt summarize --resume`; else `0`. A run ended by 429 is `rate_limited`, not halted |
| `itgraph_youtube_oldest_payload_age_seconds{kind}` | age of the oldest API payload of each kind; omitted if none exist |
| `itgraph_alerts_oldest_undelivered_seconds{platform}` | age of the oldest undelivered alert in `telegram` or `youtube`, including held-for-digest alerts |
| `itgraph_alerts_failing{platform}` | how many undelivered alerts hit the failure attempt threshold |
| `itgraph_baselines_completed_timestamp_seconds{platform}` | when the platform's last baseline recomputation finished; `0` if never |
| `itgraph_baselines_channels{platform,state}` | how many channels were `in_scope` and `with_baseline` in that run |
| `itgraph_youtube_weekly_list_computed_timestamp_seconds{route}` | when the latest weekly list for that language was computed; `0` if never |
| `itgraph_youtube_weekly_list_delivered_timestamp_seconds{route}` | when the latest weekly list for that language was delivered; `0` if never |
| `itgraph_telegram_weekly_list_computed_timestamp_seconds` | when the latest Telegram weekly list was computed; `0` if never |
| `itgraph_telegram_weekly_list_delivered_timestamp_seconds` | when the latest Telegram weekly list was delivered; `0` if never |
| `itgraph_youtube_rising_lookups_timestamp_seconds` | when the last scheduled `itgraph-yt-lookup` pass finished; `0` if never |

The process connects under `itgraph_metrics` (created without a password; granted read-only access strictly to operational columns — no titles, handles, descriptions, scores, or references). All label values come from code constants and enums so no channel, video, or person enters the metrics store. Alert rules and the dashboard live in the infrastructure repository. Workload health alerts go to the shared monitoring bot; the project's own bot speaks only about posts.

The subtitles pass is watched by its two series. `itgraph_youtube_subtitles_halted` at 1 means a run stopped — on YouTube's bot check, a 429 or a 403, or on videos refused in a row from three channels — and nobody has resumed it: the schedule still fires and records halted runs, so nothing else will look wrong. `itgraph_youtube_subtitles_last_run_timestamp_seconds{outcome}` is when the newest run of each outcome ended — a `failed` one that keeps being the newest is a route or an engine that has changed under the pass, or one video the route keeps failing on, whose id the run's error begins with. Both rules live in the infrastructure repository; "Subtitles" above says what to do.

The summaries pass is watched by its two series in the same way. `itgraph_youtube_summaries_halted` at 1 means a run stopped — on a key the provider refused, a 403, or a code that names the account, its plan or its key — and nobody has resumed it: the schedule still fires and records halted runs, so nothing else will look wrong. `itgraph_youtube_summaries_last_run_timestamp_seconds{outcome}` is when the newest run of each outcome ended: `rate_limited` as the newest says the pass is waiting on the provider — a cap, a `Retry-After`, or three overloads in a row that outlasted their nine retries — and needs nobody, while `failed` as the newest is three refusals in a row or the route failing on one video — a timeout, a connection, or a 5xx at every asking — whose id the run's error begins with. The rules live in the infrastructure repository; "Summaries" above says what to do.

If the collector breaks, `ItgraphCollectionStalled` fires (no poll for 30 minutes outside quiet hours) alongside standard container-down alerts.

A new seed's history is walked by the collector itself when no polls are overdue. `itgraph_telegram_seeds_awaiting_history` is how many seeds are waiting, and `itgraph_telegram_oldest_awaiting_history_seconds` is how long the oldest has waited since being marked seed. Usually a walk takes minutes and pauses overnight. The rule in the infrastructure repository fires after 24 hours of waiting. Most often that means the session does not know the channel (missing from cache): `itgraph tg channels --backfill` shows `skipped` with reason `no cached peer`. An unresolved channel is resolved with `itgraph tg resolve <tg_id>`. If resolved before and the cache was lost, see "Telegram session". The collector retries a deferred seed once an hour, so after resolution the walk starts on its own. If seeds wait while collector logs show no `walked …` lines, inspect the loop itself.

The collector resolves the head of the rising-candidates ranking itself — at most `resolution_cap` (10) resolutions per rolling 24 hours across all commands combined. `itgraph_telegram_resolutions_24h{command}` tracks 24h resolutions by `resolve`, `add`, and `watch`. Manual `resolve` and `add` runs may legitimately exceed the cap: it does not block them, it merely leaves the loop without a share. Under `command="watch"`, anything above the cap is a leak: the loop is spending more than allowed of the account's strictest quota. The rule on `itgraph_telegram_resolutions_24h{command="watch"} > 10` and its panel live in the infrastructure repository. If it fires: stop the collector (`scripts/on-host.sh --loop stop`), check `tg_flood_events` and the 24h journal (`SELECT command, kind, outcome, requested_at FROM tg_resolutions ORDER BY requested_at DESC`), and leave the collector stopped until fixed: the role has no input to disable resolution independently of polling. Inspect the ranking head and awaiting resolutions with `scripts/on-host.sh tg rising`.

A crashed scoring or baseline CronJob shows up to shared monitoring as a failed CronJob. A pass that succeeded against week-old baselines does not fail: that is what `itgraph_baselines_completed_timestamp_seconds{platform}` is for — the timestamp of each platform's last completed baseline run. The rule for baselines older than two days lives in the infrastructure repository.

The YouTube weekly list is computed by `itgraph-yt-weekly` and sent by the bot. If Monday's list did not arrive, `itgraph_youtube_weekly_list_computed_timestamp_seconds{route}` and `itgraph_youtube_weekly_list_delivered_timestamp_seconds{route}` show which step stalled. Not computed → check the failed `itgraph-yt-weekly` Job and its logs. Computed but undelivered → check bot logs: `attempts` and `last_error` in `yt_weekly_lists` show what Telegram replied. Do not recompute the week: delivery retries automatically, while recomputing the same week writes nothing. The rule for a list older than 7 days 6 hours lives in the infrastructure repository.

The Telegram weekly list is computed by `itgraph-tg-weekly` on Mondays at 10:00 in every environment (collecting or not) and sent by the bot to the Telegram alerts topic. It needs neither session nor keys: the pod talks only to the database. If the list did not arrive, `itgraph_telegram_weekly_list_computed_timestamp_seconds` and `itgraph_telegram_weekly_list_delivered_timestamp_seconds` show which step stalled. Not computed → check the failed `itgraph-tg-weekly` Job and its logs. Computed but undelivered → check bot logs: `attempts` and `last_error` in `tg_weekly_lists` show what Telegram replied; without `ALERT_CHAT_ID` configured, the list simply waits. Do not recompute the week for the same reason as YouTube. Preview last week's list without writing anything: `kubectl create job --from=cronjob/itgraph-tg-weekly` with args `weekly --preview` or `weekly --week <monday> --preview`. The rule for a Telegram list older than 7 days 6 hours and its panel live in the infrastructure repository.

Rising Telegram channels for review are selected by `itgraph-tg-offer` daily at 11:00 (Moscow time) in every environment; the bot sends one card per channel to the Telegram alerts topic, and decisions clicked on cards move into the inventory via the `reviews` container of the `itgraph-detect` job within 15 minutes. Preview who would be selected today without writing anything: `scripts/on-host.sh tg offer --preview`. If cards did not arrive at 11:00:

- `itgraph_telegram_rising_offers_computed_timestamp_seconds` older than 24h — selection did not run or failed: inspect Job `itgraph-tg-offer` and its logs. Empty days are recorded too, so "nothing was rising" does not stall the series.
- selection is fresh while `itgraph_telegram_rising_offers_oldest_undelivered_seconds` grows outside quiet hours — cards are not going out: check bot logs plus `attempts` and `last_error` in `tg_rising_offers`.
- selection is fresh and everything is delivered — nothing qualified today: `scripts/on-host.sh tg rising` shows the ranking.

If a clicked decision did not reach the inventory, `itgraph_telegram_rising_decisions_oldest_unapplied_seconds` grows: inspect the `reviews` container of the latest `itgraph-detect` Job. Apply manually via `scripts/on-host.sh apply-reviews`. A decision on a channel already reviewed via `itgraph tg mark` is skipped intentionally: in `tg_rising_offers` its `applied = false`.

Rules in the infrastructure repository cover all three series: selection older than 25h; card undelivered for an hour outside quiet hours; decision unapplied for an hour. Plus a dashboard panel.

Rising YouTube channels are selected by `itgraph-yt-offer` at the same 11:00 by a separate job in every environment; the bot sends cards to the YouTube chat topics, and decisions are applied by the same `reviews` container of `itgraph-detect`. Same three series prefixed with `youtube`: `itgraph_youtube_rising_offers_computed_timestamp_seconds`, `itgraph_youtube_rising_offers_oldest_undelivered_seconds`, `itgraph_youtube_rising_decisions_oldest_unapplied_seconds`. Same triage: computed older than 24h → Job `itgraph-yt-offer`; undelivered growing outside topic quiet hours → `attempts` and `last_error` in `yt_rising_offers` and bot logs; unapplied growing → `reviews` container of latest `itgraph-detect`, manually `scripts/on-host.sh apply-reviews`. Rules for each series and a panel live in the infrastructure repository.

Possible families are offered by `itgraph-offer-families` every 15 minutes at :09, :24, :39 and :54 (Moscow time) in every environment: it runs the affiliation detection of both platforms, and of the pairs across them, on their defaults and raises for the bot every pair awaiting review that has a seed on a side and was never offered. The bot sends one card per pair, «🌳 Возможно, семья», with «✅ Да» / «❌ Нет» — a pair across the platforms as one card, into Telegram's topic; what is pressed on it, and on the candidate's card that «Да» sends, is applied by the `reviews` container of the next `itgraph-detect` run, within 15 minutes. No exporter series covers these cards yet: a failed run shows as a failed CronJob.

**Reading a run that raises nothing.** A run prints one line per list: `telegram: 41 pair(s) proposed, 0 raised for the bot`, then `youtube:` and `cross:`. `0 raised` is the normal state minutes after the previous run — a pair is raised once, whatever came of its card — and so is `0 proposed` once every pair awaiting review has been labelled. It is a problem only when a pair is on the review list and no card was ever sent for it. Check in this order: `scripts/on-host.sh affiliates --source tg` (or `--source yt`, or `--source cross` for the pairs across the platforms) runs the detection by hand and prints the review list — the pairs awaiting a decision; a pair there with a seed on a side has a row in `tg_affiliation_offers` (or `yt_affiliation_offers`, or `affiliation_offers`) naming its two channels: `channel_a` and `channel_b`, or `tg_channel_id` and `yt_channel_id` for a pair across the platforms. The row says what became of it: `withdrawn_at` set means a family command withdrew its decision and the next run raises the pair again; `delivered_at` empty with `attempts` and `last_error` is a card the bot could not send (see bot logs); `delivered_at` empty with neither is a card waiting for quiet hours to end, or for `watch` to resolve a Telegram channel that has no username yet — the YouTube side of a pair across the platforms waits for nothing, a channel the inventory does not hold included. A pair with a seed on a side that is on the list and has no row at all was proposed by a run that has not finished or has failed: check the latest `itgraph-offer-families` Job.

**Reading a decision that does not land.** `itgraph apply-reviews` prints, per platform, how many pair decisions and how many candidate reviews were applied and how many were not. Not applied is by design when the pair or the channel was decided another way before the pass, or when the pair's decision was withdrawn: the row keeps `applied = false` with `applied_at` set (for a review, `review_applied`), so a later run does not take it again. A row with `decided_at` set and `applied_at` empty is waiting for the next `reviews` container of `itgraph-detect`; if it stays so past fifteen minutes, inspect that container of the latest Job, or apply by hand with `scripts/on-host.sh apply-reviews`. A card's press that answered «решение отозвано» recorded nothing. The `cross:` line counts the pairs across the platforms and the reviews under them, kept in `affiliation_offers`: there a review is not applied also when the pair's own decision did not land — only that decision makes the record of a YouTube channel the inventory does not hold — and what it recorded of applying is `review_tg_applied` or `review_yt_applied`, by the platform the reviewed channel is of.

Daily YouTube lookups appear as one series. `itgraph_youtube_rising_lookups_timestamp_seconds` is when the last scheduled `itgraph-yt-lookup` pass finished: empty passes are recorded too, so "nothing to query" does not stall the series; rule threshold 25 hours. If lookup is stale → inspect Job `itgraph-yt-lookup` and `yt_lookup_runs.error`. Chart reads (`itgraph_youtube_chart_read_timestamp_seconds`) were removed along with the chart itself on 21.11.2026 — remove its rule and panel in the infrastructure repository.

Second wind (`src/itgraph/README.md`, "Second wind") is computed and stored with every weekly list on both platforms, currently shadowed: the bot omits it. **Enabling the section or changing its thresholds is a release**: new defaults in `config.py`, tag, and bump the pin, test environment first. It is never a role input or a manual ConfigMap edit: each list records which toggle and thresholds it was computed with, and those must match what is pinned in the release. Enabling takes effect starting with the next computed list; an already-computed list goes out as computed. Preview the section with different thresholds only via `--preview` in the test environment: a Job from `cronjob/itgraph-tg-weekly` or `cronjob/itgraph-yt-weekly` with args `--preview` and env vars `WEEKLY_SECOND_WIND_ACCELERATION`, `WEEKLY_SECOND_WIND_NORM_SHARE` (prefixed `YOUTUBE_` for YouTube) in its own spec.
