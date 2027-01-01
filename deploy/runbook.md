# Deployment

The Ansible role `deploy/ansible/itgraph` deploys and updates collection, the bot, and analytics in a k3s namespace. Everything specific to where it runs (host, namespace, addresses, secrets) comes as inputs from the infrastructure repository that owns the host. No addresses, inventory, or vault live here.

Everywhere below, substitute your own `HOST` and `YOU`: host access requires your own account with sudo.

## What runs where

| Object | What it is |
|---|---|
| `itgraph-postgres` | Postgres 16 (uid 999, read-only rootfs, `itgraph-database` volume) |
| `itgraph-postgres-access` | Fixed-IP Service where the operator's SSH tunnel terminates |
| `itgraph-console` | ConfigMap with Job templates for `scripts/on-host.sh` (`plain`, `session`, `--backups`, plus `--subtitles` when keyed and `--summaries` when configured); Jobs auto-delete on exit |
| `itgraph-watch` | Telegram MTProto collector (`Recreate`: two pollers on one session are forbidden) |
| `itgraph-bot` | Telegram delivery bot (`Recreate`; no proxy access); listens on HTTP `8080` — `GET /healthz` always, `POST /webhook` where it has a public route — behind `Service/itgraph-bot` (`ClusterIP`, `80 → 8080`) |
| `itgraph-bot` route | With `itgraph_public_host` set only: `Ingress/itgraph-bot` (two `Exact` paths over TLS), `Middleware/strip-prefix`, and `Certificate/itgraph-bot-tls` from `itgraph_cluster_issuer`; see [The bot's public route](#the-bots-public-route) |
| `itgraph-proxy` | xray SOCKS5 proxy with a single outbound and no `freedom` fallback (unreachable exit fails closed) |
| `itgraph-proxy-youtube` | Isolated xray proxy for YouTube site reads (`subtitles`, `channel-links`), rendered only when a YouTube API key is set; no pod reaches both proxies |
| `itgraph-metrics` | Read-only Prometheus exporter on port 9090 (DB only, no network calls) |
| `itgraph-mcp` | MCP server for the coding agents of active subscribers (`Recreate`; DNS and the database alone, no proxy): listens on HTTP `8080` — `GET /healthz` always, `/mcp` by a subscriber's Bearer token — behind `Service/itgraph-mcp` (`ClusterIP`, `80 → 8080`) |
| `itgraph-mcp` route | With `itgraph_mcp_public_host` set only: `Ingress/itgraph-mcp` (two `Exact` paths over TLS), `Middleware/mcp-strip-prefix` under a path, and none at the host's root; `Certificate/itgraph-mcp-tls` unless it shares the bot's host, where `itgraph-bot-tls` serves both; see [MCP server](#mcp-server) |
| `itgraph-detect` | Every 15m: runs `tg derive && tg alerts`, `tg score`, and `apply-reviews` (for both platforms' rising & family cards) |
| `itgraph-offer-families` | Every 15m (`:09,:24,:39,:54`, 7m after `detect`): detects affiliation candidates (TG/YT/cross) and queues bot cards; fetches missing YT payloads in 1 call if keyed |
| `itgraph-tg-baselines` | Daily (04:30 MSK): Telegram channel baselines |
| `itgraph-embed` | Daily (04:00 MSK): embeds posts, video titles/descriptions and summaries, then subtitle chunks newest first, with the bundled local model; resumes cleanly — a night is minutes to hours, the first backfill and a model change's re-embed days ([Embeddings](#embeddings)) |
| `itgraph-backup` | Every 4h: takes due `daily/` or `weekly/` dumps and uploads to B2 if configured (no-op takes ~4s) |
| `itgraph-yt-watch`, `itgraph-yt-refresh`, `itgraph-yt-backfill` | YouTube Data API collection jobs; rendered only when a YouTube API key is set (`backfill` also gated by `itgraph_yt_backfill_enabled`) |
| `itgraph-yt-lookup` | Daily (06:00 MSK, when YT keyed): resolves TG-linked and YT-mentioned YouTube handles/videos (`yt rising-lookups`) |
| `itgraph-yt-score` | Every 15m (`:06,:21,:36,:51`): DB-only YouTube virality scoring (runs in test too) |
| `itgraph-yt-baselines` | Daily (05:30 MSK): DB-only YouTube channel baselines (runs in test too) |
| `itgraph-tg-weekly`, `itgraph-yt-weekly` | Mondays (10:00 MSK): DB-only weekly lists for the bot (6-day catch-up window) |
| `itgraph-tg-offer`, `itgraph-yt-offer` | Daily (11:00 MSK): queues top rising channels for bot review (`yt-offer` fetches titles in 1 call if YT keyed) |
| `itgraph-yt-subtitles` | Hourly (`:07`, when YT keyed): reads due captions from YouTube's site via `itgraph-proxy-youtube` (no-op while daily ceiling is `0`) |
| `itgraph-yt-channel-links` | Nightly (03:20 MSK, when YT keyed): reads external links once per channel page via `itgraph-proxy-youtube` (up to `itgraph_yt_channel_links_limit`, default `50`) |
| `itgraph-yt-summaries` | Hourly (`:27`, when summaries key set): sends stored video tracks to the chat model directly over TLS (no-op while daily video or monthly token limit is `0`) |
| `itgraph-yt-radar` | Every 15m (`:11,:26,:41,:56`, when YT keyed): DB-only; judges alerted English videos against Russian Telegram and queues a copy for each started subscriber |
| `itgraph-yt-radar-comments` | Every 15m (`:13,:28,:43,:58`, when YT keyed): reads the top comments of videos the radar passed, once each |

Each workload receives only its own secrets. Egress is denied except for what the workload needs: for the collector, that is DNS, the database, and the proxy, and nothing else. Ingress is denied too: nothing reaches a pod from another namespace unless a policy admits it, and where the bot has a public route its HTTP port admits the ingress controller's pods alone.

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

A migration that builds an index over the raw tables keeps the writers stopped for the length of its build. The four word indexes the bot's search reads (`ix_tg_raw_messages_words`, `ix_yt_raw_videos_words`, `ix_yt_raw_subtitles_words`, `ix_yt_video_summaries_words`) are estimated at about half an hour on the working database, so the run that deploys their release waits that long between stopping the writers and starting the workloads; the migration pod's hour covers it.

The role never restores data, never writes a Telegram session, and never deletes volumes. Objects removed from templates are deleted by name.

Preview changes without applying them via `--check --diff`.

> **Rolling back to pre-`tg`-group releases:** before re-running an older role from before the `tg` CLI split, delete `itgraph-tg-baselines`, `itgraph-tg-weekly`, and `itgraph-tg-offer` first (`sudo k3s kubectl -n itgraph delete cronjob ...`) and restore the old variable names in the inventory (`itgraph_telegram_collection`, `itgraph_youtube_api_key`, etc.), otherwise old and new CronJobs run side by side.

## If a run does not finish

An interrupted run can simply be re-run:
- **Lock takeover:** the `itgraph-deploy` Lease records the Ansible process ID; as soon as that process exits (or after 2 hours), the next run takes over the lock immediately.
- **Schedules & workloads:** CronJobs suspended by the role are tagged `itgraph/suspended-by-run` and automatically re-enabled on the next run (`put back: N`). Collector and bot stopped by the role (`itgraph/stopped-by-run`) stay down until the next run succeeds. Manually suspended CronJobs stay untouched.
- **Manual collector stop:** if you ran `scripts/on-host.sh --loop stop`, the role refuses to proceed until you finish your work and run `--loop start`.

For a lock or suspended CronJobs left behind by a legacy release without run annotations, clear them manually:

```bash
ssh YOU@HOST 'sudo k3s kubectl -n itgraph delete lease itgraph-deploy'
ssh YOU@HOST 'sudo k3s kubectl -n itgraph get cronjobs'
ssh YOU@HOST 'sudo k3s kubectl -n itgraph patch cronjob NAME --type=merge -p "{\"spec\": {\"suspend\": false}}"'
```

### A job the run cannot outwait

When stopping writers, the role waits for active Jobs to finish or hit their `activeDeadlineSeconds` (up to 55m for subtitles) without killing them, capped at the first hour of the 2-hour lock. If a Job is still running past an hour or past its deadline, the deploy aborts, restores schedules, and leaves everything running. Inspect or delete the stuck Job, then re-run:

```bash
ssh YOU@HOST 'sudo k3s kubectl -n itgraph get jobs'
ssh YOU@HOST 'sudo k3s kubectl -n itgraph delete job NAME'
```

Deployments updated during a run roll back to their previous template if they fail to settle; Deployments that were only stopped and restarted do not.

### The database did not come up

The role never automatically rolls back Postgres (undoing a StatefulSet leaves a stuck pod). If Postgres fails, the collector and bot stay stopped until you fix it manually:

```bash
ssh YOU@HOST 'sudo k3s kubectl -n itgraph logs statefulset/itgraph-postgres --tail=50'
ssh YOU@HOST 'sudo k3s kubectl -n itgraph rollout undo statefulset/itgraph-postgres'
ssh YOU@HOST 'sudo k3s kubectl -n itgraph delete pod itgraph-postgres-0'
```

If the namespace already has the `restricted` Pod Security label and the previous StatefulSet template violates it, remove the label first. Volume data stays intact. Once Postgres responds, re-run the role at a good release.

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

Long-running jobs can run detached via `embed` (uses its CronJob resource limits/deadline; not at a change of the embedding model — [A model changes](#a-model-changes)) or `--detach` after the variant flag (also automatic for `yt subtitles --resume`):

```bash
scripts/on-host.sh embed
scripts/on-host.sh --subtitles yt subtitles --resume
scripts/on-host.sh --summaries --detach yt summarize --limit 200
scripts/on-host.sh --detach yt backfill
```

Detached invocations wait 20s to catch immediate crashes, print logs/status commands, and return (`-` stdin is disallowed). Console Jobs retain logs for 24h (`embed` until deleted manually).

Variant flags wire the credentials and route each workload needs:

- `--session`: mounts the session, Telegram credentials, and collector proxy route, with no direct internet access. Commands needing the session (`resolve`, `backfill`, `metadata`) refuse to run while the collector holds the lease; stop the loop and wait for pod termination first:
  ```bash
  scripts/on-host.sh --loop stop
  scripts/on-host.sh --session tg resolve
  scripts/on-host.sh --loop start
  ```
- `--backups`: mounts the `itgraph-backups` volume.
- `--subtitles`: uses the subtitles proxy route and database, with no Telegram credential; exists only where a YouTube key is configured (e.g., `scripts/on-host.sh --subtitles yt subtitles --limit 3`, or `yt channel-links --limit 3`; `yt subtitles --fetch <url|id>` reads one stored video now, whatever its age and the day's ceiling; reading stored rows like `yt subtitles <id>` or `yt channel-links <channel id>` needs no variant).
- `--summaries`: reaches the summaries provider and database with the provider's key and no Telegram credential; exists only where a summaries key is configured (e.g., `scripts/on-host.sh --summaries yt summarize --limit 3`, `--fetch <url|id>`, or `--resume`; reading stored summaries needs no variant).
- No variant (`plain`): reaches the database, and the YouTube Data API where a key is configured, with no Telegram credential. `scripts/on-host.sh yt comments --fetch <url|id>` reads one stored video's top comments now, whatever its age and the day's comment ceiling (general pool cap and a day YouTube declared over still apply); `scripts/on-host.sh embed --fetch <url|id>` writes one stored video's missing or stale vectors and scans nothing else. `scripts/on-host.sh yt radar` judges the radar's candidates and needs only the database (the embedding model is in the image); `scripts/on-host.sh yt radar --replay --since 30 --list` shows what each alert matched and writes nothing, which is how the thresholds are calibrated before a subscriber is listed. `scripts/on-host.sh yt radar-comments` reads the top comments of each passed video once, where a YouTube key is configured.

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

The test environment has its own bot and three-topic chat: restore verifies delivery to each. It has no public route: `itgraph_public_host` and `itgraph_webhook_secret` stay empty there — the role refuses them where nothing is collected — and its bot takes updates by polling.

### The bot's public route

By default the bot asks the Bot API for updates by long polling, and listens on HTTP `8080` for one thing: `GET /healthz`, which the cluster's probes ask for. It reads nothing, so a restart of the database is not made a restart of the bot.

Giving the bot a route turns polling off: Telegram then posts each update to the bot's `POST /webhook`, naming the request with a token that the bot insists on. The role takes six inputs for it:

| Input | Value |
|---|---|
| `itgraph_public_host` | The host the bot is served on, a bare name — one the ingress of the cluster answers for |
| `itgraph_public_path` | The path it is served under, `/itgraph` by default: one segment, under a leading slash |
| `itgraph_webhook_secret` | 1 to 256 characters of `A-Z`, `a-z`, `0-9`, `_` and `-`; vault, `no_log`. Whoever holds it can post the bot an update, so it lives beside the bot token and nowhere else |
| `itgraph_cluster_issuer` | The ClusterIssuer the route's certificate is asked of; empty where there is no route, and refused empty where one is given |
| `itgraph_ingress_class` | The class of the Ingress that routes the bot's two paths in, `traefik` by default |
| `itgraph_ingress_namespace`, `itgraph_ingress_labels` | The namespace and the labels of the ingress controller's pods, the only ones admitted to the bot's HTTP port |

The host and the secret are set together or both empty, and the role refuses any of the six outside its form before it changes anything. A route belongs to an environment that collects: one is refused where `itgraph_tg_collection` is false, and one without an issuer. The route exposes two paths and no more of the bot's: `<path>/webhook` and `<path>/healthz`, the prefix coming off on the way in.

Setting it up, in this order:

1. **Deploy with the route.** The role renders the Ingress, the middleware, the certificate from the issuer, and the policies that admit the ingress controller to port `8080` and the ACME solver to the namespace — and from that deploy on the bot no longer polls. Read the run with `--check --diff` first, on a cluster that has Traefik's and cert-manager's kinds: one without them refuses the route's `Middleware` and `Certificate` even in a check, which is one more reason the inputs stay empty in a test environment. Once `itgraph-bot` has rolled out and settled, the deploy checks `getWebhookInfo` with Telegram and calls `setWebhook` (without deleting first or dropping pending updates) whenever the bot's manifests or secrets changed, or Telegram's URL or `allowed_updates` differ. Unchanged re-runs make only the read-only `getWebhookInfo` call.
2. **Manual fallback (`tasks_from: webhook`).** Kept for dropping pending updates on first registration (`itgraph_webhook_drop_pending=true`) or manually re-registering without a deploy: it calls `deleteWebhook` first, taking off whatever stood, and then `setWebhook` with `https://<host><path>/webhook`, the secret, and `message` and `callback_query`. Has no check mode, being two writes. During a first-time certificate issuance, if `setWebhook` in `main` runs before TLS finishes provisioning, rerun the deploy or run `tasks_from: webhook` once the certificate is Ready.
3. **Check it from outside.** `https://<host><path>/healthz` answers `200`, and `/status` in the chat is answered.

A new secret is a new value and a deploy — the bot restarts, nothing else does, and the deploy updates `setWebhook` with the new secret once settled.

**Taking the route away is one deploy.** Both inputs emptied, and a run that finds the Ingress on the cluster tells Telegram itself, first: under the lock, before anything else is changed, it calls `deleteWebhook` from wherever the role runs — the bot is about to be put back on polling, which Telegram serves nothing while a webhook stands. It then redeploys the bot and deletes what the route had rendered: the Ingress, its two policies and, on a cluster that has their kinds, the `Middleware`, the `Certificate` and the TLS `Secret` it issued. A run in check mode says it would tell Telegram, and asks nothing. Does Telegram refuse the deletion, the run stops with the route as it is, and is to be run again.

## Test environment

`itgraph_tg_collection: false`. The collector is at zero replicas, there is no YouTube key, no off-site backups and no public route, and the role refuses to run if given any of them; the sole egress is a `blackhole` proxy that closes every connection. In place of the collector, the role runs one pod with the collector's spec: it must acquire the session lease, log its proxy route, and exit non-zero, all of which is verified. Real MTProto, the session, and the entity cache are not exercised here; production is their first real check.

## Restore

Test-environment restore rehearsals run in one command from the infrastructure repository using the latest `weekly/` full dump (or its B2 copy; `premigration/` dumps stay on the host). The `restore` entry point refuses to run where collection is active or without `itgraph_restore_allowed`.

What the role executes:
1. **Load & migrate:** stops the bot and schedules, restores the dump, checks every table row count, and migrates the schema (pre-scrub dumps have personal fields stripped first). A dump carries no index: `pg_restore` builds each one after the data, and the four word indexes over the raw tables (`ix_*_words`) take about half an hour of this step on the working database's dump.
2. **Neutralise & verify:** runs `files/neutralise.sql` and `files/readback.sql`. This wipes operator notes/subscriptions, closes unsent alerts (TG & YT), weekly lists, second-wind items, daily summaries, and rising/family cards (keeping pending button clicks unapplied for production), clears MCP token hashes and usage counters, and scans all payloads for personal data. If neutralisation fails before finishing, the test database is wiped; rerun restore to completion if killed mid-run.
3. **Exercise live writes:** starts the bot, runs fresh baselines and a fresh dump, verifies weekly `--preview` outputs include second-wind sections, and sends synthetic alerts to all three test topics (deleted at the end). During quiet hours (midnight-spanning if start > end, disabled if equal), alert delivery cannot be proven and the report notes the quiet window instead.

> **Residual WAL:** old values can persist in test-VM WAL segments until overwritten, accessible only to the same two operators who have production access.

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

`yt subtitles` reads captions directly from YouTube's site via `itgraph-proxy-youtube` (never the Data API; see [CLI docs](../src/itgraph/README.md#subtitles)). Test environments have no YouTube key, so the second proxy, Secrets, and CronJobs are omitted there (`itgraph_yt_proxy_outbound: blackhole`).

| Input | Purpose & default | Where |
|---|---|---|
| `itgraph_yt_proxy_outbound` | Isolated xray outbound (`blackhole` when collection is off) | vault, `no_log` |
| `itgraph_yt_proxy_password` | SOCKS password (≥20 alphanumeric chars) | vault, `no_log` |
| `itgraph_yt_subtitles_daily_videos` | Daily request ceiling (`0` = disabled) | inventory |
| `itgraph_yt_subtitles_run_videos` | Per-run cap (`150`) | inventory |
| `itgraph_yt_subtitles_monthly_gigabytes` | 30-day traffic cap (`250`) | inventory |
| `itgraph_yt_subtitles_backfill_enabled` | Also read videos past the poll horizon (`false`) | inventory |

**Rollout steps:**
1. Deploy (test → prod) with `itgraph_yt_subtitles_daily_videos: 0`. Confirm proxy egress check passes and hourly CronJobs log complete empty runs without restarting the collector.
2. Pilot manually: `scripts/on-host.sh --subtitles yt subtitles --limit 3`, then inspect stored tracks via `scripts/on-host.sh yt subtitles <video_id>` (Russian dubbed videos store English + Russian; non-dubbed store original).
3. Raise `itgraph_yt_subtitles_daily_videos: 500` and deploy (no pod restarts — Jobs read ConfigMap per run). Monitor `yt_subtitle_reads`, `yt_subtitle_runs`, and `yt_raw_subtitles` table size.
4. Raise the ceiling (up to `3000` for 24×150 runs/day; ~23 days for ~67k stock) and set `itgraph_yt_subtitles_backfill_enabled: true`. Active-horizon videos always precede backfill.

**Troubleshooting & bumps:**
- **Halted (`itgraph_youtube_subtitles_halted == 1`):** inspect the latest row of `yt_subtitle_runs` (errors starting with `channel links: ` came from `yt channel-links`).
  - *Bot check / 429 / 403:* check or rotate `itgraph-proxy-youtube` (never the collector's proxy), then run `scripts/on-host.sh --subtitles yt subtitles --resume`.
  - *3 consecutive refused channels:* check `yt_subtitle_reads` for YouTube's reasons (e.g., 3 members-only videos from 3 channels just need `--resume`; site-wide refusals indicate a broken route/extractor).
  - *Emergency stop without a release:* set `itgraph_yt_subtitles_daily_videos: 0`.
- **Single failing video:** route errors leave the video due (`error` starts with its ID); skip permanently with `scripts/on-host.sh --subtitles yt subtitles --skip <id>`. Ambiguous multi-ASR track choices fail once and auto-shelve on the 2nd attempt (`verdict_failures >= 2`, retried after 28 days).
- **One video wanted before its age** (for example one just alerted about): `scripts/on-host.sh --subtitles yt subtitles --fetch <url|id>`. The same reading as the pass's, through the same exit, whatever the video's age and the day's ceiling; it is kept in the `urgent_*` columns of `yt_subtitle_reads` and spends no age, so the 48-hour and 28-day readings still run. It obeys an open halt and the month's budget, records a run, and exits non-zero when nothing was read.
- **Upgrading `yt-dlp`:** deploy with daily ceiling `0`, run `--limit 3`, and verify request count and bytes per video match expectations before re-enabling.
- **Infra repo alerts:** graph `itgraph_youtube_subtitles_last_run_timestamp_seconds` by outcome and alert on `itgraph_youtube_subtitles_halted == 1` for 5m and `time() - itgraph_youtube_subtitles_last_run_timestamp_seconds{outcome="complete"} > 3 * 3600` for fifteen minutes (an ambiguous track choice ends a run `failed` by design, and two such runs in a row put the next complete at about the three hours), scoped to prod.

### Channel links

`itgraph-yt-channel-links` runs nightly (03:20 MSK, `itgraph_yt_channel_links_schedule`, limit `50` via `itgraph_yt_channel_links_limit`) through `itgraph-proxy-youtube`, sharing the subtitles monthly traffic cap and halt state.

- **Rollout:** run `scripts/on-host.sh --subtitles yt channel-links --limit 3` and verify stored rows with `yt channel-links <channel_id>` against the live YouTube page. Then drain the backlog manually in `--limit 50` batches (`known` = in TG inventory, `new` = absent from video description).
- **Halts & failures:** bot checks / 429 / 403 / 3 consecutive refused channel pages set `itgraph_youtube_subtitles_halted = 1` (error prefixed `channel links: `) and block both passes until `yt subtitles --resume`. A non-channel-page error fails the run; on the 3rd failure, the channel is shelved in `yt_channel_link_failures`. Un-shelve by deleting its row:
  ```bash
  ssh YOU@HOST "sudo k3s kubectl -n itgraph exec -i statefulset/itgraph-postgres -c postgres -- psql -U itgraph -d itgraph -c \"DELETE FROM yt_channel_link_failures WHERE channel_id = 'CHANNEL_ID'\""
  ```
- **Draining queued `t.me` links:** uninventoried `t.me` usernames queue automatically for `tg resolve` (`youtube_link`) within 15 minutes (`tg watch` drains 10/day). To drain the backlog manually:
  ```sql
  SELECT count(*) FROM tg_pending_mentions
  WHERE attempts = 0 AND username IN (SELECT username FROM tg_pending_link_sources);
  ```
  ```bash
  scripts/on-host.sh --loop stop
  scripts/on-host.sh --session tg resolve --limit N
  scripts/on-host.sh --loop start
  ```
- **Rollback to pre-`youtube_link` releases:** reassign `discovered_via` before deploying the older tag:
  ```bash
  ssh YOU@HOST "sudo k3s kubectl -n itgraph exec -i statefulset/itgraph-postgres -c postgres -- psql -U itgraph -d itgraph -c \"UPDATE tg_channels SET discovered_via = 'mention' WHERE discovered_via = 'youtube_link'\""
  ```

## Summaries

`yt summarize` sends public titles, descriptions, and stored subtitle tracks directly over HTTPS (no proxy) to an OpenAI-compatible chat model ([CLI docs](../src/itgraph/README.md#summaries)). No personal or curated data is sent. Where the track is English, the same request asks for the summary and the same in Russian: the Russian text is stored beside the summary, quoted by the [topic radar](#topic-radar)'s messages and by the alert chat's Russian topic, and embedded beside the summary for `itgraph search`, which lists a video by the best of its vectors; the radar compares by the English summary alone.

| Input | Purpose & default | Where |
|---|---|---|
| `itgraph_yt_summaries_api_key` | Provider key (**empty** omits Secret, CronJob, and `--summaries`) | vault, `no_log` |
| `itgraph_yt_summaries_base_url` | HTTPS endpoint (`https://api.z.ai/api/paas/v4`) | vault |
| `itgraph_yt_summaries_model` | Model ID (`glm-4.7-flash`) | vault |
| `itgraph_yt_summaries_request_extra` | Extra JSON body (`{"thinking": {"type": "disabled"}}`) | vault |
| `itgraph_yt_summaries_daily_videos` | Daily video ceiling (`0` = disabled) | inventory |
| `itgraph_yt_summaries_run_videos` | Per-run video cap (`150`) | inventory |
| `itgraph_yt_summaries_run_minutes` | Scheduled run cutoff in minutes (`40`; Job deadline is +15m) | inventory |
| `itgraph_yt_summaries_monthly_tokens` | 30-day input+output token cap (`0` = disabled) | inventory |
| `itgraph_yt_summaries_backfill_enabled` | Summarize videos past the poll horizon (`false`) | inventory |

Every inventory must declare `itgraph_yt_summaries_api_key` explicitly (empty in test; *Standard* Z.AI key in prod so coding-plan quota is untouched).

**Rollout steps:**
1. Deploy (test → prod) with both ceilings at `0` and backfill off. Confirm empty runs complete hourly (`the day's ceiling is spent; the month's budget is spent`).
2. Pilot 3 videos: `scripts/on-host.sh --summaries yt summarize --limit 3`, then inspect via `scripts/on-host.sh yt summarize <video_id>` to verify model ID, extra body params, and output quality.
3. Run a 200-video sample across lengths/languages (`scripts/on-host.sh --summaries --detach yt summarize --limit 200`) and check `yt_video_summaries`, `yt_summary_reads`, and `yt_summary_runs` (~1.5h at 28–164s per video, 15–85 videos/hour).
4. Set `itgraph_yt_summaries_daily_videos` and `itgraph_yt_summaries_monthly_tokens` (stock is ~380M tokens / ~67k videos, ~1M tokens/day fresh), then enable `itgraph_yt_summaries_backfill_enabled: true` after a few clean days.

**Troubleshooting (`yt_summary_runs` & `yt_summary_reads`):**
- **`rate_limited`:** 429 limit, long `Retry-After` (>3.5m), or 3 consecutive videos exhausting 9×20s overload retries (`1305`). Next run retries automatically after `wait_until`. Lower daily ceiling if hitting a daily free-tier cap.
- **`halted` (`itgraph_youtube_summaries_halted == 1`):** 401/403 or account/plan code (`1113` no balance, `1309` expired coding plan, `1311` missing model, `1313` flagged account, `1314` expired enterprise, `1315` enterprise-coding-only key). Fix key/account, then run `scripts/on-host.sh --summaries yt summarize --resume`. Set daily ceiling to `0` to pause without a release.
- **`failed` (3 consecutive refusals):** prompt, model, or extra-body bug — fix and re-queue with `--retry <id>`. Single-video refusals (400, >600k chars, empty speech) stay refused; those videos remain searchable by title and subtitle chunks.
- **One video wanted out of turn** (for example one just alerted about): `scripts/on-host.sh --summaries yt summarize --fetch <url|id>`. Summarizes one stored video with a searchable track now, bypassing daily/per-run/monthly/minute ceilings and backfill, while honoring the provider key, an open halt, active `429` waits, and existing current-track summaries or refusals; records a run, clears any `yt_urgent_videos` row on summary or refusal, and exits non-zero if halted, rate-limited, or failed.
- **Infra repo alerts:** graph `itgraph_youtube_summaries_last_run_timestamp_seconds` by outcome and alert on `itgraph_youtube_summaries_halted == 1` (5m), `complete` stale >3h (15m hold), and prolonged `rate_limited`/`failed`.

## Embeddings

Every vector is made by the model the image carries — `Snowflake/snowflake-arctic-embed-m-v2.0`, its int8 ONNX export, under the key `snowflake-arctic-embed-m-v2.0-int8` — by `itgraph-embed` and, between its runs, by the radar for the posts it compares ([CLI docs](../src/itgraph/README.md#text-embeddings-embed-and-search)). The vector tables hold one row a text, so a vector of a new model replaces the old one where it is made and nothing runs beside the working release: the search, the words and the radar rank rows of their own model's key alone.

| Input | Purpose & default | Where |
|---|---|---|
| `itgraph_embed_active_deadline` | Seconds a run of `itgraph-embed` may take (`43200`, twelve hours). A release that changes the embedding model sets it to days, in both inventories, for that release | inventory |

### A model changes

A change of the embedding model is a release whose first `itgraph-embed` run remakes every vector, in place: 4–8 days at four threads on the corpus of 2026-12 — posts, video texts and summaries in the first day, then the subtitle chunks, newest first. The release carries what follows from the model: the radar's two thresholds in the role's defaults and the words bound in the code. The inventories set one thing for it.

1. **Both inventories:** `itgraph_embed_active_deadline: 1209600` — fourteen days — for this release.
2. **Tag the release; deploy to the test environment** — the role's run, its pods up and its embed job started on its own database.
3. **Deploy to production the same day, in the evening before 04:00 Moscow.** The 04:00 run is the re-embed: one pod for as long as the work takes. `concurrencyPolicy: Forbid` keeps each next firing off it, and a pod that dies — a node's reboot — is not retried (`backoffLimit: 0`); the next firing continues from what the last commit covered.
4. **Leave `scripts/on-host.sh embed` out of it.** It starts a run at any hour with the same deadline and resources, but the Job it makes is not the CronJob's own: the controller finds a CronJob's jobs by a controller owner reference, and a Job made by hand carries an owner reference without it. The 04:00 firing would start a second run beside it. Two runs corrupt nothing — a batch is one transaction, and the second to write a video's track fails on its row and dies — but a crashed Job is the last thing these days need.
5. **The first day:** the embed Job (`ssh YOU@HOST 'sudo k3s kubectl -n itgraph get jobs'`; its `embedded …` line comes at its end, and until then its absence is the run), the bot pod's memory (`kubectl top pod`; its limit is `1.5Gi` and the model grew), and a search or two as the posts return, channel by channel. The radar depends on none of it — it makes the vectors it compares — and its first passes are about an hour late. The words come back with the rows: a word is common against the rows already remade, so the first hours search only the rarest.
6. **When the Job is `Complete`** — its one line, `embedded … (snowflake-arctic-embed-m-v2.0-int8)`, four to eight days later — set the deadline back to the default by the next role run: remove the inventory's line.
7. **To go back:** revert the pin; the previous tag's first run remakes the old vectors the same way, in two to three days, the old model being the faster — and its thresholds and words bound return with it.

While the run is on, a role run that must stop writers — a migration, a change of the database — cannot outwait it: it aborts after its hour and leaves everything as it was, as [A job the run cannot outwait](#a-job-the-run-cannot-outwait) says. Deploy such a release with the model's, or after the run completes. The vector tables grow by about 0.9 GB as their rows are rewritten, and every dump after them by as much.

## Topic radar

A long English video that alerts becomes a radar candidate; `yt radar` judges it against the Russian Telegram of the last days and queues a copy for each active, started, non-expired subscriber in `bot_subscribers` who has not turned the hot topics off (`🔥 Темы: вкл` in the bot; `hot_topics_off_at`), and the bot sends it to their private chat ([CLI docs](../src/itgraph/README.md#topic-radar)) — the video's summary quoted in Russian where one is stored beside it ([Summaries](#summaries)), and in English otherwise. Subscriptions are managed through `🛠️ Админка` in the bot admin's DM (`itgraph_bot_admin`).

| Input | Purpose & default | Where |
|---|---|---|
| `itgraph_bot_admin` | Single bot admin's private chat id (`BOT_ADMIN_ID`; receives manual-review cards, early-access applications, `/status`, and `🛠️ Админка`) | vault |
| `itgraph_bot_subscribers` | Legacy one-time startup bootstrap seed (`[]` = none; does not overwrite or re-activate rows once `chat_id` is stored) | inventory |
| `itgraph_bot_search_hash_key` | Secret keying the blake2b hash of a stranger's chat id for trial counts (20–64 letters and digits; generate 32 random chars) | vault |
| `itgraph_bot_translation_api_key` | Key of the language model the bot asks for a search query's translation (**empty** = no translator; a search is as it is without a translation) | vault, `no_log` |
| `itgraph_bot_translation_api_url` | Where that model is asked (**empty** = the summarizer's address, as this run gives it to that pass; the end-to-end suite gives a stub's) | inventory |
| `itgraph_yt_radar_window_days` | Days of Russian Telegram compared (`14`) | inventory |
| `itgraph_yt_radar_max_families` | Families that may hold a close post and still pass (`1`) | inventory |
| `itgraph_yt_radar_threshold` | Cosine a post is close from, blended (`0.6`; the embedding model's scale — see [Embeddings](#embeddings)) | inventory |
| `itgraph_yt_radar_fallback_threshold` | Cosine for a title judged alone (`0.63`; below the other is refused) | inventory |
| `itgraph_yt_radar_max_age_hours` | Hours a queued candidate waits for its summary (`48`) | inventory |
| `itgraph_yt_radar_replay_days` | Days a replay judges (`30`) | inventory |

**The search's translation.** Where `itgraph_bot_translation_api_key` is set, the bot's public search sends a reader's query — once a search, with a fixed instruction and nothing of the reader — over HTTPS to the language model the summaries use, to have it written in the other language, so that each language's channels rank by their own phrasing and `Все языки` holds both ([CLI docs](../src/itgraph/README.md#bot)). Where the key is set, the role also writes the summarizer's address and model (`itgraph_yt_summaries_base_url`, `itgraph_yt_summaries_model`) into the ConfigMap as `BOT_TRANSLATION_BASE_URL` and `BOT_TRANSLATION_MODEL`, so the bot asks the model the summaries ask — its pod holds none of that pass's Secret — and a change of either is a restart the next run brings; without a key neither is written. Nothing is stored: the translation lives in the bot's memory for an hour. Without a translation in five seconds the search is answered as without one. The bot reaches the model by the `internet` label it already carries for the Bot API, from the host's own address; the role refuses nothing where the key is empty, and a test environment may hold the bot's own key, as it holds its token. `/status` in the admin's DM counts the searches `translated`, `translation_refused` and `translation_skipped`.

**Rollout:**
1. Set `itgraph_bot_admin` and `itgraph_bot_search_hash_key` in the test environment's vault, then in production's vault (its own key).
2. Deploy (test → prod). On startup, `BOT_SUBSCRIBER_IDS` bootstraps any existing subscribers into `bot_subscribers` with unlimited terms (`expires_at = NULL`).
3. Before promoting, set the bot's texts in BotFather by hand: its Description from `openspec/changes/archive/2026-12-21-add-bot-search-and-onboarding/proposal.md` and its About from `openspec/changes/add-hot-topics-toggle-and-copy/proposal.md` (*Target Bot Copy* in each; the second path takes the change's archive prefix once it is archived). Do not set extra commands (the reply keyboard is persistent and `/start` restores it).
4. Manage subscribers (list, add by `@username` or ID, adjust duration in days, remove) and reset non-subscribers' trial counts from `🛠️ Админка` in the admin's private chat, or tap `✅ Выдать доступ` directly under an early-access application (they still send `/start` to turn the hot-topic alerts on; a subscriber turns them off again with `🔥 Темы: вкл`, which the admin list reads as `темы выключены`).


## MCP server

`itgraph-mcp` serves the project's public data to the coding agents of active subscribers over MCP (Streamable HTTP): ten read-only tools, each call charged to the subscriber's daily limit. It is a second copy of the app image (`itgraph mcp`), kept apart from the bot so that a search by meaning — seconds of CPU over every vector — never delays a webhook or an alert ([CLI docs](../src/itgraph/README.md#mcp)). It reaches DNS and the database alone, under its own role `itgraph_mcp`: public `seed` data, the tokens' hashes and the daily counters, and no curation column. Its Secret holds one value, the database URL with that role's password.

A token is issued in the bot: `🤖 MCP` in a subscriber's keyboard shows the status and the connection snippets, and issues or replaces the one token. The database keeps its SHA-256 hash alone; the raw token is shown once. Per Moscow day the server counts, per subscriber, calls and refusals in three buckets — `vector` (search by meaning), `transcript`, `read` — and nothing of a request: no query text, argument or result.

| Input | Value |
|---|---|
| `itgraph_mcp_postgres_password` | The `itgraph_mcp` role's password: 20 or more letters and digits, required. The role sets it in place and restarts `itgraph-mcp` alone when it changes |
| `itgraph_mcp_public_host`, `itgraph_mcp_public_path` | The optional public route: a bare host, and a path of one segment (`/itgraph-mcp` by default) or empty, for `/mcp` and `/healthz` on the name itself — the bot's route needs its path, this one does not ([The bot's public route](#the-bots-public-route)). An empty host means no Ingress, and the Service stays `ClusterIP` |
| `itgraph_mcp_daily_vector_limit`, `itgraph_mcp_daily_transcript_limit`, `itgraph_mcp_daily_read_limit` | Calls a subscriber may make per bucket in a Moscow day: `50`, `60`, `300` |
| `itgraph_mcp_rate_per_minute`, `itgraph_mcp_vector_rate_per_minute` | Calls a subscriber may make in a minute: `20` in all, `6` of them in `vector` |
| `itgraph_mcp_max_concurrent_vector` | Searches by meaning the server runs at once, for all subscribers together: `2`. A call that finds them busy is refused `busy` and spends nothing |

A route belongs to an environment that collects — one is refused where `itgraph_tg_collection` is false — and exposes two paths, `<path>/mcp` and `<path>/healthz`: `/mcp` and `/healthz` on the name itself where the path is empty, and under the path, stripped on the way in, where it is not. The ingress controller's pods alone are admitted to port `8080`. On the bot's host the path must differ from the bot's, and the bot's certificate serves both; on a host of its own the route brings `Certificate/itgraph-mcp-tls`. The bot is given the route's address as `MCP_PUBLIC_URL`, for its snippets. Moving a route to the host's root takes away the middleware its path needed, as a removed route takes away its objects.

**Rollout:**
1. The password reaches every environment from the infrastructure repository, where it derives from the vault seed as the other database roles' passwords do; no vault holds it.
2. Deploy (test → prod). In test there is no route: the server runs, and `/healthz` and `/mcp` are asked inside the cluster.
3. Give production its route in the inventory, and read the run with `--check --diff` for the Ingress, the middleware and the certificate.
4. Check it from outside: `https://<host><path>/healthz` answers `200`, and a real client (Cursor, Claude Code, Kilo Code) connects with a token the bot issued.

A restore clears `mcp_tokens` and `mcp_usage_days`, and `readback.sql` fails a copy that still holds a row of either. The daily counters and the number of active tokens are on the dashboard of the infrastructure repository; whether the pod runs, restarts or holds its memory is the shared workload alerts'.


## Monitoring

`itgraph metrics` serves Prometheus series on port 9090, `GET /metrics` (returning 503 if Postgres is unreachable). It runs as a standalone read-only process, so that the collector opens no listening port and the bot's one port is HTTP `8080` — its health check, and its webhook where it has a public route — which serves no series. It computes every series at scrape time from the database, and never contacts Telegram, YouTube, or B2.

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
| `itgraph_radar_alerts_oldest_undelivered_seconds` | age of the oldest undelivered radar alert; copies closed unsent count in neither radar series |
| `itgraph_radar_alerts_failing` | how many radar alerts are undelivered past the failure attempt threshold |
| `itgraph_baselines_completed_timestamp_seconds{platform}` | when the platform's last baseline recomputation finished; `0` if never |
| `itgraph_baselines_channels{platform,state}` | how many channels were `in_scope` and `with_baseline` in that run |
| `itgraph_youtube_weekly_list_computed_timestamp_seconds{route}` | when the latest weekly list for that language was computed; `0` if never |
| `itgraph_youtube_weekly_list_delivered_timestamp_seconds{route}` | when the latest weekly list for that language was delivered; `0` if never |
| `itgraph_telegram_weekly_list_computed_timestamp_seconds` | when the latest Telegram weekly list was computed; `0` if never |
| `itgraph_telegram_weekly_list_delivered_timestamp_seconds` | when the latest Telegram weekly list was delivered; `0` if never |
| `itgraph_mcp_active_tokens` | how many MCP tokens are unrevoked and belong to active subscribers |
| `itgraph_mcp_calls_today{bucket}` | calls charged in the current Moscow day, by bucket (`vector`, `transcript`, `read`); reset at Moscow midnight |
| `itgraph_mcp_quota_refusals_today{bucket}` | calls refused because the day's limit of that bucket was spent |
| `itgraph_mcp_busy_refusals_today` | searches by meaning refused because the server already ran its cap of them; they spend nothing |
| `itgraph_mcp_last_call_timestamp_seconds` | when a token was last used; `0` if never |
| `itgraph_youtube_rising_lookups_timestamp_seconds` | when the last scheduled `itgraph-yt-lookup` pass finished; `0` if never |

The process connects as `itgraph_metrics` (read-only over operational columns only — no titles, handles, descriptions, scores, or references; all label values are code constants). Alert rules and dashboards live in the infrastructure repository; workload alerts go to the shared monitoring bot.

### Triage

- **Subtitles & channel links:** `itgraph_youtube_subtitles_halted == 1` stops both passes while schedules keep logging halted runs; persistent `failed` timestamps point to a broken route/extractor or a single failing video ID in `yt_subtitle_runs.error`. See [Subtitles](#subtitles).
- **Summaries:** `itgraph_youtube_summaries_halted == 1` means an auth/billing/plan halt; `rate_limited` auto-recovers after `wait_until`; persistent `failed` means 3 consecutive refusals or a broken route on the video ID named in `yt_summary_runs.error`. See [Summaries](#summaries).
- **Collector & seed backfills:**
  - `ItgraphCollectionStalled` fires after 30m without a poll outside quiet hours.
  - `itgraph_telegram_oldest_awaiting_history_seconds > 86400`: usually missing peer cache (`itgraph tg channels --backfill` shows `skipped` / `no cached peer`). Run `itgraph tg resolve <tg_id>` (or check [Telegram session](#telegram-session)); the loop retries hourly.
  - `itgraph_telegram_resolutions_24h{command="watch"} > 10`: resolution-cap leak in the loop (manual `resolve`/`add` may legitimately exceed 10). Immediately stop the collector (`scripts/on-host.sh --loop stop`), inspect `tg_flood_events` and `SELECT command, kind, outcome, requested_at FROM tg_resolutions ORDER BY requested_at DESC`, and inspect `tg rising`. Leave stopped until fixed.
- **Baselines, weekly lists & lookups:**
  - Stale `itgraph_baselines_completed_timestamp_seconds` (>2d): inspect `itgraph-tg-baselines` / `itgraph-yt-baselines` Job logs.
  - Missing Monday list (`*_weekly_list_*_timestamp_seconds` >7d 6h): if `computed` is stale, check `itgraph-{tg,yt}-weekly` logs; if `delivered` is stale, check `attempts`/`last_error` in `tg_weekly_lists` / `yt_weekly_lists` and bot logs (without `ALERT_CHAT_ID`, lists wait). Never recompute the same week; preview safely via `kubectl create job --from=cronjob/itgraph-tg-weekly ... -- weekly --preview`.
  - Stale `itgraph_youtube_rising_lookups_timestamp_seconds` (>25h): inspect `itgraph-yt-lookup` logs and `yt_lookup_runs.error`.
- **Rising offers (`tg-offer` & `yt-offer`, 11:00 MSK):**
  - `*_rising_offers_computed_timestamp_seconds` >24h → inspect `itgraph-{tg,yt}-offer` Job logs (empty days still update this metric).
  - `*_oldest_undelivered_seconds` growing outside quiet hours → check `attempts`/`last_error` in `tg_rising_offers` / `yt_rising_offers` and bot logs.
  - Both healthy and nothing sent → nothing qualified today (`scripts/on-host.sh tg rising` / `yt rising`).
  - `*_oldest_unapplied_seconds` growing → inspect the `reviews` container of `itgraph-detect` or run `scripts/on-host.sh apply-reviews` (`applied = false` is expected if already curated via `mark`).
- **Possible families (`itgraph-offer-families`, every 15m):** no dedicated metrics yet (failures show as failed CronJobs); cross-platform cards go to the Telegram topic, and `reviews` in `itgraph-detect` applies presses within 15m.
  - *Pair on `affiliates` list but no card sent:* `0 raised` is normal once offered. Check `tg_affiliation_offers` / `yt_affiliation_offers` / `affiliation_offers` (`channel_a`/`channel_b`, or `tg_channel_id`/`yt_channel_id`):
    - `withdrawn_at` set → next run re-raises it;
    - `delivered_at` null + `attempts`/`last_error` → bot send failure;
    - `delivered_at` null + no error → waiting for quiet hours or for `tg watch` to resolve a TG channel with no username yet (YT never waits);
    - no row at all for a seed-touching pair → `itgraph-offer-families` hasn't finished or failed.
  - *Pressed button didn't land:* `scripts/on-host.sh apply-reviews` logs applied vs skipped counts. `applied = false` with `applied_at` set (or `review_applied` / `review_tg_applied` / `review_yt_applied`) is intentional when already decided another way, withdrawn (bot answers «решение отозвано»), or on `cross` when the parent pair's decision failed to apply. Otherwise inspect `itgraph-detect`'s `reviews` container.
- **Second wind (shadow mode):** computed and stored on weekly lists (`--preview` prints it, bot omits it). Enabling or changing thresholds requires a code release in `config.py` (never a ConfigMap edit or role input) so stored list metadata matches pinned code. Test new thresholds only via `--preview` in the test environment with `WEEKLY_SECOND_WIND_ACCELERATION` and `WEEKLY_SECOND_WIND_NORM_SHARE` (prefixed `YOUTUBE_` for YouTube).
