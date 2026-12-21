# IT-media graph

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](https://github.com/the-shop/mitnc/blob/main/LICENSE)

**English** | [Русский](README.ru.md)

Analytics over IT channels on Telegram and YouTube: who reposts, mentions, and comments on whom.

The project collects the history of public IT channels into a single Postgres database and builds a reference graph from it. From that graph come the metrics the project was built for: who bridges different communities and who stays within their own, which posts travel the furthest, and what clusters the scene splits into. Telegram and YouTube today; other platforms later.

Collection, curation, and real-time alerts are wired up as CLI commands; offline analytics — clustering, channel roles, writing style, and single-channel reports — live as standalone scripts in [`notebooks/`](notebooks/) that output xlsx workbooks, an interactive HTML map, and markdown reports.

## How it works

- **Collection runs over MTProto (Telethon) from a regular user account.** The Bot API cannot read channel history, so there is nothing a bot can collect — aiogram is only here to send alerts to the operator. Channels are read through the peer the session already holds, with or without a username, and never by joining them: mass joining is the single strongest ban signal.
- **The raw layer is immutable.** The collector stores each payload as received and parses nothing out of it. There are two exceptions: anything that names a person — user accounts, mentions by user ID, author signatures under posts — is stripped before writing, and earlier rows were scrubbed once by a migration; and the NUL character, which PostgreSQL cannot hold, is dropped from a payload's strings as it is written. Channels stay wherever they appear. Edges, metrics, and everything else derived are recomputed from the raw layer and survive any change to parsing rules — re-fetching history is expensive and puts the account at risk.
- **Storage is Postgres**, with schema changes managed solely through Alembic migrations. There is no graph database: the edge count is small, and the graph is loaded into memory (`networkx` for export, `igraph` with `leidenalg` for clustering).
- **Channels are reviewed by a human.** What enters scope and what stays out is decided manually and stored in the inventory; this is the only data in the project that cannot be rebuilt by recomputing, so it is backed up regularly with read-back verification.
- **Personal data never enters the graph.** The inventory holds channels alone and leaves the operator's private dialogs, work chats and legacy group chats out of scope; a channel that publishes no username is read by its id, with the access the account already has. User IDs are dropped at the parsing boundary, and database dumps live outside the repository.

## Repository layout

| path | contents |
|---|---|
| [`src/itgraph/`](src/itgraph/) | the `itgraph` CLI — collection, curation, alerts, and search. Instructions: [src/itgraph/README.md](src/itgraph/README.md), module map: [src/itgraph/AGENTS.md](src/itgraph/AGENTS.md) |
| [`docs/`](docs/) | [`INFRASTRUCTURE.md`](docs/INFRASTRUCTURE.md) (shared infra requirements), [`RESEARCH.md`](docs/RESEARCH.md) (measurements and design notes), and GitHub Pages (`index.html`, `privacy.html`, `terms.html`) |
| [`notebooks/`](notebooks/) | analytics: scripts that build the repost graph, cluster channels, and compute who and what gets reposted the most |
| `data/` | analytics outputs. Spreadsheets, GEXF files, and channel reports stay out of git — the spreadsheets include curation columns, and a report is sent once (keeping a copy in the repo would only invite sending it a second time); the cluster map is tracked, as it contains only seed channels and the graph between them |
| [`deploy/`](deploy/) | Ansible role: runs the collector, bot, and analytics in a k3s namespace. [deploy/runbook.md](deploy/runbook.md) |
| [`openspec/`](openspec/) | change proposals: infrastructure is specified before it is written |
| [`tests/`](tests/) | tests; network calls are mocked, fixtures are anonymized |

## Quick start

```bash
uv sync
cp .env.example .env          # fill in TELEGRAM_API_ID and TELEGRAM_API_HASH
docker compose up -d          # Postgres on port 5433
uv run alembic upgrade head   # apply schema
uv run itgraph tg login       # one-time Telegram authorization
```

Next — the [CLI instructions](src/itgraph/README.md): channel inventory, curation, history collection, building the graph. The command order is:

```bash
uv run itgraph tg dump-dialogs   # import public subscriptions into the inventory
uv run itgraph tg mark @channel --seed --kind personal
uv run itgraph tg backfill --since 2026-01-01   # fetch history into the raw layer
uv run itgraph tg derive         # build graph edges
```

## Alerts

Running on top of collection is a bot that sends what is happening right now to Telegram — across both platforms. There are two kinds of events, answering different questions:

- **repost cascade** — a post was picked up by several independent channel families;
- **metric spike** — a post has noticeably more views, reactions, forwards, or comments than a post of the same age on the same channel typically gets.

The second is not "lots of views", it is a z-score: post age and channel size are accounted for separately, so a 15-minute-old post on a 3,000-subscriber channel and an 8-hour-old post on a 500,000-subscriber channel are compared fairly. The default threshold is z 3.7 for Telegram and 3.0 for YouTube, shared across all metrics and all channels.

![First-release bot message: post forwards noticeably above normal for this channel — metric, z-score, post age, link](images/bot_screenshot.png)

Standalone alerts gain a «👄 Топ комментариев» button once the post's or video's comments have been collected.

```bash
uv run itgraph tg watch        # collect Telegram counter snapshots continuously
uv run itgraph tg derive       # build edges from the raw layer
uv run itgraph tg alerts       # detect cascades
uv run itgraph tg baselines    # daily channel norms (also `yt baselines`)
uv run itgraph tg score        # detect spikes (also `yt watch` / `yt score`)
uv run itgraph yt radar        # judge alerted videos against Russian Telegram
uv run itgraph bot             # deliver alerts, weekly lists, and review cards
```

Collection is the only part that needs an MTProto session; everything else reads the database. The bot talks over the Bot API, runs as a separate process, and connects under its own Postgres role granted only the tables for what it delivers and maintains: alerts, weekly lists, and rising-channel cards. A bot token can easily end up on someone else's machine, and the role is what limits the damage.

Details are in the [CLI instructions](src/itgraph/README.md); deployment is in [`deploy/runbook.md`](deploy/runbook.md).

## Analytics

The scripts in `notebooks/` are not part of the package: they have no test coverage and no spec. You run them, look at the output, tweak the constants at the top of the file, and run them again. Each begins with a detailed docstring explaining what it computes and what it deliberately leaves out.

```bash
uv sync --group data
uv run notebooks/export_graph.py
```

| script | what it does |
|---|---|
| [`export_graph.py`](notebooks/export_graph.py) | seed → seed subgraph in GEXF for Gephi |
| [`channel_scorecard.py`](notebooks/channel_scorecard.py) | one row per seed channel: volume, link diversity, engagement |
| [`cited_posts.py`](notebooks/cited_posts.py) | posts reposted by more than two channel families |
| [`anomalous_posts.py`](notebooks/anomalous_posts.py) | posts that outperformed their own channel's usual numbers |
| [`channel_style.py`](notebooks/channel_style.py) | how a channel writes: length, code, links, emoji; depth and dryness scores |
| [`clusters.py`](notebooks/clusters.py) | channel clusters from links: three sheets — channels, clusters, bridges — and GEXF |
| [`cluster_map.py`](notebooks/cluster_map.py) | the same clusters as an interactive map in a single HTML file |
| [`channel_report.py`](notebooks/channel_report.py) | a single-channel markdown report — something you can hand back to its author |

Outputs go to `data/`. Shared across all scripts: edges within a single family of affiliated channels are dropped (an author reposts themselves, and without subtracting those they top every ranking), and post metrics are a single snapshot taken at collection time, so fresh posts are excluded from counts.

### Clusters

Leiden clustering runs over the undirected graph of reposts *and* mentions: reposts alone leave roughly half of seed channels disconnected, so adding mentions is what pulls the scene together. Alongside links, `channel_style.py` computes plain, ML-free aggregates for post length, code blocks, links, and emoji (`depth` and `dryness` as averages of robust z-scores). Comparing how often a channel reposts vs. mentions inside its own cluster reveals clear structural splits (e.g., job feeds link to each other constantly while reposting from outside).

Two caveats before citing cluster labels: **resolution is a tuning choice, not a measurement** (default `1.6`), and channels with `stability < 0.80` across 50 Leiden seeds sit on community borders rather than cleanly inside one cluster.

![Cluster map: graph of 470 channels, clusters spaced apart and labeled, list of named clusters on the right](images/cluster_map.png)

The map is a self-contained HTML file (no CDN, fonts, or outbound requests) with zoom, pan, search, click-to-isolate, generated OKLCH cluster palettes, and four coloring modes (cluster, depth, dryness, stability). Cluster names come from TF-ratio over lemmatized titles and descriptions. Further design rationale lives in the docstrings of [`clusters.py`](notebooks/clusters.py) and [`cluster_map.py`](notebooks/cluster_map.py).

### Channel report

```bash
uv run notebooks/channel_report.py opensource_findings
uv run notebooks/channel_report.py opensource_findings --lang ru
```

Generates a single-channel markdown report from the computed xlsx sheets and the database (`--lang en|ru` writes separate files by language, and multiple arguments combine channels of one author). To avoid leaking internal pipeline state, the script refuses non-seed channels, omits curation notes and operator alert verdicts, names only seed channels and confirmed family members, and opens the bot section with the observation window before showing any spike table. Details are in [`channel_report.py`](notebooks/channel_report.py).

## Development

```bash
make validate      # lint + typecheck + test + ansible-lint — after every code change
make lint          # ruff check --fix + ruff format
make typecheck     # mypy src/
make test          # pytest
make ansible-lint  # ansible-lint over deploy/
make test-e2e      # the role on a throwaway k3d cluster, ~40 min, outside validate
```

- Python environment is managed by **uv**: `uv run <cmd>`, dependencies via `uv add`. Never bare `python` or `pip`.
- The role in `deploy/ansible/` uses only ansible-core built-in modules: no collections need to be installed for deployment or `make ansible-lint`.
- Tests **never hit the network** — Telethon is mocked, fixtures are synthetic. They run against separate databases whose names end in `_test`, created and dropped by a fixture.
- `make test` runs across eight workers (`pytest-xdist`), one database per worker: `itgraph_gw0_test`, `itgraph_gw1_test`, and so on. Each builds the schema once per run, and tables are cleared with `TRUNCATE` between tests. A full run takes a few minutes; tests are dispatched with `--dist worksteal`, with the rationale documented at the `test` target in `Makefile`. A killed run leaves its databases behind, and the next run cleans them up by dropping before creating. Reading a failing test is easier in a single process — `make test WORKERS=0`.
- Schema changes go strictly through migrations: `uv run alembic revision --autogenerate -m "..."`. Migrations are verified on a scratch database whose name ends in `_test` — `alembic downgrade` is blocked on the working database because it drops tables along with manual curation.
- Never commit `.env`, session files (`*.session` — full account access), or any database dumps.
- Architecture decisions live in [`openspec/`](openspec/); agent rules live in [`AGENTS.md`](AGENTS.md).

## License

MIT, see [LICENSE](LICENSE).
