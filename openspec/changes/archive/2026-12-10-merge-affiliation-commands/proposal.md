# Proposal

## Why

Affiliation is asked about the same way on both platforms, by four commands that differ only in their prefix: `itgraph tg affiliates` and `itgraph yt affiliates` print one report over two inventories, and `itgraph tg family` and `itgraph yt family` record one kind of decision. The operator's naming rule (AGENTS.md, "Naming rules") says what a command callable for one platform or for all is called: no prefix and `--source`. Pairs across the platforms come next (`detect-affiliation-across-platforms`), and a pair of a Telegram channel and a YouTube one would have no command of its own — six commands where two suffice. The operator decided on 2026-12-09 to merge them, in a change applied before that one and released with it.

## What Changes

- **BREAKING — `itgraph tg affiliates` and `itgraph yt affiliates` are removed; `itgraph affiliates --source <tg|yt|all>` replaces them**, `all` by default. `--source tg` prints Telegram's report as `itgraph tg affiliates` printed it and `--source yt` YouTube's — the coverage, the summary line and the review list; `all` prints both, Telegram first. Every option keeps its name and bounds the sources that read it; `--limit` bounds each list. An option that no source asked for reads is refused, naming it.
- **BREAKING — `itgraph tg family` and `itgraph yt family` are removed; `itgraph family` replaces them.** A channel is named `tg:@name`, `yt:@name`, a Telegram id or a YouTube id. A bare `@name` is taken as the one channel of the two inventories that carries it; where a channel on each platform does, the command refuses and asks for the prefixed spelling. A prefixed name the platform's inventory does not hold is refused, as an unknown channel is.
- **`--reject-all` answers every platform in one statement.** After one typed confirmation that states how many pairs each platform awaits, every pending pair with a seed on a side is rejected on both. `--reject-token` stays YouTube's.
- **The review list's ready-to-run line spells each channel with its platform**, so a line pasted from the report runs whatever else its names name.
- Everything that names the four commands by text: the docstrings of `apply-reviews` and `offer-families`, `src/itgraph/README.md`, the runbook, the tests. No migration, no change to a job, no change to the bot's behaviour.

Not in scope: `itgraph tg channels` and `itgraph yt channels`, `tg mark` and `yt mark`, `tg offer` and `yt offer` — each acts on one platform's inventory and stays under its group; pairs across the platforms and the `cross` source, which `detect-affiliation-across-platforms` brings.

## Capabilities

### New Capabilities

- `affiliation-commands`: the two commands the operator reviews affiliation through, whatever platform its pairs are on — the report and its source, the family command and how it names a channel, and the bulk rejection that covers every platform.

### Modified Capabilities

- `affiliation-offers`: "Detection Runs Unattended Every Fifteen Minutes" names the hand commands the unattended run mirrors.

## Impact

- **Code**: `src/itgraph/cli.py` — two commands in place of four, a source enum of affiliation's own (the `search` command's belongs to the embeddings) that `offer-families` takes as well, the confirmation lines, the docstrings of `apply-reviews` and `offer-families`; the docstring of `derive/affiliation_offers.py` and a comment in `db/models.py` that name a command.
- **Tests**: `tests/test_tg_cli.py` and `tests/test_yt_affiliation_cli.py` call the commands by their new names; a new `tests/test_affiliation_cli.py` covers what the merged commands add.
- **Documents**: `src/itgraph/README.md`; `deploy/runbook.md`. The Russian README is the operator's translation.
- **For the operator**: every note and reflex that names the four commands. A rollback to the previous release brings the old names back and no others; nothing in the database depends on this change.
- **Untouched**: the database, both detectors, the bot, every job.

## Decisions Of The Operator (2026-12-09)

The two commands merge as above, `affiliates` with `--source` and `family` without one, its arguments naming the platform. A bare `@name` that both inventories hold is refused until it is spelled `tg:@name` or `yt:@name`; the prefixed spelling is always allowed, and is refused when the platform's inventory does not hold the name. `--reject-all` rejects the shown pairs of every platform. The change is applied before `detect-affiliation-across-platforms` and the two are released together.

## Not Covered By The Requirements

Choices made while capturing, for the operator to confirm or veto:

- An option that no source asked for reads is refused, naming it, rather than ignored: `--source yt --max-share 0.5` fails instead of printing a report that used nothing of the option.
- `--limit` bounds each source's list, as it bounded each command's, so `all` with `--limit 5` shows at most five pairs of each platform.
- Under `all` Telegram's report comes first, as it does in `offer-families`, in `apply-reviews` and in their run lines.
- The ready-to-run line is spelled `itgraph family tg:@a yt:@b` — every channel with its prefix, whether or not the name is ambiguous, so that one rule serves every line.
- A prefixed id (`tg:123`) is accepted beside the bare one, and a name with or without its `@`, as today.
- A fixture or helper the two platforms' command tests share moves to `conftest.py` as the testing rules require.
