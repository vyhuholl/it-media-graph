# AGENTS.md
Analytics over the IT-media graph: who reposts, mentions and comments on whom. Telegram first, later YouTube / Threads / Instagram.

The infrastructure requirements every project shares are in force, and this file keeps to them; read them before any work: @docs/INFRASTRUCTURE.md

## Hard rules
1. **Never run project code via Python directly.** Always `uv run <cmd>` — no bare `python`, no `pip`, no activating a venv. Dependencies change via `uv add` / `uv add --dev`, never by hand-editing `pyproject.toml`. Ansible tooling is also run via `uv run`. Inside the published image there is no uv: its containers run the entry point from the environment CI built with `uv sync --locked --no-dev --no-editable` — the same lock file, which is what this rule protects.
2. **Run `make validate` after every change that touches code.** Fix what it reports before declaring the task done. Never report success on a red validate.
3. **Never commit secrets or personal data.** See "Never commit" below. If it looks like a secret has to live in a file, stop and ask.

## Commands
```bash
make lint          # ruff check --fix + ruff format
make typecheck     # mypy src/
make test          # pytest
make ansible-lint  # ansible-lint over deploy/
make test-e2e      # the role on a throwaway k3d cluster; outside validate, needs Docker and k3d
make validate      # lint + typecheck + test + ansible-lint   <- after every change

uv run alembic revision --autogenerate -m "..."
uv run alembic upgrade head
uv run itgraph --help    # CLI entrypoint (typer)
```

## Naming rules
**Platform naming treats every channel platform as a peer; none is the unprefixed default.** Here "platform" means one of the channel platforms in our database (Telegram, YouTube, later Threads / Instagram) — not the platform the alert bot itself runs on. There is only one bot, so its own components, credentials, and delivery/webhook settings take no `tg` prefix even though it uses Telegram (e.g. `itgraph bot`, `bot_daily_summaries`, `itgraph_bot_token`, `itgraph_public_host`, `itgraph_webhook_secret`).

CLI commands, database objects (tables, views, platform-only enum types), Python modules, test files, CronJobs, and Ansible role variables follow these rules:
- **Not tied to one channel platform (cross-platform, shared infrastructure, or the bot itself): no prefix.** E.g. `affiliation_offers`, `itgraph backup`, `itgraph_alert_chat_id`.
- **Single channel platform only: `tg` prefix for Telegram, `yt` prefix for YouTube.** Tables use `tg_` / `yt_` (e.g. `tg_channels`, `yt_channels`), role variables use `itgraph_tg_*` / `itgraph_yt_*`, and CLI commands live under the corresponding subcommand group (`itgraph tg ...`, `itgraph yt ...`). Per-channel-platform items in or around the bot still take the prefix (`itgraph_tg_alert_topic` beside `itgraph_yt_alert_topic_en`, `bot/tg_review.py`, `tg_alerts`).
- **Multi-platform CLI commands (callable for a single platform or for all): no prefix, with `--source <tg|yt|all>` (default `all`).** E.g. the `search` command.

## Architecture invariants
- **Collection is MTProto (Telethon), from a user account.** The Bot API cannot read channel history, so aiogram is never an option for collection. aiogram is used only for the alert bot that sends notifications to the user.
- **The raw layer is immutable.** The collector writes raw payloads to `tg_raw_messages` and does nothing else. All parsing, enrichment and metrics derive from it and must be re-runnable from scratch. Never move parsing logic into the collector — re-fetching history is expensive and risks the account.
- **One exception: what names a person is never stored.** `without_people` in `tg/payload.py` strips user accounts, user-ID mentions, post author signatures, and forward sender names before writing (earlier rows were scrubbed by revision `fb31bd0b6656`). Channels stay wherever they appear; derived layers read none of these fields. Any new personal-data field must be added to `without_people`, its tests, `files/readback.sql`, and a backfill migration.
- **A second exception: the NUL character is never stored.** PostgreSQL text cannot hold NUL bytes. `dump` in `db/payload.py` (used as the JSON serializer on every engine built by `Database` in `db/session.py`) strips NUL from every JSON string and key on write. All engines writing payloads must come from `Database`, and payload columns must stay `JSONB` (plain `JSON` is bypassed by Postgres drivers).
- **YouTube's raw layer is refreshed, not frozen.** Payloads in `yt_raw_*` are overwritten on refresh and deleted when YouTube stops returning the object; statistics readings are append-only. What YouTube returned lives only in `yt_raw_*` (never duplicate titles or handles elsewhere); mentions and references are derived on read. Collection stores raw payloads only, and all derived data stays re-runnable.
- **YouTube site reads (`yt subtitles`, `yt channel-links`) pace themselves.** Neither uses the Data API; both use `yt-dlp` sequentially after a gap, bounded by operator ceilings (daily videos/channels, monthly traffic), fetching only what is needed (no player scripts/manifests; only English tracks and, for Russian videos, Russian tracks). Channel links read once per channel; channels failing three runs are shelved in `yt_channel_link_failures`. Always measure third-party tool request counts before trusting unattended runs.
- **One bot check halts site collection until `--resume`.** Any bot check, 429, 403, or 3 consecutive refused channels/pages halts both `yt subtitles` and `yt channel-links` and keeps future runs from starting until a human runs `yt subtitles --resume`. Never retry, rotate clients, or switch proxies.
- **The YouTube site proxy is isolated.** `itgraph-proxy-youtube` has its own config beside the collector's proxy, used only by `yt subtitles` and `yt channel-links` (including via `--subtitles` on the console). The Data API stays direct on the host's own address.
- **Postgres only.** No graph database. Graph work loads edges into `igraph`/`networkx` in memory.
- **Schema changes only through an Alembic migration.** Never edit tables directly.
- **The inventory is backed up and verified.** `db/backup.py` dumps curation tables often and the full database weekly outside the repo (`~/itgraph-backups` locally, persistent `itgraph-backups` volume on the host) using PostgreSQL tools from the app image or `docker exec`. Every dump is verified with `pg_restore --list` before counting or pruning. `alembic upgrade` takes a local `premigration/` full dump first; only scheduled tiers upload off-site. Restore rehearsals are exercised, not assumed (see `src/itgraph/README.md`).
- **A migration is verified on a scratch database, never on the working one.** `alembic downgrade` drops tables, and the URL comes from the environment, so the safe command and the destructive one are keystroke-identical. `db/guard.py` refuses a downgrade unless the database name ends in `_test` — point `DATABASE_URL` at a scratch database, or use `alembic downgrade --sql` to read what it would do. The `ITGRAPH_ALLOW_DESTRUCTIVE=1` override exists for deliberate use after a backup; reaching for it to make an error go away is the mistake it is named after.

## Telegram collection rules
- Handle `FloodWaitError` with honest backoff. Never work around a limit by switching sessions or accounts — that is what escalates to a ban.
- **Never join channels.** A channel is read with `iter_messages` through the peer the session file holds, by its id; one the session does not hold is skipped, not read through `get_entity`, which spends a resolution — the tightest daily quota in the project. Mass joining is the single strongest ban signal.
- The collector must be resumable: persist `offset_id` per channel, so an interrupted backfill continues instead of restarting.

## Testing
- **A test runs the production code it is named for, and its fixture can produce the failure it describes.** A test that only stores and reads back, or scans a file for an absence, proves nothing; and when a change removes or inverts a behavior, its test goes or is rewritten in the same commit, not flipped to assert the new state.
- **Each externally visible result is asserted once, at the widest seam that can fail for it.** A test one layer below stays only for what the wider one cannot see: a boundary, a distinct rejection, a numerical case. A count of handlers, statements or rows that follows the implementation is not a result.
- **Test this repository, not its vendors.** What a third-party tool does with its own input is exercised where this repository calls it, and nowhere else.
- **A fixture or helper copied into a third test module moves to `conftest.py`**, and takes the suffix rail and the migration lock with it, unchanged.
- **An oracle lives in the tests.** A function, constant or re-export that only tests call belongs to the test file, not to `src/`.
- **No network in tests.** Telethon is mocked; fixtures are saved, anonymized payloads under `tests/fixtures/`.
- Real `api_id` / `api_hash` / session files never appear in tests. CI holds no secret but its own token, so there is nowhere to add them to, and making it run the collector "for real" is not a reason to give it more.
- Fake credentials are spelled out in words (`test-api-hash`, `fake-…`), never as plausible-looking hex. `tests/` is deliberately **not** excluded from the gitleaks hook, so a realistic fake trips it — and the fix is to make the value obviously fake, not to add an exclude, a `# gitleaks:allow`, or a fingerprint allowlist. A fake that looks real also costs a human reviewer the ability to tell the difference.
- **A fake id cannot be real.** Ids in tests are patterned or below any real id's range, never a plausible number: one generated id matched a chat in the inventory. 
- Tests use separate databases on the same Postgres instance, created and dropped by a fixture in `conftest.py`. That fixture refuses to run against a database whose name does not end in `_test` — never weaken the check, per-worker names included.
- `make test` runs eight workers (`pytest-xdist`), one database each (`itgraph_gw0_test`, …). The schema is built once per run and the tables are emptied with `TRUNCATE` between tests — building it per test was two thirds of the suite's wall clock. **Nothing in the suite may alter the schema**, because it now outlives the test that changed it; a test that needs its own schema has to build its own database. `make test WORKERS=0` runs in one process, which is how a failure is read.
- **The suite's wall-clock is part of the suite.** `make test` deals tests out with `--dist worksteal`: under the default a worker keeps the block it was dealt, and one slow file then keeps one or two of the eight busy to the end while the rest stand idle (measured with coverage: 9:01 against 3:34).
- **A push to `master` gates nothing, and a tag does.** One person works on this repository, so pre-commit is the gate for a push: ruff and ansible-lint on commit, mypy on push — the suite takes too long for a hook, and the release runs it at every tag. `.github/workflows/image.yml` builds `linux/amd64` and pushes `ghcr.io/vyhuholl/it-media-graph:<commit>` on every push to master; it runs no tests and blocks nothing. A hook skipped with `--no-verify` is still not caught there. A version tag means something, since what it publishes is what an operator will run: `.github/workflows/release.yml` runs the suite and the role's checks first, and publishes nothing if they fail. A push or a tag that never got its run is started by hand on the same ref: both workflows take `workflow_dispatch`, and the commands are in `deploy/runbook.md`.

## Deploying
- **A deploy is an operator running the role `deploy/ansible/itgraph` at a pinned release**, from the repository that owns the host, in the test environment first. Everything about where it runs is an input: the role names no host, no address and no repository, and neither does anything else here. Nothing deploys on a merge or a tag. See `deploy/runbook.md`.
- **The session never reaches a test environment.** A test environment has `itgraph_tg_collection: false`, a proxy whose one outbound closes every connection, no YouTube key, no off-site store and its own credentials, and the role refuses anything else there. No task of the role writes a session, and the session lease cannot see across databases, so this rule is what protects the account.
- **Each workload holds only its own secrets, and reaches only what it needs.** A new secret goes to the workloads that read it and no others; a new outbound connection needs a label in `deploy/ansible/itgraph/vars/main.yml`. The collector reaches DNS, the database and the proxy, and nothing else.
- **The reader is an operator's door, and no workload's.** `itgraph_reader` reads every table through the tunnel and writes nothing; its password reaches no pod and no Secret's data, and no process connects as it. Its session guards are against accidents, not a boundary: the grants are the boundary, so a new privilege for it is a revision, never a setting.
- **What the restore neutralises keeps up with the schema.** A change adding a note someone writes, or anything that would act on restored data, names the restore in its design: `files/neutralise.sql` and `files/readback.sql`, whose tests remove each statement in turn. A field naming a person goes into the collector's rule instead; the read-back looks for its type in every payload, and fails a copy that still holds one, since production would too.
- **A round trip is what a run costs.** Every task that reaches the cluster is one — a fork and a `kubectl` in `e2e.sh`, and on a deploy the trip to the host as well — every loop item one more, and a task skipped still costs a step. A run with nothing to change made 96 calls and visited 276 steps, 88 of them skipped; with its reads folded it makes 59 and visits 241, 66 of them skipped (both measured on 2026-12-20). So read a list in **one call** and work it out where the playbook runs — `kubectl get` over every name at once, with `-o name --ignore-not-found`; one `get pods` under a label selector — and never loop a task that only reads. What is judged alone is asked for alone: each stream's diff, since each is applied by itself and a Secret's is never shown, and each workload's rollout, since one that does not come up is put back by itself. Loop a task that writes only over what that read found differing from what is declared: what has left the templates, a mark to clear, a password whose mark has moved, the pod a killed run left. A run that changes nothing then writes nothing. **Prove a folded read by drift** — stage on the stub what it is to find, and see the run name it and act on it — before calling the change done: lint renders no Jinja, and on 2026-12-20 four folded calls reached the stub with arguments Jinja had built wrong, which only the whole-run tests saw. A read that fails fails the run, and a part the answer never reached is a finding, never an empty list of findings: a long-running workload the settling read names no pod of fails the deploy. A call naming a kind the cluster has not fails whole, a read with `--ignore-not-found` as much as a delete. What a run costs is read back from the stub: `run.calls` in a whole-run test is every call it made.
- **In Jinja, what a loop iteration assigns to a name does not outlive the iteration.** Carry what crosses iterations in a list or a dict, with `append` and `update`, as `__itgraph_jobs_overdue` and `settle.yml` do.
- **A branch skipped whole is an `include_tasks` under its `when`, never a `block` or an `import_tasks` whose tasks each carry the condition.** An import visits every task it brings, and a `block` copies its `when` onto each of its tasks: every one is a step to skip, where an include that does not apply is one — a rollout that came up, a password whose mark has not moved, a database not there yet. What needs `rescue` or `always` keeps its `block`, inside the included file, as `restore.yml` and `trial_youtube.yml` do.

## Never commit
- `.env`, `*.session`, `*.session-journal` — a session file is full account access
- the Telegram **bot token**. Unlike the api hash it plausibly ends up on a machine you do not own, which is why the bot also gets its own database role: the role is what bounds the damage when the token leaks, and a token in a migration or a fixture defeats both
- the **proxy password** (`PROXY_PASSWORD`), on the same footing as the api hash. It buys someone else a shared exit billed to the operator, and — worse — an address the collector's traffic is known to come from
- **production's inventory or vault**, or any value from them. They live on the controller alone, and this repository is public: no host, address, token or chat id belongs in it, in code, docs, OpenSpec artifacts or commit messages. Inputs under `deploy/ansible/inputs/` are synthetic and spelled so
- **the infrastructure repository's name, its local path, or the names of any other projects or bots sharing the server** — this repository is public; refer to them neutrally (e.g. *the infrastructure repository*, *other bots*, *other services*) across code, docs, OpenSpec artifacts and commit messages
- the **YouTube API key** (`YOUTUBE_API_KEY`), on the same footing as the api hash. Whoever holds it spends the project's daily quota
- the **B2 application key** (`b2_application_key`), on the same footing as the api hash. Whoever holds it fills the off-site store the account pays for; the account's caps are $0 precisely so that this fails loudly instead of billing quietly
- the **age identity** that decrypts the off-site copies. It pairs with the public recipient the role is given as `itgraph_backup_age_recipient`; on the collection host it would undo the point of encrypting before upload (the host cannot read its own copies), and anywhere else it turns every off-site copy into plaintext for whoever finds it. It lives in the password manager only
- **review files** from `itgraph yt review-export` (`*.review.tsv`). They hold real collected channel data, so they live outside the repository and are deleted once applied
- any dump of the user's own subscriptions or real collected channel data
- commenter user IDs or any other personal data. The raw layer does not keep them; anything that ever must keeps them hashed; none of it goes into git

Test fixtures are synthetic or anonymized. There is no such thing as a "small real sample, just for a test".

- **The operator's private dialogs, work chats, and legacy group chats are out of scope.** History is fetched only for channels with status `seed`, including channels without a username.
- **Nothing derived from the operator's own subscriptions is publishable.** Exports select an explicit column list filtered to `status = 'seed'`; never `SELECT *`, and never include `discovered_via`, `reject_reason`, `reject_note` or `kind_note`.
- **Any real private information or personal detail of the operator** — including IP address, email address or phone number.

## Requirements discipline
A gap or a contradiction in the requirements is **a question for the user**, never a guess in the code. A guess pinned down by a green test is worse than no code at all: it looks like a solution.

Before starting on a feature:

1. Ask about everything that admits more than one reading — and wait for the answers.
2. List the assumptions you made explicitly. Mark any assumption the user has not confirmed as **"not covered by the requirements"** in the artifacts.

When the prompt and the actual behaviour of a library or of the code disagree, do not pick a side silently. Check the sources, show the evidence, and record the user's decision.

- Use the **context7** and **ansible-know** MCP servers for documentation. Check before writing rather than trusting recall.

## Workflow
- Standard / infrastructure tasks (collector, schema, API, bot): implement via OpenSpec: `/opsx:explore` -> write change artifacts -> `/opsx:apply` -> `/opsx:verify` -> `/opsx:archive`.
- A small change — a bugfix, a narrow cleanup — needs no new OpenSpec change. But if it changes behaviour an existing spec describes, the spec in `openspec/specs/` should be updated, so the specs never disagree with what the code does.
- Exploratory analytics (clustering, edge weights, engagement baselines): no spec. Iterate in `notebooks/`, promote to `src/` only once the approach is settled.
- One commit per logical unit of work.
- Commit messages — in English. Follow conventional commits standard.
- **Commit to `master`. Never create a branch unless asked for one.** One person works on this repository, so a branch buys no review and costs a merge on every change. If something is risky enough to want isolating, say so and ask — do not decide it by branching.
- **A change that makes something unreachable removes it in the same commit**: the code, the option, the test, and the comment or docstring that explained why it existed. That nobody calls it any more is the reason to delete.
- **A rule is stated once, where it is read.** A bound belongs on the option's declaration, not in a check after it; an envelope, a lock or a check belongs in the one place every caller passes through, not spelled again at each call site.
- **A guard fails closed.** Nothing that protects the database, the session or a secret may be switched off by a missing attribute, an empty value or a default: a fallback that would silence a guard is a bug, not robustness.
- **A document states the present.** A change that removes or renames a command, target, setting or source corrects every place that names it; a dated record of a decision is labelled as history.
- **A comment cites only what exists**: a spec requirement it names is in a spec, and a reason it gives still holds.

## Style
- ruff and mypy settings are deliberate. Do not loosen config or sprinkle `# type: ignore` to make an error disappear — fix the code, or ask.
- English everywhere except bot texts or any other text meant to be read by a Russian-speaking person other than the operator.

### Bot texts
- **Bot button text:** one to three words, with a leading emoji: `🔘 Да`. The leading emoji does not count as a word. No trailing punctuation.

Bot messages fall into three categories:
- **External users** (direct messages, `/start`, search, About/Description, and other public bot surfaces): address readers informally (`ты`, never mix `ты` and `вы`), and follow the tone and error-message rules below.
- **Bot admins** (messages addressed to a bot admin): address readers formally (`вы`, never mix `вы` and `ты`).
- **Operator's private alert group:** not held to these rules — the operator decides what reads best there.

External-user rules:
- **Plain, grounded tone — no internal jargon or promo fluff.** Do not expose terms like embeddings, vectors, `z-score`, chunks, or `UTC`; describe what the user sees instead (e.g. «поиск по смыслу», «фрагмент субтитров», «последние 7 дней»). Avoid hype and filler clichés.
- **Limit and error messages name a clear next step,** not just a status (e.g. «расширь период», «нажми `🔍 Поиск`»).

## Database access
During explore you may read the production database as `itgraph_reader`, a read-only user. The operator opens SSH tunnel, and the password is in `~/.pgpass`: do not look for it or print it.
```bash
PGPASSFILE=~/.pgpass PGOPTIONS='-c statement_timeout=60s' /opt/homebrew/opt/libpq/bin/psql -h localhost -p 15433 -U itgraph_reader -d itgraph
```
Rules:
* This is the working database, and the collector writes to it while you read. Read large tables through aggregates and with `LIMIT`. If a query hits `statement_timeout`, narrow it rather than lifting the limit.
* This user may not write. Do not work around a refusal or look for other credentials.
* Do not point `DATABASE_URL` or `.env` at this tunnel. Do not run alembic, the `itgraph` CLI or the tests against this database.
* You may read everything, YouTube data and notes included. But no value from the database goes into the repository's files, OpenSpec artifacts, commits or pull requests: the repository is public. Artifacts get only the schema and aggregates: counts, distributions, JSON keys.
* Save no exports to files unless explicitly asked to by the operator.