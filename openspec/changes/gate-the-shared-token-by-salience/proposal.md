# Proposal

## Why

The rare shared token is the affiliation signals' noisiest. On the working database a pair that this token alone proposed was confirmed 22 times and rejected 74 on Telegram, 59 and 150 on YouTube. The cause is not rarity — on Telegram a token carried by two channels splits 15 confirmed to 25 rejected and one carried by three splits 20 to 49 — but that an ordinary word shared by chance looks like a brand as long as only its carrier count is read. The token is also read from one field per platform: a brand written in a channel's title is invisible on Telegram, a handle's parts are invisible on YouTube.

## What Changes

- **Tokens come from two fields on both platforms.** A token is read from a channel's username and from its title. Titles: lowercased, split on whitespace, punctuation removed from the edges of words. Usernames: split on underscore, hyphen and dot and on the boundaries of camel case, lowercased; a username with no such boundary is one token.
- **A token is read in one field.** It proposes a pair between two usernames or between two titles, never a username against a title.
- **A shared token proposes only when the names are mostly it.** A pair is proposed when the two names share two or more rare tokens, or when one shared token is at least a configured minimum (60 % by default) of each of the two names. The carrier cap stays and no longer weighs. **BREAKING** in effect: a pair proposed today by one token inside two longer names is no longer proposed.
- **One parameter.** `--min-token-coverage` on both `affiliates` commands: the unattended detection keeps the default, a hand run may lower it.
- **A discussion chat carries no token** on Telegram: it is counted among no token's carriers and is paired by no token.
- **A hidden pair nobody proposes any more is removed.** A run deletes a pending candidate that no signal of the run proposed and that is hidden for want of a channel in scope. Decided candidates and shown ones are never removed.
- **Evidence, the report and the card.** The stored evidence of a pair names the field the token sat in, how many tokens the names share and the coverage; the report's evidence column and the bot's card say where the token sat.

Not in scope: the minimum token length (stays 4 — the operator's decision, networks of channels being caught by the share of reposts inside the group); a token carried by many channels, an organisation's, on Telegram; the named-handle signal's reading of usernames; corroborated groups on YouTube beyond their title tokenizer; the corroborated-group and concentration signals' own thresholds.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `channel-affiliation`: "Shared Username Token Signal" gives way to a signal that reads usernames and titles, in one field, gated by how much of the two names the token is; a discussion chat carries no token; a hidden pair nobody proposes is removed; the minimum coverage is a parameter; the named-handle signal keeps its own reading of a username.
- `youtube-affiliation`: "Shared Title Token Signal" gives way to the same signal reading titles and handles; a hidden pair nobody proposes is removed; the minimum coverage is a parameter; a corroborated token is withheld from the shared token signal as it was from the rarity signal.

## Impact

- **Schema** (Alembic): on `tg_affiliation_candidates` and `yt_affiliation_candidates` three columns — the token's field, the count of shared tokens, the coverage; on `tg_affiliation_runs` and `yt_affiliation_runs` the minimum coverage; `SELECT` on the new columns for `itgraph_bot`, which reads a card's evidence column by column.
- **Code**: a platform-agnostic token module; `tg/affiliation/signals.py` and `yt/affiliation/signals.py` (the token signal; YouTube's corroborated groups take the title tokenizer); the two `detect.py` and `run.py`; `db/tg_affiliation.py` (the stored spelling of a username and titles join the inventory; the removal) and `db/yt_affiliation.py`; `cli.py` (the option, the evidence column); `bot/family.py` (the clauses); `db/*_affiliation_offers.py` (the evidence a card reads).
- **Tests**: the token module, both signals, detection, the database layer, the role's grants, the card's clauses, the report.
- **Operator**: at the first run under the new rule 69 Telegram and 13 YouTube hidden pending pairs — every pair awaiting review today, none with a seed on a side — are removed, and the pairs the gate admits and nothing proposed before come as cards: 10 on Telegram and none on YouTube at capture time.

## Measured (2026-12-08, aggregates of the working database)

Under the rule above, cap 3, coverage 0.6:

| | Telegram | YouTube |
| --- | --- | --- |
| confirmed families this signal finds | 13 of 56 (today's rule: 23; 4 gained, 14 lost) | 21 of 57 (today's rule: 44) |
| decided pairs: confirmed : rejected | 13 : 2 | 27 : 3 |
| of which two or more shared tokens | 4 : 0 | 5 : 1 |
| of which one token, coverage at least 0.6 | 9 : 2 | 22 : 2 |
| below the gate | 24 : 39 | 42 : 137 |
| new pairs with a seed at the first run | 10 (read by hand: 3 families) | 0 |
| the same without the gate | 29 families, 37 : 41, 227 pairs | 44 families, 69 : 140, 5 pairs |

A lower minimum buys families for cards: Telegram 17 families, 18 : 8 and 27 pairs at 0.5; 21, 23 : 16 and 55 at 0.4. YouTube 26, 36 : 16 and 1 at 0.5; 32, 46 : 45 and 2 at 0.4.

## Decisions Of The Operator (2026-12-08)

The gate as above, with 0.6 on both platforms; a token read in one field; the cap kept at 3; the minimum coverage the one knob, the unattended detection on the default; tokenization of titles and usernames as stated in "What Changes"; a discussion chat is not a carrier — chats stay candidates until the operator decides what to do with them; a pending pair nobody proposes any more is removed; the minimum token length stays 4; an organisation's channels on Telegram are a family in the operator's own labelling and are left to a change of their own.

## Not Covered By The Requirements

Choices made while capturing, for the operator to confirm or veto:

- **Coverage is taken of each of the two names and the smaller kept.** The exploration's wording said "the shorter name"; its numbers were measured this stricter way, and this is the rule behind them. Taken of the shorter name instead, the same bar finds 23 Telegram families and 33 YouTube ones at 24 : 9 and 48 : 26, with 58 and 3 new pairs.
- A camel-case boundary is also placed before the last capital of a run of capitals that a lowercase letter follows (`FAKENetwork` is `fake` and `network`); a digit stays with what precedes it (`Fake4Notes` is `fake4` and `notes`).
- A trailing `'s` or `’s` is removed with a word's edge punctuation (`Fakey's` is `fakey`); nothing inside a word splits it, so `Fake-Notes` and `Fake Notes` share no token.
- A token's carriers are counted over both fields together, and one cap serves both.
- A discussion chat takes no part in the signal at all. Only left out of the count, it would still be paired: the same 13 families, and 7 more of the first run's cards, each with a chat on a side.
- The named-handle signal on Telegram keeps splitting a username on underscore and hyphen alone; YouTube's corroborated groups take the new title tokenizer with the shared token signal, so that one function reads a title — on the working database both tokenizers give the same 14 corroborated tokens and 583 pairs.
- Only a hidden pending pair is removed. A shown one stays until decided, because a hand run with a lower minimum is meant to raise cards for its pairs and nothing would then be left to decide.
- The stored evidence of the shared token gains three columns — the field, the count of shared tokens and the coverage — and the token recorded is the one with the largest coverage; the card names that one and the count, not every shared token.
- Strength is 1 for two or more shared tokens and otherwise the smaller coverage; the coverage's default is 0.6.
- The card's clauses, drafted in `design.md`.
