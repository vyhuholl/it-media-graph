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
**Platform naming treats every platform as a peer; none is the unprefixed default.** CLI commands and database tables (along with views, platform-only enum types and anything restricted to single platform) follow these rules:
- **Platform-agnostic (not belonging to one platform): no prefix.** E.g. the `bot` command and the `bot_daily_summaries` table.
- **Single-platform only: `tg` prefix for Telegram, `yt` prefix for YouTube.** Tables use `tg_` / `yt_` (e.g. `tg_channels`, `yt_channels`); CLI commands live under the corresponding subcommand group (`itgraph tg ...`, `itgraph yt ...`).
- **Multi-platform CLI commands (callable for a single platform or for all): no prefix, with `--source <tg|yt|all>` (default `all`).** E.g. the `search` command.

## Architecture invariants
- **Collection is MTProto (Telethon), from a user account.** The Bot API cannot read channel history, so aiogram is never an option for collection. aiogram is used only for the alert bot that sends notifications to the user.
- **The raw layer is immutable.** The collector writes raw payloads to `tg_raw_messages` and does nothing else. All parsing, enrichment and metrics derive from it and must be re-runnable from scratch. Never move parsing logic into the collector — re-fetching history is expensive and risks the account.
- **One exception: what names a person is never stored.** A user's account, a mention of a user by id, a name signed under a post or carried by a forward — removed by `without_people` in `tg/payload.py` before any payload is written, and removed once from what was stored before by the revision `fb31bd0b6656`. Channels stay wherever they appear. Nothing derived reads any of it. A new kind of it goes into that rule, its tests and the restore's read-back, with a revision of its own for rows already stored.
- **A second exception: the NUL character is never stored.** PostgreSQL's text cannot hold it, so a payload that carries one fails as a whole — a YouTube comment brought one on 2026-12-08 and ended the refresh's run. `dump` in `db/payload.py` is the serializer of the engine `Database` builds in `db/session.py`: it drops the character from every string of every JSON value on the way to the database, keys included, and changes nothing else. An engine that writes a payload is built by `Database` and nothing else, and the column types stay `JSONB`: on PostgreSQL's drivers a JSON type is replaced by the driver's own on its way to a statement, so a type of the project's cannot do this.
- **YouTube's raw layer is refreshed, not frozen.** A payload in `yt_raw_*` is overwritten in place by a refresh and deleted when YouTube stops returning the object; a statistics reading is appended and never updated. What YouTube said lives only in `yt_raw_*` — no copied titles or handles elsewhere — and what is read out of it, such as which channels a video mentions, is worked out when needed. The rest of the invariant holds: the collector only stores payloads, and everything derived is re-runnable from them. Re-fetching fifty channels costs one unit, which is why the latest fetch wins here rather than the first.
- **Subtitles are read from YouTube's site, where nothing paces the system but itself.** The Data API has a quota YouTube enforces and a contract it documents; the subtitle track has neither. So the pass makes its requests to YouTube outside the Data API one at a time, after a gap, under a daily ceiling of videos and a monthly one of traffic that are an operator's inputs — and fetches nothing a subtitle needs: no player script, no manifest, and no track beyond the two kept — the English one, and where the video is Russian the Russian one. Each reader of the site keeps that pace on its own; the two share the exit, and nothing holds their runs apart — one may stand beside the other. A third-party tool's defaults are written for a person at a keyboard, so what it asks for by default is measured before an unattended job is trusted with it. The links a channel lists on its page are read from the site the same way — by a nightly job where a YouTube key is configured, and by hand; each run under a limit, one request a channel, and each channel once — and are in the same budget of traffic. A channel whose page ends three runs failed is shelved until a person deletes its row.
- **One bot check ends subtitle collection until a person resumes it.** YouTube decides per address whether a caller is a bot; the host's own addresses drew that verdict on two probes a week apart. The first answer that says so — or a 429, or a 403 — ends the run, is recorded, raises an alert, and keeps every later run from starting. Nothing is retried and no other client or address is tried in its place: that is the move the Telegram rules refuse, for the same reason. Videos refused in a row from three different channels end it the same way: what YouTube refuses whatever the channel is a route that has changed, while a channel's own videos it refuses by content. The reader of channel links shares the exit, and the halt ends both: it records its own where the pass records its, makes no request while one is open, and three channel pages refused in a row end it as three videos do.
- **The exit subtitles leave by is theirs alone.** It is a config of its own beside the collector's, to be changed, blanked or dropped without touching the collector's route, and of the workloads only the subtitles pass reaches YouTube's site through it — the reader of channel links does too, from its nightly job and by hand from the console's `subtitles` variant, and nowhere else. The Data API stays on the host's own address.
- **Postgres only.** No graph database. Graph work loads edges into `igraph`/`networkx` in memory.
- **Schema changes only through an Alembic migration.** Never edit tables directly.
- **The inventory is backed up, and the backups are read back.** `db/backup.py` dumps the hand-reviewed tables often and the whole database weekly, outside the repository — into `~/itgraph-backups` on the operator's machine, and on the collection host into the backups volume, which outlives the removal and recreation of every workload in the namespace, the database's included — because a dump carries the operator's own subscriptions. The PostgreSQL tools need nothing installed on the host itself: they come from the application image there, and run through `docker exec` on the operator's machine. Every dump is verified with `pg_restore --list` before it counts, and pruning only ever follows a good one. An `alembic upgrade` on the working database first takes a dump of the whole database into a tier of its own, which stays on the host: only the scheduled tiers are copied off-site, since the store's budget is sized by the schedule. Restoring is exercised, not assumed: see `src/itgraph/README.md`.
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

## Never commit
- `.env`, `*.session`, `*.session-journal` — a session file is full account access
- the Telegram **bot token**. Unlike the api hash it plausibly ends up on a machine you do not own, which is why the bot also gets its own database role: the role is what bounds the damage when the token leaks, and a token in a migration or a fixture defeats both
- the **proxy password** (`PROXY_PASSWORD`), on the same footing as the api hash. It buys someone else a shared exit billed to the operator, and — worse — an address the collector's traffic is known to come from
- **production's inventory or vault**, or any value from them. They live on the controller alone, and this repository is public: no host, address, token or chat id belongs in it, in code, docs, OpenSpec artifacts or commit messages. Inputs under `deploy/ansible/inputs/` are synthetic and spelled so
- the **YouTube API key** (`YOUTUBE_API_KEY`), on the same footing as the api hash. Whoever holds it spends the project's daily quota
- the **B2 application key** (`b2_application_key`), on the same footing as the api hash. Whoever holds it fills the off-site store the account pays for; the account's caps are $0 precisely so that this fails loudly instead of billing quietly
- the **age identity** that decrypts the off-site copies. It pairs with the public recipient the role is given as `itgraph_backup_age_recipient`; on the collection host it would undo the point of encrypting before upload (the host cannot read its own copies), and anywhere else it turns every off-site copy into plaintext for whoever finds it. It lives in the password manager only
- **review files** from `itgraph yt review-export` (`*.review.tsv`). They hold real collected channel data, so they live outside the repository and are deleted once applied
- any dump of the user's own subscriptions or real collected channel data
- commenter user IDs or any other personal data. The raw layer does not keep them; anything that ever must keeps them hashed; none of it goes into git

Test fixtures are synthetic or anonymized. There is no such thing as a "small real sample, just for a test".

- The operator's own private dialogs, work chats and legacy group chats are out of scope. History is fetched only for channels with status `seed` or `accepted`, and for a channel that publishes no username as for any other.
- Nothing derived from the operator's own subscriptions is publishable. Exports select an explicit column list filtered to `status = 'seed'`; never `SELECT *`, and never include `discovered_via`, `reject_reason`, `reject_note` or `kind_note`.
- Any real private information or personal detail of the operator — including IP address, email address or phone number.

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
- **Bot button text:** one to three words, with a leading emoji: `🔘 Да`. The leading emoji does not count as a word. No trailing punctuation.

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