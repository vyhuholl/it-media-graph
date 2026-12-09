# Design

## Context

See `proposal.md` for why. What shapes the how:

- **Four commands, two bodies of logic.** `affiliates` under `tg` (`cli.py`) builds Telegram's `Thresholds` and `Weights`, runs `tg.affiliation.run.run_detection` and prints the coverage, the summary line and the review list; `affiliates` under `yt` does the same with `yt.affiliation.run` and YouTube's own printing. `family` under `tg` resolves each argument with `_channel_ref` — a bare number is an id, anything else a username — and calls `confirm_affiliation`, `reject_affiliation`, `withdraw_affiliation`, `reject_all` and `count_shown_pending` in `db/tg_channels.py`; `family` under `yt` passes `UC…` ids and handles to the same six names in `db/yt_channels.py`, plus `reject_token`. Each command opens one session and ends it.
- **Both reports store what they compute.** A hand run is a detection run: it upserts the pairs and records the run's thresholds. A refused option therefore has to be refused before any report starts, or "nothing is written" is false.
- **The two option lists overlap.** Both read `--min-token-length`, `--max-token-channels`, `--min-token-coverage`, `--weight-token`, `--limit`, `--all` and `--any-status`; the other nine of Telegram's belong to its signals and the other three of YouTube's to its. Each platform's defaults are its own dataclass's.
- **A source enum already exists, and belongs to another command.** `Source` in `embed/search.py` — `tg`, `yt`, `all`, with `.telegram` and `.youtube` — was made for `search`; `offer-families` borrows it. It sits at the top of `cli.py` because an option's choices are needed to describe the option, and the module reads no environment.
- **Each platform resolves a channel its own way.** `find_channel` in `db/tg_channels.py` takes an id or a username without the `@`, matches case-insensitively, and raises on none and on two; `db/yt_channels.py` takes a `UC…` id or a handle with or without the `@`, and raises its own two errors. A YouTube channel whose payload is not stored has no handle to be found by.
- **The lines are printed in two places.** Telegram's review list ends a group with `itgraph tg family <usernames>`; YouTube's with `_yt_confirm_line`, the same wrapped at 76 columns with backslashes. Two tests assert those strings.
- **`scripts/on-host.sh` passes its arguments through** to `itgraph`, so it needs nothing; only the runbook's sentence names a command.

## Goals / Non-Goals

**Goals:**

- One report command and one family command, each source printing what its own command printed, so that no number, line or decision changes.
- A channel's platform stated once, in the name, wherever a line can mix platforms.
- Nothing new in the database and no new option.

**Non-Goals:**

- Pairs across the platforms, and the `cross` source: `detect-affiliation-across-platforms`.
- Merging `tg channels` with `yt channels`, `tg mark` with `yt mark`, `tg offer` with `yt offer`.
- An alias or a deprecation period for the four old names.

## Decisions

### 1. Two commands on the root, and a source of affiliation's own

`itgraph affiliates` and `itgraph family` are registered on the root app, where `offer-families` and `apply-reviews` are; the four old commands are deleted in the same commit as their tests' invocations change. `AffiliationSource` — `tg`, `yt`, `all`, with the same two properties — is defined in `cli.py` above the commands that take it, and `offer-families` takes it in place of the embeddings' `Source`. `search` keeps `Source`.

*Why a second enum:* `Source` is "where a search looks". `detect-affiliation-across-platforms` gives `affiliates` and `offer-families` a `cross` source, which a search must never take; a value one command of three refuses is worse than two enums. *Alternative — add `cross` to `Source` and have `search` refuse it:* refused. *Alternative — leave `offer-families` on `Source` until the next change:* the switch belongs with the merge, which is what makes the two commands one subject.

### 2. What an option reaches, and where it is said

Every option of the two reports is one option of `itgraph affiliates`, defaulting to no value. A value given is taken by every source that reads it; no value leaves each source on its own platform's default, which is what its old option default held. The two flags `--all` and `--any-status` stay booleans, read by both.

Which source reads which option is stated once, in a mapping beside the command from an option's name to the sources that read it. The same mapping drives three things: the refusal before anything is written — `--max-share is read by the Telegram report alone: ask for it with --source tg or all` — the help of an option, which names the platform where one alone reads it, and the filling of each platform's `Thresholds` and `Weights`, which start from that platform's defaults and take the values the mapping says are its own.

Under `all` Telegram's report is printed as soon as it is computed and YouTube's runs after it, each through its own unchanged printing. `--limit` is passed to both.

*Why refuse and not ignore:* an ignored option makes a report look as if it used something it never read; the operator tuning Telegram's concentration under `--source yt` needs the mistake named, not a list computed without it. *Why per-source defaults and not one default in the help:* the defaults are measured per platform and documented per platform; one shown default would be true of at most one of them.

### 3. How a channel is named

A name is `tg:` or `yt:` and what that platform's `family` always took — a Telegram id or a username, a `UC…` id or a handle, the `@` optional — or a bare word. A bare word is looked up in both inventories through the platforms' own `find_channel`, unchanged: Telegram's takes it as an id when it is all digits and as a username otherwise, YouTube's as an id when it has the id's shape and as a handle otherwise. Found on one platform, it is that channel; found on none, the command fails as an unknown channel does; found on both, it fails asking for the two spellings — `@fake_notes is carried by a Telegram channel and a YouTube one: name it tg:@fake_notes or yt:@fake_notes`. Two rows on one platform keep that platform's own error. A prefixed name is looked up on its platform alone, and fails with that platform's own message when nothing there carries it.

The options are checked first — at most one statement, a rejection of two channels, no channels with `--reject-all` or `--reject-token` — so that a malformed statement opens no session. The names are then resolved in the command's one session, and the statement is split by platform. In this change a statement naming channels of two platforms fails — `a statement names channels of one platform: tg:@fake_notes and yt:@fake_podcast name two` — and nothing is written; `detect-affiliation-across-platforms` lifts that, when there is a table for the pair.

*Why both lookups and not a prefix always:* the operator's decision of 2026-12-09 keeps the bare name where it is unambiguous. *Why the platforms' own `find_channel` and not a new lookup:* how a handle matches is each platform's rule, stated once in each; a third lookup would be a third place for it to drift.

### 4. One transaction for `--reject-all`

The command asks both platforms how many shown pairs await review in one session. With neither above zero it prints `nothing awaits review`. Otherwise one prompt states both — `Telegram: 12 pairs await review; YouTube: 3. Rejecting records them all as not affiliated; undoing it afterwards is one pair at a time.` — and only the word `yes` proceeds, as before. Both `reject_all` run in that one session, so one statement has one outcome, and `--note` reaches both. It prints one line per platform: `12 Telegram pairs rejected; 3 YouTube pairs rejected`.

*Why one transaction:* two commands were two outcomes, each readable on its own; one `yes` for both is one decision, and a failure on the second platform must not leave the first rejected with no line saying so.

### 5. Every line that can mix platforms states the platform

The ready-to-run line names each channel with its prefix and an `@` before a name: `itgraph family tg:@fake_notes tg:@fake_podcast`, and on YouTube the same through `_yt_confirm_line`, wrapped as before. The result lines of `family` do the same — `tg:fake_notes and tg:fake_podcast: not affiliated` — and the platform's functions still return what they were given.

*Why always the prefix and not only where two inventories share a name:* one rule for every line, and nothing has to be looked up again to know whether a line is ambiguous — the third scenario of "The Printed Confirmation Names Each Channel's Platform" is a line printed on a day when it was not, and run on a day when it is.

### 6. No alias, and what else names the commands

The old names are gone and nothing answers to them: Typer's "no such command" is the refusal. The docstrings of `apply-reviews` and `offer-families`, of `derive/affiliation_offers.py` and the comment in `db/models.py` that names `itgraph tg family` are corrected in the same commit. `src/itgraph/README.md`'s block and the runbook's paragraph — `scripts/on-host.sh affiliates --source tg` (or `--source yt`) — follow. Left as they are: the docstrings of two migrations and of one test that record a run made under an old name, which is history; and `README.ru.md`, which is the operator's translation.

*Why no alias:* an alias is a name that still works and that no document names; the repository's rule is that what is unreachable goes in the same commit.

### 7. Tests

`tests/test_tg_cli.py` and `tests/test_yt_affiliation_cli.py` keep their tests and call the new names in the commit that brings the commands: a Telegram invocation becomes `affiliates --source tg …` and `family … tg:@name`, a YouTube one `--source yt` and `yt:@name`; the two assertions on a ready-to-run line change with the line. What the merged commands add is asserted in a new `tests/test_affiliation_cli.py`, once per scenario of the delta: the sources and their order, an option's reach and its refusal, the limit under `all`, a name on both platforms and a prefixed name its platform does not hold, a statement of two platforms, the one prompt and the one transaction of `--reject-all`, a line run as printed. Each platform's own behaviour — a confirmation's effect, a token's rejection, a withdrawal — stays asserted where it is, through the new name.

## Risks / Trade-offs

- **[A note or a habit names an old command]** → it fails loudly as no command, and the README and the runbook name the new ones from the same release.
- **[A hand-typed bare name changes meaning when the other platform's inventory takes the same handle]** → every line the tool prints is prefixed, so only a name typed by hand depends on it, and two carriers refuse instead of choosing.
- **[`--help` shows no default where an option had one]** → each option's help names the platform that reads it where one alone does, and each report prints the values it used, as it always has.
- **[The search's enum and affiliation's look alike]** → each is named by what it is a source of, and the one that gains a value is affiliation's.
- **[Rollback]** → the previous release; nothing in the database depends on this change.

## Migration Plan

1. No migration, no new job, no secret. Applied before `detect-affiliation-across-platforms`; the operator releases the two together.
2. Deploy the test environment, then production; nothing is run by hand on either.
3. Rollback: the previous tag, which knows the old names and no others.

## Not Covered By The Requirements

The proposal's list, and these made while designing:

- `AffiliationSource`'s name and its place in `cli.py`.
- An option's help names the platform where one alone reads it.
- Under `all` a source's report is printed as soon as it is computed.
- A bare word is looked up through both platforms' own `find_channel`, so a bare all-digit word is a Telegram id and never looked for on YouTube.
- The option checks come before any session opens.
- `--note` reaches both platforms under `--reject-all`; one result line per platform.
- The result lines of `family` carry the prefix, and `@` is printed before every name.
- The wording of the three messages and of the prompt, as drafted in Decisions 2–4.
- `tests/test_affiliation_cli.py` as the file for what the merged commands add.
- Two migrations' docstrings and one test's, which record a run under an old name, stay as history.
