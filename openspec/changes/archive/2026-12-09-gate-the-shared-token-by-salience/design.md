# Design

## Context

See `proposal.md` for why. What shapes the how:

- **Both token signals are pure functions over plain mappings** (`tg/affiliation/signals.py`, `yt/affiliation/signals.py`), merged by `detect.py`, loaded and stored by `db/tg_affiliation.py` and `db/yt_affiliation.py`, run by `run.py`. Each platform carries its own tokenizer today: Telegram splits a username on underscore and hyphen; YouTube reads maximal runs of letters, digits and combining marks from a title and never the custom URL.
- **The other signals share those tokenizers.** Telegram's named-handle signal reads the username parts of the same function; YouTube's corroborated groups read titles through the same `title_tokens`, so that two signals cannot disagree about what a token is, and a token one of them read is withheld from the rarity signal.
- **The inventory lowercases a Telegram username on load**, so that a handle parsed out of a description matches it; camel case needs the spelling as the platform stores it. On the working database 268 of 2 103 usernames carry a capital letter, 0 of 1 152 YouTube handles do, and no username or handle is held by two channels with one spelling.
- **A pending row is "shown" when a seed is on a side** — `shown_pending` in `db/tg_channels.py` and `db/yt_channels.py`, read by `--reject-all` and by the raising. `itgraph offer-families` raises every shown pending pair that has no live offer, a hand run's pairs included (the operator's decision of 2026-12-08). A sent card whose pair vanished from the table keeps buttons that decide nothing: the card is drawn through a join on the candidate row.
- **The bot's role reads column by column.** `Evidence` in `db/*_affiliation_offers.py` selects the token columns of a candidate; a new column reaches a card only through a grant.
- **Measured on the working database (aggregates, 2026-12-08):** the token signal alone decided 22 : 74 pairs on Telegram and 59 : 150 on YouTube; by carrier count 15 : 25 against 20 : 49 and 36 : 79 against 34 : 63, so rarity does not separate. By what the token is of the names — the token shared in one field, a channel's own chat left out — two or more shared tokens give 4 : 0 and 5 : 1, one token covering at least 0.6 of each name 9 : 2 and 22 : 2, the rest 24 : 39 and 42 : 137. YouTube's handles are one token in 1 091 cases and six tokens sit on two or more channels; a token shared between a username and a title gave 0 families in 25 pairs read by hand. 439 Telegram channels are recorded as another channel's discussion chat, and 47 tokens are over the cap of three only because of such a chat. Every pair awaiting review is hidden — 69 on Telegram, 13 on YouTube — and none has an offer.

## Goals / Non-Goals

**Goals:**

- One tokenizer for a title and one for a username, read by both platforms, with no new dependency.
- A shared token proposes a pair only on evidence that held about nine decided pairs in ten on both platforms.
- Nothing visible changes for a pair that is shown: no sent card loses its question, and a hand run's pairs keep being raised.
- The first run clears what the old rule left pending.

**Non-Goals:**

- Recalling what the gate drops: the minimum coverage is the operator's to lower by hand.
- An organisation's channels on Telegram, a token on many channels there.
- Reading camel-case boundaries in the named-handle signal.
- Naming every shared token on a card.

## Decisions

### 1. One pair of tokenizers, in a module of no platform

A new module at the top level, `affiliation_tokens.py` — platform-agnostic as `usernames.py` is — holds the two pure functions both signals and both loaders import:

- `title_tokens(title, min_length)`. Lowercase, split on whitespace. From each word's edges remove every character that is not a letter, a digit or a combining mark — `_token_char`'s rule, moved here — then a trailing `'s` or `’s`. Keep what is left when it is at least `min_length` characters. Nothing inside a word splits it: `Fake-Notes`, `FakeNotes` and `freecodecamp.org` are each one token.
- `username_tokens(username, min_length)`. The username as the platform stores it, without a leading `@`. Split on underscore, hyphen and dot; before a capital letter that follows a lowercase letter or a digit; before the last capital of a run of capitals that a lowercase letter follows. Lowercase the parts and keep those of `min_length` characters at least. A digit stays with what precedes it. Case is read with the string's own predicates, so a capital of any script counts; neither platform's usernames hold one today.

*Why one module:* the title rule is the same on both platforms and the username rule is the same on both; a copy per platform is what let them drift into two title rules. *Alternative — keep each platform's own:* two places to change for one rule, refused.

*Why the operator's edge rule and not today's runs of letters:* measured without any gate, it finds 26 confirmed families on Telegram where the runs rule finds 23, and as many on YouTube. Its price is known: a word with a dot inside no longer matches the word before the dot, and 25 titles on the working database carry a possessive, which the trailing `'s` rule turns back into the word.

### 2. Carriers, the field, and a discussion chat

A channel carries a token when it is among the token's username tokens or its title tokens. A token's carriers are counted over both fields together and bounded by `max_token_channels`, as today. A token proposes a pair between two carriers only where it sits in the same field of both — in both usernames or in both titles.

On Telegram a channel whose `linked_to` names another channel contributes nothing to this signal: it is in no token's carrier set, so it makes no token common, and it stands in no pair.

*Why carriers over both fields:* a word is as common in a title as in a username; one cap and one number on the card.

*Why a chat is left out whole:* the count alone would keep the same 13 families and add 7 cards with a chat on a side at the first run; the operator keeps chats as candidates until she decides what to do with them, and this signal then asks nothing about them.

### 3. The gate, and what a pair is worth

For a pair and a field, the tokens the two names share there are the rare tokens both carry in that field. The pair fires on the field when it shares two or more, or when one shared token covers at least `min_token_coverage` of each name; a token's coverage of a name is its length over the name's count of letters, digits and combining marks, a word too short to be a token included. Strength is 1 for two or more shared tokens and otherwise the smaller of the two coverages. A pair that fires in both fields is proposed once, on the field with more shared tokens, then the higher coverage.

The token recorded is the shared one with the highest coverage; ties break on the longer token, then alphabetically — the total order the rarity signal already needs to be reproducible.

*Why coverage and not rarity:* the numbers in Context. *Why coverage of each name and not of the shorter one:* the shorter admits a one-word brand against a longer name that merely contains the word — 23 families for 58 new pairs on Telegram, 33 for 3 on YouTube, at 24 : 9 and 48 : 26.

*Not taken, each measured on the decided pairs:* the token leading both names (15 : 11 and 24 : 32 in the zone below the gate); an English dictionary (45 : 47 on YouTube; on Telegram it would drop the token of four families, one of five channels); the token's case in stored posts; the cap at five (12 more pairs on Telegram under the gate, 2 of them a family by hand).

*Known cost:* a generic phrase two descriptive titles share passes as two tokens — of the 10 pairs the first run raises on Telegram, 4 rest on two tokens and by hand one of them is a family.

### 4. What the other signals read

- **Telegram's named-handle signal** keeps its reading: a username's parts as its own separators delimit them, lowercased. Its function stays beside the signal with a name of its own. Camel-case boundaries would let any part of a fused handle sign a group, which is a change to that signal the operator was not asked for.
- **YouTube's corroborated groups** read titles through the new `title_tokens`, as they read them through the old one: one function reads a title. Run with both tokenizers on the working database, the production signal gives the same 14 corroborated tokens and the same 583 pairs.
- **A token another signal read** is withheld as today: it is skipped before the shared tokens are counted.

### 5. What is stored, and who reads it

On each candidates table three columns beside `shared_token` and `shared_token_channels`:

| Column | Type | What it holds |
| --- | --- | --- |
| `shared_token_field` | the platform's `*_token_field` (Telegram: username, title; YouTube: title, handle) | the field the token was read in |
| `shared_token_shared` | integer, at least 1 | how many rare tokens the two names share there |
| `shared_token_coverage` | double precision, above 0 and at most 1 | the recorded token's coverage of each name |

A check ties them to the token: the three are null together, and never while `shared_token` is null; the count is at least 1 and the coverage above 0 and at most 1. Rows measured before this change keep their old evidence and nulls in the new columns — the values they were computed under stay as they were, and the check is written so that they may. On each runs table `min_token_coverage`, nullable as `max_handle_token_channels` is: a run recorded before the parameter existed had none.

`itgraph_bot` gains `SELECT` on the three columns of each table, and the role test runs a card's statement as the bot — the lists are column by column, and a column left out passes every test that runs as the owner.

*The restore:* nothing new to neutralise. The three columns are measured evidence, as `shared_token` is, and neither a note of the operator's nor anything that acts on restored data.

*Alternative — an array of every shared token:* names them all on a card, at the price of a column whose first element repeats `shared_token`. Not taken; the count and the best-covered token are stored.

### 6. A hidden pending pair nobody proposes is removed

After the upsert, one statement per platform deletes the candidates that await review, are not shown — the complement of the `shown_pending` predicate in `db/tg_channels.py` and `db/yt_channels.py`, the one `--reject-all` reads — and are not among the pairs the run proposed.

*Why hidden only:* a hand run with a lower minimum is meant to raise cards for its pairs, by the operator's standing decision that a hand run's pairs are offered like any other. The next unattended run, on the default, would remove those pairs within fifteen minutes — often before their cards are read — and a sent card whose pair is gone keeps buttons that decide nothing. A hidden pair is never raised, so nothing visible depends on it; it is stored only for the day a side becomes a seed, and that day has nothing to show if no signal proposes it.

*What else stays:* a decided row is never removed, and a shown pending row stays on the review list until the operator decides it.

### 7. The parameter

`--min-token-coverage` on `itgraph tg affiliates` and `itgraph yt affiliates`, a share above 0 and at most 1, refused outside that range by name before any work; `Thresholds.min_token_coverage`, default 0.6; stored with the run. `itgraph offer-families` passes no parameter and so keeps the default.

The report's evidence column says the field: `token:username:x/2` and `token:title:x/2` where it says `token:x/2`.

### 8. The card's clauses

`Evidence` gains the three columns; the clauses are drawn from them as drafted under "The Cards". A Telegram card still heads with usernames alone, so a token read from titles is named by the clause and the titles themselves are not on the card.

## The Cards

Drafts on synthetic channels; the operator corrects the words. `N` is the carriers other than the pair's own two, and reads «больше ни у кого» when there are none.

| Signal | The clause |
| --- | --- |
| a shared token, in the usernames | «в юзернеймах общее слово „token“ — оно ещё у N каналов» |
| a shared token, in the titles | «в названиях общее слово „token“ — оно ещё у N каналов» |
| two or more shared tokens, in the titles | «в названиях два общих слова, среди них „token“ — оно ещё у N каналов» |
| two or more shared tokens, in the usernames | «в юзернеймах два общих слова, среди них „token“ — оно ещё у N каналов» |

«два», «три», «четыре» are spelled out and a larger count in digits. The other clauses of a card — the description reference, the named handle, the corroborated token, the edges — are as they are.

```
🌳 Возможно, семья: @fake_notes и @fake_talks
В названиях общее слово „fakey“ — больше ни у кого.
```

The two are titled `Fakey` and `Fakey AI`; a Telegram card names a channel by its username, so the titles are not on it.

## Risks / Trade-offs

- **[The gate drops families it used to find]** → by the operator's decision, measured in `proposal.md`: 10 fewer on Telegram net and 23 fewer on YouTube, of the shape "a brand and a role" — a word in the middle of two names. The minimum coverage is hers to lower for a sweep, and what that sweep raises stays until she decides it.
- **[New pairs are less clean than the decided ones suggest]** → on decided pairs about nine in ten hold; of the first run's 10 Telegram cards, 3 are families by hand. A pair that is not is refused once and never proposed again, as any rejected pair.
- **[A second channel of a brand appears with a role word and is not paired]** → the corroborated-group signal on YouTube where a description links the carriers; on Telegram nothing until the operator lowers the bar or confirms by hand.
- **[The bot's role reads more]** → three columns of evidence per table, reads alone; the writes stay where they are.
- **[Rollback]** → the revision down drops the columns and the grants; the rows the first run removed are stored again by the old rule's next run, none of them having been decided.

## Migration Plan

1. Tag a release; deploy to the test environment; the role runs the revision.
2. On the copy: `itgraph offer-families` run by hand from its CronJob — the hidden pairs go, the pairs the gate admits are raised — and `itgraph tg affiliates` with a lower minimum, whose pairs then stay on the list.
3. Production: the first run removes the 69 Telegram and 13 YouTube hidden pairs awaiting review, and raises what the gate admits and nothing proposed before: 10 cards on Telegram and none on YouTube at capture time.
4. Rollback: the previous tag, after `alembic downgrade` of the one revision.

## Not Covered By The Requirements

The proposal's list, and these made while designing:

- The module's name, `affiliation_tokens.py`.
- Telegram's inventory carries a username as the platform stores it, and the description signal normalizes it where it builds its lookup — the one place that needs the lowercase form.
- The three evidence columns' names and types, the check that ties them to the token, and the runs' column being nullable.
- A pair firing in both fields is recorded on the field with more shared tokens, then the higher coverage.
- The report's evidence column as spelled in Decision 7.
- The card's clauses as drafted, and «редкое» left out of the YouTube clause: the token is within the cap, and the word described a weight it no longer has.

Made while applying, for the operator to confirm or veto:

- Where the shared count and the coverage of two fields tie alike, the username's field is recorded — the handle's on YouTube: a pair fires in both and nothing tells them apart.
- A token read from a handle is said on a YouTube card as «в хэндлах …»; the drafts above say «в юзернеймах», which no YouTube channel has.
- A pair measured before this change keeps the report's old form, `token:x/2`, and its card names the field the old signal read — the usernames on Telegram, the titles on YouTube.
- The words shared are declined with their count — «два общих слова», «5 общих слов» — and a share is never more than the whole: a letter that lowercases to two characters cannot put a coverage past 1, which the check refuses.
- Both "A fused username is one token" and "A fused handle is one token" read `fakenotes` against `FakeNotes`: `fake_notes` against `FakeNotes` shares `fake` and `notes`, two tokens, by the camel-case rule above.
