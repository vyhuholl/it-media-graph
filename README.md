# IT-media graph

**English** | [Русский](README.ru.md)

Analytics over IT Telegram channels: who reposts, mentions, and comments on whom.

The project collects the history of public IT channels into a single database and builds a graph of connections from it: an edge is a repost or mention of one channel by another. From that graph come the metrics the project was built for: who bridges different communities and who stays within their own; who gets reposted the most; which posts travel the furthest; what clusters the scene splits into and how they differ from each other. Telegram and YouTube today; other platforms later.

Collection, curation, and real-time alerts are wired up as CLI commands and documented; offline analytics — clustering, channel roles, writing style — live as standalone scripts in [`notebooks/`](notebooks/) that query the database and output xlsx workbooks, an interactive map, and per-channel markdown reports.

**Collected so far** (as of November 21, 2026): 597 Telegram channels and 892 YouTube channels in scope, 295k messages in the Telegram raw layer and 66k videos, and 3.3M metric snapshots since August 3, 2026.

## How it works

- **Collection runs over MTProto (Telethon) from a regular user account.** The Bot API cannot read channel history, so there is nothing a bot can collect — aiogram is only here to send alerts to the operator. Channels are read through the peer the session already holds, with or without a username, and never by joining them: mass joining is the single strongest ban signal.
- **The raw layer is immutable.** The collector stores each payload as received and parses nothing out of it. There are two exceptions: anything that names a person — user accounts, mentions by user ID, author signatures under posts — is stripped before writing, and earlier rows were scrubbed once by a migration; and the NUL character, which PostgreSQL cannot hold, is dropped from a payload's strings as it is written. Channels stay wherever they appear. Edges, metrics, and everything else derived are recomputed from the raw layer and survive any change to parsing rules — re-fetching history is expensive and puts the account at risk.
- **Storage is Postgres**, with schema changes managed solely through Alembic migrations. There is no graph database: the edge count is small, and the graph is loaded into memory (`networkx` for export, `igraph` with `leidenalg` for clustering).
- **Channels are reviewed by a human.** What enters scope and what stays out is decided manually and stored in the inventory; this is the only data in the project that cannot be rebuilt by recomputing, so it is backed up regularly with read-back verification.
- **Personal data never enters the graph.** The inventory holds channels alone and leaves the operator's private dialogs, work chats and legacy group chats out of scope; a channel that publishes no username is read by its id, with the access the account already has. User IDs are dropped at the parsing boundary, and database dumps live outside the repository.

## Repository layout

| path | contents |
|---|---|
| [`src/itgraph/`](src/itgraph/) | the `itgraph` CLI — channel collection and curation. Instructions: [src/itgraph/README.md](src/itgraph/README.md), module map: [src/itgraph/CLAUDE.md](src/itgraph/CLAUDE.md) |
| [`docs/`](docs/) | documentation: [`docs/INFRASTRUCTURE.md`](docs/INFRASTRUCTURE.md) — shared infrastructure requirements |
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

There are no feedback buttons under alerts anymore: the 👍/👎 rating was removed in November 2026 — over three months it was used once, and the threshold gets discussed by re-reading the alerts anyway. The one button under an alert sent on its own is «👄 Топ комментариев», put there once its comments are read.

```bash
uv run itgraph tg watch        # collect counter snapshots continuously
uv run itgraph tg derive       # edges from the raw layer
uv run itgraph tg alerts       # cascades
uv run itgraph tg baselines    # what is normal for a channel; once a day
uv run itgraph tg score        # spikes
uv run itgraph bot             # deliver to the operator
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

The scene does not split along a single axis, and the axes argue with each other — that is not noise, it is the most informative part of the result.

**Connections.** Leiden clustering over the undirected graph of reposts *and* mentions. Reposts alone are not enough: only 279 of 544 channels repost even a single other seed channel, so half the inventory would be left without a cluster for lack of an edge rather than lack of a community. With mentions, the graph has 470 connected channels and around fifteen clusters — the exact count shifts from run to run because the collector runs continuously and the graph grows underneath.

**Style.** Depth and dryness are plain aggregates over the text already collected, with no ML: median post length varies 14x between the 5th and 95th percentiles, separating essayists from meme channels more sharply than anything else. Both scores are averages of robust z-scores over columns stored in the same sheet, so any score can be broken back down into its numbers.

**Divergence.** For each channel, the scripts compute what share of its reposts and what share of its mentions stay inside its own cluster. The gap between the two is the substantive finding: for example, the jobs cluster holds 0.96 on mentions versus 0.37 on reposts — job feeds link to each other constantly while reposting from outside.

Two things worth reading before trusting a label. **Resolution is a choice, not a measurement**: 12 clusters at 0.8, 31 at 3.0; the default is 1.6, where the hundred-channel lump in the middle breaks apart. And each channel has a `stability` column — the fraction of 50 Leiden runs with different seeds in which it landed with the same neighbors. Currently 204 channels are below 0.80; that is not a defect, it is the border between communities, though cluster membership for those channels cannot be cited.

![Cluster map: graph of 470 channels, clusters spaced apart and labeled, list of named clusters on the right](images/cluster_map.png)

The map is a single self-contained HTML file: no CDN, no fonts, no outbound requests. Zoom, pan, search, click-to-isolate a cluster, and four coloring modes — by cluster, depth, dryness, and stability.

Every cluster gets its own color, however many there are. The palette is not stored, it is generated for the specific run: evenly spaced OKLCH hues across several lightness bands, separately for light and dark backgrounds. A stored list cannot work — the cluster count shifts with the graph, and a hardcoded list already ran short twice, failing silently: the extra cluster got painted grey, and grey on this map means "no cluster". Guarantees verified from 12 to 22 clusters: every color stays inside its lightness band and above the chroma floor — meaning none will drift into grey.

What cannot be guaranteed is pairwise distinguishability across all colors. That is arithmetic: the more hues divide the circle, the closer neighbors sit. At fifteen clusters the worst pair yields ΔE 9.3 on a light background against a threshold of 15, and 0.9 under color vision deficiency against a target of 8. So color makes the picture readable at a glance, without carrying anything alone: clusters are separated in space, named in the legend, named in tooltips, and isolated on click.

Cluster labels come from the frequency ratio of lemmas in channel titles and descriptions: terms frequent here and rare everywhere else. Lemmas specifically, rather than inflected forms — otherwise "вакансия", "вакансии", and "вакансий" (Russian inflections of "vacancy") split their weight three ways and look like noise individually.

### Channel report

```bash
uv run notebooks/channel_report.py opensource_findings
uv run notebooks/channel_report.py opensource_findings --lang ru
```

The only script whose output goes outside: a markdown report on a single channel that you can hand back to its author — their affiliated channels, reach, writing style, position in the graph, who reposts them, which posts traveled the furthest, and what the alert bot caught on it. Numbers come from the already-computed sheets, and from the database only what lives in no sheet: counterparts, family, and alerts. Passing multiple names in arguments produces a single file: channels of one author are treated as one voice.

The bot section opens with the observation window, and that is not politeness. An empty table under a heading about spikes reads as "this channel never spikes", whereas over a window started a few days ago that is simply untrue — so it first states the start date and how many posts the bot has actually watched, and only then shows the table or notes that nothing crossed the threshold.

`--lang` (`en` by default, also `ru`) changes the language of the report itself and nothing else: the same numbers in the same order, formatted with Russian separators and ordinals when set (`12 645`, `1,14%`, `97-й`). The language goes into the filename rather than overwriting the sibling file: replying to an author in both languages is natural, and a run that silently replaced the previous one would only be discovered after sending. Translations are keyed side by side, and the script refuses to run if even a single string lacks its pair.

Hence the boundaries the script enforces itself, rather than leaving to whoever copies rows out of xlsx. Only seed channels are named: what a channel points to itself is mostly unreviewed candidates — i.e., the pipeline's working state — so outgoing links appear as a count and never as a list. The cluster roster is not printed: that is dozens of inventory channels, so instead of a roster the report gives the cluster's size, keywords, and dominant kind. Curation columns are never read at all, and a non-seed channel is refused rather than given a page of blank cells.

There is exactly one exception — the author's own channels: a confirmed family member is named regardless of status, because it is the recipient's own channel being handed back to them. Even then, nothing travels with it about *how* the pair was found: no score, no feature columns, no reviewer note. By the same logic, operator verdicts are stripped from the bot section: which alerts the operator found useful is labeled data the project uses to tune thresholds, and it says something about the operator rather than the channel.

Cluster stability is put into the prose rather than the percentile table: it measures not the channel, but how much the clustering can be trusted for it. Below 0.80, the report states explicitly that the label cannot be cited as membership — otherwise the first thing that happens to the number is a quote in someone's channel.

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
