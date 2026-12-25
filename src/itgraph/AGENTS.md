# src/itgraph
Collection and storage layer for the IT-media channel graph: the Telegram client, raw ingestion, database models, and the CLI that drives them.

Local conventions. Project-wide rules live in the root `AGENTS.md`.

## Module map
| path | role |
|---|---|
| `cli.py`, `config.py`, `schedule.py`, `usernames.py` | Typer CLI entrypoints, pydantic-settings config, schedule/quiet-hour helpers, username/link parsing |
| `tg/` | Telethon MTProto client, dialog import, backfill, metadata, continuous `watch`, resolution, flood tracking |
| `yt/` | YouTube Data API v3 client, quota ledger, `watch`, `backfill`, `refresh`, lookup/search passes, site readers (`subtitles.py`, `channel_links.py`), LLM summaries |
| `db/` | SQLAlchemy models, Alembic migrations, `dump` NUL sanitizer (`payload.py`), backup/off-site upload (`backup.py`, `offsite.py`), table query modules |
| `derive/` | Offline graph edge derivation, mention/link candidate queues, YouTube references, rising rankings |
| `scoring/` | Platform-agnostic virality baselines, growth curves, negative-binomial comment scoring, spike folding |
| `affiliation/` | Intra-platform and cross-platform channel family detection (`tg/affiliation/`, `yt/affiliation/`, `affiliation/`) |
| `bot/` | aiogram delivery daemon, digests, daily summaries, interactive rising/family review cards, public search and the query's translation (`translation.py`) |
| `embed/` | Local `snowflake-arctic-embed-m-v2.0` (int8 ONNX) text/subtitle chunk embedding and cosine search; the bot's ranking a lane a language (`rank.py`) |
| `metrics/` | Read-only Prometheus HTTP exporter (`itgraph metrics`) |

## Conventions
- Read settings via `from itgraph.config import settings`. Nothing else reads `os.environ` as configuration — building a child process's environment, as `db/backup.py` does for the PostgreSQL clients it spawns, is plumbing, not settings.
- New CLI command: argument parsing in `cli.py`, logic in its own module. Keep command bodies short enough to read at a glance.
- DB sessions come from the factory in `db/`; no module-level engine, no globals.
- Anything that parses, derives or aggregates lives outside `tg/`.
- `logging` for diagnostics, typer's `echo` for user-facing CLI output. No `print`.
- New subpackage → create an empty `__init__.py`.