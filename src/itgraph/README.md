# itgraph

**English** | [Русский](README.ru.md)

CLI tool for collecting and curating a database of IT Telegram channels: inventory, history download into the raw layer, and the repost and mention graph.

All commands are run from the repository root. Project overview — in the [root README](../../README.md).

Workflow: `login` → `dump-dialogs` / `add` → `mark` → `backfill` → `metadata` → `derive` ↔ `resolve` → `affiliates` / `family`.

- [Requirements](#requirements) · [Installation](#installation) · [Database](#database) · [Backups](#backups) · [Off-site backups](#off-site-backups) · [Telegram authorization](#telegram-authorization) · [Proxy](#proxy)
- [Channel inventory](#channel-inventory) — `dump-dialogs`, `channels`, `mark`, `add`
- [History collection](#history-collection) — `backfill`, `floods`
- [Channel metadata](#channel-metadata) — `metadata`
- [Graph: reposts and mentions](#graph-reposts-and-mentions) — `derive`, `resolve`
- [Affiliated channels](#affiliated-channels) — `affiliates`, `family`, `offer-families`

## Requirements
- [uv](https://docs.astral.sh/uv/) — manages the Python environment; never invoke `python` or `pip` directly
- Python **3.14.3**, pinned to an exact version in `.python-version`. Not `3.14`: on a machine without a released 3.14, uv picks a beta under that spec, and `pydantic` crashes on import on `3.14.0b2` (`_eval_type() got an unexpected keyword argument 'prefer_fwd_module'`). Having the exact same interpreter on every machine is why the pin exists in the first place
- Docker (for Postgres)
- `api_id` and `api_hash` from [my.telegram.org](https://my.telegram.org)

## Installation

```bash
uv sync
cp .env.example .env   # fill in TELEGRAM_API_ID and TELEGRAM_API_HASH
```

`TELEGRAM_API_ID` and `TELEGRAM_API_HASH` are needed only by commands that connect to Telegram: `login`, `dump-dialogs`, `add`, `backfill`, `resolve`, `metadata`, `watch`. Without them, settings load and everything else works, while those commands refuse to run and name both settings. You cannot set only one of the two. `DATABASE_URL` is required by everything.

On the collection host, each process receives only its own credentials: the bot gets neither Telegram API credentials nor B2 and YouTube keys, and its `DATABASE_URL` points to its own database role.

### Database

```bash
docker compose up -d          # Postgres on port 5433
uv run alembic upgrade head   # apply schema
```

Schema downgrades are blocked on the working database: `alembic downgrade` drops tables along with channel curation, and the URL comes from the environment — meaning the safe command and the destructive one are typed the exact same way. Downgrade is therefore allowed only on a scratch database whose name ends in `_test`:

```bash
# preview what a downgrade would do without touching anything
uv run alembic downgrade --sql head:base

# verify a migration on a scratch database
DATABASE_URL=postgresql+asyncpg://itgraph:itgraph@localhost:5433/itgraph_scratch_test \
  uv run alembic downgrade base
```

If you truly need to downgrade the working database, take a full backup first (`uv run itgraph backup --full`), then set `ITGRAPH_ALLOW_DESTRUCTIVE=1` for that single run.

### Backups

Channel curation is manual work that cannot be reconstructed by any other means: a channel can be re-downloaded, but a decision of "this one is in scope, that one is out" cannot. Backups therefore run on two scheduled tiers, a third tier runs on every migration, and every backup is **verified by reading** — a file that cannot be read by `pg_restore` does not count as a backup and is not credited.

| tier | what | frequency | retention |
|---|---|---|---|
| `daily/` | `tg_channels` + `tg_backfill_state` + `tg_affiliation_candidates` + `yt_channels` + `yt_search_queries` + `yt_affiliation_candidates` | every 20 hours | 30 copies |
| `weekly/` | entire database, including the Telegram raw layer | once a week | all copies within 28 days, at least 4 copies |
| `premigration/` | entire database | before every `alembic upgrade` on a database with tables | last 5, by count |

Full backups are retained by age rather than count: `itgraph backup --full` writes its dump into the same `weekly/` directory, and count-based pruning would let several manual runs in one day evict every weekly backup. That happened on November 1, 2026 with three migrations while migration dumps still went to `weekly/`; migration dumps now have their own tier, `premigration/`. The four newest copies are kept even if older than 28 days, in case backups were not taken for a while. Pre-migration dumps taken before that tier existed remain in `weekly/` as `full-…` and age out under the same 28-day rule.

YouTube tables go into the full dump intact like all other tables: counter snapshots (`yt_raw_video_stats`) are a time series that cannot be re-downloaded. Search queries (`yt_search_queries`) are your words and dates, so they also live in the daily backup alongside curation. Channel family decisions (`tg_affiliation_candidates`, `yt_affiliation_candidates`) are manual work as well — every confirmed and rejected pair on both platforms; the detection runs that proposed them are recomputed from scratch.

Backups live outside the repository: a dump contains your subscriptions. On the operator's machine this is `~/itgraph-backups`; on the collection host it is the `itgraph-backups` volume, which outlives deleting and recreating any workload in the namespace, the database included (`BACKUP_DIR` points there). Filenames use UTC with a `Z` suffix — a dump taken at 13:08 Moscow time is named `...T100802Z`.

PostgreSQL utilities do not need to be installed on the host anywhere: on the collection host, `pg_dump`, `pg_restore --list`, and `psql` come from the application image and run as local processes against the address in `DATABASE_URL`; on the operator's machine they are the same binaries, run via `docker exec` inside the Compose container.

Next to the dumps, each tier maintains a symlink to its newest **verified** dump — `weekly/full-LATEST.dump`, `daily/inventory-LATEST.dump`, and `premigration/premigration-LATEST.dump`. This lets a restore refer to a fixed path instead of picking a file by eye: picking yesterday's dump for a move means losing a day of counter snapshots, which, unlike message history, cannot be rebuilt. The symlink is relative, so it survives copying the directory to another machine.

```bash
uv run itgraph backup             # take whatever is due
uv run itgraph backup --full      # full dump right now
uv run itgraph backup --inventory # curation tables only
```

On the collection host, scheduled backups run as the role's `itgraph-backup` CronJob. On a laptop that is up to the operator: a fixed hour there is "whenever the lid is closed", so the command checks dump ages on disk and takes whatever is due; an extra invocation is free.

In addition, a full database dump is taken automatically before every `alembic upgrade` on a working database — into its own tier, `premigration/`. The schedule ignores it: it neither delays the weekly dump nor evicts it. It is not uploaded off-site from the host (see [Off-site backups](#off-site-backups)). The last five are kept regardless of age (`backup_keep_premigration`). If the backup fails, the migration refuses to run — override once with `ITGRAPH_SKIP_BACKUP=1`.

There is one exception: a database that has no tables yet. That is the first `alembic upgrade` on a fresh installation — there is nothing to lose, and `pg_dump` of an empty database produces an archive with zero entries, which verification rightly rejects as a failed backup. Schema setup on a clean database therefore skips the dump; a single table is enough to make the backup mandatory again. `make backup` has no such exception: an empty database there is the news.

#### Restore

Run through the procedure at least once — an untested restore is not a backup.

```bash
# restore a backup into a separate database and inspect it
docker compose exec -T postgres psql -U itgraph -d postgres \
  -c 'CREATE DATABASE itgraph_restore_test'
docker compose exec -T postgres bash -c \
  'cat > /tmp/r.dump && pg_restore -U itgraph -d itgraph_restore_test --no-owner /tmp/r.dump' \
  < ~/itgraph-backups/weekly/full-LATEST.dump
docker compose exec -T postgres psql -U itgraph -d itgraph_restore_test \
  -c 'SELECT status, count(*) FROM tg_channels GROUP BY status'
```

Restoring on top of the working database only makes sense once you already know exactly what was lost: `pg_restore --data-only --table=tg_channels` loads rows back without touching the schema. If you need the whole database, take whichever is newer between `weekly/full-LATEST.dump` and `premigration/premigration-LATEST.dump` — and after a failed migration specifically the second one: the full backup may be up to a week older, and that week of snapshots would be lost.

**Dumps taken before the Telegram table rename.** Starting with revision `e4df494b6fc4`, Telegram tables and Telegram-only enum types carry the `tg_` prefix. An older dump uses the old names: restored as above, it answers `FROM channels` rather than `FROM tg_channels`. A full dump is unaffected — migrating to head renames it like any old database. A daily dump breaks: `--data-only --table=tg_channels` finds nothing in it. Funnel its rows through a separate database that migrations walk across the rename:

```bash
# database at the revision right before the rename; name must end in `_test`
docker compose exec -T postgres psql -U itgraph -d postgres -c 'CREATE DATABASE itgraph_inventory_test'
DATABASE_URL=postgresql+asyncpg://itgraph:PASSWORD@localhost:5433/itgraph_inventory_test uv run alembic upgrade b092acf2a3ff
# rows from the old dump into it, then run the rename
docker compose exec -T postgres bash -c \
  'cat > /tmp/i.dump && pg_restore -U itgraph -d itgraph_inventory_test --data-only /tmp/i.dump' \
  < ~/itgraph-backups/daily/inventory-OLD.dump
DATABASE_URL=postgresql+asyncpg://itgraph:PASSWORD@localhost:5433/itgraph_inventory_test uv run alembic upgrade head
# and under the new names into the working database
docker compose exec -T postgres bash -c \
  'pg_dump -U itgraph -d itgraph_inventory_test --data-only --table=tg_channels --table=tg_backfill_state | psql -U itgraph -d itgraph'
```

Daily backups live for `backup_keep_inventory` days (30), so a month after the rename none remain.

##### On the collection host

There, backups live in the `itgraph-backups` volume, and `pg_restore` is inside the Postgres pod. A restore rehearsal is a single command in the test environment: the latest full dump, row-count verification of every table against the dump, a migration stripping people from payloads if the dump predates it, copy neutralisation, and real writes through the running service (`deploy/runbook.md`, "Restore").

Restoring on top of the working database is the path the role points to when it stops on a database with untyped columns. The dump streams from a pod mounting the backup volume directly into the Postgres pod, leaving no files on the host itself. First stop everything that writes: the collector, the bot, and all CronJobs.

```bash
scripts/on-host.sh --loop stop
ssh YOU@HOST 'sudo k3s kubectl -n itgraph scale deploy/itgraph-bot --replicas=0'
ssh YOU@HOST 'for job in $(sudo k3s kubectl -n itgraph get cronjobs -o name); do sudo k3s kubectl -n itgraph patch "$job" --type=merge -p "{\"spec\": {\"suspend\": true}}"; done'
```

A short-lived Job mounting the backup volume reads the dump — the same one `scripts/on-host.sh --backups` uses. Two tiers hold the full database: weekly `weekly/` and `premigration/` (the dump taken before each migration). Pick whichever is newer, and after a failed migration specifically `premigration/`: `full-LATEST.dump` may be up to a week older, costing a week of snapshots. Which is newer is visible from the filenames the symlinks point to:

```bash
job=$(ssh YOU@HOST "sudo k3s kubectl -n itgraph get configmap itgraph-console -o 'jsonpath={.data.backups\.json}' | sudo k3s kubectl -n itgraph create -f - -o name")
ssh YOU@HOST "sudo k3s kubectl -n itgraph wait --for=condition=Ready pod -l batch.kubernetes.io/job-name=${job#*/} --timeout=180s"
ssh YOU@HOST "sudo k3s kubectl -n itgraph exec $job -c itgraph -- ls -l /backups/weekly/full-LATEST.dump /backups/premigration/premigration-LATEST.dump"
dump=/backups/premigration/premigration-LATEST.dump   # or /backups/weekly/full-LATEST.dump if newer
ssh -T YOU@HOST "sudo k3s kubectl -n itgraph exec $job -c itgraph -- cat $dump | sudo k3s kubectl -n itgraph exec -i statefulset/itgraph-postgres -c postgres -- bash -euo pipefail -c 'rc=0; pg_restore -U itgraph -d itgraph --no-owner --clean --if-exists || rc=\$?; cat >/dev/null; exit \$rc'"
ssh YOU@HOST "sudo k3s kubectl -n itgraph delete $job"
```

`cat >/dev/null` after `pg_restore` is not decoration: `pg_restore` can stop reading the pipe before EOF, and unread trailing data exceeding the buffer hangs `kubectl exec` permanently — even after the restore inside the pod has finished. The exit code remains whatever `pg_restore` returned.

Afterward, unsuspend the CronJobs, run `scripts/on-host.sh --loop start`, and run the role: it checks database consistency, migrates the schema if the dump is older than the code, starts the bot, and verifies everything works. Each `LATEST` is the newest **verified** dump of its tier, not merely the newest file.

**A full dump older than the Telegram table rename (revision `e4df494b6fc4`) cannot be restored that way.** `--clean` only drops what is named in the dump: old `channels`, `raw_messages`, and the rest would land beside `tg_*`, `alembic_version` would roll back, and the next migration would crash on table names that are already taken. Such a dump goes into an empty database, the way rehearsal does — instead of `pg_restore … --clean --if-exists` in the command above:

```bash
… | sudo k3s kubectl -n itgraph exec -i statefulset/itgraph-postgres -c postgres -- bash -euo pipefail -c 'export PGUSER=itgraph; dropdb --force itgraph; createdb -O itgraph itgraph; rc=0; pg_restore --exit-on-error --no-owner -d itgraph || rc=\$?; cat >/dev/null; exit \$rc'
```

Everything after that is the same: the role migrates the schema across the rename. So that `full-LATEST.dump` stops being that kind of dump on deploy day rather than a week later, take a full dump right after deploying that revision to production: `scripts/on-host.sh --backups backup --full`.

After restoring from a full dump, YouTube data is intact: channels, videos, snapshots, upload history, and walk records. Restoring from a daily backup brings back only curation and search queries; `itgraph yt refresh` restores channel titles, the next `yt watch` brings current videos, and the `itgraph-yt-backfill` CronJob recovers upload history if enabled (about 430 quota units for 100 channels and 2,140 for 500). Snapshots taken before the restore are lost in that case.

### Off-site backups

A copy on the volume survives recreating any workload, but not losing the host itself, so every **verified** inventory and full backup — manual runs included — is also uploaded off-site, encrypted. A copy that fails `pg_restore --list` is never uploaded: there is no point shipping an archive that cannot be read locally.

The pre-migration dump stays on the host. Storage budget is the schedule multiplied by retention, and this tier has no schedule: as many migrations as you run, that many copies. While those dumps went to `weekly/` and were uploaded alongside full backups, fifteen copies in 17 days filled the free tier (November 17, 2026). Losing the host loses whatever is not in the latest off-site full backup — up to a week of counter snapshots; that is the accepted cost.

The upload pass runs at the end of every `itgraph backup` on the collection host and picks up every local verified backup younger than seven days that is not yet in the store — inventory and full alike, nothing from `premigration/`. Transient B2 failures — 408, 429, 500, 503 (such as `no tomes available`), or a dropped connection — retry up to five times with a fresh upload URL and delays of 1, 2, 4, 8 seconds, as B2 docs advise. A failed upload leaves local backups and pruning untouched; it fails the run naming every unuploaded copy, and the next run retries.

The store is a private Backblaze B2 bucket with object names `inventory/…` and `full/…` ending in `.age`, never reused: a new backup never takes an old one's place. Copies are encrypted with `age` on the host using the public recipient key `itgraph_backup_age_recipient`; the paired identity lives only in the operator's password manager, so the host cannot decrypt its own backups. The host's B2 key can only upload files and list names (`listFiles`, `writeFiles`): it cannot delete, overwrite, or download a backup. Retention is handled by the bucket, not us: lifecycle rules hide `inventory/` after 30 days, `full/` after 28, and delete the day after hiding; local pruning does not touch the bucket. Account billing caps are set to $0 — exceeding the free tier fails the upload (`cap_exceeded`) instead of charging money.

#### Restoring from an off-site backup

Run from the operator's machine where the `age` identity lives; downloading needs a key with `readFiles` — the host key cannot read, by design.

```bash
# download a copy from the bucket (B2 console or `b2` CLI) and decrypt with your identity
b2 download-file-by-name <bucket> full/full-20261019T080000Z.dump.age /tmp/full.dump.age
age -d -i <identity-file-from-password-manager> -o /tmp/full.dump /tmp/full.dump.age

# the copy must read cleanly as an archive — and match the original dump byte for byte
pg_restore --list /tmp/full.dump | head

# restore into a scratch database whose name must end in `_test`
docker compose exec -T postgres psql -U itgraph -d postgres \
  -c 'CREATE DATABASE itgraph_restore_test'
docker compose exec -T postgres bash -c \
  'cat > /tmp/r.dump && pg_restore -U itgraph -d itgraph_restore_test --no-owner /tmp/r.dump' \
  < /tmp/full.dump
docker compose exec -T postgres psql -U itgraph -d itgraph_restore_test \
  -c 'SELECT status, count(*) FROM tg_channels GROUP BY status'
```

Compare the seed channel count with the count on the collection host — that is the rehearsal check. Afterward, delete `/tmp/full.dump*` and the scratch database.

### Telegram authorization

One-time operation. Data collection runs over MTProto from a regular user account rather than a bot: the Bot API cannot read channel history.

```bash
uv run itgraph tg login
```

The command asks for your phone number, the code from Telegram, and your two-factor password if enabled, and creates a session file (`TELEGRAM_SESSION`, `itgraph.session` by default).

#### If the code does not arrive

For a third-party `api_id`, Telegram sends the login code **only as a message in the "Telegram" service chat** — there is no SMS. Sometimes the server reports "sent" and the message never arrives; that cannot be fixed from the client side. When that happens, use QR login, which bypasses code delivery altogether:

```bash
uv run itgraph tg login --qr
```

A QR code appears in the terminal; on your phone open **Settings → Devices → Link Desktop Device** and scan it. The token lives for about half a minute and the command reissues it automatically — scan whichever code is currently on screen. Your two-factor password, if enabled, is asked after scanning. The result is the exact same session file as regular login.

Do not run `login` repeatedly in a loop if the code does not arrive: failed attempts accumulate on Telegram's side and trigger a multi-hour `FloodWaitError`.

**The session file is full access to your account.** It is in `.gitignore`; never commit it under any circumstances. All other commands only read an existing session and never prompt for a code: if the session is missing or logged out, the command exits non-zero and points here.

## Proxy

Required on any collection host. What matters is not "a datacenter IP" by itself — Telegram is blocked in the operator's country, so the account already connects through a commercial VPN, which is also a datacenter IP, and collected 211 thousand messages in eleven days without hitting a single limit on collection. What stands out is not a datacenter, but **an IP nobody else connects from**: a VPS's own address is used by exactly one thing, and that thing is the collector. You therefore need an exit shared with real humans: a VPN provider's SOCKS5 endpoint if available, or a residential proxy.

On the collection host that exit is not an external endpoint directly, but an xray proxy inside the namespace (`itgraph-proxy`): password-protected SOCKS input inside, and a single outbound outside — the same VPN server the laptop used, so Telegram sees no IP change across the move. The proxy has no `freedom` outbound and no fallback route, so an unreachable exit drops the connection rather than leaking the host's own IP; the bot and YouTube's Data API connect directly — the host IP poses no risk to them.

A second proxy (`itgraph-proxy-youtube`) stands beside it for one job: YouTube's subtitles are read from the site, not the Data API, and the host's own address is refused there. It is built the same way — one outbound and no routing — and has a config of its own, another password and another label (`itgraph/youtube`), so that it is changed, blanked or dropped without touching the collector's route, and no pod reaches both proxies. Only the subtitles job carries that label. It exists only where a YouTube key is configured.

If unset, connections go direct; that was the working setup on the operator's laptop, where the address was shared with real users.

```bash
PROXY_TYPE=socks5   # socks5 or http
PROXY_HOST=proxy.example.com
PROXY_PORT=1080
PROXY_USERNAME=     # optional
PROXY_PASSWORD=     # optional; never commit, same as api hash
```

Settings are validated as a whole: a host without a port, a port without a host, a username without a host, or an unknown type fails at **settings load**, before anything connects. Otherwise a half-configured setup would surface hours later on an unattended machine and look like a collector bug rather than a typo in `.env`. On the collection host, the playbook puts these values into a Secret: `itgraph-proxy`, port 1080, SOCKS username and password.

**Only MTProto and the subtitles are proxied.**

| command | what it does | route |
|---|---|---|
| `login`, `dump-dialogs`, `add`, `backfill`, `resolve`, `metadata`, `watch` | MTProto as the user account | via proxy |
| `yt subtitles` (the pass) | YouTube's site, for a video's caption tracks | via the subtitles' proxy |
| `bot` | Bot API over plain HTTPS | direct |
| every other `yt` command | the Data API with a key | direct |
| `derive`, `alerts`, `affiliates` | offline, no network | — |

The bot intentionally bypasses the proxy: it carries no ban risk, and an extra proxy in its path is just another failure point for zero gain. The Data API goes direct for the same reason.

**There is no fallback, and that is the core design choice here.** An unreachable proxy fails the command with a non-zero exit code. No `try` around the connection, no retry without proxy, no library option that falls back quietly. A proxy that silently drops to a direct connection is worse than having no proxy at all: the process keeps running, logs look green, and the whole time the account is connecting from the exact IP you meant to hide. A safety control whose failure looks like success turns a known risk into an unknown one.

The tradeoff is accepted: a broken proxy halts collection. The loop survives downtime — an eleven-hour outage already proved that; missed snapshots are dropped rather than backfilled — so an hour of proxy trouble costs an hour of early curves. An hour of unproxied collection costs a risk you can neither measure nor undo.

Which route the connection took is printed on the very first log line:

```
INFO  itgraph.tg.client Telegram route: socks5 proxy at itgraph-proxy:1080
INFO  itgraph.tg.client Telegram route: direct, no proxy configured
```

This is the only way to tell a proxied deployment apart from one whose `.env` did not make it: in the second case everything works, nothing fails, and the IP is wrong. Passwords are never logged.

### Moving to another machine

**Copy the session file; do not run `login` again.** This is not convenience, it is a cost measured in days of collection: `itgraph.session` is not just the auth key, it is also the peer cache where `backfill` and `metadata` get `access_hash`. A fresh session lacks it, so all seed channels will be marked `skipped` until `resolve` works through them — and `resolve` is rate-limited to a couple hundred usernames per day. See [Session file and what happens if you lose it](#session-file-and-what-happens-if-you-lose-it).

Changing the IP of an **already-authorized** session does not require re-authorization — it looks identical to switching VPN regions, which happens anyway. Confirmation is only triggered by a **new login** from an unfamiliar location, which is precisely the scenario we avoid. Keep `DEVICE_MODEL`, `SYSTEM_VERSION`, and `APP_VERSION` unchanged when moving.

## Channel inventory

Nothing can be collected until there is a list of channels to collect from. The list comes from your own subscriptions and is curated manually.

```bash
uv run itgraph tg dump-dialogs   # import public subscriptions
uv run itgraph tg channels       # status summary + full list
uv run itgraph tg mark <tg_id|@username> --seed|--maybe|--reject ...
```

A channel can be addressed by numeric `tg_id` or username — with or without `@`, case-insensitive. If a username somehow belongs to two channels in the inventory (the old owner has not been re-imported yet), the command refuses to guess and asks for the numeric ID.

Only publicly addressable entities enter the inventory: channels and supergroups with a username. Private dialogs, legacy basic groups (`Chat`), and channels without a username are skipped — the command prints only their count, without names. Private chats never enter the database.

`dump-dialogs` is idempotent: re-running it updates usernames and channel titles without touching curation. Channels are never deleted — unsubscribing from a channel does not remove it from the inventory, and rejected channels stay in the database as labeled data for a future candidate classifier.

### Curation workflow

```bash
uv run itgraph tg dump-dialogs
uv run itgraph tg channels --status candidate

# an author's IT channel about their work — promote to seed
uv run itgraph tg mark 1234567890 --seed --kind personal

# job feed — same thing by username
uv run itgraph tg mark @example_jobs --seed --kind vacancies

# off-topic — reject, reason is required
uv run itgraph tg mark 1234567892 --reject --reason crypto --note "trading signals"

# unsure, revisit later
uv run itgraph tg mark 1234567893 --maybe

uv run itgraph tg channels        # how many remain unreviewed
```

`--kind` values: `personal`, `aggregator`, `company`, `vacancies`, `media`, `community`, `event`. This describes what the channel **is**, not what topics it posts about.

`--reason` values: `not_it`, `adjacent`, `crypto`, `infobiz`, `ads`, `content_farm`, `other_scene`. Any reason can carry a free-text `--note`.

### Adding channels by name

`dump-dialogs` pulls what the account subscribes to; `resolve` pulls what turned up in links. Channels you already know about enter through a third door:

```bash
uv run itgraph tg add @example_channel
uv run itgraph tg add --from-file channels.txt --limit 25
```

**Subscribing is unnecessary, and never was cheaper.** To open a channel by name, any client still has to spend `contacts.resolveUsername` — the exact same request this command makes. Subscribing adds `channels.joinChannel` on top, the single strongest ban signal available, and buys nothing in return. It also drags the entire public dialog list of whichever account subscribed into the inventory. `add` joins nothing and never reads dialog lists.

File format is one name per line; blank lines and `#` comments are ignored, so you can keep notes alongside names. Accepted forms: `name`, `@name`, and links `t.me/name`, `t.me/s/name`, `t.me/name/123`. Invite links (`t.me/+…`, `joinchat`) are rejected at parse time — they require a different API method and only work where the account has already been admitted. All invalid lines are reported at once with line numbers **before** the first network call: a typo on line 90 should not cost 89 lookups.

A channel already in the inventory costs zero requests. That doubles as the resume mechanism: a run interrupted at channel 60 picks up from 61 when given the same file. `--limit` counts **requests**, not lines — skipped rows are free and consume no budget.

The quota on `contacts.resolveUsername` is roughly two hundred per day, unbatched, shared with `resolve`. A hundred channels is around half the daily budget, so split larger lists across multiple passes. If that method recently hit a flood wait, the command warns before starting — without refusing to run: `tg_flood_events` records the command rather than the underlying account, and a row alone cannot tell whether the wait is still active.

Every lookup is logged in the resolution journal (`tg_resolutions`) under command `add`: timestamp, by name, and outcome — channel, not a channel, or failure (a long flood wait counts as failure too). The name itself is omitted from the journal: a name could turn out to be a person. From this journal `watch` reads its daily ceiling — `resolution_cap` resolutions per rolling 24 hours across all commands combined (see [Rising candidates](#rising-candidates)), so an `add` run consumes part of the loop's budget. `add` itself is not stopped by that ceiling.

`--seed` and `--kind` only work with names passed on the command line and are rejected alongside `--from-file`. A typo resolves to whoever holds the wrong username, and with `--seed` it would slip straight into scope unseen by a human; a list nobody re-read is the exact failure case. For file imports, curation stays the usual two steps: `itgraph tg channels --status candidate`, then `mark`.

Names that failed to resolve are printed at the end. `--failures-out failed.txt` also writes them to a file in the exact format `--from-file` reads, with the failure reason in a comment — turning the next pass's input into a byproduct instead of manual retyping. When zero failures occur, no file is created: an empty file would be ambiguous to interpret.

`add` never alters curation on an existing record — neither status, kind, nor rejection reason. Only username and title are refreshed. A channel rejected a week ago that stays in the file stays rejected.

## History collection

Curation answers which channels to collect from. `backfill` does the collecting — fetching message history into the raw layer.

```bash
uv run itgraph tg backfill --since 2026-01-01
```

You do not need to walk a new seed manually: `watch` walks it automatically, a page at a time when no poll is overdue, down to `history_walk_since` (see [walking new seeds](#walking-new-seeds)). Both use the exact same walk, sharing the same cursor and message ceiling. `backfill` remains for deeper walks and the initial pass over the inventory — and for `backfill`, as before, the watch loop must be stopped.

**The entire payload is stored as received**, except anything that names a person: user accounts (recent commenters, paid reactors, user authors, forward sources), mentions by user ID, author signatures under posts and forwards, and ID lists. `tg/payload.py` strips these before writing — scalar fields become `null`, list entries are dropped, and channels remain untouched. Nothing derived reads any of it, and there is no reason to store other people's accounts. Nothing is parsed on the way in: reposts, mentions, links, and language are computed later from those same stored rows. The reason is simple — parsing logic will change many times, whereas re-fetching history just to fix a parsing rule is far too expensive. Media files are not downloaded; only metadata inside the payload is kept.

| option | what it does | default |
|---|---|---|
| `--since` | do not fetch messages older than this date | required |
| `--limit` | process at most this many channels | all |
| `--delay` | base pause between requests, seconds | 4.0 |
| `--batch-size` | messages per request | 100 |
| `--max-messages` | at most this many messages per channel — ever; `0` for no cap | 2000 |

`backfill` does not touch channel descriptions or linked discussion chats — that is a separate command, [`itgraph tg metadata`](#channel-metadata), split not for neatness but because the two cost different quotas.

The `--max-messages` cap bounds a channel, not a run. Without it, a handful of high-volume news aggregators posting dozens of times a day would dominate the database — while being the least informative nodes in the graph: they repost everyone and nobody reposts them. Once a channel hits the cap, it is closed **permanently**: the walk stops and future runs skip it even with an older `--since`. The cap counts rows already in the raw layer, so messages from previous runs count toward it. The report counts these channels separately as `capped`, and `cutoff_at` records the timestamp of the oldest actually saved message rather than the date passed to `--since`.

### Careful first run

A full pass across 200+ channels is several thousand requests and **hours of runtime**. This is the project's first command that talks to Telegram at scale, so start small:

```bash
# two channels, shallow — see what actually happens
uv run itgraph tg backfill --since 2026-06-01 --limit 2

uv run itgraph tg channels --backfill   # inspect the result
```

Once everything looks sensible, gradually raise `--limit` and move `--since` earlier. Interrupting the command is safe: each channel's progress commits in the same transaction as the messages it covers — the next run resumes from where it stopped rather than starting over.

The defaults are intentionally slow. Speeding up `--delay` without good reason gains nothing: Telegram rate limits apply per account, so rushing saves no quota and just looks automated.

**An initial pass over the whole inventory takes hours, not days.** This section used to say "several days": each channel previously cost two daily-quota requests before fetching its first message, so walking a couple hundred channels hit a daily counter that no amount of sleeping could shrink. Now history walking spends zero daily-quota calls — `messages.getHistory` is burst-limited rather than day-limited — so runtime is bounded only by time. Figure a couple of seconds per hundred messages plus inter-channel pauses.

Interrupting is still safe, and `--limit` is still there: it helps inspect behavior before turning the command loose on the full inventory.

### Pacing

The delay before each request is not fixed. It is sampled uniformly around `--delay` (±50%, i.e. `[2, 6]` seconds at the default), and occasionally — roughly once every fifty requests — replaced by a long pause of 20–60 seconds. Between channels there is a separate 10–40 second pause — a boundary where previously there was no pause at all.

Keep clear what solves what. Jitter does not reduce the **count** of requests per day, so it does nothing for daily counters — it is cheap camouflage, not protection. Daily quota is saved not by jitter, but by removing quota-bearing calls from the walk: peers come from the session cache, and descriptions plus linked chats moved to [`itgraph tg metadata`](#channel-metadata). On top of that, a long `FloodWait` aborts the run instead of sitting idle in it for a day.

| setting (`.env`) | what it controls | default |
|---|---|---|
| `pacing_jitter` | width of the jitter band around `--delay`, as a fraction of it | `0.5` |
| `pacing_long_pause_chance` | probability of a long pause instead of a normal one | `0.02` |
| `pacing_long_pause_min` / `_max` | long pause bounds, seconds | `20` / `60` |
| `backfill_channel_pause_min` / `_max` | pause between channels, seconds | `10` / `40` |
| `flood_abort_threshold` | `FloodWait` above this aborts the run instead of sleeping | `1800` |
| `request_timeout_seconds` | how long to wait for **one request** before aborting it | `180` |
| `channel_metadata_max_age_days` | how many days a stored channel description stays fresh | `30` |

`request_timeout_seconds` bounds only the request itself — waiting out a flood limit sits outside it and remains unbounded. It must be larger than `flood_sleep_threshold` (Telethon sleeps through short waits **inside** a request), or settings validation fails.

Leave these untouched during normal operation. The time to adjust them is after an incident: hit a long `FloodWait` → raise the inter-channel pause; collecting channels that constantly rewrite their descriptions → lower `channel_metadata_max_age_days`.

### Reading collection state

```bash
uv run itgraph tg channels --backfill
```

The last column shows how far collection has progressed:

| value | meaning |
|---|---|
| `-` | channel has not been touched yet |
| `running` | currently running, or the previous run was interrupted |
| `complete to 2026-01-01` | history collected back to this date |
| `skipped` | not collected, and not due to an error: missing username, or the session file does not know this channel (see [session file](#session-file-and-what-happens-if-you-lose-it)) |
| `failed/permanent` | channel is private, deleted, or its username no longer resolves; will not be retried |
| `failed/transient` | network, timeout, or server error; the next run will retry |

Re-running with the same date skips already-collected channels. Running with an **earlier** date does not skip them — it continues deeper, allowing you to expand the window incrementally.

On a `FloodWaitError` shorter than `flood_abort_threshold` (30 minutes by default), the command honestly sleeps as long as Telegram specifies and retries the same request. No alternate session or account exists anywhere on this path: evading a rate limit is what turns throttling into a ban.

### What to do if a run stops on its own

Waits longer than the threshold are not slept out in-process. The command prints its normal summary (actual committed work already saved), prints to stderr how long to wait and when work can resume, and exits with status 1:

```
completed 34, capped 2, skipped 1, failed 0; 5120 new messages; 12 channels awaiting `itgraph tg metadata`
FloodWait of 86400s exceeds the 1800s halt threshold; stopping.
Work may resume after 2026-07-27 14:05 UTC.
```

There is only one thing to do: wait until the stated time and run the same command again. The walk resumes from its saved cursor like after any interruption; the channel it stopped on is not marked failed and is not dropped from future runs. The non-zero exit code prevents a halted scheduled run from looking successful.

The trailing clause reports how many channels await `itgraph tg metadata`. It prints whenever there are any, computed from the database with zero network calls.

A day-long wait on this command now signals something new rather than the old daily quota: history walking no longer touches quota-bearing methods. Check `tg_flood_events` to see which method triggered it before changing settings.

### What exactly hit the limit

Every flood wait is recorded in `tg_flood_events` along with the method that triggered it. There is no separate CLI command to read it: inspect it through the reader tunnel like any other table.

Why this table exists: each command now owns its own quota-bearing method, and the `command` column makes that invariant **verifiable**.

| command | what it spends | daily quota |
|---|---|---|
| `resolve` | `contacts.resolveUsername`, `channels.getChannels` | yes, and the strictest — around a couple hundred per day, unbatched |
| `metadata` | `channels.getFullChannel` | yes |
| `backfill` | `messages.getHistory` | no — burst-limited, waits are seconds |

A `ResolveUsernameRequest` logged under `backfill` or `metadata` is not a curiosity — it is a regression: both must read peers from the session cache instead of resolving usernames. That check is the entire reason the `command` column exists; a method name alone could never catch it.

What the table does **not** tell you:

- **A row does not prove a request went over the wire.** Telethon tracks waits per method internally and rejects calls to a method still under cooldown — raising the exact same `FloodWaitError`. The exception itself cannot distinguish the two, so the table does not try: counting rows as spent requests overcounts actual traffic.
- **Short waits are absent.** Anything shorter than `flood_sleep_threshold` (60 seconds) is slept through silently inside Telethon and never reaches the table. Yet a rising rate of short waits is the early sign that throttling has begun, and it is invisible here.

### Session file and what happens if you lose it

A channel is addressed by its `access_hash`, issued **per account**. The database stores only `tg_id` and username; hashes live in the session file where Telethon caches them as it encounters channels — during `dump-dialogs` and `resolve`.

`backfill` and `metadata` pull peers **exclusively from there** and never go to the network for one. That keeps both out of daily quota, with one tradeoff: a channel unknown to the session file is **skipped** — with status `skipped` and a recorded reason — rather than quietly resolved. Skipping does not mark the channel failed and does not remove it from collection scope; the next run with a warmed cache collects it as usual.

Practical takeaway: losing `itgraph.session` **loses no data**, but until `dump-dialogs` (for subscriptions) or `resolve` (for channels found via links) warms the cache again, collection will skip channels. If a `backfill` run suddenly reports dozens of `skipped` channels, look here first.

Do not back up the session file: it is full account access.

## Channel metadata

A channel's description and linked discussion chat arrive in one request — `channels.getFullChannel`. It is not cached, so every call goes over the wire and counts against a **daily quota**. Two hundred channels would spend two hundred daily-quota requests just to re-read descriptions that change once every few months.

That is why it is its own command rather than a step inside history collection:

```bash
uv run itgraph tg metadata --limit 50
```

| option | what it does | default |
|---|---|---|
| `--limit` | fetch at most this many channels | all that are due |
| `--delay` | base pause between requests, seconds | 4.0 |
| `--refresh` | re-fetch all channels, even those whose stored description is still fresh | off |

Freshness uses `channel_metadata_max_age_days` (30 by default). Channels whose description is newer than that are silently skipped; `--refresh` is how you say "I know the stored copy is stale."

**Why split them.** When metadata ran before every walk, hitting its quota prevented history collection too — the expensive pass dragged the cheap one down with it. Now `metadata` can halt on the very first channel and the next `backfill` still walks the entire inventory. That is exactly what `test_a_halted_metadata_pass_leaves_history_collectable` verifies.

Practical cadence: `backfill` whenever needed, `metadata` roughly once a month. Splitting the first inventory pass with `--limit` is convenient; stopping early only leaves the rest of that queue for later.

Hard to forget to run it: `backfill` prints at the end of its report how many channels are waiting for it.

```
completed 34, capped 2, skipped 1, failed 0; 5120 new messages; 12 channels awaiting `itgraph tg metadata`
```

Just like `backfill`, the command skips channels missing from the session file instead of resolving their usernames: resolution belongs to [`itgraph tg resolve`](#resolve) and its budget. Flood wait behavior is the same: sleeps through short `FloodWait`s, exits with code 1 on long ones and prints when to resume.

## Real-time watching

`backfill` collects history and finishes. `watch` never finishes: it polls seed channels on schedule, appends new posts to the raw layer, and records **metric snapshots** — how many views, forwards, reactions, and comments a post has at that moment.

```bash
uv run itgraph tg watch
```

Snapshots are necessary because `tg_raw_messages` is immutable by design: the first fetch of a message wins, so live counters cannot live there. Every view count in the raw table is a single sample taken when `backfill` happened to reach the channel, on a post of arbitrary age. A spike is invisible from one sample: whether 5,000 views is high or low depends on the channel and how many hours old the post is.

### One request does two jobs

`messages.getHistory` returns each message with its counters **as of the response time**. A single window of a channel's recent history therefore answers two questions at once: whether anything new was posted, and where already-known posts currently stand. Cost is per channel per poll, not per post: a channel with four live posts updates all four in one request.

### Schedule

A post is sampled on a decaying schedule from publication — 15 minutes, 30m, 1h, 2h, 4h, 8h, 24h, 48h — and leaves the active schedule after that; beyond that point only [late readings](#late-readings) apply, which add zero requests. A channel's next poll time is the earliest scheduled reading among its live posts; for a channel with no live posts, the interval comes from its own publishing pace clamped to bounds (30 minutes to 12 hours by default).

From that follows the budget. Across a 500+ channel inventory, that is roughly 3–4k requests per day — about one request every 20–25 seconds, gentler than `backfill`.

**A missed snapshot is lost, never caught up later.** If a laptop sleeps for eight hours, on wake `watch` will not backfill the backlog: each post gets the snapshot matching its *current* age, and skipped ones simply never happened. That is a decision, not a compromise: a snapshot meant for minute 30 of a post's life taken at hour 8 is not a late early-curve sample, it is a different measurement wearing the wrong name. The cost is that posts published overnight or during downtime have no early curve; they remain measurable on later signals.

For the same reason, anything reading `tg_message_metrics` must compute age as `observed_at` minus publication time, never as "which sample number this is."

### Late readings

The fetch window is measured in messages rather than time, so posts older than 49 hours arrive in it too: on the median channel, the window reaches back roughly 17 days. Previously their counters were discarded as "done moving" — except they do still move: views grow 1.12x at the median between day one and day two. Now a post past the active horizon but younger than `watch_late_horizon_days` gets a snapshot on the first poll after each late age in `watch_late_offsets_days` if not already sampled at that age — one snapshot per poll regardless of how many offsets elapsed, stamped with the poll's own time.

This is the only snapshot in the project taken past its nominal mark — and the rule above still holds: missed early snapshots are dropped so downtime does not trigger a storm of requests, whereas a late reading costs no extra request. Late posts **never make a channel overdue and never widen the window**: a post outside the window is not read. Channels posting more than three times a day will therefore have almost no late readings.

Scoring ignores them: age bands end at the alert window, and baseline fitting uses only snapshots younger than the horizon. They feed a dedicated consumer — the "second wind" section in the weekly list.

| setting (`.env`) | what it does | default |
|---|---|---|
| `watch_late_offsets_days` | late ages in days; an empty list disables late readings | `[3, 4, 5, 7, 10, 14, 21, 30]` |
| `watch_late_horizon_days` | posts older than this are not sampled at all | `35` |

In the loop's summary line, late snapshots are included in the total and broken out separately: `polled 25, 3 new messages, 61 snapshots (9 late)`.

### Quiet hours

Polling pauses overnight: 02:00–07:00 in `watch_timezone` by default. Real user accounts sleep, this cuts a noticeable share of daily requests, and nothing in this corpus needs sub-minute reaction at four in the morning. To disable quiet hours, set `watch_quiet_from_hour` and `watch_quiet_to_hour` to the same value.

### One process holds the session

This is the first long-running process in the project, and it occupies the session file for its entire lifetime. Two processes sharing a session file means a corrupted file and, at worst, a revoked authorization, so **every networked command takes an exclusive lease**, and a command that cannot acquire it refuses to run:

```
$ uv run itgraph tg backfill --since 2026-05-01
the Telegram session itgraph.session is in use by itgraph watch pid=4131@olga-mini (since 2026-08-03 09:12).
One process at a time may hold it — two would corrupt the session file. Stop the running command (or the `itgraph tg watch` loop) and try again.
```

In practice: to run `backfill`, `metadata`, `resolve`, or `add`, stop the watch loop first. The lease is a Postgres advisory lock on a dedicated connection, so a killed process releases it automatically: nothing to clean up, no PID files.

`watch` stops on Ctrl-C or `SIGTERM` after finishing the current channel. One important caveat: the signal handler sets a flag checked **between** iterations — meaning a loop blocked inside a single `await` will not exit on `SIGTERM` at all. That is why requests have a timeout and the loop has a stall watchdog (see [disconnect handling](#what-happens-on-disconnect)); the pod's 90-second grace period is the last line of defense, not the first.

### What happens on rate limits

Short `FloodWait`s are slept out and retried like everywhere else. A long wait that causes `backfill` to exit with code 1 does **not stop the loop** here: the entire schedule shifts past the end of the wait and work continues. A batch job can afford to exit; a daemon cannot, because staying up is its job.

Rate limits are recorded in `tg_flood_events` under command `watch`. Polling and walking spend zero quota-bearing calls — peers come from the session cache, just like `backfill`. The loop's only quota-bearing calls are [resolving rising candidates](#resolving-rising-candidates), capped at `resolution_cap` per rolling day across all commands combined. A `GetFullChannelRequest` row under `watch` is therefore always a regression, while `ResolveUsernameRequest` or `GetChannelsRequest` is a regression only if loop resolutions in 24 hours exceed the cap (caught by the alert on `itgraph_telegram_resolutions_24h{command="watch"}`).

### What happens on disconnect

On August 13, 2026, the loop stopped collecting while staying up: 67 hours of `active (running)`, 551 channels overdue, zero errors in the logs after the first minute. Telegram closed the connection, Telethon began reconnecting, and the loop sent the next request right then — `send()` keeps accepting requests while reconnecting. The request went into the send queue. When reconnection eventually failed, Telethon failed only the requests already on the wire; the queued one was neither sent nor failed. Its `await` never returned.

From that come three layers, each closing one failure mode:

- **Every request has a timeout.** If it expires, the request is aborted and the connection is treated as broken and closed: the next channel will not be polled over the same dead socket. Waiting out a rate limit remains unbounded; those are separate things.
- **The loop checks the connection before every poll** and reconnects on its own. While offline, it polls nothing and **records no errors against channels**: a dropped link is not the fault of whichever channels happened to be due, and they should not drift apart in backoff over it.
- **A loop that stops making progress exits non-zero**, letting the cluster restart it. Progress means a poll that finished somehow: saved, skipped, or received an error from Telegram. The check runs in a separate task beside the loop rather than inside it: an inside check only fires when the loop reaches its next iteration, and reaching the next iteration was the exact thing that failed.

An idle run does not trigger it: an empty queue, quiet hours, and a rate-limit-shifted schedule count as normal operation, not a stall.

| setting (`.env`) | what it controls | default |
|---|---|---|
| `watch_reconnect_delay_seconds` | pause between reconnect attempts | `30` |
| `watch_stall_minutes` | how long the loop may go without finishing any poll before exiting | `30` |

### Inspecting status

```bash
uv run itgraph tg watch-status
```

```
412 channel(s) scheduled, 7 due now
oldest overdue by 0:04:31
snapshots: 118 in the last hour, 2843 in the last day, 61204 in all
```

This command takes no session lease — otherwise you could not run it while the loop is running, which is the exact moment you need it.

### Walking new seeds

Any seed whose history walk is incomplete is walked by `watch` itself — whether marked via `itgraph tg mark --seed`, `itgraph tg add --seed`, or a bot button. There is no need to stop the loop and run `backfill` manually for it.

- **How deep.** Down to `history_walk_since` — July 24, 2025 by default, the date the initial inventory was walked to. The same `backfill_max_messages` ceiling applies as in `backfill`. A channel hitting the cap is recorded as walked to its oldest saved post rather than to a date it does not have.
- **When.** One page (`backfill_batch_size` messages) at a time, and only when no poll is overdue. After each page, the loop re-checks quiet hours, the connection, and overdue polls. Pre-request pacing matches `backfill`; no walking happens during quiet hours. Seeds run one at a time, oldest-marked first. The next seed waits at least the inter-channel pause, though the loop polls or waits during that time rather than sleeping idle.
- **Completed walks.** Once a seed's walk is marked complete, the loop leaves it alone regardless of depth. Going deeper is still `itgraph tg backfill --since`, which still requires stopping the loop.
- **Failures.** A seed missing from the session cache is recorded as `skipped` with a reason; its username is not resolved. Transient errors record `failed/transient`. In both cases the seed is set aside for an hour while the loop walks others. Permanent errors (private or deleted channel) drop the channel from scope: it is neither walked nor polled again. Deferrals live in process memory, so on restart the loop retries all waiting seeds once — at most one request per seed.
- **Rate limits.** A long `FloodWait` on a walk page shifts the poll schedule just like on a poll, holding the walk until the same timestamp.

A new seed receives its graph edges on the next `derive` (every 15 minutes), which processes new rows like any others. In the loop's summary line, walking is reported separately: `walked 3 page(s), 214 messages, 1 walk(s) complete`, plus `, 1 set aside for an hour` if any were deferred.

### Reading comments

When no poll is overdue and no seed walk has a page due, the loop reads the comments of one post whose thread has fallen due — the third idle turn, after the walk's page and the rising resolution. A post joins the comments schedule where the poll learns it has comments (a snapshot with a comment count above zero), so the turn is one indexed lookup rather than a scan of the raw layer.

A post's thread is read whole — through its discussion chat, two requests of our own, each through the same flood handling as every other request — and read twice: 48 hours and 7 days after publication (`COMMENTS_FIRST_AGE_HOURS`, `COMMENTS_SECOND_AGE_DAYS`), then never. Measured, 96% of a post's comments at a month are there by 48 hours and 99.5% by the week. Every comment is stored as text with its date, its reactions and the id of the comment it answers, and nothing about who wrote it — the author is removed before storage, exactly as a post's own signatories are. A chat that refuses to show its thread is recorded in `tg_unreadable_chats` and none of that channel's posts is asked again; nothing is ever joined.

- **The backfill.** Posts that no poll ever saw with comments — history before the release, and the recent posts of channels too busy for any poll window to reach — never joined the schedule. With `COMMENTS_BACKFILL_ENABLED` on, the idle turn first seeds the schedule from the raw layer — one bounded page a turn — and reads what it seeded newest-first, at most `COMMENTS_BACKFILL_DAILY_READS` (2,000) readings a day.
- **Rate limits.** A long `FloodWait` on a thread holds the whole schedule, as on a poll. A transient failure holds the post for an hour. The summary line reports the turn separately: `; comments read in 3 thread(s), 412 stored`, `, 1 chat(s) unreadable`.

### Resolving rising candidates

When no poll is overdue and no seed walk has a page due, the loop resolves the head of the [rising ranking](#rising-candidates) — one candidate at a time, using the same steps as `resolve`: a channel known only by ID is resolved by ID, a name from the mentions queue by username. A username that turns out to be a channel is created as `candidate` (`discovered_via = mention`), and the next `derive` turns its sources into edges. Failures are recorded in the same place `resolve` uses, and the loop does not retry them.

Ahead of the ranking, the turn resolves a channel of a pair [offered to the bot as a possible family](#offering-pairs-to-the-bot-offer-families) that has no identity yet and was never tried — the strongest pair first, and only a pair whose card is not sent. The card waits for the channel's username; a resolution that fails does not hold it, and the card names the channel by its id.

The loop makes no resolution request if:

- less than `rising_resolve_gap_minutes` (20) has elapsed since the loop's last resolution (read from `tg_resolutions`, so restarts do not reset the interval);
- the journal already has `resolution_cap` (10) or more resolutions in the rolling 24-hour window across **all commands combined** — operator `resolve` and `add` runs spend the loop's share, while not being capped themselves;
- `tg_flood_events` holds an active wait on `ResolveUsernameRequest` or `GetChannelsRequest`, regardless of which command logged it: rate limits belong to the account;
- neither a pair awaiting its card nor anything rising is awaiting resolution.

The interval, cap, and flood wait are checked in the journal on each idle tick — three cheap queries. The ranking itself is heavier: if nothing in it awaited resolution, the loop waits `rising_resolve_gap_minutes` before recomputing it.

**A rate limit on resolution holds only resolution.** Any `FloodWait` there is recorded under `watch` and is not slept out: polling and seed walking continue immediately, the poll schedule does not shift, and resolution stays paused until the recorded wait expires — across restarts as well. The loop also keeps the wait deadline in memory regardless of which method Telegram named: a limit without a request name is recorded as `unknown` and invisible to the method filter. The candidate is not marked failed; once the wait ends it is retried. A resolution request that times out closes the connection just like a poll.

The loop never logs a queued username — neither on success nor on failure: loop logs are retained, and a name could belong to a person. A channel known by ID is logged by its ID.

In the loop's summary line: `resolved 2 rising candidate(s)`, and `resolution held by 1 rate limit(s)` if a wait blocked resolution.

| setting (`.env`) | what it controls | default |
|---|---|---|
| `rising_window_days` | window over which families are counted | `14` |
| `rising_min_families` | how many distinct families make a candidate rising | `2` |
| `resolution_cap` | total resolutions across all commands in a rolling 24h before the loop stops resolving; `0` disables | `10` |
| `rising_resolve_gap_minutes` | minimum interval between loop resolutions | `20` |

### What `watch` does not do

It does not build edges, compute scores, send notifications anywhere, or alter channel statuses in the inventory. It writes raw payloads and snapshots; `itgraph tg derive` still runs separately and parses what was collected just like everything else.

The `backfill_max_messages` cap does not apply to forward collection: it bounds how far into the past is worth paying to walk, not ongoing collection. A channel that hit the backfill cap is one of the busiest in the inventory, and having a blind spot on it going forward would be the worst possible gap. Walking new seeds inside the loop honors the cap just like `backfill`.

## Alerts

While `watch` accumulates snapshots, the one thing you can compute without warm-up is **repost cascades**: a post picked up by several independent channels.

```bash
uv run itgraph tg alerts    # detect cascades, record alerts
uv run itgraph bot          # deliver to the operator
```

### How often it will alert

Roughly **one alert per day** — measured up to early August 2026 over densely collected 30- and 60-day windows with intra-family reposts excluded:

| families picking up the post | alerts per day | what it is |
|---|---|---|
| 1 | ~19 | "someone reposted this" — noise |
| 2 | ~1.1 | default threshold |
| 3 | ~0.35 | once every three days |
| ≥4 | ~0 | one case in two months |

There is almost no middle ground between noise and silence, so thresholds stop at `(2, 3)`: a fourth level would never fire and would mislead whoever opens the config next.

**That volume is expected, not broken.** A cascade is a sparse signal; volume comes from metric scoring (next section), and delivery was built early specifically so deduplication, caps, and message formatting would already be battle-tested on a trickle before volume arrived.

Median time to the second family is 4 hours 37 minutes. Cascades unfold over hours, so an alert is never "a minute ago"; the message explicitly shows the post's age.

### Virality: posts outperforming normal

The second alert source is not "who got reposted" but "how much engagement it drew," computed from the snapshots `watch` collects:

```bash
uv run itgraph tg baselines   # recompute what is normal per channel
uv run itgraph tg score       # detect spikes, record alerts
```

**`baselines` is required before the first `score`.** Without it there is nothing to compare against, so `score` honestly does nothing and says so aloud instead of inventing defaults. After that, run it **daily** (CronJob `itgraph-tg-baselines`, 04:30 Moscow time): a channel's reference comes from its own recent posts and is only as fresh as the latest baseline run.

The score is a z-score, read as: **z 3 means "roughly three times what a post of this age on this channel normally gets."** Not "three times the channel's average": post age is accounted for separately, so a 15-minute-old post and an 8-hour-old post are each judged against their own norm.

```
  expected(age) = channel_reference × factor × curve(age, kind, metric)
  z             = log(actual / expected) / spread
```

**A channel's reference comes from its own recent posts.** The median reached at 8 hours by its 20 latest posts (`baseline_recent_posts`) no older than 90 days, with a minimum of 10. Its factor is 1: it is already an 8-hour value. It uses recent post count rather than a day window so the reference keeps up with a fast-growing channel. A post whose 8th hour fell inside collector quiet hours (posts published around 19:00) is excluded from the reference: nobody observed its 8-hour reading.

Previously the reference was the median of "settled" posts (28–120 days) with a channel-kind factor — and it **had not moved since July**: the raw layer keeps the first read, and `watch` reads every new post at age zero, so no post after backfill ever entered it. 72 of 229 channels sat more than 1 z away from zero: channels that had grown alerted on almost every post, while channels whose posts accumulate views over weeks could never alert. With a channel's own recent reference, only 3 such channels remain. The settled median stays as a **fallback** for channels with too few recent posts; both `score` and `baselines` count them separately ("scored against their settled history"), and over two weeks they produced 2 of 196 alerts.

Default threshold is **z 3.7, roughly eight messages per day** after burst folding. One threshold across all metrics: dividing by each metric's own spread is precisely what makes z comparable across them, and separate per-metric thresholds would undo that.

The threshold was recalibrated twice, worth knowing if you compare against older records. It started at 3.0; fixing the reference — a bounded median window and per-band spread — shifted the scale itself, making 3.0 fire 1.5x more often; 3.3 reproduced the original volume on the same week. Then per-channel recent references removed channel drift from the spread — narrowing it from 0.40 to 0.18 on personal channels and from 0.23 to 0.18 on aggregators — raising z on the same posts; 3.7 reproduces those same eight messages per day across the same two weeks. Both times the order was: fix, measure, then recalibrate — otherwise you cannot tell what caused what.

One post emits **one alert** — on whichever metric scored highest. Otherwise the most interesting post of the day would send four messages over an hour.

**One channel event — one message.** When a whole channel's audience surges at once (an ad buy, a livestream, view botting), all of its recent posts cross the threshold together. Individually each is scored accurately, yet it is one event, not seven. The channel's first spike therefore becomes the *lead* alert, and any spikes on the same channel within `alert_spike_fold_hours` (6 h) **fold** into it: they are not sent separately, and the lead message notes "plus N other post(s) from the channel above normal." Previously 41% of spike alerts arrived in bursts like that; `@aigency360`, whose posts are artificially boosted every evening alike, went from 66 messages in two weeks down to 10.

A folded alert is not discarded: it stays in the queue pointing to its lead (`folded_into`), so the post will not resurface once the window closes, and `--replay` and `/status` see it. An alert that folds into an already-sent lead sends nothing: the event has already been reported.

The window is anchored at the lead alert and does not slide: six hours covers the widest gap within a single event (5.5 h), while anything 12–24 hours later is a separate event. A 24-hour window would fold into yesterday's alert and unrelated posts.

**A burst of messages counts as one post.** Messages from the same channel published less than `scoring_burst_seconds` (60 s) apart are scored as a single post — on the first message, just like an album is scored on its first part. That handles the "text first, then each video separately" pattern that Telegram does not group as an album.

**Per-band spread requires at least 100 distinct posts** (`baseline_min_band_spread_posts`); otherwise the band falls back to the metric's overall spread. Twenty readings can easily belong to just four posts, and a spread across a handful of posts is artificially narrow — inflating z. On October 18, the 150-minute band for `event` channels came out to 0.104 instead of 0.345, giving a post at ×1.4 of norm a z-score of 6.86.

**Comments are scored as a count**, not as a log-ratio: more than half of comment readings are exact zero, which log-ratio cannot model (at threshold 3.7 it produced 0.1 messages a day). Expected count is the mean 8-hour comment count across the channel's 20 recent posts including zeros, multiplied by a curve computed as a ratio of sums (zeros included). The count is modeled as negative binomial with that mean and a per-kind dispersion fitted by maximum likelihood and stored on the baseline run (`metric_baselines.dispersion`). Score is a z-equivalent on the same right tail, so the threshold stays `alert_spike_z` and a post still gets one alert on its strongest metric.

Comments have no settled-history fallback: channels without enough recent posts do not have comments scored. Fewer than `alert_spike_comments_min` (10) comments never alerts, no matter how unusual for the channel. The alert reports the count and the channel's norm at that age: `"💬 Комментарии — 117, обычно меньше одного (z 14.2)"` ("Comments — 117, usually under one"). A baseline run lacking dispersion — from before this version — skips comment scoring and says so in the pass summary; the next `itgraph tg baselines` enables it.

Replaying this code over the 16 days prior to November 7, 2026 with daily-refreshed baselines yielded 0.75 comment alerts per day; of the top twenty over 30 days, seventeen were organic reactions to news.

`score` counts channels lacking a baseline instead of staying silent. A channel has a baseline if it has enough recent posts or enough settled history in the 28–120 day window; channels posting too rarely for either stay unbaselined. The settled median window is deliberately capped at 120 days: without an upper bound, the median covered the channel's entire history (median post six months old, oldest eight years), comparing a channel that had grown against its past self.

"This channel had no alerts," "this channel is not scored," and "this channel is scored against settled history" are three distinct facts, and the summary line keeps them apart.

### Tuning the threshold without waiting a day

```bash
uv run itgraph tg score --replay                    # what would have fired over the past week
uv run itgraph tg score --replay --threshold 2.5    # same at a different threshold
uv run itgraph tg score --replay --since 3          # past three days
```

`--replay` writes nothing and sends nothing: it prints the posts that would have triggered, along with z, actual vs expected values, and age; folded alerts show which lead post they folded into. It runs the exact same scoring pass given a past timestamp, not a second reimplementation — otherwise the replay would match live on every test case anyone checked and diverge on the one case that matters.

### Weekly list: `weekly`

Once a week — the channels whose posts over the week outperformed their usual level the most. Same shape as YouTube's list (`yt weekly`), except there is one list and it goes to the Telegram topic of the alerts chat.

```bash
uv run itgraph tg weekly                          # list for the latest completed week
uv run itgraph tg weekly --preview                # same by ID, writes nothing
uv run itgraph tg weekly --week 2026-11-16        # another completed week, by its Monday
```

The command reads only already-collected data: it never touches Telegram, takes no session or lease, and runs alongside the collector or in an environment that collects nothing. On the host, CronJob `itgraph-tg-weekly` runs it Mondays at 10:00; a missed run catches up for six days and still computes that same completed week. In the test environment, the list goes to the test chat.

**Week** is Monday 00:00 to next Monday 00:00 Moscow time, by post publication time. Telegram scoring bands end at 9.5 hours, so a Sunday evening post is already fully scored by Monday 10:00; later snapshots (`add-late-readings`) match no band and do not score.

**Scoring matches the live pass.** Posts are read the same way `score` reads them: albums on the first part, message bursts on the first message, non-chat seed channels only. Each reading is evaluated against the baseline run that was newest at the reading's timestamp — Telegram baseline runs are never deleted. A reading taken before the first baseline run is skipped and counted in the summary. Metrics, comment minimum, and threshold match live alerts: `alert_spike_metrics`, `alert_spike_comments_min`, and `alert_spike_z`. The list has no separate threshold, so it moves with the alert threshold. A post's score is its best across all readings and metrics.

**One entry per channel.** A channel enters via its best post at or above threshold; its other posts at or above threshold are counted ("+N more channel posts above threshold"). Channels sort by descending score; ties break by whichever crossed the threshold earlier, then by post ID. The list holds at most `weekly_list_size` (10) channels; if fewer crossed the threshold, the list is shorter. All channel kinds rank together.

**Summary and preview.** The summary line reports how many channels and posts met the threshold and how many made the list, how many posts were published and scored, against which baseline runs (by ID), and how many readings predated the first baseline run. `--preview` prints each entry: rank, z, signal, channel ID, post ID, and `+N` other posts. Logs hold IDs only.

**What is stored.** `tg_weekly_lists` — week, computation timestamp, threshold, list size, comment minimum, posts scored, channels above threshold, delivery state. `tg_weekly_entries` — rank, channel, post, reading, signal, score, actual counter in that reading and expected value it was scored against, count of other posts above threshold, delivery state. Neither post text nor channel title is stored: the bot reads those at send time, like alerts. An entry cascades on deletion with its reading, and readings cascade with their channel. Re-running the same week writes nothing and says so.

**Message.** The bot sends the list to the Telegram topic of the alerts chat, and nowhere else: exempt from the daily cap, outside the digest, after quiet hours, with link previews disabled, split into parts if it exceeds one message; sent parts are recorded so only a failed part retries. Without a configured chat, the list waits. Header shows the week, count of scored posts, and computation time in Moscow time attributed to itgraph. Each entry matches an alert: channel and `@username`, post age, link if the channel has a username, first line of text (up to 120 chars, truncated with "…"), signal — fold-increase over channel norm, or count and norm for comments — with z, and how many more channel posts crossed the threshold. Raw view, reaction, and forward counts are omitted, just like in alerts. A week with nothing above threshold still sends: `"Выше порога — ничего"` ("Nothing above threshold") with the scored post count, distinguishing "nothing spiked" from "nothing was scored."

**Verification on backup.** Restore rehearsal marks unsent Telegram lists as sent and checks this; it then runs `weekly --preview` on the restored data and asserts nothing is written.

#### Second wind

A section after the weekly list entries: older posts that picked up speed again during the week. Currently **in shadow mode**: computed, stored, and printed by `--preview`, while the bot omits it until thresholds are calibrated (from the week of November 30, two or three lists) and the section is enabled by a release. Enabling it is changing the default in `config.py` and releasing, not a role input.

**Eligible posts.** Published earlier than last week, and no older than the late-reading horizon (`watch_late_horizon_days`, 35 days before the week's start) — the same posts `score` considers: albums on first part, bursts on first message, non-chat seeds. Views only.

**Three readings and two rates.** For each post, take the latest reading no later than last week's start, no later than this week's start, and no later than this week's end (or computation time). Rate is views per day between adjacent readings; the gap must be at least two days or the post is not judged. A post qualifies if both hold:

- this week's rate is at least `weekly_second_wind_acceleration` (3) times last week's rate — or it did not grow at all last week;
- views gained this week are at least `weekly_second_wind_norm_share` (0.5) of the channel's norm: how many views a new post gets in 8 hours according to the newest baseline run. Channels without a baseline have no norm, and their posts are not judged.

A drop in views does not count as a second wind.

**One entry per channel**, ranked by share of norm, breaking ties by higher acceleration, then post ID; other qualifying posts on the channel are counted. At most `weekly_second_wind_size` (5) entries. A channel may appear in both the main list and this section.

**Toggle.** `weekly_second_wind_enabled` (off by default) is read at computation time and recorded on the list alongside the thresholds (`second_wind_shown`, `second_wind_acceleration`, `second_wind_norm_share`, `second_wind_size`). The bot sends the section only for a list computed with it enabled, so toggling mid-week never alters an already-computed list. An enabled section with zero entries prints one line: `"🔁 Второе дыхание — ничего не разогналось."` ("Second wind — nothing accelerated.")

**Summary and preview.** The summary line adds: how many channels made the section out of how many qualified, how many older posts were judged, and whether the section is shown or shadowed. `--preview` always prints the section after the main entries regardless of the toggle: rank, daily rate, acceleration (`x4.0` or `new growth`), norm share, channel ID and post ID, `+N`.

**What is stored.** `tg_weekly_revivals` — rank, channel, post, timestamps of the three readings, both rates (prior rate null if not growing then), norm, count of other qualifying posts, delivery state. An entry cascades with the reading ending its week.

**Message.** Under `"🔁 Второе дыхание — старые посты, которые разогнались за неделю"` ("Second wind — older posts that picked up steam this week"), numbered from 1: channel, age, link, first line, how many times faster than last week views grew and what share of channel norm that is — attributed to itgraph. No raw counters, like the main list. The header travels with the first entry so pagination cannot orphan it. Delivery marks are tracked per section; an entry whose post disappeared is skipped and numbering closes up.

**Verification on backup.** Restore marks unsent section entries as sent and verifies this; `--preview` on the copy must print the section.

### Data freshness

Alerts are only as fresh as `itgraph tg derive`. A full pass takes around 11 seconds and never hits the network, so the answer is scheduling rather than incremental processing:

```bash
uv run itgraph tg derive && uv run itgraph tg alerts
```

The alerts pass itself prints the age of the edges it read. That is not decoration: the normal state of an alert system is silence, and without that line "nothing cascaded" and "derive hasn't run since Tuesday" look identical.

### Bot database role

The bot token is the one secret in the project that can plausibly end up on someone else's machine. The bot therefore has its own Postgres role that can write only delivery state — for alerts (which message carried one, when the top-comments button was put under it and, for a YouTube alert, when a summary was written into it, included), weekly lists, rising-channel cards and possible-family cards (the delivery of a pair's card and of the candidate's under it, and the decision pressed on either, each on the pair's own row) — plus card button decisions: it cannot write to the inventory, raw layer, the comments read of either platform, snapshots, edges, or YouTube data, and on the YouTube queue it can neither raise an alert nor alter which video or score an alert refers to. Moving a card's decision into the inventory is done not by the bot, but by the detection job under the shared role.

The migration creates the role **without a password** — a password inside a migration file would be a committed secret. Set the password manually once:

```sql
ALTER ROLE itgraph_bot LOGIN PASSWORD 'generate-a-long-one';
```

The bot connects under this role through the same `DATABASE_URL` variable — except in its pod that URL carries `itgraph_bot` and nothing else: the Ansible role places only that single variable in the bot's Secret. Which role the bot connected as is printed at startup. The residual risk is stated plainly: the role bounds writes, not reads — the bot reads post text, channel titles, the comments of either platform, the stored summaries of videos — their text alone — the possible families' pairs with the signals that proposed them, and (for YouTube alerts) API data in `yt_raw_*` — so until there is a reason to host it elsewhere, keep it on the same machine.

### Metrics for shared monitoring

`itgraph metrics` serves Prometheus series on port 9090, `GET /metrics`. It is a standalone process, so neither the collector nor the bot opens any listening ports. Every series is computed at scrape time from what is already in the database, so a stopped collector is measured just like a running one. The port serves only that single route, handles read-only queries, and never contacts Telegram, YouTube, or B2. If the database is unreachable, it returns 503.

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
| `itgraph_youtube_subtitles_last_run_timestamp_seconds{outcome}` | when the newest `yt subtitles` run that ended `complete`, `halted` or `failed` ended; `0` if never. A schedule still fires while collection is halted, so this and the series below are what say whether anything is read |
| `itgraph_youtube_subtitles_halted` | `1` while the newest `yt subtitles` run stopped — on YouTube's bot check, a 429 or a 403, or on videos refused in a row from three channels — and nobody has run `yt subtitles --resume`; else `0` |
| `itgraph_youtube_summaries_last_run_timestamp_seconds{outcome}` | when the newest `yt summarize` run that ended `complete`, `rate_limited`, `halted` or `failed` ended; `0` if never. The job exists only where a summaries key is configured, so `0` is also what an environment without one serves |
| `itgraph_youtube_summaries_halted` | `1` while the newest `yt summarize` run stopped — on a key the provider refused, a 403, or a code that names the account, its plan or its key — and nobody has run `yt summarize --resume`; else `0`. A run a 429 ended is `rate_limited`, not halted: nobody has to resume it |
| `itgraph_youtube_oldest_payload_age_seconds{kind}` | age of the oldest API payload of each kind; omitted if none of that kind exist |
| `itgraph_alerts_oldest_undelivered_seconds{platform}` | age of the oldest undelivered alert in `telegram` or `youtube`, including held-for-digest alerts |
| `itgraph_alerts_failing{platform}` | how many undelivered alerts hit the failure attempt threshold |
| `itgraph_baselines_completed_timestamp_seconds{platform}` | when the platform's last baseline recomputation finished; `0` if never |
| `itgraph_baselines_channels{platform,state}` | how many channels were `in_scope` and `with_baseline` in that run |
| `itgraph_youtube_weekly_list_computed_timestamp_seconds{route}` | when the latest weekly list for that language was computed; `0` if never |
| `itgraph_youtube_weekly_list_delivered_timestamp_seconds{route}` | when the latest weekly list for that language was delivered; `0` if never |
| `itgraph_telegram_weekly_list_computed_timestamp_seconds` | when the latest Telegram weekly list was computed; `0` if never |
| `itgraph_telegram_weekly_list_delivered_timestamp_seconds` | when the latest Telegram weekly list was delivered; `0` if never |

The process connects under role `itgraph_metrics`. The migration creates it without a password and grants read access only to operational tables — from `yt_raw_*` only the fetched timestamp column, from `yt_alerts` only timestamps and delivery state, from baseline runs of both platforms only completion time and channel counts, from YouTube weekly lists only language and timestamps, from Telegram weekly lists only timestamps, from daily rising-channel selections of both platforms only timestamps, and from the runs of the subtitles and the summaries passes only when they started and ended, how they ended and when they were resumed: it cannot read titles, handles, or descriptions, see which video triggered an alert or at what score, inspect channel references/curves/factors, see which channel was offered or what was decided, or write anywhere. A YouTube alert excluded by language counts as neither undelivered nor stuck: it was never supposed to be sent. All label values come strictly from code constants and enums, so no channel, video, or person can ever enter the metrics store. Alert rules and dashboards live in the infrastructure repository; the project's own chat alerts are separate.

### Database reader role

`itgraph_reader` is the role for an operator inspecting the database over an SSH tunnel (`deploy/runbook.md`, "Database over a tunnel"). No project process connects under it. It reads every table and view in schema `public`, including `yt_raw_*` and reviewer notes, and can modify nothing: it has no `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, sequence, or table-creation privileges. Tables added by future migrations are readable immediately: default privileges are granted on the migrating role.

The migration creates it without a password and without `LOGIN`. Deployment sets the password from `itgraph_reader_postgres_password`; if empty, login stays disabled. When deployment changes or clears the password, it terminates open sessions for the role.

Each session starts with guardrails: read-only transactions, 16 MB `work_mem`, 10-minute statement timeout, 5-minute idle-in-transaction timeout, and at most 4 concurrent connections. Those guard against accidents, not malice: a session can override any setting except the connection limit. The actual boundary is permissions: even in a session that turns off read-only mode, writes fail with `permission denied`.

### What the bot does and does not do

It delivers alerts to the configured destination and **ignores everyone else**: a message from any chat not in settings is dropped before any handler runs. The bot's username is public, while the inventory is your subscriptions.

Destinations are **topics inside a single forum supergroup** `alert_chat_id`. Telegram messages go to `telegram_alert_topic`; YouTube alerts go to the topic matching the channel's language: `youtube_alert_topic_en` or `youtube_alert_topic_ru`. Language is read **at send time**: if a channel is relabeled while an alert waits, it routes to the new language topic. Channels with language `other` receive no alerts: such alerts close as excluded without sending, and `/status` counts them separately. A channel that stops being a seed still receives any alert already raised for it. The chat and all three topics must be set together or omitted together: without them, alerts queue up as undelivered.

An alert sent on its own carries one button, **«👄 Топ комментариев»**, and no other. The 👍/👎 feedback buttons that stood under every alert from day one were clicked once in three months — to test them — and are gone; thresholds are tuned by re-reading alerts. Clicking buttons left on old messages does nothing.

Each destination has **its own accounting**: its own daily cap, quiet hours, digest, and daily summary. A Telegram burst does not spend YouTube's cap, and the English topic does not spend the Russian one. Settings are per platform: Telegram uses `alert_daily_cap` (20), `alert_quiet_*_hour`, `alert_digest_hour`; both YouTube topics use `youtube_alert_daily_cap` (10), `youtube_alert_quiet_*_hour`, `youtube_alert_digest_hour`, `youtube_alert_timezone`.

Overnight the bot stays quiet (02:00–07:00 by default) and at 09:00 sends a digest of everything accumulated, stating the total count. Alerts raised during quiet hours or past the daily cap are **marked held for digest** and skipped by direct delivery: previously ten held alerts at the head of the queue blocked all direct delivery until the morning digest. Held alerts go out strictly in the digest even if the daily cap resets beforehand. A digest exceeding one Telegram message (4096 chars) is sent **in parts**: each alert stays intact inside one part, and the first part states the total count. A failed part increments the failure count for each alert in it and retries on the next pass; already-sent parts do not repeat. Previously such a digest failed as a whole and retried every minute. The digest hour must fall outside quiet hours, enforced on settings load.

A **daily summary** closes each topic's day: as soon as its quiet hours start (02:00 by default), the bot sends everything delivered directly to that topic over the past day — from the end of the previous quiet window to the start of this one — one entry per alert, ordered by post or video publication time. Each entry repeats the alert lines: header with signal and score (for comments, count and norm; for cascades, family count without listing reposters), then channel (for YouTube, video and channel) with hourly publication timestamp, then link. Header is `"Сводка за 18.11.2026"` ("Summary for 18.11.2026") with no counter. Empty days stay silent; alerts held for digest are excluded — the digest already summarizes them; rising-channel cards and weekly lists are not alerts and stay out too. The summary is exempt from the daily cap and ignores quiet hours: it is a single message triggered by the start of the quiet window. Which date was closed is stored in `bot_daily_summaries`, so a restart never duplicates yesterday's summary; an interrupted summary retries as a whole.

The **top-comments button** is put under the message that carried an alert sent on its own, once a reading of its post's or video's comments has stored some — 48 hours after publication on Telegram, on the seventh day on YouTube, so the message is about two days old by then on Telegram. It is put by editing the message's keyboard: nothing is sent to the chat, nothing is counted, and it waits for no quiet hour. Where the top is already stored when the alert is sent, the button is put under the message in the same pass. A press sends one message with the top, as `itgraph comments` prints it and as a reply to the alert's message, in its topic, whatever the hour. The message names the post's channel, or the video and its channel, and links to it; then each comment of the top in order with its reaction count (likes on YouTube) and its text in italics — a count of zero is not shown, a comment without text is a link to the comment, and no link shows a preview. A top too long for one message goes as one: the comments that fit, whole, and a last line counting the rest. The button stays: a later press sends the top as it is then, the second reading's where that reading has replaced it. Nothing about a press is recorded, and a press counts towards no cap, is held for no digest and stays out of the day summary; a press with nothing to show is answered by a short notice. **A digest carries no button** — one message holds several alerts — and `itgraph comments <link>` prints the same top without the bot. Every alert sent on its own about a post gets a button under its own message. A message deleted before its comments are read is given up; an edit that fails for any other reason is tried on the next pass and holds back no other alert's. The bot's line counts both (`, 3 top-comments button(s)`, `, 1 given up`). It starts with the alerts delivered with their message recorded, and an alert that the top-comments message the bot used to send already answered keeps that mark and gets no button.

A **summary is written into an alert** sent without one. A video's summary is almost never stored by the time an alert about it is sent — a track is first read 48 hours after publication, and the summaries pass then works through its queue — so where an alert sent on its own went without one and a summary of its video is stored later, the bot writes it into the message. The message is drawn again as the alert was sent, at the moment of its delivery, so the video's age is the one it was told at, with the summary's two lines between the video and the link exactly as an alert sent with a summary carries them; a fold recorded since the alert went is stated with them. The edit asks for the text alone: nothing is sent, the top-comments button under the message and the link's preview stay, and it waits for no quiet hour and counts towards no cap — Telegram shows the message as edited, which is the only trace. A message is edited for a summary at most once: one made again afterwards, from a replaced track or by another model, is not written in. The rule reaches alerts sent before the release as well. **A digest carries no late summary** — its part is packed to the message limit and cannot grow by an edit — and `itgraph yt summarize <link>` prints the video's summary instead. A message deleted before its summary is stored is given up; an edit that fails for any other reason is tried on the next pass and holds back no other alert's. The bot's line counts the summaries written in (`, 2 summar(ies) written in`) and the alerts given up with the button's.

**Possible families** arrive as cards too, one for each pair the unattended detection raises ([Offering pairs to the bot](#offering-pairs-to-the-bot-offer-families)): «🌳 Возможно, семья: @a и @b» — titled on YouTube — and one line naming each signal that proposed the pair with what it measured, and no score. Under it **«✅ Да»** and **«❌ Нет»**. A card goes to the Telegram topic, or on YouTube to the Russian topic when a seed on a side is `ru` and to the English one otherwise. It is not an alert: it is spent from no cap, is never digested or summarized, and has no daily ceiling — but it does wait for quiet hours to end. A channel of a pair that has no username yet is resolved by `watch` ahead of the rising ranking (see [Resolving rising candidates](#resolving-rising-candidates)); the card waits for it, and after one failed attempt goes out naming the channel by its id. No card shows a link preview. A press records the decision on the pair's own row, and the card then says «✅ Семья» or «❌ Не семья» without its buttons; a second press answers `"уже размечено"`, and a press on the card of a pair withdrawn since answers `"решение отозвано"`. **«Да» on a pair with a `candidate` sends that channel's card at once** — «🌱 Канал из новой семьи» — as a reply to the pair's, whatever the hour and in the same topic, with the rising card's own buttons: «🌱 В сиды», «🤔 Может быть», «🚫 Отклонить», the kinds, the reasons, and on YouTube the languages. A send that fails counts an attempt, and the next pass sends it; the press and a pass take turns, so a candidate gets one card. A card whose pair was decided another way in the meantime, or whose channels became one family through other pairs, is not sent; a sent one that lost its question that way is silently edited to say so — «Семья — размечено не в боте», «Не семья — размечено не в боте» or «Уже в одной семье» — whatever the hour, and a message the chat no longer holds is given up. Both cards are counted in the bot's line (`, 3 family card(s)`, `, 2 family card(s) closed`). Who pressed is never read. What was decided reaches the inventory by `itgraph apply-reviews`, as [the command's section says](#offering-pairs-to-the-bot-offer-families).

Everything taken from a post, channel, or video is HTML-escaped: messages use HTML parse mode, and unescaped `<` or `&` would make Telegram reject every send attempt.

`/status` replies in the topic where it was invoked, and a single reply covers both platforms: first Telegram — alerts raised (and how many folded into bursts), undelivered, awaiting digest, failing, and poll queue lag — then YouTube — raised, folded, excluded by language, and per-topic undelivered, digest-held, failing, plus when `yt watch` last completed a full pass.

At startup, the bot queries Telegram for the configured chat and **refuses to start**, naming the setting, if the chat is unknown or not a forum. The Bot API provides no way to check whether a topic exists without sending: an unreachable topic fails on send, increments attempt counters and `itgraph_alerts_failing{platform="youtube"}`, and never reroutes elsewhere.

### Chats and topics

**Alerts chat** is a supergroup with topics enabled and three topics: "Telegram", English, and Russian. You create the topics; the bot is an ordinary member, not an admin, and cannot create or close topics — so a leaked token cannot rename, close, or delete them. Topic IDs come from a link to any message inside the topic: "Copy Link" gives `https://t.me/c/<id>/<topic>/<msg>`; `alert_chat_id` is `-100<id>`, not the bot's ID or your personal ID. The chat and all three topics must be set together or not at all: the bot refuses to load half a config.

**To share alerts with multiple people, no code change is needed:** invite them to that chat. For `/status` to work, **turn off privacy mode in BotFather** or invoke the bot explicitly as `/status@bot_username`: with privacy mode on, the bot only sees commands addressed to it.

A public channel would be a different product, not a config change: `/status` exposes operational internals and must never be published.

The bot takes no session lease and opens no MTProto connection, so it runs happily alongside `itgraph tg watch`.

## Graph: reposts and mentions

The raw layer stores whole messages without parsing anything inside them. `derive` builds graph edges from those rows — who reposts and mentions whom — while `resolve` fetches usernames and titles for channels discovered via links. They are separate commands because operationally they have nothing in common: `derive` is fast, repeatable, and **never hits the network**; `resolve` is slow, rate-limited, and carries the same account risk as all networked code in the project.

```bash
uv run itgraph tg derive     # build edges from the raw layer
uv run itgraph tg resolve    # resolve newly discovered channels (hits the network)
uv run itgraph tg derive     # second pass writes mention edges
```

### Why two passes instead of one

A forward carries the source channel's numeric ID — the primary key — so both the channel row and the edge can be created immediately in the same pass. A mention carries only `@username`: without an ID, neither a channel row nor an edge can be created. Those usernames go into a separate queue (`tg_pending_mentions`); `resolve` turns them into channels, and the **next** `derive` writes the edges. Mention edges lag by one cycle by design, and the graph fills in over two or three alternating passes: derive → resolve → derive. That is intentional, not a limitation to work around.

`derive` is **safe to rerun at any time**: running over unchanged data writes nothing (edges insert with `ON CONFLICT DO NOTHING` on the natural key `source + message + kind + target_channel + target_post`). Derived data is disposable — it can always be rebuilt from the raw layer, which is precisely why mistakes here are cheap and iteration is cheap, unlike collection.

> **After the "post level forwards" migration, `tg_edges` is empty — one `derive` pass is needed.** That migration adds a reference to the original post to each edge, and inserts use `ON CONFLICT DO NOTHING`: backfilling new columns on existing rows cannot work with that insert — a rerun would treat them as conflicts and leave the columns null while reporting success. The migration therefore clears `tg_edges` completely, and after `alembic upgrade head` a single `derive` rebuilds the graph. The raw layer is untouched and nothing needs re-fetching; `tg_pending_mentions` stays intact too.

### derive

| option | what it does |
|---|---|
| `--rebuild` | clear `tg_edges`, `tg_pending_mentions`, and mention sources, then rebuild from scratch. The only path that deletes derived data; it leaves `tg_channels` and the raw layer untouched, so channels discovered via forwards survive `--rebuild` while their edges simply rebuild |
| `--batch-size` | messages per batch (default 1000) |

What enters the graph:

- **forward from a channel** → `forward` edge to the source channel. The edge also carries the original post: its ID and original publication timestamp (`fwd_from.channel_post` and `fwd_from.date`). A forward without original post metadata still produces an edge — those fields simply stay null. Forwards from a user, hidden-source forwards (author privacy), and self-reposts by the same channel produce no edge: there is no second channel at the other end.
- **`@username` and `t.me/...` link** → `mention` edge. A link to a specific post (`t.me/name/123`, `t.me/c/<id>/<msg>`) carries that post's ID; a channel-level link or plain `@mention` does not. Invite links (`t.me/joinchat/...`, `t.me/+...`), service links where the first `t.me` path segment is an action rather than a channel (`t.me/addlist/...` and `t.me/addlist?slug=...` folder links, `t.me/addstickers/...` sticker packs, plus `addemoji`, `addtheme`, `setlanguage`, `share`, `proxy`, `socks`, `login`, `confirmphone`, `invoice`, `giftcode`, `contact`, `boost`), bot or user mentions, and non-Telegram links produce no edge. A service keyword looks like a normal username, so without an explicit allow/deny list every such link created a nonexistent `addlist` or `addstickers` row in `tg_pending_mentions` that could never resolve.
- one message referencing **the same post** twice produces one edge; two links to different posts on the same channel produce two edges; a forward from a channel plus a mention of it in the same message produce two edges of different kinds.
- **a forwarded album** arrives as multiple messages, each with its own `fwd_from`. Each produces its own edge, sharing the same `grouped_id`; `derive` does not collapse them — collapsing an album into one event is a counting choice belonging to analytics, not parsing. `grouped_id` is meaningful only together with the source channel.

**Sources and targets.** Edges are built only from channels in status `candidate`, `seed`, or `maybe`. The statuses are listed explicitly rather than as "everything except `rejected`": when a new value is added to `channel_status`, it must be included or excluded deliberately — an allowlist fails loudly on a new status (edges disappear on the next `--rebuild`), whereas a blocklist would admit it silently, and for a table that grows the inventory, loud failure is safer. Discussion groups (`is_chat`) are never sources even if their status is listed: a forward inside comments is a user's repost, not a channel post. **Target** channels are not filtered: an edge pointing to a rejected channel is still written — the fact that a seed reposts a rejected channel is a fact about the seed.

**Rejection takes effect only on `--rebuild`.** Plain `derive` never deletes rows, so edges from a channel rejected after collection remain until the next `derive --rebuild`, which clears `tg_edges` and rebuilds without the rejected source. The inventory itself is untouched: channels previously introduced by that source (via forward or mention) stay in `tg_channels` with their original `discovered_via`. Channels are never deleted — `--rebuild` stops adding new data from a source rather than erasing the past.

Travel time — the difference between the original post timestamp and the repost timestamp — is deliberately not stored: it is a subtraction of two columns in the same row, and keeping it in the observations table would introduce the first derived column there. For the same reason, albums are not collapsed and no counters are stored on edges.

Personal data never enters the graph and does not exist in the raw layer: user IDs and signatures are stripped by the collector before writing, and derivation reads channels only. That is what keeps the derived tables safe to visualize.

### resolve

Resolves both queues at once: channels discovered via forwards (by ID) and usernames from the mentions queue (via public lookup). Follows the same rules as `backfill`: sequential requests, randomized delay from the same jitter band, honest waiting on short `FloodWaitError`s, and the same halt on long ones with exit code 1 and the same recovery (wait until the stated time and rerun). Both queues stop together on a limit: rate limits belong to the account, not to whichever link came next.

| arg / option | what it does |
|---|---|
| `TG_ID` | resolve only this exact channel and nothing else |
| `--limit` | at most this many requests in one run, summed across both queues |
| `--delay` | base pause between requests, seconds |
| `--retry-failed` | retry links that failed to resolve previously |
| `--min-sources` | resolve only usernames mentioned by at least this many distinct channels |

Every request is logged to the resolution journal (`tg_resolutions`) under command `resolve`: timestamp, by ID or by name, and outcome — channel, not a channel, or failure (a long flood wait counts as failure too). Neither the ID nor the name is stored in the journal. `watch` reads this journal for its ceiling — `resolution_cap` resolutions per rolling 24 hours across `resolve`, `add`, and the loop combined — so `resolve --limit 50` spends the loop's budget for the next day. `resolve` and `add` themselves are not stopped by the ceiling.

### A single channel by ID

The ID queue runs in `tg_id` order, so `--limit 1` resolves the **smallest** pending ID rather than whichever channel you have a question about. To query one specific channel, pass it directly:

```bash
uv run itgraph tg resolve 2000000001                  # one request, and only this channel
uv run itgraph tg resolve 2000000001 --retry-failed   # same, after a previous failure
```

The mentions queue is completely untouched — neither queried nor read. `--limit` and `--min-sources` are rejected alongside `TG_ID`: the first caps a run that already takes one request, and the second sorts a queue that is not even consulted.

**The argument narrows the queue rather than overriding its rules.** The named channel must already be in that queue; otherwise the command refuses and says why:

| state | what to do |
|---|---|
| channel not in inventory | `itgraph tg add`, or check the ID |
| already resolved | nothing; username and title are already present |
| failed previously | retry with `--retry-failed` |

Refusal happens **before connecting to Telegram**: no session lease is taken, so a nonexistent ID can never keep `itgraph tg watch` from starting.

Use the ID in the form the inventory stores — as printed by `itgraph tg channels`, without the `-100` prefix shown by some clients.

### The mentions queue is ordered by evidence weight

The ID queue is cheap while the mentions queue is expensive: each row costs one `contacts.resolveUsername`, capped at roughly a couple hundred per day with no batching. So what matters is not how many rows exist, but the order they run in.

Measurement on the real queue: **nine out of ten usernames are mentioned by just one channel.** In the "who reposts and mentions whom" graph they create degree-1 leaves — meaning daily quota was going to the least informative nodes in the inventory.

```
2888 rows in pending_mentions
├─  365  username already exists as a channel → excluded from queue altogether
├─  122  failed in previous runs              → only under --retry-failed
└─ 2401  actual queue
     ├─ 2152  mentioned by one channel
     └─  248  mentioned by two or more        ← head, ~one day of quota
```

The queue is therefore ordered by descending count of **distinct** channels mentioning the username; `first_seen_at` breaks ties so `--limit` stays deterministic within a run. Mentioning the same username repeatedly inside one channel still counts as one channel's vote, not two.

```bash
uv run itgraph tg resolve --limit 200 --min-sources 2   # head of queue, two days
uv run itgraph tg resolve --limit 200                   # tail afterward, same order
```

Order can shift between runs: a new `derive` adds sources and promotes a username higher. That is by design — new evidence should reprioritize — though it means the mentions queue makes a weaker ordering promise than the ID queue, which always walks rows in fixed order.

**A username whose channel already exists is never queried.** Such rows accumulate from asymmetry between the two queues: a channel discovered via forward and resolved by ID gains a username, while the row in `tg_pending_mentions` waiting on that same name used to stay behind — only the mentions queue deleted from itself. Querying that row could only return a channel already in the inventory. Now the queue skips them, and ID resolution deletes the redundant row it just rendered obsolete. Existing stale rows clear on the next `derive --rebuild`.

**Who mentioned a username is recorded by `derive`**, as `(channel → username)` pairs rather than a counter: a counter would break derivation's key invariant — rerunning over unchanged data writes nothing, whereas an increment writes every time. Each pair carries two timestamps — publication times of the channel's first and last message mentioning that name (`first_referenced_at`, `last_referenced_at`), letting the rising-candidates ranking see who mentioned a name within the last two weeks. Pairs upsert so the first timestamp only moves earlier and the last only moves later; rows whose timestamps would not move are not written at all, keeping reruns no-op and counts stable. Sources are deleted together with the username on resolution, and together with the queue on `derive --rebuild`.

> **After the "rising candidates" migration, source timestamps stay null until `derive` runs.** Columns are added empty; the very first pass reads the raw layer and fills them — on the host that is the next `itgraph-detect` within 15 minutes. Until then, the ranking treats dateless pairs as no evidence inside the window: pending names do not rise, while channels are unaffected.

> **After migration, the sources table is empty until `derive` runs.** Until then, every username has zero sources, `--min-sources 2` returns empty, and plain `resolve` silently falls back to arrival order. Populating it in a migration is impossible: counts come from parsing payloads, and freezing a copy of the parser inside an Alembic revision is a bad idea. `resolve` detects this and logs a warning. The fix is one plain `itgraph tg derive` — offline, no `--rebuild`.

**`contacts.resolveUsername` is spent only by `resolve`, `add`, and the `watch` loop within its cap.** Neither `backfill`, `metadata`, nor polling touches it. The loop resolves at most `resolution_cap` (10) per rolling 24 hours across all three commands combined and stops once `resolve` and `add` have spent that ceiling — so the operator still plans the quota while the loop takes whatever remains. This is the tightest quota in the project: the method has no batch form, so the mentions queue drains at around a couple hundred per day with no way to speed it up. Pacing across days via `--limit` is the only lever.

Resolving a channel by ID requires an `access_hash`, issued per account and absent from raw payloads; Telethon caches it in the session file while collecting. An unresolvable ID is therefore a cache miss rather than a verdict: a subsequent `backfill` encountering that channel can make it resolvable. Normal runs skip previously failed links while `--retry-failed` tries them again — treating the first failure as permanent would silently prune the graph. Username resolution needs no hash (it is a public search), so mentions do not hit cache misses — though they spend the quota.

Anything that resolves to a user or bot rather than a channel creates no channel row and is recorded as such: the graph stores channels only.

## Rising candidates

A channel that several seed families recently started talking about is a candidate for becoming a seed. `itgraph tg rising` displays those channels without writing anything:

```bash
uv run itgraph tg rising
scripts/on-host.sh tg rising     # on the host; no --session: neither client nor lease
```

**What rises.** A channel in status `candidate` or `maybe`, or a pending username from the mentions queue with no matching channel yet, if within the last `rising_window_days` (14) days it was referenced — by forward or mention — by seeds from at least `rising_min_families` (2) distinct families. Only non-chat seed channels count. A family is the key in `tg_channel_families`, or the channel itself if unaffiliated. The candidate's own family is excluded: an author announcing their own new channel is not evidence that anyone else noticed it. For channels, reference time is the message date on the edge; for pending names, it comes from source dates — in-window if the last mention falls in the window, pre-window if the first mention precedes it. A dateless source (before the first `derive` after migration) counts as nothing.

**How it ranks.** More families in the window ranks higher. Ties favor fewer families before the window — meaning newer arrivals. Remaining ties break deterministically: channels by ID, then names alphabetically, so identical data always produces the exact same ranking. The ranking is computed on read and never stored.

**What prints and what does not.** Ranked entries show channels with a public username: rank, `@username`, title, families in-window and pre-window, and first reference in the window. Everything else appears only as counts:

| line | meaning |
|---|---|
| `awaiting a resolution` | channels known only by ID and never resolved, plus never-queried pending names; `watch` resolves them one by one |
| `left out` | `chat` — supergroup; `no username` — channel resolved with no public username; `not a channel` — user or bot; `failed` — resolution failed; not retried |
| `resolutions in the last 24 hours` | journaled resolutions over the rolling 24h against `resolution_cap`, by command |

**A pending username from the queue is never printed** — neither in the report nor in logs: it could be a person. Rejected channels and channels already marked `seed` do not appear in the ranking and are not counted under `left out`.

Intended for a human at a terminal: it prints channel titles, and cluster job logs persist, so no role job ever runs it.

### Reviewing in the bot

Every day at 11:00 Moscow time, the `itgraph-tg-offer` job picks up to `rising_offers_per_day` (5) never-offered channels with usernames from the ranking, and the bot sends one card per channel to the Telegram topic of the alerts chat.

```bash
uv run itgraph tg offer                  # select today's offers; prints counts only
uv run itgraph tg offer --preview        # show who would be selected, writing nothing
scripts/on-host.sh tg offer --preview    # same on the host; no --session
```

- **Once per day.** The day is the Moscow date of selection; a second run on the same day writes nothing and reports that today's offers already exist. Empty days are recorded too so monitoring can see the job ran even when nothing was rising.
- **Once per channel.** A channel once offered is never offered again — regardless of what happened to it, even if left untouched. There are no reminders: an unreviewed channel stays `candidate` and can be labeled with `itgraph tg mark`.
- **The rest wait for tomorrow.** Channels outside the top five wait for the next day, when the ranking recomputes from scratch: someone new may rise overnight.
- **Output.** Without `--preview`, counts only: job output is stored in the cluster. `--preview` names channels and is for a human at the terminal; role jobs never pass it.

**Card.** The bot sends one message per channel in rank order: `@username` with link, title, how many seed families referred to it in the window and before it, timestamp of the first reference in the window, and up to three referring seed posts — one per family, newest first. Link preview points to the channel itself: Telegram displays its avatar and description, which the project does not store. Cards bypass quiet hours, do not count against the alert cap, and stay out of the digest. A card that fails to send retries on the next bot pass; already-sent cards do not repeat. A channel reviewed elsewhere (e.g., via `itgraph tg mark`) before its card is sent is skipped — the offer closes without sending.

**Buttons** match `itgraph tg mark`:

| button | what it does |
|---|---|
| `"🌱 В сиды"` ("Seed") | shows the seven channel kinds (`--kind`) and `"↩️ Назад"` ("Back") |
| `"🤔 Может быть"` ("Maybe") | sets `maybe` immediately |
| `"🚫 Отклонить"` ("Reject") | shows the seven reasons (`--reason`) and `"↩️ Назад"` ("Back") |
| kind or reason | applies: seed of that kind, or reject with that reason |

Bot decisions are final: the card appends a status line (`"✅ В сиды · медиа"`) and removes its buttons. If two people tap simultaneously, one decision wins and the second gets `"уже размечено"` ("already reviewed"). Mistakes are corrected with `itgraph tg mark`. Who clicked is never recorded or logged. Buttons work only in the alerts chat.

**When the decision reaches the inventory.** The bot writes the decision only on the offer row itself: its database role has no write access to `tg_channels`. `itgraph apply-reviews` — the third container of the `itgraph-detect` job, running within 15 minutes — applies it just as `itgraph tg mark` would. A seed approved in the bot is then walked by `watch` (see [Walking new seeds](#walking-new-seeds)) and gets edges from the next `derive`. If the channel was reviewed another way before the decision applied, the existing curation stands and the bot decision is recorded as unapplied. Each decision is applied once. The [possible families' cards](#offering-pairs-to-the-bot-offer-families) are decided the same way, and the same command applies their decisions first.

```bash
uv run itgraph apply-reviews   # apply manually without waiting for the job; prints counts only
```

**Verification on backup.** Restore marks unsent cards as sent and flags decisions clicked in production before application as unapplied — they belong in production, not in the copy; read-back verifies this. From there, the test environment selects and sends its own cards from its copy into its own chat, just like the weekly list.

## Affiliated channels

Authors often run several channels of their own and cross-repost heavily. Every such repost is a real observation and a real edge, yet it is not a connection between two people: raw edge counts falsely push such a channel to the top of "who reposts the most distinct channels." So role metrics can subtract those edges, channels belonging to one author must be linked together.

```bash
uv run itgraph tg affiliates                          # propose and rank candidate pairs
uv run itgraph tg family @main @podcast               # confirm a pair
uv run itgraph tg family @a @b @c @d                  # confirm a whole group at once
uv run itgraph tg family @main @other --reject        # reject
uv run itgraph tg channels --family @podcast          # inspect a family
```

`affiliates` **never hits the network**: everything it needs is already collected — inventory, edges, and channel descriptions from `itgraph tg metadata`. You can therefore sweep thresholds as much as you like; reruns cost nothing.

Only pairs where **at least one channel is `seed`** are displayed. The rest are computed and saved as usual — `--any-status` displays them — because reviewing a pair of two out-of-scope channels answers a question nobody has asked yet. As soon as either enters scope, the pair surfaces automatically with no recomputation needed.

The filter costs four of the five signals nothing, structurally: edges exist only for channels walked by `backfill`, which walks seeds; descriptions exist only for channels fetched by `metadata`, which also targets seeds. So outgoing concentration, mutual density, description links, and signed handles always have a seed on at least one side. On the real database, all 72 hidden pairs came from the token signal alone, and 24 of those named an already-rejected channel.

### The command proposes, you decide

`affiliates` never writes a family link. It computes signals, builds a ranked list, and records the evidence behind each proposed pair. Only `itgraph tg family` writes a family — manually.

Confirmation order does not matter, and which specific pairs detection found does not matter: confirming a pair bridging two families merges them. If an entire group is known, name them all in one command — every pairwise link between the listed channels is recorded.

This is not caution for caution's sake: on this data there is **no threshold separating an author's second channel from a close peer**. A falsely confirmed family subtracts real cross-author edges from metrics, corrupting the exact signal it exists to fix.

Rejections are stored too — specifically so the same pair is not suggested on every future run. Rejection takes exactly two channels: it is a statement about that pair. It means "this pair is not evidence," not "these two are unrelated" — if other confirmed links connect them, they stay in the same family.

`--withdraw` retracts any decision and also takes two channels. Withdrawing a pair splits a family only if nothing else connects its two halves; if anything else connects them, the family is unchanged.

### Offering pairs to the bot: `offer-families`

Every 15 minutes the `itgraph-offer-families` job runs the same detection unattended and offers the bot what it finds, on both platforms:

```bash
uv run itgraph offer-families                   # both platforms; prints counts only
uv run itgraph offer-families --source tg       # Telegram's pairs alone
scripts/on-host.sh offer-families --source yt   # same on the host; no --session
```

A run is two things. First, each platform's detection exactly as `itgraph tg affiliates` and `itgraph yt affiliates` run it with no parameters: the same candidates, under the same defaults. Second, the raising: every pair that awaits review, has a seed on a side and was never offered is raised for the bot — one the detection has just proposed and one an earlier run stored alike.

- **Once per pair.** A raised pair is not raised again, whatever came of its card. `--withdraw` is the way back: it withdraws the pair's offer too, and the next run raises the pair again.
- **Never the report.** The hand commands' reports name channels, so they stay a person's. A run prints one line of counts per platform — pairs proposed, pairs raised — and nothing else, and its log names no channel: a job's output is kept.
- **No session.** Everything the detection reads was collected by earlier passes. The command makes no request to Telegram and takes no lease.
- **One call to YouTube.** Where a key is configured, the run buys a payload for each channel of the pairs it is about to raise that has none — one `channels.list` a fifty channels, booked as `offer-families` — and stores it in the same transaction as the offers. With no key it makes no request; a refused call loses only the titles.

**When the decisions reach the inventory.** What is pressed on the cards — «✅ Да» / «❌ Нет» on a pair's, the review buttons on the candidate's card under it — is recorded on the pair's own row, in `tg_affiliation_offers` or `yt_affiliation_offers`: the bot's database role writes no family and no review. `itgraph apply-reviews` — the `reviews` container of `itgraph-detect`, within 15 minutes — applies it before the rising decisions: each platform's pairs first, as `itgraph tg family` and `itgraph yt family` would record them, to a pair that still awaits review; then the candidates' reviews, as `itgraph tg mark` and `itgraph yt mark` would, to a channel still a candidate or a maybe. A pair or a channel decided another way in the meantime keeps that decision, and a withdrawn pair's decision is not applied at all: its offer no longer counts. Each decision is applied once, and the command's lines say of each kind how many landed and how many did not.

```bash
uv run itgraph apply-reviews   # by hand, without waiting for the job; prints counts only
```

### Five signals

| Signal | Meaning | Threshold |
|---|---|---|
| link in description | one channel's description names the other | — |
| signed handle | a channel's description names an `@handle` carried by its own and sibling usernames | `--min-token-length`, `--max-handle-token-channels` |
| shared token in username | `gonzo_reviews` ↔ `gonzo_podcast` | `--min-token-length`, `--max-token-channels` |
| outgoing concentration | fraction of a channel's edges going to one target | `--min-out-edges`, `--max-share` |
| mutual density | A and B repost each other heavily | `--min-mutual-edges` |

Two measurements on the real database (504 seeds, 15,651 edges, 195 descriptions) shaped the design more than initial intuition:

**Description links cannot require mutuality.** Exactly one pair has mutual links. Of 37 one-way links, 31 point to channels with no description at all — there is nowhere for a back-link to exist. Requiring mutuality would measure metadata coverage rather than affiliation, so a one-way link stands as independent evidence without being penalized for an unverifiable return link. Incidentally, `@mentions` dominate descriptions over `t.me` links: 155 vs 34.

**For tokens, rarity matters, not length.** Without a frequency cap, the token signal emits 216 pairs, almost all from words like `channel`, `tech`, `news`, `jobs`, `data`, each shared by 5–11 unrelated channels. That is a topic, not an author. `--max-token-channels 3` leaves 44 pairs.

**Signals do not corroborate one another.** Mutual descriptions and shared tokens overlap in 0 pairs, mutual descriptions and mutual edges in 0, concentration and tokens in 6 of 19. So the signals combine as a union rather than an intersection: one signal is enough to propose a pair, and weights (`--weight-about` etc.) mainly govern merge order across near-disjoint lists rather than calibrating one unified score.

Both edge kinds carry signal — concentration finds 10 candidates from forwards alone, 13 from mentions alone, and 19 from both — so both count by default; `--edge-kind` narrows to one.

**An author's signed handle is not the same as a rare token, which is why it was added.** An entire family shape was invisible to all four earlier signals at once: a main channel plus satellites sharing a suffix. The token signal stays silent because the more channels an author runs under one handle, the more that handle looks like a topic: `1red2black` appears in five usernames under `--max-token-channels 3`. Raising the cap does not help — the "4–7 channels per token" band mixes topics (`code`, `math`, `python`, `career`) with real families (`nazarov`, `neurogen`, `ozon`), and the formula `(M + 1 − d) / M` hits its minimum at `d = M`, pushing the target group to the bottom of the list. The other three signals fail for their own reasons: only the main channel has a description, satellites have too few outgoing edges for the denominator, and a hub → satellite star is one-way by construction.

What separates them is **whether the token appears signed as a handle in a carrier channel's own description**. `tg_1red2black` has `"Блоггер @1red2black"` in its bio, and that is the exact token shared across five usernames. Across the real database (2,057 usernames, 528 descriptions), that rule fires on 9 groups and nothing else — not a single topic word passes it. Seven of the nine match manually confirmed families; two add new discoveries.

Requiring "named by a carrier" provides the signal's entire precision. Without it, `@yandex` — mentioned in someone else's description and appearing in 13 usernames — enters the group, turning 27 pairs into 105.

Signal strength **does not decay** with group size: five channels signed with one handle are no weaker than two. `--max-handle-token-channels` is a safety fuse on the `d(d−1)/2` pair count rather than a rarity threshold; on the current database it cuts nothing.

Handles use a broader pattern than Telegram usernames: a leading digit is allowed because `1red2black` is not a valid Telegram username yet still serves as an author's signature. That is safe precisely because matches are checked against the closed set of inventory tokens: anything matching no channel's token creates no pair and goes nowhere. In `derive/references.py`, loosening that rule would create rows in `tg_pending_mentions` and spend resolution attempts, so it is deliberately absent there.

**A signed token counts once.** If a token is both signed and sufficiently rare, only the handle signal contributes: both observe the same fact, and adding them would double-count it.

Pairs from one handle print as a grouped block rather than scattered down the list, along with a ready-to-run `itgraph tg family` line: a five-channel family is nine pairs and **one** decision. `--limit` still bounds pairs, so a truncated block reports how many of its pairs were omitted.

### How a family is stored

**A family is a set with no primary channel.** No column on `tg_channels`: a family is a connected component in the graph of confirmed pairs, exposed via the `tg_channel_families` view. A family can hold any number of channels in any topology: `affiliates` discovers an arbitrary graph of pairs within one author's channels rather than forcing a star.

```sql
SELECT channel_id, family_key FROM tg_channel_families
```

One row per channel with at least one confirmed pair. If a channel is absent, it is a family of one by itself, so any channel's family is `COALESCE(f.family_key, c.tg_id)`. An intra-family edge is equality of those two keys:

```sql
SELECT e.*
  FROM tg_edges e
  JOIN tg_channels s ON s.tg_id = e.src_channel_id
  JOIN tg_channels d ON d.tg_id = e.dst_channel_id
  LEFT JOIN tg_channel_families fs ON fs.channel_id = s.tg_id
  LEFT JOIN tg_channel_families fd ON fd.channel_id = d.tg_id
 WHERE COALESCE(fs.family_key, s.tg_id) <> COALESCE(fd.family_key, d.tg_id)
```

That is self-repost subtraction: edges with both ends in the same family are dropped, while for the unaffiliated majority the keys differ and need no special case.

`family_key` is the smallest ID in the set. It is a **component label, not a canonical channel**: no code gives that channel special treatment and it is never printed externally. The earlier canonical-channel model was removed deliberately — it forced a star topology where data gives an arbitrary graph, making confirmation order dictate the shape.

Nothing is stored redundantly, so nothing can drift out of sync with pairs. Merging two families is confirming one row; splitting is deleting a row; neither needs dedicated logic and both fall straight out of the view.

**Intra-family edges are never deleted.** The repost genuinely occurred; excluding them belongs to analytics, not derivation.

## YouTube

English-language (and incidentally Russian-language) IT YouTube, following the same order as Telegram: first channel inventory, then polling, then alerts.

All YouTube commands live under `itgraph yt`:

```bash
uv run itgraph yt --help
```

There is no session and no session lease here, and no proxy for the Data API: it is accessed with an API key, so the Telegram account-safety section does not apply to YouTube. Subtitles are the one exception to the route: they are read from YouTube's site through a proxy of their own — see [Proxy](#proxy) and [Subtitles](#subtitles-yt-subtitles).

### API key

`YOUTUBE_API_KEY` in `.env`, and on the collection host the role input `itgraph_yt_api_key`. This secret is on the same footing as the API hash: whoever holds the key spends the project's daily quota. The key is sent in a request header and never in the URL: httpx logs every URL.

Without a key, Telegram commands and the bot continue working as before. Networked YouTube commands refuse immediately and name the setting. Offline commands (`quota`, `channels`, `mark`, file review) work without a key.

### Quota

10,000 units per day per project; `channels.list`, `playlistItems.list`, and `videos.list` each cost 1 unit per call, including invalid calls. A day is a Google quota day: resets at midnight Pacific time, which is 10:00 Moscow time in summer and 11:00 in winter. Twice a year a day lasts 23 or 25 hours.

Every request reserves its units in the shared database ledger first and hits the wire second. Two commands running concurrently therefore cannot together overspend quota. Units are never refunded even if the request fails: YouTube bills errors too.

A request answered with a server error or a rate limit, and one that gets no answer — a timeout, a broken connection — is asked again, twice at most, waiting 2 and then 4 seconds; every attempt reserves its units first, as any request does. An attempt that got no answer stays in the ledger's journal (`yt_requests`) with its outcome unknown, since YouTube may have charged it. When the attempts are used up the command stops, keeping what it completed.

| slice | size | who spends it |
|---|---|---|
| safety buffer | 10% | nobody: cushion against drift between our ledger and Google Console |
| watch reserve | 4,000 | only the `yt watch` poll loop |
| general pool | remainder, 5,000 | `yt add`, `yt refresh`, `yt backfill`, `yt tg-lookup`, `yt mention-lookup`, `yt rising-lookups` |
| search pool | 90 calls (100 minus the same 10%) | only `yt search` |

Search (`search.list`) has sat in its own Google quota bucket since June 1, 2026: 100 calls per day at 1 unit each, outside the 10,000 quota. It therefore has its own pool and setting, `YOUTUBE_SEARCH_DAILY_QUOTA`. `channelSections.list` costs 1 unit from the main bucket like the rest.

The pool is determined by the command rather than chosen by caller code: `yt watch` spends only its watch reserve, `yt search` only the search pool, and the rest only the general pool. They cannot borrow from each other even when a neighbor still has budget left.

If YouTube replies `quotaExceeded`, the day is over for the entire bucket that request belongs to, regardless of what our ledger says. The main bucket covers both the general pool and the watch reserve: until reset, no YouTube command other than search will send a request. The search bucket covers search alone: exhausted search does not stop polling, and vice versa. Waiting and retrying is pointless. How Google signals exhaustion of the search bucket is undocumented; if the error is not `quotaExceeded`, the command simply stops with an error without marking the bucket.

```bash
uv run itgraph yt quota
```

prints spending for the current quota day — by pool, by command, and by method, plus whether each bucket is exhausted. It also prints the reset time in UTC and local time. `unknown` covers requests that were reserved but never got a response (killed process, dropped connection). Their units count as spent.

### Refresh

Everything YouTube says about a channel (title, handle, description, subscribers) lives apart from curation. On the YouTube side of the database there are two tables:

- `yt_channels` — ours: channel ID and curation. Kept indefinitely and included in the daily backup.
- `yt_raw_channels` — theirs: the latest API response for the channel. Each refresh overwrites it in place.

There is deliberately no title column on `yt_channels`: storing it in two places would require keeping both fresh.

- **Channel refresh.** `itgraph yt refresh` re-fetches anything older than 25 days (`YOUTUBE_REFRESH_AFTER_DAYS`), at 50 channels per quota unit. All statuses refresh, including rejected channels: 500 channels cost 10 units per cycle.
- **Featured channel lists.** Their freshness window is separate: `YOUTUBE_SECTIONS_AFTER_DAYS` (7 days) rather than 25. Each read appends a new row to `yt_raw_channel_sections` — previously the table stored only one latest read per seed; now it keeps history so "channel appeared in a featured list" derives from two adjacent reads. A list remains valid evidence for 30 days (`youtube_answers_fresh_days`), as before.
- **Gone channels.** If YouTube stops returning a channel, its raw response is deleted immediately and the channel is marked `gone` with a timestamp. Curation stays intact. If the channel comes back, the next refresh clears the flag.
- **Past uploads.** While upload history backfill is enabled (`YOUTUBE_BACKFILL_ENABLED`, see [Upload history: `yt backfill`](#upload-history-yt-backfill)), `refresh` also re-fetches — 50 per unit — every seed video older than the watch horizon and younger than the backfill depth (one year) whose stored payload is older than 25 days. That includes both backfilled videos and videos `yt watch` read up to the horizon. Each refresh also writes a counter snapshot. Videos older than one year stop being refreshed and stay as last read. Measured in October, that is 6–12 units/day per 100 channels and 30–60 per 500. When backfill is off, past uploads do not refresh.

```bash
uv run itgraph yt refresh
# due 120, refreshed 119, gone 1, back 0
#   gone: UC...
```

On the host, CronJob `itgraph-yt-refresh` runs `refresh` once a day (05:00 Moscow time) whenever the vault supplies a key. A run missed during downtime fires on recovery as long as less than 24 hours have passed since schedule.

If quota runs out mid-refresh, everything refreshed up to that point is committed and the next run picks up the remainder. The command exits with code 1 so a scheduled run registers as failed.

#### Late readings of past uploads

The final step of `refresh` is late readings: counters alone for every past upload it keeps fresh — daily until the video is `youtube_late_daily_until_days` (120 days) old, and every `youtube_late_weekly_interval_days` (7 days) afterward up to the backfill depth. Due time triggers three hours early so a daily job starting a minute later than yesterday never turns "daily" into "every other day." Videos whose full data was already refreshed in the same run are not read twice: refreshing full data already wrote a snapshot.

The call is `videos.list` with `part=statistics`: the same 1 unit per 50 videos, without descriptions, leaving `yt_raw_videos` payloads untouched — those refresh every 25 days in the step above. Counters embedded inside video payloads therefore lag behind the latest snapshot and must not be read there: scoring, alerts, and the weekly list read counters strictly from snapshots. A video absent from the response is deleted along with its snapshots, like on any video fetch. Shorts and past broadcasts are read like any other video. The point: a video that takes off weeks or months after publication now shows up within a day to a week instead of waiting for the next 25-day refresh.

At November 2026 volume, that is around 20k snapshots and ~400 general-pool units per day; the very first run after enabling reads everything at once — around 1,050 units, once.

```bash
uv run itgraph yt refresh
# due 0, refreshed 0, gone 0, back 0; featured lists due 0, read 0; past uploads due 3, refreshed 3, removed 0, readings 3; late readings due 412, read 412
```

#### Reading comments

After the late readings, `refresh` reads the comments of every video whose ages have come round — 7 and 28 days after publication (`YOUTUBE_COMMENTS_FIRST_AGE_DAYS`, `YOUTUBE_COMMENTS_SECOND_AGE_DAYS`), then never. One `commentThreads.list` per video: the first page of threads in YouTube's own relevance order, at most `COMMENTS_CAP` (50) threads. Threads are stored whole — the top-level comment and the replies the page carried — and replaced by the next read; the video's raw layer is refreshed, not frozen, as everywhere on YouTube.

The step spends from the general pool under its own ceiling, `YOUTUBE_COMMENTS_DAILY_UNITS` (3,000), measured in booked units — retries included — so a run that keeps failing cannot spend without end. What the ceiling leaves is due again the next day. A video YouTube no longer returns is removed here as any other request removes it. A video whose comments are turned off, and one whose threads YouTube will not give this caller — a members-only video, which the Data API returns as any other, so that nothing tells it off beforehand — is recorded as an empty reading; the second is counted as refused, since it says what was missed rather than what the video is. Anything else stops the step. A run refused for its first ten videos and having read none stops as failed, having spent nine ages: that is a request wrong for every video rather than ten members-only videos in a row, and left alone it would spend every age it asked about and store nothing.

The summary line carries the step: `; comments due 180, read 130, refused 4` — `refused` only when there were any — and the run's record counts all three.

Every `refresh` run is logged in `yt_refresh_runs`: start and end timestamps, outcome (`complete`, `exhausted`, `pool_spent`, `failed`), and how many late readings were due vs fetched. A run without an API key records `failed`, and one on a day YouTube already declared exhausted records `exhausted`; neither makes a single request. A run killed mid-flight leaves no row and therefore does not count as complete — backing `itgraph_youtube_last_complete_refresh_timestamp_seconds`.

In logs, `refresh` writes channel IDs only: cluster job logs (`kubectl logs`) persist on their own schedule, and channel titles do not belong there.

### Subtitles: `yt subtitles`

The text layer held every Telegram post and, of YouTube, titles and descriptions. A video's subtitles are the finished transcript — generated by YouTube for most, written by hand for some — and the Data API does not return them: they are read from the site, as a viewer who is not signed in sees them, with no key and no unit of quota. The host's own address is refused there, so the pass leaves through the second proxy, [a config of its own](#proxy).

```bash
uv run itgraph yt subtitles                      # the pass: what the timer runs
uv run itgraph yt subtitles --limit 3            # by hand: at most three videos, whatever the daily ceiling
uv run itgraph yt subtitles --resume             # after a halt: the next run reads
uv run itgraph yt subtitles --skip VIDEO_ID      # a video that keeps failing: never asked for again
uv run itgraph yt subtitles https://www.youtube.com/watch?v=...   # prints what is stored, nothing asked
```

**An English track where YouTube has one, and for a Russian video the Russian original beside it**; nothing in another language is kept, and no translation is asked for: YouTube answers a translation with a 429 to a caller without cookies. The English track is the first of these that YouTube names and that needs no token: a track written by hand in English; the video's own generated one, where the original is English; the captions of YouTube's English dub, where YouTube dubbed the video — a generated track in English that is no translation. Where a video has none of these, it keeps no English track. A video YouTube dubs automatically has a generated track for every dubbed language, and the engine lists a dub's before the original's. Of several, the one in the language of the video's original audio is the video's, as the engine names it from the audio tracks; where it names none, the track YouTube marks as the original's. Where neither says — the operator's rule — the first track in the channel's language is taken, by hand or generated, where that language is English or Russian: imperfect subtitles are better than none. Where it is not, or no track is in it, the first run to meet the video fails, naming the video and the languages it found; from the second the video is shelved, as "How it stops" says. Where the original is Russian, its track is kept beside the English one — written by hand over a generated one — and never a translation into Russian: a video that speaks English keeps no Russian track, whatever its channel's language. The chat replay of a stream, which the engine lists among the tracks, is not a track. Without a generated one, the first track written by hand is the video's own. Each line is kept with its text, its start and its duration, in `yt_raw_subtitles` — one row a track, by video and language, with how the track came to be: `manual`, `asr` or `dub` — as the raw layer keeps everything: replaced by a later reading only with a better kind of track, gone with its video.

**When.** A video is read 48 hours after publication and checked at 28 days (`YOUTUBE_SUBTITLES_FIRST_AGE_HOURS`, `YOUTUBE_SUBTITLES_SECOND_AGE_DAYS`); the second reading fills a track that is missing and replaces a stored one only with a better kind: written by hand over the original's generated, that over a dub's captions. A broadcast counts from when it ended. With the backfill on, the videos the poll loop still tracks are read before any past its horizon, whatever their lengths, so a new video is read at its first age while the backfill runs. In each group those that have never failed come before any that has, then longest first, so the hours of the stock arrive before its short ones. A shelved video comes after everything else due, and is due again only by the first run 28 days after its last attempt — the second age's setting, `YOUTUBE_SUBTITLES_SECOND_AGE_DAYS`. Videos past the poll loop's horizon are read only with the backfill switched on: the role input `itgraph_yt_subtitles_backfill_enabled`.

**How it is paced.** Nothing on the site paces the pass but itself, so it does: one video at a time, a request every `YOUTUBE_SUBTITLES_GAP_SECONDS` (3) whatever the engine makes of it, at most `YOUTUBE_SUBTITLES_RUN_VIDEOS` (150) a run, and no video once the day has cost `YOUTUBE_SUBTITLES_DAILY_VIDEOS` or thirty days `YOUTUBE_SUBTITLES_MONTHLY_GIGABYTES`. The ceiling's default is 0: a deployment reads nothing until the operator says how much; `--limit` overrides it by hand and counts towards it all the same. The pass asks the engine for nothing a subtitle needs — no player script, no manifest, no retry — and counts the bytes of what it transfers: two requests for a listing, the page and a player answer, and one for a track — three for an English video, four for a Russian one.

**How it stops.** Four ways, each recorded in `yt_subtitle_runs` with what it spent — and, where a video ended it, an error beginning with the video's id:

- a ceiling or the budget spent — `complete`, and what is left stays due;
- a failure that is not YouTube's answer — a connection, a timeout, the proxy, a track that cannot be read — `failed`, the video still due and nothing marked by it; a video that keeps failing by the route ends run after run and is `--skip`ped by hand;
- YouTube's bot check, a 429 or a 403 — `halted`, and **no later run makes any request** until `--resume`. Nothing is retried and no other client or address is tried.
- videos refused in a row from three different channels — `halted` the same way: what YouTube refuses whatever the channel is the route or the page that has changed. The run's error names the videos, and each keeps YouTube's reason in `yt_subtitle_reads`, so a person can tell a changed route from three members-only videos before resuming.

A video YouTube will not serve — private, removed, age-restricted, members-only — is recorded as unplayable with YouTube's reason and never asked again. Refusals of one channel in a row end nothing: a channel's own videos YouTube refuses by content, and those come from one channel.

The pass's own failure is the exception among failures. Where of several generated tracks nothing names the video's, and the channel's language is neither English nor Russian or no track is in it, the pass cannot choose a track: the first run to meet the video ends `failed`, naming the video and the languages it found, and from the second the video is **shelved** — the failure is counted, in `verdict_failures` on its row of `yt_subtitle_reads`, the run's line ends `; shelved <id>`, and the run reads on and is recorded `complete`. A shelved video is asked again only by the first run 28 days after its last attempt, after everything else due; it stays due and unmarked until it reads or `--skip` takes it. To find such videos, read the rows of `yt_subtitle_reads` whose `verdict_failures` is two or more.

The engine is `yt-dlp`, pinned, with no JavaScript runtime, no token and no account: on the probe of 2026-11-29 it returned the tracks of three seed videos with none of the three, where requests of our own to the same endpoints were refused. Two series are served of the runs — when the newest of each outcome ended, and whether collection is halted — and the alert on a halt is theirs.

In logs the pass writes ids and counts, never a title and never the proxy's password.

### Summaries: `yt summarize`

A search found a video by its title — what a creator chose to call it — or by one fragment of its subtitles, two and a half minutes of it. A summary of the whole track is the video's subject at a length one vector holds whole: connected prose of a few sentences, in the track's language, asked for in at most 120 words — an answer that runs past is stored up to three times that. It is written by a chat model reached over an API — GLM-4.7-Flash by default, which its vendor lists as completely free. The provider is three settings: the address, the key and the model (`YOUTUBE_SUMMARIES_BASE_URL`, `YOUTUBE_SUMMARIES_API_KEY`, `YOUTUBE_SUMMARIES_MODEL`), spoken to as an OpenAI-compatible chat completion with a bearer key, so another provider is a change of inputs and not of code. A JSON object of settings, `YOUTUBE_SUMMARIES_REQUEST_EXTRA`, is added to every request's body for a switch of the provider's own; its default turns the default provider's thinking off, since reasoning is output tokens — time at a concurrency of one — that a summary does not use.

**This is the first workload to send what was collected to a party other than Telegram and YouTube.** What leaves is public — titles, descriptions and transcripts, in clear, over TLS, from the host's own address and through neither proxy. Nothing a person wrote into the database is read for a request, and nothing of the operator's. The address must be `https://`, and with no key the pass exits non-zero naming `youtube_summaries_api_key`, before any request and before any run is recorded.

```bash
uv run itgraph yt summarize                                         # the pass: what the timer runs
uv run itgraph yt summarize --limit 3                               # by hand: at most three videos, whatever the ceilings
uv run itgraph yt summarize --resume                                # after a halt: the next run asks
uv run itgraph yt summarize --retry VIDEO_ID                        # a video the pass refused: asked for again
uv run itgraph yt summarize https://www.youtube.com/watch?v=...     # prints what is stored, nothing asked
```

**What is sent and what is kept.** One request a video, and the same again only after an overload or a 5xx: its title, its description and the lines of its track joined in order without their timings — the English track where one is stored, otherwise the Russian one — with an instruction naming the track's language and the word limit. The answer is stored as it was given, trimmed of the whitespace around it: one row a video in `yt_video_summaries`, naming the track it was made from (its language and the time of its reading), the model that wrote it, its tokens and the moment. An answer that is empty, cut off by its limit of tokens or over three times the word limit is not stored. The summary's vector lives on the same row, absent until the embedding job makes it and cleared when the summary is replaced — [Text embeddings](#text-embeddings-embed-and-search) embeds what is missing, so a summary written in the day is searchable from the next night's run.

**When.** A video is summarized once, and again when its track changes — a better track, the arrival of its English one, another configured model — as it is chunked again. While the backfill is off, only the videos the poll loop still tracks are summarized; the stock is switched on by the role input `itgraph_yt_summaries_backfill_enabled`. Inside the horizon before past it, those that have never failed on the route before any that has, longest first, and among one length the newest.

**How it is paced.** One video at a time, never two requests at once, `YOUTUBE_SUMMARIES_GAP_SECONDS` (1) between the end of one request and the start of the next; at most `YOUTUBE_SUMMARIES_RUN_VIDEOS` (150) a run; no video once `YOUTUBE_SUMMARIES_RUN_MINUTES` (40) have passed since a scheduled run started; and no video once the day has cost `YOUTUBE_SUMMARIES_DAILY_VIDEOS` or thirty days `YOUTUBE_SUMMARIES_MONTHLY_TOKENS`. The ceilings are 0 by default: a deployment asks for nothing until the operator says how much. The minutes are what end a run: a video took 28 to 164 seconds on the pass's first day, at a concurrency of one, and the count is the outer bound. The role reads the minutes from its input `itgraph_yt_summaries_run_minutes` and ends the Job fifteen minutes later, so that no scheduled run is cut off by the deadline — a run cut off records no row. A run by hand with `--limit` is bounded by its limit alone, whatever the ceilings and the minutes, and what it asks for counts towards the ceilings all the same — the pilot runs under ceilings still at zero. A video counts as asked when a request was made for it, whatever came of it, and counts once however many times it was asked: each try after an overload or a 5xx is one of the run's requests in `yt_summary_runs`, and the video is one against the ceiling. A track too long to send is refused without a request and does not count.

**How it stops.** Five ways, each recorded once at its end in `yt_summary_runs` with what it spent — and, where a video ended it, an error beginning with the video's id:

- a ceiling or the budget spent — `complete`, and what is left stays due;
- the run's minutes spent — `complete`, as a ceiling's, the video in hand finished, the line saying `the run's minutes are spent`, and what is left stays due;
- the provider's 429 — `rate_limited`: no run asks again before thirty minutes (`YOUTUBE_SUMMARIES_RETRY_MINUTES`) or, where it is later, the moment a `Retry-After` names. An overload is asked again first: a 429 whose code is in `YOUTUBE_SUMMARIES_OVERLOAD_CODES` (`1305`, the provider's *temporarily overloaded* — a moment, where a cap is not) gets the same request again, each try one of the run's requests, up to `YOUTUBE_SUMMARIES_OVERLOAD_RETRIES` (9) times, `YOUTUBE_SUMMARIES_OVERLOAD_SECONDS` (20) apart. A `Retry-After` later than that pause and no later than the pauses together is waited in its place; a longer one ends the run at once, as every other 429 does. An overload that outlasts the retries is not a cap — the provider answers the next video as readily as it refused this one — so the video stays due, counted once against the day's ceiling, and the run waits the pause once more and reads on to the next video. Three videos in a row that outlast theirs end the run as a 429 does, the error naming the three and the code; a stored summary ends the row. The error names the code the provider answered, where its body has one. A run that starts inside the wait asks for nothing and is recorded the same way, so the series say the pass is waiting rather than that it completed;
- a 401, a 403, or a 429 whose code is in `YOUTUBE_SUMMARIES_HALTING_CODES` — `1113`, no balance; `1309`, a coding plan expired; `1311`, a plan without the model; `1313`, an account flagged; `1314`, an enterprise package expired; `1315`, a key for enterprise coding only — `halted`, and **no later run makes any request** until `--resume`;
- a failure of the route — a connection, a timeout, or a 5xx that stayed — on a video that has never failed on it: `failed`, the video still due. An answer of 5xx is asked again first, up to `YOUTUBE_SUMMARIES_FAILURE_RETRIES` (2) times, `YOUTUBE_SUMMARIES_OVERLOAD_SECONDS` apart, each try one of the run's requests; a connection that fails and a timeout are not, since the request may have been answered and paid for. From the second failure on one video, under one track and one model, the video is refused and the run reads on; a success clears the count. Three refusals in a row end the run `failed` the same way, naming the three: what is refused whatever the video is the pass's own fault, in its request or in what it accepts, and the run after a release needs nobody to resume it.

An overload and an answer of 5xx are the two answers asked again in a run. No other is — a timeout, a refusal or a 429 of another code ends the run or refuses the video at once — and no other key, model or address is tried in its place.

**The ways a video stops being asked for.** A refusal is recorded in `yt_summary_reads` with its reason and holds while the video's track and the model stay: a request the provider will not take (a 400, or any other answer that is none of the above), an answer that cannot be stored, a track longer than `YOUTUBE_SUMMARIES_MAX_CHARS` (600,000 — never split in parts), a track with no line that carries text, and a second failure of the route. `--retry <video>` clears the refusal and the failures, by link or id, so that a prompt corrected or a limit moved reaches the videos refused before it; for a video that is not stored it changes nothing and exits non-zero.

**The pilot.** The instruction's wording is what the first runs calibrate: three videos by hand say whether the model's id is right as the provider spells it and whether it takes the switch in the extra body — an unknown parameter is a 400 on every request, and three refusals in a row end a run at once. Then about 200 across the lengths and both languages, read through the tunnel: lengths and languages of the summaries, refusals and their reasons, the tokens a video. Where the pilot says so, the instruction is corrected in a release and the refused videos are brought back with `--retry`. The runbook has the steps.

Given a link or a video id, the command prints what is stored — the summary with its track, the model, its tokens and the moment, or the refusal and its reason — and reaches nothing beyond the database. Two series are served of the runs — when the newest of each outcome ended, and whether the pass is halted — and the alerts are theirs. In logs the pass writes ids and counts, never a title and never the key.

### Adding channels: `yt add`

The starter list was assembled manually from outside suggestions, including LLM outputs. That means it contains renamed, dead, and hallucinated handles — and a hallucinated handle can turn out to be someone else's real channel. Every entry is therefore resolved to a channel ID via the API before anything is written to the inventory. Entries that fail to resolve create nothing.

```bash
uv run itgraph yt add @fakehandle https://www.youtube.com/channel/UC...
uv run itgraph yt add --from-file seeds.txt --limit 50 --failures failed.txt
```

File format is one entry per line. Blank lines and `#` comments are skipped, and inline `#` comments after a space are allowed. Accepted inputs:

- `@handle` and bare `handle`;
- `youtube.com/@handle` with or without scheme, with `www.`/`m.`, with tails like `/videos` or `?si=...`;
- `youtube.com/channel/UC...` and bare `UC...`;
- legacy `youtube.com/user/NAME`.

Rejected all at once with line numbers **before** the first network call:

- `youtube.com/c/NAME` and bare `youtube.com/NAME`: the API has no lookup method for custom URLs, and guessing a handle from a name risks landing on the wrong channel;
- links to videos, Shorts, streams, and playlists.

For all of those, the answer is the same: open the link and copy `@handle` from the channel page.

What costs quota and what is free:

- an entry the inventory already answers itself (ID present, or handle stored in a channel's raw data) costs nothing, so rerunning the same file after a halt picks up from where it left off;
- channel IDs batch at 50 per unit, handles cost 1 unit each;
- `--limit` counts requests, not lines.

New entries start unreviewed (`candidate`), and `yt add` never sets curation: whether a handle now belongs to someone else is judged by a human looking at the fetched channel, not by the text file that named the handle. Channels already in the inventory have only their API data refreshed; curation is untouched.

`--failures PATH` writes unresolved entries in the same format with the reason as a comment, ready as input for the next run. `--failures -` writes failures to stdout and the report to stderr so they stay separate over SSH (see [Running from the host](#running-from-the-host)).

### Running from the host

The working database, bot, and collection live on the host, while curation is bulky, routine work best done on your own machine. Commands therefore run on the host with stdin and stdout wired back here:

```bash
scripts/on-host.sh yt channels
scripts/on-host.sh yt add --from-file - --failures - < seeds.txt > failed.txt
```

The host comes from `ITGRAPH_SSH`: your account on the host, `you@host`, with sudo. Arguments arrive exactly as typed, preserving spaces and quotes, and the exit code matches the command on the host.

This is not a tunnel to Postgres. With a tunnel, local code could outpace the host's schema and `DATABASE_URL` would alternate between the working database and local Postgres — the exact "one keystroke, two databases" hazard `db/guard.py` guards against.

Each command runs in a dedicated Job built from what the role deployed, so it executes the deployed image rather than local code. The Job is deleted once the command exits. Maximum lifetime is four hours: a command running longer is terminated, and `backfill` resumes from where it left off on rerun.

A long command is left to its Job instead, and the terminal is free. `embed` and a resume of the subtitles pass are; any other command is with `--detach`, after the variant flag — for a pass a schedule runs that has to be started by hand:

```bash
scripts/on-host.sh embed
scripts/on-host.sh --subtitles yt subtitles --resume
scripts/on-host.sh --detach yt backfill
```

There the command is the Job's own: `embed` from its CronJob's template, which carries the memory and the deadline it needs; any other from the console's manifest, with the command in the sleep's place and the same four hours as its bound. The script returns once the Job has run for twenty seconds without failing, printing what it has said so far, its name, and the commands to follow its logs, read its status and remove it — or at once if the Job has already ended, with what it said and its exit status. One that fails inside those seconds ends the script with status 1 and its last lines. Nothing is exec'd into the Job and nothing deletes it: an interrupted pass is resumed by the next run, the Job's own deadline ends a stuck one, and its logs stay — a day for a console's, until they are no longer wanted for `embed`'s. The two output streams arrive as one, and such a command reads no standard input: an argument of `-` alone is refused.

Commands needing the Telegram session — `resolve`, `backfill`, `metadata` — conflict with the collector: [one process holds the session](#one-process-holds-the-session). Forgetting to stop it is not a disaster — the command refuses and names the holder — and the normal sequence is:

```bash
scripts/on-host.sh --loop stop           # returns once the collector pod is gone: session is free
scripts/on-host.sh --session tg resolve  # with session; routes strictly via the namespace proxy like the collector
scripts/on-host.sh --loop start          # returns once the collector is ready again — same deployed image
```

Waiting for the pod to terminate is half of what `stop` does: without it, the next command races the shutting-down collector for the session and loses.

The subtitles pass is run by hand through its own variant, which reaches the subtitles' proxy and the database and holds no Telegram credential — a first run before the ceiling is raised, a resume, a skip. The resume is a whole pass, so it is left to its Job as [above](#running-from-the-host); the others are read here:

```bash
scripts/on-host.sh --subtitles yt subtitles --limit 3
scripts/on-host.sh --subtitles yt subtitles --resume   # left to its Job: the terminal is free
```

Printing what is stored needs neither: `scripts/on-host.sh yt subtitles <link or id>` reads the database alone.

The summaries pass has a variant of its own in the same way, which reaches the summaries' provider and the database and holds that provider's key and no Telegram credential — the pilot's run by hand, a resume, a video asked for again. A long run by hand, the pilot's two hundred across the lengths, is left to its Job with `--detach`, after the variant flag:

```bash
scripts/on-host.sh --summaries yt summarize --limit 3
scripts/on-host.sh --summaries yt summarize --resume
scripts/on-host.sh --summaries --detach yt summarize --limit 200
```

And printing what is stored needs neither here too: `scripts/on-host.sh yt summarize <link or id>` reads the database alone. Both variants exist only where their key is configured.

### YouTube: review

Curation runs via a TSV file exported from the host, edited locally in an editor, and applied back:

```bash
mkdir -p ~/itgraph-review
scripts/on-host.sh yt review-export > ~/itgraph-review/batch.review.tsv
# edit in VS Code / Sublime; open each channel via the link in the last column
scripts/on-host.sh yt review-apply - < ~/itgraph-review/batch.review.tsv
rm ~/itgraph-review/batch.review.tsv
```

By default, unreviewed channels are exported. `--status maybe` exports deferred channels along with whatever was already recorded on them.

The file is TSV. Left columns are editable: `decision`, `kind`, `lang`, `reason`, `note`. Right columns help recognize the channel: handle, title, subscriber count, declared language and country, channel link, and `source` — how the channel entered (`manual`, `telegram`, `mention`, `featured`, `search`; search discoveries also show the query from the earliest run within 30 days that returned it). Counts are omitted: no seed counts, family counts, or result counts. Right columns are ignored on apply. A file exported before the `source` column existed is rejected by `review-apply` as having altered headers: re-export it. The header notes the export timestamp and valid values. Columns are tab-separated; if your editor converts tabs to spaces on save, `review-apply` detects and rejects it — disable tab-to-space expansion for `.tsv`.

| column | values | when required |
|---|---|---|
| `decision` | `seed`, `maybe`, `reject`, empty | empty — row skipped |
| `kind` | `personal`, `company`, `media`, `event`, `education` | for `seed` |
| `lang` | `en`, `ru`, `other` | for `seed` |
| `reason` | `not_it`, `adjacent`, `crypto`, `infobiz`, `ads`, `content_farm`, `consumer_tech` | for `reject`, and only for `reject` |
| `note` | free text | — |

On rejection, `note` stores into the rejection note; otherwise into the kind note. Values are case-insensitive.

**Apply is all-or-nothing.** The entire file is validated first. A seed missing kind or language, a rejection missing a reason, a typo in a value, an unknown channel ID, a duplicate channel row, or kind/lang/reason filled without a decision — all are reported together with line numbers, and while any error exists, nothing is written, not even valid rows.

If a channel was reviewed (e.g., via `mark`) after export, that row is a **conflict**: it is skipped while all non-conflicting rows apply. Re-applying the same file changes nothing, not even curation timestamps.

The file holds collected channel data. Deleting it after applying is your part of the workflow. Never commit it; `.gitignore` catches `*.review.tsv` if saved in the repo by mistake.

To review one channel at a time or change an existing decision, use `mark`. Review files never overwrite an existing decision. Flags omitted from `mark` are left untouched: `--maybe` without `--kind` keeps the existing kind, language, and note; `--reject` keeps the existing kind and language. The difference from TSV is deliberate: the TSV shows current values so an empty cell means "clear", whereas `mark` shows nothing so an omitted flag means "leave alone." Rejection notes travel with the reason: a new `--reject` without `--note` clears the rejection note.

```bash
scripts/on-host.sh yt mark @fakehandle --seed --kind personal --lang en
scripts/on-host.sh yt mark UC... --reject --reason consumer_tech --note "phone reviews"
scripts/on-host.sh yt mark UC... --maybe
scripts/on-host.sh yt channels                  # progress: statuses, seed languages, payload freshness
scripts/on-host.sh yt channels --status seed
```

Channels can be addressed by `UC...` ID or by handle (with or without `@`, case-insensitive). Handles are looked up in stored channel payloads, so channels without a fetched payload can only be addressed by ID.

#### What kind means

What the channel **is**, not what it covers. Same rule as Telegram:

- `personal` — an individual creator's channel, including educators;
- `company` — a company channel, including devrel;
- `media` — editorial outlet, publication;
- `event` — conferences, meetups, communities: on YouTube, talk archives;
- `education` — an institution or course publisher (universities, freeCodeCamp-style orgs).

Podcast is a format, not a kind: an individual's podcast is `personal`, a company's podcast is `company`.

#### The "IT" boundary

| channel | decision |
|---|---|
| gadget reviews, consumer tech, PC builds, consumer hardware | `reject consumer_tech` |
| gamedev: devlogs, engines | `seed` |
| gaming, game reviews | `reject not_it` |
| CS and math pop-science | `seed` |
| general pop-science | `reject adjacent` |
| "make money with AI" | `reject infobiz` |
| faceless AI channels, stolen talk reuploads | `reject content_farm` |
| IT in a third language | `seed`, `lang other` — topic decides, not language |
| channel inactive for a long time | not a reason to reject: activity shows up in videos |

A content farm accidentally accepted as a seed is not a disaster. That was how a weakness in the Telegram cascade detector got discovered in production.

### Affiliated channels: `yt affiliates` and `yt family`

The same two commands as on Telegram, over the YouTube tables, for the same reason: an author's channels reference each other, and [those references are one family](#channels-from-telegram-yt-tg-lookup-and-yt-tg-candidates), not several.

```bash
uv run itgraph yt affiliates                          # propose and rank candidate pairs
uv run itgraph yt family @main @podcast               # confirm a pair
uv run itgraph yt family @a @b @c @d                  # confirm a whole group at once
uv run itgraph yt family @main @other --reject        # reject
uv run itgraph yt family @main @other --withdraw      # undo a decision
uv run itgraph yt family --reject-token acme          # reject every pending pair one token proposed
uv run itgraph yt family --reject-all                 # reject every pair the review list shows
```

`yt affiliates` hits no network and spends no quota: it reads the titles, descriptions and handles stored in `yt_raw_channels.payload`. Three signals propose a pair — a description that names the other channel, a title token the two share (`--min-token-length`, `--max-token-channels`), and a token that a reference between two of its carriers corroborates (`--max-corroborated-channels`). The list shows only pairs with a seed on a side; the rest are computed and stored, and `--any-status` shows them.

`yt family` is the only command that records a YouTube family, and it records only what you decided: `affiliates` proposes. A family is the connected components of the confirmed pairs, read through the `yt_channel_families` view, with no main channel; confirming a pair that bridges two families merges them. Channels are addressed by `UC…` id or by handle, as `yt mark` takes them.

[`itgraph offer-families`](#offering-pairs-to-the-bot-offer-families) runs this detection unattended every 15 minutes, and offers the bot the pairs of both platforms.

### Poll loop: `yt watch`

One pass of the loop: discover newly uploaded seed videos and take due counter snapshots. On the host, CronJob `itgraph-yt-watch` runs every 15 minutes when a key is set in the vault; cadence is controlled by `itgraph_yt_watch_schedule` (cron syntax), in Moscow time. There is no daemon: each run is a separate pod that does its job and exits; `Forbid` concurrency prevents overlapping runs. A hung pass is killed by `activeDeadlineSeconds` after 10 minutes — matching the old systemd `TimeoutStartSec` — so it cannot silently block future passes.

```bash
uv run itgraph yt watch
# complete: 100 channels, listed 3, new 2, readings 14, removed 0
```

What each pass does:

1. **Queries all seeds**, 50 channels per unit, refreshing their stored API data at the same time. The response includes each channel's public video count.
2. **Lists uploads** (`playlistItems.list`, 1 unit per channel) only for channels whose video count changed in either direction — plus once every 24 hours for every channel regardless of count: the video count is just a cheap hint. An upload and a deletion in the same interval leave it unchanged, and YouTube does not document how fast the counter updates. A "new" video is one unseen so far and published within the 29-day watch horizon. A channel's very first listing therefore picks up recent videos too: their snapshots begin at an arbitrary age, giving us the late part of the curve immediately instead of waiting four weeks.
3. **Reads videos** (`videos.list`, 50 videos across any channels per unit): newly discovered ones first, then all due snapshots from youngest to oldest. Each response refreshes stored video data and records a counter snapshot — views, likes, comments.

Snapshot schedule: on discovery, then at 1, 2, 4, 8, 12, 18, 24, and 36 hours, and 2, 3, 4, 5, 7, 10, 14, 21, and 28 days. Stream age counts from actual stream start; all other videos count from publication. Missed snapshots are not backfilled, just like Telegram: age is a fact stored on each row, not a slot index. Scheduled premieres/livestreams are not sampled until live; they are checked at their scheduled start and hourly afterward, and dropped a week after a no-show.

All formats are polled — standard videos, Shorts, livestreams, premieres. Format is not recorded anywhere; scoring infers it. Undocumented playlists like `UUSH` and scraping outside the API are never used.

**Why check video count instead of listing every channel.** Playlist listing costs 1 unit per channel and does not batch: 500 channels every 15 minutes would cost 48,000 units per day on a 10,000-unit quota. Using the video count plus a daily sweep costs roughly 440–540 units/day per 100 channels and 1,830–2,500 per 500 by the estimate made before deployment. Measured in production it is about 3 units a channel a day, most of it discovery — 2,760–2,925 for 894 channels — and the watch reserve is 4,000, which holds to about 1,250 channels. Past that the loop paces itself; from about 1,360 channels discovery and the counts that moved alone spend the reserve, and the loop stands idle at the end of each quota day.

**Where things live.** Videos sit in `yt_raw_videos` and snapshots in `yt_raw_video_stats`; both are in full dumps. A video's next due time and discovery source sit on the video row itself and go with it. A video YouTube stops returning (deleted or privated) is deleted immediately along with all its snapshots. Past the horizon, `yt watch` stops polling the video; until it turns a year old, `yt refresh` keeps it fresh via past-upload refreshes. Operational tables — `yt_channel_polls` (whose listing is due, last run, errors) and `yt_watch_passes` (what each pass did) — store no YouTube payloads.

**Pacing and exhausted pool.** The pass compares spending over the Pacific day against an even share of the reserve plus 10%. If running ahead of pace, daily checks and snapshots for videos older than a week defer while everything else proceeds normally. If the reserve runs out or YouTube returns `quotaExceeded`, the pass stops, commits completed work, and exits **with code 0**, printing the reset time — an expected condition, so scheduled runs need not go red 30 times until reset. Exit code 0 is also returned if a pass starts while another is already running: two concurrent passes would duplicate snapshots and double-spend quota, so the second declines. Exit code 1 means a real error: YouTube rejected calls fatally, or the key is missing.

The pass lock is separate and unrelated to the Telegram session: `yt watch` and Telegram commands never block each other. There are no quiet hours: there is no user account trying to look human, and Moscow night is US evening when uploads peak.

```bash
scripts/on-host.sh yt watch          # run manually from host
scripts/on-host.sh yt watch-status   # what is tracked and what the last pass did
# 214 video(s) tracked, 3 due now
# watch pool: 1210 of 4000 units today, on pace
# found in 7 days: 31 by the video count, 2 by the daily check, 0 by first listings
# last pass 2026-10-27 09:15 UTC, complete: listed 2, new 1, readings 9, removed 0
```

The `found in 7 days` line is the main check on the design: anything caught by the daily check was missed by the video count. If that number grows large, the discovery scheme needs revisiting.

**First run.** The first pass lists uploads for every seed at once: 100–500 units in one go, inside the reserve. Run it by hand and inspect `yt watch-status` and `yt quota` to verify YouTube accepts our `fields`, how hidden counters come back, and what initial listing costs; trust the cron timer after that.

Pass logs contain channel and video IDs only.

**Retention.** Everything stays forever: both videos and snapshots. Only videos YouTube stops returning are deleted.

### Upload history: `yt backfill`

Polling sees only a channel's last 29 days — around 650 videos per hundred seeds. The mention graph and candidate discovery read whom a channel mentions and links to, and a full year of uploads is roughly twelve times larger. Each seed's uploads playlist is therefore walked back once — one year by default (`YOUTUBE_BACKFILL_DAYS`) — and from then on the rolling year maintains itself: `yt watch` feeds the front, `yt refresh` keeps it fresh, and videos older than a year age out at the back.

```bash
scripts/on-host.sh yt backfill                         # all unwalked seeds
scripts/on-host.sh yt backfill @fakehandle --whole     # named channels, to end of playlist
scripts/on-host.sh yt backfill --limit 100             # at most 100 requests
scripts/on-host.sh yt backfill-status
```

**What the pass does.** Pages through a channel's uploads 50 items at a time (`playlistItems.list`, 1 unit per page) and fetches video details for each page (`videos.list`, 1 more unit). Stops on the page containing the first video older than the depth cutoff (the page was already paid for in full). With `--whole`, walks to the end of the playlist while still saving only videos within the depth cutoff — verifying the ordering assumption that early-stop relies on. Each page commits together with the videos it reached. Per channel, at most `YOUTUBE_BACKFILL_MAX_VIDEOS` videos (1,000; `0` for unlimited). The most prolific current seed uploads ~590 videos per year, so the ceiling cuts nothing today.

**Ordering is verified, not assumed.** YouTube nowhere documents that uploads playlists strictly run newest-to-oldest. The first page truly is newest, confirmed from polling. Later pages are tracked by the walk itself: every video newer than an already-seen video, every undated item, and every video omitted by `videos.list` — those are the three counters in `backfill-status`. Undated items are queried rather than skipped: they can be unstarted scheduled streams.

**What the walk leaves to polling.** Videos younger than the poll horizon (29 days) are left untouched for `yt watch` to discover and poll. Videos already in the database are never re-fetched or overwritten. A scheduled stream whose listing timestamp falls outside the horizon would never be spotted by polling; the walk stores it with `due_at` at its scheduled start so `yt watch` picks it up at stream start, polls it on schedule, and drops it a week after a no-show. Its discovery path stays `backfill`.

**Every video also writes a snapshot.** The walk requests videos with `statistics`, so every video saved by `backfill` or refreshed by `refresh` writes a snapshot (`yt_raw_video_stats`) from the same response — providing the settled channel level that scoring needs.

**Where things live.** Videos sit in `yt_raw_videos` with source `backfill` and `due_at` NULL. Walk state lives in `yt_backfill_walks`, one row per channel: when walked, back to when, pages and videos count, the three anomaly counters above, whether capped, and last error. No YouTube payloads or video dates live there. Both tables are in full dumps. A channel's walk record clears if it stops being a seed (via `mark` or review file) or if YouTube stops returning it; a channel later re-promoted to seed gets walked again.

**Switch.** `YOUTUBE_BACKFILL_ENABLED`, and on the host `itgraph_yt_backfill_enabled` in role defaults (`deploy/ansible/itgraph/defaults/main.yml`). Off (`false`) by default in code, enabled on the host alongside the mention graph (change 4). When off:

- CronJob `itgraph-yt-backfill` does not exist; nothing walks automatically;
- `yt refresh` skips past uploads, leaving them as initially read.

Manual walks still work when the switch is off — that is how verification runs are done. Turned on together with the mention graph (`yt mentions`, below), its first consumer. When on, the role installs CronJob `itgraph-yt-backfill` (hourly at :30 Moscow time) to walk any unwalked seeds while `yt refresh` keeps walked history fresh. Hourly ensures a newly promoted seed gets its year of history within an hour of review; a run with nothing to walk makes zero requests and spends zero units. It used to run once a day at 11:30 right after quota reset when walking entire batches of seeds; now it handles one or two channels at ~9 units each, guarded by the general pool floor at any hour.

**Quota.** The walk spends from the general pool while leaving `YOUTUBE_BACKFILL_GENERAL_FLOOR` units (2,000) reserved for `yt add`, `yt refresh`, and future channel discovery. The floor is enforced at reservation time by the same conditional `UPDATE` as the pool ceiling. Measured in October (105 seeds, 0.22 uploads/channel/day), a full year costs ~430 units per 100 channels and ~2,140 per 500 — or 740 and 3,680 at twice the upload rate. One run for 100 channels, one day for 500. The walk has its own lock: it neither blocks nor waits on `yt watch` or Telegram commands.

**Exits.** Reaching the floor, exhausting the pool, `--limit`, or `quotaExceeded` halts the pass **with exit code 0**: committed progress is saved and the next run picks up. Exit code 0 is also returned if another walk is already running. Exit code 1 means a real error: a request failed after all retries, YouTube failed fatally, or the API key is missing. The channel interrupted mid-walk stays marked unwalked and restarts from page 1 next time (page tokens are not persisted across runs because YouTube does not document their lifetime); already-saved videos are not re-fetched, so restarting only replays listing pages. A channel whose uploads playlist is missing (404) or forbidden (403) records an error on that channel and moves on.

**First run.** Pick five seeds with fewer than 300 videos and walk them completely:

```bash
scripts/on-host.sh yt backfill UC... UC... UC... UC... UC... --whole
scripts/on-host.sh yt backfill-status
scripts/on-host.sh yt quota
```

That costs around 25 units. Zero in "out of order" confirms the ordering assumption behind early stopping; "undated" and "not returned" show how the API surfaces deleted, private, and scheduled videos. If order fails, investigate before enabling the scheduled CronJob.

Logs record channel and video IDs only.

### YouTube virality: `yt baselines` and `yt score`

The equivalent of `baselines` and `score` for Telegram, adapted for videos: each video is judged against its own channel, its own format, and its own age.

```bash
uv run itgraph yt baselines   # recompute what is normal per channel
uv run itgraph yt score       # detect spikes, record alerts
```

Neither command needs a YouTube API key: both read only stored videos and snapshots, make no YouTube calls, and spend zero quota. On the host, CronJob `itgraph-yt-baselines` runs `yt baselines` at 05:30 after `yt refresh`, and `itgraph-yt-score` runs `yt score` every 15 minutes, six minutes after `yt watch`. Both run in every environment, including test.

**What is scored.** Videos of `seed` channels with language `en` or `ru`: `other`-language channels receive no alerts and are skipped from scoring. Ownership is whichever channel YouTube attributes the video to right now. Three signals — views, likes, comments — each against its own curve. A counter hidden by YouTube (hidden likes, disabled comments) is skipped rather than treated as zero.

**Two formats.** Short-form — no broadcast metadata and duration ≤ 180 seconds (`youtube_scoring_short_max_seconds`, the Shorts limit); long-form — everything else without broadcast metadata. There is no "is a Short" flag in the API. Measured on our corpus, 61–180s videos behave like one-minute clips rather than long videos, while `#shorts` appears on only one in eight short videos. Each channel gets two references — short-form and long-form — because Shorts and conference talks do not share view scales. Livestreams and premieres (carrying `liveStreamingDetails`) are not scored. Videos lacking a readable duration are skipped too. Both counts appear in the pass summary.

**Age — from 3 hours to 8.5 days.** Contiguous bands, each covering one scheduled `yt watch` reading: 4, 8, 12, 18, 24, 36 hours, and 2, 3, 4, 5, 7 days. Nothing scores below 3 hours: view counts lag early on — at hour 1 one in ten videos reads zero, and at hour 2 a quarter stay unchanged between reads. Past 8.5 days, no alerts are raised.

**Channel reference.** Median at 1 day old (the 21–30h band) across the channel's 20 latest videos of that format no older than 180 days, requiring at least 10 (`youtube_baseline_recent_*`). For comments, the mean including zeros. Channels with too few recent videos use a fallback reference: the median across their settled videos, one reading per video — the earliest reading in the 29–120 day window (`youtube_baseline_mature_*`), requiring at least 10 videos, multiplied by the channel-kind factor. Earliest rather than latest: late readings sample past uploads daily up to 120 days, so "latest" would use readings at the video's current age — causing the reference to climb for three months straight and z-scores to sink artificially. Settled readings come from `yt refresh` (every 25 days with full data plus [late readings](#late-readings-of-past-uploads)) and `yt backfill`. Comments have no settled-history fallback, just like Telegram.

**Curves and spread** are per channel kind and format. A kind lacking enough data borrows the overall curve for its format, noted in baseline output (`borrowed`). Spread is per age band, using a band's own spread only from 100+ distinct videos.

**One video — one alert per signal**, on its strongest reading. The alert links the snapshot that produced that score and takes the displayed comment count from that same snapshot. Its message reads as a Telegram alert's — the signal and how far past the usual, the video by its title and channel with its age, the link to it on YouTube — with no counts and no time of a score, and with the video's stored summary quoted before the link where one is stored when the message is rendered; a track is first read 48 hours after publication, so an alert on a younger video carries none, and where one is stored later the bot writes it into the message of an alert sent on its own, as the Alerts section says. **A channel's spikes over 24 hours** (`youtube_alert_spike_fold_hours`, 24 h) fold into one event: the first becomes the lead message and later ones fold into it, so a conference uploading a batch of talks produces one alert rather than ten. Twenty-four hours rather than Telegram's six: video readings are spaced across hours and days, so videos from one upload batch cross threshold at different scheduled ages.

**Dedicated threshold** — `youtube_alert_spike_z` shared across both languages, along with comment floor `youtube_alert_spike_comments_min`: `3.0` and `10`. Calibrated via replay of November 2–12, 2026: yields roughly three English alerts per day, inside the target 2–5, with nearly all crossings holding. The comment floor stays at Telegram's 10 for now: in that replay, comments never crossed threshold at any tried floor.

**Replay.**

```bash
uv run itgraph yt score --replay                                   # what would have fired over two weeks
uv run itgraph yt score --replay --threshold 3.7 --threshold 4.5   # two thresholds in one pass
uv run itgraph yt score --replay --comments-min 5                  # different comment floor
uv run itgraph yt score --replay --since 7 --list                  # one week, listing every video
```

Unlike Telegram's replay, baselines here refit in memory at the start of each day (Moscow time) so each day is judged against its own prior baseline — otherwise over two weeks of data, curves would fit on the very days being scored. Replay writes nothing. It prints alerts, crossings, and folded alerts per language and per day, crossings per signal and format, and gaps between crossings on the same channel (which size the fold window). With `--list`, every video prints by ID with z, actual, and expected values, plus what folded alerts folded into.

**Replay verifies whether a hit "held" automatically instead of by eye.** Each crossing is followed to the video's latest snapshot:
- **held** — the latest snapshot is at least 3 days newer, and the video still stands at least 2x above what that channel's format normally reaches at that age;
- **faded** — equally old snapshot, yet the video settled back toward norm (typically an early view counter catching up, a brief flash, or an overly narrow band spread);
- **too early** — no snapshot 3+ days later yet.

Those shares appear alongside volume per language. Pick the lowest threshold whose volume fits the target and whose crossings mostly hold. Three days and 2x are replay evaluation criteria only; the live pass ignores them. Without flags, days before November 12, 2026 are excluded: settled readings from past uploads arrived on the 11th, and each day only sees snapshots taken before that day started. `--late-settled` lets each day use settled readings taken later up to the end of the replay window — and only those. Settled videos are a month or more old, not the ones being scored, so there is no future-leakage hint about the scored videos. The tradeoff is reading settled videos a few days older than they would have been; at that age it barely shifts counts and the kind factor absorbs it. The output notes when the flag is active. Initial threshold tuning used November 2–11 with it; later calibration omits it.

The pass summary line, like Telegram's, distinguishes "nothing happened," "channel not scored," and "channel scored against settled videos," and separately counts skipped broadcasts and videos without duration.

### Weekly list: `yt weekly`

Once a week, per language — the channels whose videos over the week outperformed their usual level the most.

```bash
uv run itgraph yt weekly                          # lists for the latest completed week
uv run itgraph yt weekly --preview                # same by ID, writes nothing
uv run itgraph yt weekly --week 2026-11-16        # another completed week, by its Monday
```

No YouTube key needed: the command reads only stored videos, snapshots, and baseline runs. On the host, CronJob `itgraph-yt-weekly` runs Mondays at 10:00; missed runs catch up for six days and still compute that same completed week. Runs in every environment including test, sending to its own chat there.

**Week** is Monday 00:00 to next Monday 00:00 Moscow time, by video publication time. Every video appears in at most one weekly list. Snapshots are read up to computation time: a Sunday evening video has hours of snapshots by Monday morning, while last Monday's video has seven days. Scoring accounts for age, so a young video is not penalized for youth, though its spread is wider.

**Scoring matches the live pass.** Each snapshot is scored against the baseline run that was newest when the snapshot was taken — the exact baseline `yt score` used, which is why baseline runs are never deleted. Snapshots taken before the first baseline run are skipped and counted in the summary. Signals and comment floor match live alerts. Broadcasts and durationless videos are skipped.

**One entry per channel.** A video qualifies if its best score reaches at least `youtube_weekly_list_z` (2.0). A channel enters via its best qualifying video; its other qualifying videos are counted ("+N more channel videos above norm"). Channels sort by descending score; ties break by whichever crossed first, then by video ID. Lists hold at most `youtube_weekly_list_size` (10) channels; if fewer qualify, the list stays shorter rather than padding below threshold. Shorts and long-form videos compete together, with Shorts tagged. Language is the channel's label at computation time: a computed list never migrates between topics.

**What is stored.** `yt_weekly_lists` — week, language, computation timestamp, parameters, videos scored, channels above threshold, delivery state. `yt_weekly_entries` — rank, channel, video, snapshot, signal, score, expected value, count of other qualifying videos. No titles and no YouTube counts are stored: the bot reads them at send time like alerts. An entry cascades on deletion with its snapshot. Rerunning the same week writes nothing and says so.

**Message.** The bot sends each list to its language topic: exempt from the daily cap, outside the digest, after quiet hours, link previews disabled, split into parts if longer than one message. Sent parts are tracked so a failed part retries without duplicating already-sent parts; continuation headers say so. Each entry shows what an alert leaves out — YouTube counts with observation timestamp, and the itgraph score attributed to itgraph — and, as an alert does, the link to the video on YouTube, its title, channel and age. For views and likes, the score reads as fold-increase above normal (lists store the expected value scored against); for comments, count and norm. A week with nothing above threshold still sends: `"Выше нормы — ничего"` ("Nothing above norm") with the scored video count, distinguishing "nothing spiked" from "nothing was scored."

**Verification on backup.** Restore marks unsent lists as sent and checks this; it then runs `yt weekly --preview` on the restored data. Preview writes nothing, so scheduled computation on the copy is unaffected.

#### Second wind

Same as Telegram's weekly list (`weekly`, "Second wind"), inside each language list and with its own settings: `youtube_weekly_second_wind_enabled` (off), `youtube_weekly_second_wind_acceleration` (3), `youtube_weekly_second_wind_norm_share` (0.5), `youtube_weekly_second_wind_size` (5). Also shadowed until calibrated and enabled by a release. Differences:

- **Eligible videos.** Long-form videos (longer than `youtube_scoring_short_max_seconds`, 180 seconds) of in-scope channels published before last week and no older than backfill depth (`youtube_backfill_days`, one year). Shorts and broadcasts are excluded. Language is the channel's label at computation time.
- **Norm** — views a new long-form video on that channel gets in 1 day, from the newest baseline run.
- **What is stored.** `yt_weekly_revivals` — timestamps of the three snapshots and two itgraph multipliers: acceleration (null if not growing the prior week) and norm share. Zero YouTube numbers: the bot reads view counts at send time from the week-start and week-end snapshots, and an entry cascades with either snapshot.
- **Message.** Under `"🔁 Второе дыхание — старые видео, которые разогнались за неделю"` ("Second wind — older videos that picked up steam this week"): title, channel, age, link, `"YouTube: 12 345 просмотров на 16.11 05:02 MSK → 15 145 на 23.11 05:01 MSK (+2 800)"` (omitting today's date), and separately the itgraph tg score — how many times faster than last week and what share of the channel's norm.
- **Preview** prints the section after each language: rank, acceleration (`x8.0` or `new growth`), norm share, video ID and channel ID, `+N`.

### Mentions: `yt mentions`

Who seeds link to and mention in their video titles and descriptions — past uploads and new alike. Offline and keyless.

```bash
scripts/on-host.sh yt mentions                 # all, 50 lines per list
scripts/on-host.sh yt mentions --min-seeds 2   # only targets named by at least two seeds
scripts/on-host.sh yt mentions --limit 0       # no line limit
```

**Nothing is stored.** No graph lives in the database: the command re-parses whichever payloads are currently stored on every run. A description edited and refreshed drops an old link; a deleted video drops everything derived from it. The command writes nothing to the database.

**What is read.** Titles and descriptions of seed videos — both polled and backfilled — plus seed featured channel lists fetched by `yt refresh`. A channel in a featured list creates a `featured` link from the seed with no video. Non-seed videos and channel descriptions are ignored. Channel descriptions yielded only two new targets across 101 descriptions while requiring site copy changes to justify reading them.

**What counts as a link.**

- Channel links: `youtube.com/@handle`, `youtube.com/channel/UC…`, `youtube.com/user/name` — with `www.`, `m.`, `music.`, with or without scheme, with any path/query tail.
- Video links: `watch?v=`, `youtu.be/`, `/shorts/`, `/live/`, `/embed/`, `/v/`, `youtube-nocookie.com`. `list=`, `t=`, and `si=` are stripped.
- Bare `@handle` — only if that handle matches a channel already in the inventory. Bare `@` in video descriptions are mostly X/Twitter user accounts: they match inventory handles 5–47x less often than URLs. Unknown bare `@` therefore go unqueued and are only counted; each new channel added to the inventory turns existing mentions of it into edges automatically.

Handles follow YouTube's syntax: letters and digits of any script, `_ - . ·` internally, 3–30 characters, case-insensitive. `@scope/package`, email addresses, and a channel's links to itself are ignored.

**Output.** A known target — an inventory channel or stored video — produces an edge. An unknown target becomes a target for change 5 alongside the seeds referring to it: handle, legacy `/user/` name, channel ID, or video ID. The command creates no inventory rows. Both lists sort by distinct referring seeds — the only number computed over the graph. Weights, ranks, and clusters do not exist for YouTube yet.

**"not followed."** Counted but not resolved:

- `custom URLs` — `/c/name` and `youtube.com/name`: the API cannot resolve them, and guessing a handle risks hitting someone else's channel;
- `playlist pages` — playlist ownership requires `playlists.list`, which is not among the methods listed on the site;
- `shortened links` — expanding a short URL means hitting servers outside YouTube;
- `Telegram links` — count only: discovering Telegram channels from YouTube data is outside the stated goal, so names are not printed;
- `mentions outside the inventory` — bare `@` handles noted above.

**Never scheduled.** The command prints handles — YouTube API data. Cluster job logs persist, so run it only interactively via `scripts/on-host.sh`. Never save output into the repository. Manifest tests verify no CronJob runs it. Logs write only IDs and counts.

### Channels from Telegram: `yt tg-lookup` and `yt tg-candidates`

Which YouTube channels Telegram seeds link to — ranked by distinct families — and the top channels not yet in the inventory as curation candidates. Posts already sit in `tg_raw_messages`: no Telegram session is needed and collection need not stop.

```bash
scripts/on-host.sh yt tg-lookup --limit 5      # first pass: five requests
scripts/on-host.sh yt quota                     # inspect what they spent
scripts/on-host.sh yt tg-lookup                 # all pending lookups; repeat until 0 left
scripts/on-host.sh yt tg-candidates             # ranking: top 100 and one line for the rest
scripts/on-host.sh yt tg-candidates --top 30 --min-families 3
scripts/on-host.sh yt tg-candidates --add       # top 100 → candidates with source telegram
scripts/on-host.sh yt refresh                   # fetch their API data; otherwise overnight refresh gets them
scripts/on-host.sh yt review-export > ~/itgraph-review/telegram.review.tsv
```

**What is read.** Own posts of non-chat `seed` channels across all collected history. Links come strictly from three places: Telegram link entities in text, links under text, and preview URLs. Parsed with `yt mentions` grammar, one link at a time.

Ignored:

- plain text that Telegram did not mark as a link;
- preview title, description, author, and site name: unreliable for identifying a channel;
- `@name` — in Telegram that is a Telegram username, not a YouTube handle;
- forwarded posts, regardless of source. Links inside a post were chosen by the original author, whereas the forwarder endorsed the post rather than the link — a "my YouTube" signature under a viral post would otherwise credit every family that forwarded it. If the author is a seed, their own post is read anyway.

`/c/name` and `youtube.com/name` cannot be resolved by the API: they print in the report with family counts so handles can be found manually and added via `yt add` as `manual`. Playlists and shortened links are only counted.

**Unit is a family.** Affiliated channels of one author are one family; an unaffiliated channel is a family of one. No matter how many posts, links, and channels of one family point to a YouTube channel, that is one family. A link to a video credits its channel.

**`yt tg-lookup` is the only networked step.** Resolving who owns a video, handle, or legacy `/user/` name queries only targets not already answered by stored data: a channel ID answers itself, a stored video answers from its payload, a handle answers from an inventory channel payload if unique, and everything else checks lookups newer than `YOUTUBE_ANSWERS_FRESH_DAYS`. Queries request IDs only: `items(id,snippet/channelId)` for videos, `items(id)` for handles and legacy names. Videos batch 50 per unit; handles and legacy names cost 1 unit each. Targets referenced by the most families go first, so `--limit` (counting requests) spends quota on the strongest candidates. Every response — including "not found" — commits before the next request, so stopping via `--limit`, quota, or error loses nothing and resumes cleanly. Uses the general pool with no floor: backfill leaves the floor specifically for commands like this.

Responses sit in `yt_raw_lookups`. An answer older than `YOUTUBE_ANSWERS_FRESH_DAYS` (30 days by default) expires and the next `tg-lookup` re-queries it. Who links to which channel is never stored: it is a join of Telegram posts with API answers, recomputed on read.

**`yt tg-candidates` is offline and keyless.** Channels outside the inventory (existing rows in any status, including `gone`, are excluded) sort by family count, breaking ties by newest post with a link, then channel ID. Defaults to 2+ families and top 100. Each line shows channel ID, handle or name as written in Telegram, family count, and date of newest post — no titles or subscriber counts, which appear in the review file. Below it prints pending lookups, not-found counts, `/c/` names, playlists, and short links.

`--add` creates the displayed top as `candidate` rows (`source = telegram`) without curation or API data. It refuses if any link still awaits lookup, preventing cutoffs based on half the evidence. `yt refresh` fetches payloads for the new rows at 2 units per hundred. Anything already in the inventory is never proposed again, and rows are never deleted, so rejected channels stay rejected and the next `--add` yields the next hundred — which is how English channels get reached once the Russian-heavy top has been reviewed (language becomes visible during review).

**First run.** `--limit 5` and `yt quota`: YouTube's docs do not specify how `videos.list` responds to a batch containing a deleted video. If batches fail 404 as a whole, the code falls back to querying each video individually — up to 50 units instead of 1. Old posts contain many deleted videos, which would hit the pool ceiling. A second unknown was Cyrillic handles in `forHandle`: if rejected, that shows up in the "not found" count.

**Reports are never scheduled.** The report reveals what the operator's own subscriptions link to, and cluster CronJob logs persist, so `yt tg-candidates` runs manually only — enforced by manifest tests. Lookups themselves do run on schedule (`yt rising-lookups`, below), printing counts only and zero handles. Never save report outputs. Logs print IDs and counts only, and httpx URL logging (which contains handles) is suppressed during lookup passes.

The first run on November 1 settled the batch question: no video batch failed 404 as a whole — deleted videos were simply omitted from the response, so calls equaled video count divided by 50.

### Scheduled lookup: `yt rising-lookups`

Both lookup passes — names referenced in Telegram seed posts and names from seed video descriptions — run in a single daily pass: Telegram first, then video descriptions, each using its own command's code and stopping at its own request budget — `YOUTUBE_TG_LOOKUP_DAILY_REQUESTS` and `YOUTUBE_MENTION_LOOKUP_DAILY_REQUESTS` (10 each, ~0.3% of daily quota per pass). Within each pass, ordering stays strongest-evidence-first and every answer commits before the next call, so hitting the cap loses nothing and the next run continues from the remainder. Uses the general pool with no floor. Setting a cap to 0 disables that pass; an empty pass with nothing to ask still records a run, distinguishing "nothing to ask" from "failed to ask."

Every run records into `yt_lookup_runs`: timestamps, requests made and names remaining per pass, and outcome. If the general pool is exhausted, the pass makes zero requests and records halted — spending zero quota so an operator command afterward hits the pool cap cleanly just like the job. Days YouTube declared exhausted or missing API keys record `exhausted` and `failed`, also with zero requests.

On the host, CronJob `itgraph-yt-lookup` runs daily at 06:00 Moscow time (after `refresh`) wherever a key is set; a run missed during downtime starts on recovery. Prints counts only: reports containing handles remain manual. Manual `tg-lookup` and `mention-lookup` are unchanged — their `--limit` is operator-controlled and unaffected by the daily caps.

### Rising channels: `yt rising`

Who started getting referenced and added to featured lists, in one unified ranking. Computed from stored data on each run, writes nothing, requires no key: links are never materialized. Until 21.11.2026 there was a second ranking — channels from regional Science & Tech `mostPopular` feeds — which yielded mostly noise and was removed completely.

**Reference ranking.** Any channel absent from the inventory (any inventory status — present means not ranked) rises if referred to within the last `RISING_WINDOW_DAYS` (14) days by at least `RISING_MIN_FAMILIES` (2) distinct families — the same settings as Telegram. Families are platform-prefixed: a Telegram family and a YouTube family count as two regardless of link count. Three kinds of evidence, each dated by content rather than parse time:

- a Telegram seed post with a link (Telegram seed's family) — resolved via stored payloads and lookups, like `yt tg-candidates`;
- a YouTube seed video with a channel link, handle, or video link in title or description (YouTube seed's family) — resolved like the mentions queue; names inside featured lists do not count here;
- appearing in a featured list: channel present in a seed's newest read and absent in the previous read — at any age — dated by the read timestamp. A seed's very first featured read establishes the baseline list; nothing in it counts as a new appearance.

Sort order: more families in the window, ties broken by fewer families before the window (newer), then channel ID. Any channel already in the inventory is omitted from both the ranking and the omitted counts.

The report prints IDs, counts, and dates — nothing from API data except the ID: what a channel looks like is inspected during review from its fetched data.

```bash
uv run itgraph yt rising
# rising: referred to by 2+ families in the last 14 days
#   1. UC…  3 families in the window, 1 before; first in the window 2026-11-14
# awaiting a lookup: 3 — run `itgraph yt rising-lookups`
# looked up, no channel: 1 references
# seeds with a featured list out of date: 0
```

Links awaiting lookup are counted without naming channels; lookups yielding no channel are counted as empty. Featured lists older than `YOUTUBE_ANSWERS_FRESH_DAYS` do not count as evidence and appear in the out-of-date count. `--top` limits how many ranked lines print while still computing the full ranking.

### Offering rising channels to the bot: `yt offer`

Every day at 11:00 Moscow time, job `itgraph-yt-offer` picks never-offered channels from the ranking — up to `YOUTUBE_RISING_LINK_OFFERS_PER_DAY` (3) channels. The bot sends one card per channel to the YouTube topics of the alerts chat, just like the weekly list.

```bash
uv run itgraph yt offer                  # select today's offers; prints counts only
uv run itgraph yt offer --preview        # show selected IDs without writing anything
scripts/on-host.sh yt offer --preview    # same on the host
```

- **Once per day and once per channel.** Same as Telegram: the day is the Moscow date of selection, a second run writes nothing, offered channels are never offered again, no reminders, and unreviewed channels remain `candidate`.
- **Inventory row and payload on day one.** Selection creates each offered channel as `candidate` automatically — like `--add` on the queues, recording the strongest evidence as source (most families; ties break `telegram`, then `mention`, then `featured`). Where a key is set, the same run fetches payloads for all offered channels in one `channels.list` call (1 unit), committed in the same transaction as the offer day before the bot picks it up — so the day-one card carries the channel title. Without a key or if the call fails, it falls back to the old behavior: the next overnight `yt refresh` fetches the payload, and until then the card links by ID and shows language as unknown.
- **Ranking uses stored data only.** Computing the ranking makes no API calls and needs no key, so selection runs in every environment including test with its restored backup.
- **Output.** Without `--preview`, counts only; `--preview` prints channel IDs (job logs persist and a title may not exist yet) for a human at the terminal.

**Card.** `"📈 Растёт"` ("Rising"), link by handle from payload or by ID without it, title, families in-window and before-window, and first reference in the window. Language appears on the card only when not one of the two alert languages: `"Язык: не определён"` ("Language: unknown") or `"Язык: de"`. Preview is forced to the channel URL — Telegram renders the channel page, which the project does not store. Everything coming from the channel is HTML-escaped. The card routes to the language's topic (`en` or `ru` from fetched payload; otherwise English). Bypasses topic quiet hours, alert cap, and digest; an unreachable topic fails the attempt without sending elsewhere.

**Buttons** match `itgraph yt mark`. `"🌱 В сиды"` ("Seed") presents the five kinds; language is asked only when unknown or not `en`/`ru` via `"🇬🇧 EN"`, `"🇷🇺 RU"`, `"🌐 Другой"` ("Other"); `"🚫 Отклонить"` ("Reject") presents the seven reasons including `"📱 Гаджеты"` ("Gadgets"); `"🤔 Может быть"` ("Maybe") applies immediately; `"↩️ Назад"` ("Back") appears on every second step. Bot decisions are final, executed by the same code as `itgraph yt mark`; buttons work only in the YouTube alerts chat, and who clicked is never stored.

**When the decision reaches the inventory.** `itgraph apply-reviews` applies decisions for both platforms — the third container of `itgraph-detect`, within 15 minutes — identically to `itgraph yt mark`: a seed receives `reviewed_at` and is walked by `yt backfill` within an hour. If already reviewed another way, that curation stands and the decision records as unapplied; each decision applies once. The command applies the possible families' decisions of both platforms first — [how they reach the inventory](#offering-pairs-to-the-bot-offer-families). Restore rehearsal marks unsent YouTube cards as sent and unapplied decisions as unapplied; read-back verifies this.

### Round to 500: four candidate queues

Target: 500 English-language seeds (decided November 1; Russian channels come along incidentally and do not count toward the goal). Channels enter from four queues. Each has its own report, `--add`, and `discovered_via` value, making each source's yield directly visible in the inventory. There is no unified ranking: adding Telegram families to YouTube seeds would build a new metric partially out of API data.

| queue | what it counts | default floor | network | source |
|---|---|---|---|---|
| `yt tg-candidates` | distinct Telegram seed families linking to the channel | 2 families | `yt tg-lookup` | `telegram` |
| `yt mention-candidates` | distinct seeds whose videos link to the channel (after lookup) | 2 seeds, then 1 | `yt mention-lookup` | `mention` |
| `yt featured-candidates` | distinct seeds featuring the channel | 1 seed | `yt refresh` | `featured` |
| `yt search-candidates` | nothing: YouTube search ranking order, query by query | results within `YOUTUBE_ANSWERS_FRESH_DAYS` | `yt search` | `search` |

Any channel already in the inventory — in any status, including `gone` — is never proposed by any queue. Rejected channels never return. A channel appearing in multiple queues enters the inventory once via whichever `--add` reaches it first.

**A round step by step.**

```bash
# 1. Featured lists: read by overnight refresh, 1 unit per seed.
scripts/on-host.sh yt refresh
scripts/on-host.sh yt featured-candidates

# 2. Mentions: lookup first, then report.
scripts/on-host.sh yt mention-lookup --limit 5
scripts/on-host.sh yt quota
scripts/on-host.sh yt mention-lookup               # until 0 left
scripts/on-host.sh yt mention-candidates           # from 2+ seeds
scripts/on-host.sh yt mention-candidates --min-seeds 1

# 3. Search: queries one per line from a file on this machine.
scripts/on-host.sh yt search --from-file - --limit 5 < ~/itgraph-review/queries.txt
scripts/on-host.sh yt quota                         # check search line
scripts/on-host.sh yt search --from-file - < ~/itgraph-review/queries.txt
scripts/on-host.sh yt search --type channel --from-file - < ~/itgraph-review/queries.txt
scripts/on-host.sh yt search-candidates

# 4. Candidates — around a hundred per round across queues.
scripts/on-host.sh yt featured-candidates --add --top 30
scripts/on-host.sh yt mention-candidates --add --top 30
scripts/on-host.sh yt search-candidates --add --top 40
scripts/on-host.sh yt refresh                       # fetch their API data
scripts/on-host.sh yt review-export > ~/itgraph-review/round.review.tsv
# review; then
scripts/on-host.sh yt review-apply - < ~/itgraph-review/round.review.tsv
rm ~/itgraph-review/round.review.tsv
```

New seeds are walked the next night by `yt backfill`: their descriptions and featured lists yield candidates for the next round.

**What each costs.** Featured costs 1 unit per seed every 25 days, from the general pool inside overnight refresh. `mention-lookup` costs 1 unit per handle or legacy name and 1 unit per 50 videos; the first pass was ~170 units, and afterward only expired targets still referenced. Search costs 1 unit per page of 50 results from its dedicated 90-call/day pool outside the 10,000 quota. Upload backfill for new seeds costs 4.5–9 units per seed overnight.

**Search.** Queries are your own words. Keep the file locally; committing it is unnecessary, and it holds no personal data. Blank lines and `#`-prefixed lines are skipped; inline `#` comments are not parsed so `"C# tutorial"` stays a valid query. Default is `--type video`: uploads from the last `YOUTUBE_ANSWERS_FRESH_DAYS` (30 days), ensuring every discovered channel is currently active since alerts need fresh videos. `--type channel` matches channels by their own metadata, including abandoned ones. Language is English (`relevanceLanguage=en`). Only each result's channel ID is read. A query of the same type already run inside the window skips for free; `--force` re-runs it — for videos, only since the previous run. In round one, run the same queries with both types and compare yield: whichever type finds more English seeds becomes the primary mode.

**Round outcome.** After review, inspect the aggregates — channel counts by source, status, and language. Numbers only — read-only SQL over `yt_channels`:

```sql
BEGIN TRANSACTION READ ONLY;
SELECT discovered_via, status, coalesce(lang::text, '-') AS lang, count(*)
FROM yt_channels GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;
ROLLBACK;
```

**Never scheduled.** The reports, their `--add` flags, mention lookups, and search are human-reviewed round steps; search also reads your query file and spends its own bucket. Manifest tests verify no CronJob runs them. The sole automatic part is featured lists inside overnight `yt refresh`. Logs record IDs and counts only: search queries and handles never enter logs.


## Top comments: `comments`

Every post's and every video's comments are collected (see [Reading comments](#reading-comments) and the refresh's step of the same name), and the top of a thread is worked out from what was stored — never stored as a ranking:

- **How many.** A share of the item's own comment count, clamped: `ceil(COMMENTS_SHARE * C)` between `COMMENTS_FLOOR` (10) and `COMMENTS_CAP` (50). A thread of four comments is its own top; a video with 800 threads tops out at 50, which is also all that is collected.
- **What order.** Telegram: reactions, then the older comment — so a group without reactions yields its earliest comments, which is what every reader of the thread saw. YouTube: YouTube's own relevance order, as the reading stored it.
- **What is printed.** The channel and date, the count and when it was read, then each comment with its date, its reactions or likes and its text in full; a YouTube thread's replies are indented under it, the video's channel's own replies marked.

```bash
uv run itgraph comments "https://t.me/some_channel/1234"
uv run itgraph comments "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
uv run itgraph comments "https://t.me/some_channel/1234" --limit 3
```

The command reaches nothing beyond the database: no request to either platform, no quota unit, no session lease. Where nothing has been read yet it says so — readings accumulate from the release onward, and the backfill switch fills older posts when it is turned on.

## Text embeddings: `embed` and `search`

A vector is made for what a text is about, so that it is found by its subject and not by its words. Nothing is collected for it: the texts are already stored — a Telegram post's text, a YouTube video's title and description, a video's summary and its subtitles.

```bash
uv run itgraph embed                              # the nightly job: what is missing or stale, and nothing else
uv run itgraph search "why do pods get evicted"   # Telegram and YouTube together
uv run itgraph search "..." --source yt           # YouTube alone; `--source tg` is Telegram alone
uv run itgraph search "..." --top 5
```

**What is embedded.** One vector for a Telegram text, one for a video's title with its description and one for a video's summary — a text longer than the model's window is embedded from its head and its tail discarded. A summary is written by [the summaries pass](#summaries-yt-summarize); its vector sits on its own row and is made again when the summary is replaced or the model changes. A video's subtitles are too long for one and are embedded as chunks. The video's English track is the one embedded where a track is stored, otherwise its Russian one; it is cut at line boundaries into chunks that each fit the window — about 150 seconds of speech — at a pause where one falls near the cut, so that every line is in exactly one chunk and nothing is lost. A vector a chunk, in `yt_subtitle_chunk_embeddings`, naming the lines it was made from; a chunk's time and text are read from its track when a result prints them, never copied. A video is chunked again when its track is replaced by a better one or its English track arrives. The model is `intfloat/multilingual-e5-small`, carried in the image, and every row names it: another model is every row embedded again under the new name, never a migration.

**The job.** `itgraph embed` embeds what is missing or stale, one committed batch at a time: the first run on a database is the backfill, an interrupted run is resumed by the next, and a day's increment is minutes. It runs once a day at 04:00 Moscow time, on the schedule the role is given (`itgraph_embed_schedule`), and reaches nothing beyond the database. The first pass over a database's subtitles is hours rather than minutes, and is left to successive nightly runs or taken at once by `scripts/on-host.sh embed`, which starts the job from its CronJob's template, with the memory and the deadline it needs, and returns once the job has started, leaving it to run and its logs to the Job.

**The search.** `itgraph search` embeds the query with the same model and ranks by cosine, brute force over every vector in memory. A video is listed once, by the best of its three vectors — the one made from its title and description, the one from its summary, or the best of its chunks; found by a chunk, its line carries the chunk's time in the video and its link opens the video there, and found by its title or its summary it is listed with the title and a link to the video. `--source tg` or `--source yt` searches one platform; by default both are ranked in one list.

**One list over both platforms is not an even one.** A text in the query's language scores a little above the same text in another language: measured on twelve synthetic pairs, by 0.01 for a Russian query and 0.03 for an English one, against 0.04 to 0.06 between a relevant and an unrelated text. A Russian query therefore leans to Telegram's posts and an English one to YouTube's; a source of its own is the way around it. Through the console, as [Running from the host](#running-from-the-host) says.
