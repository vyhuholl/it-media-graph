# Design

## Context

See `proposal.md` for why. What shapes the how:

- **Detection is a pure pass over stored data** (`tg/affiliation/run.py`, `yt/affiliation/run.py`): it reads the inventory and the payloads, scores in memory and upserts `*_affiliation_candidates`, touching no decision column. It is run by hand only today, and its report prints usernames and titles — which is why `youtube-affiliation` forbids a scheduled job and why the unattended form cannot be that report.
- **A pair is "shown" when it is pending and a seed is on a side.** That predicate is stated once, in `_shown_pending` of `db/tg_channels.py` and `db/yt_channels.py`, and read by `--reject-all`. A pair whose channels are already in one family is never *proposed*, but its stored row stays `pending`.
- **The rising offers are the pattern** (`db/tg_offers.py`, `db/yt_offers.py`, `bot/tg_review.py`, `bot/yt_review.py`, `bot/app.py::_deliver_offers`): the detection job raises rows, the bot sends cards with buttons and records a decision on its own row, and `itgraph apply-reviews` — the `reviews` container of `itgraph-detect` — writes it into the inventory. The bot's database role may update only its offers' delivery and decision columns.
- **Resolution on Telegram belongs to the poll loop** (`tg/rising.py::resolve_rising_once`): it holds the session's lease, resolves the head of the rising ranking when no poll and no walk is due, at most once every `rising_resolve_gap_minutes` (20) and never past `resolution_cap` (10 in a rolling 24 hours, every command counted). `itgraph tg resolve` cannot run beside it.
- **A job's output is kept.** A CronJob prints counts or ids, never a name — the rule `itgraph tg offer` follows.
- **Measured on the working database (aggregates, 2026-12-08):** no pair ever had an unresolved side (Telegram 0 of 400, YouTube 0 of 824); 2 070 of 3 229 Telegram candidates have no identity, 2 045 of them never tried; 16% of the edges go to unresolved channels, so only the concentration signal can pair one. A `candidate` stood in 18 of 169 confirmed Telegram pairs and in 0 of 477 YouTube ones. 583 of 824 YouTube pairs carry the corroborated-token signal; the largest groups hold 5 channels on Telegram and 28 on YouTube.

## Goals / Non-Goals

**Goals:**

- A new pair with a seed is in the chat within one detection interval and one bot pass of appearing, named by channels the operator can open.
- The bot's token still cannot write a family or a review; every such write stays in the detection job, under the owner's role.
- A card never asks a question that no longer exists.
- No second copy of the rising review's buttons or of the family commands' logic.

**Non-Goals:**

- A card per group, a ceiling on a day, a daily selection: refused by the operator.
- Retiring a card's question while its pair is still open in another sense (a seed lost on both sides): left as it is.
- A link preview or a title under a pair's card beyond what the requirement names.

## Decisions

### 1. The unattended detection is a command of its own, in a CronJob of its own

`itgraph offer-families [--source <tg|yt|all>]` (default `all`) runs each platform's `run_detection` with `DEFAULT_THRESHOLDS`, `DEFAULT_WEIGHTS` and every edge kind, then raises the new pairs (Decision 2), and prints one line per platform: pairs proposed, pairs raised. It names nothing else. `--source` follows the naming rule for a command that serves either platform.

It runs as CronJob `itgraph-offer-families` at `9-59/15 * * * *`, seven minutes after `itgraph-detect`'s derivation (`2-59/15`), which refreshes the edges the concentration signal reads. It is not a fourth container of `itgraph-detect`: that job's pod holds no secret but the database's URL (`collection-deploy`, "The analysis jobs"), and the YouTube buy (Decision 3) needs the key. The job holds the database's URL and, where a key is configured, the YouTube key — `itgraph-yt-offer`'s shape, labels included.

*Alternative — a counts-only flag on the hand commands:* two commands to schedule, and a flag whose omission in a job would print names into kept logs. *Alternative — inside `itgraph-detect`:* refused by the secrets scenario above.

Each run records a row in `tg_affiliation_runs` and `yt_affiliation_runs`, as a hand run does: 96 rows a day of small width. Not worth a special case.

### 2. A pair's offer is a row of its own table, raised by the unattended detection

`tg_affiliation_offers` and `yt_affiliation_offers`, one row per pair ever raised:

| Group | Columns |
| --- | --- |
| the pair | `id`, `channel_a`, `channel_b` (foreign keys to the platform's channels, `ON DELETE CASCADE`), `score` |
| the card | `raised_at`, `delivered_at`, `message_id`, `attempts`, `last_error`, `lost_at`, `withdrawn_at` |
| the pair's decision | `decision` (the platform's `affiliation_decision` type: confirmed, rejected), `decided_at`, `applied_at`, `applied` |
| the candidate's card | `review_channel_id`, `review_delivered_at`, `review_message_id`, `review_attempts`, `review_last_error` |
| its decision | `review_decision` (`channel_status`: seed, maybe, rejected), `review_kind`, `review_reject_reason`, `review_decided_at`, `review_applied_at`, `review_applied`; on YouTube also `review_language` |

Checks, failing closed as the rising offers' do: a decision is timestamped exactly when it is made (both decisions); `message_id` only on a sent card; `review_channel_id` is one of the pair's channels and only on a confirmed pair. A partial unique index on `(channel_a, channel_b) WHERE withdrawn_at IS NULL`: one live offer per pair.

**Raised** by one `INSERT … SELECT … ON CONFLICT DO NOTHING`: the shown-pending predicate `--reject-all` reads (made importable rather than copied), less the pairs whose channels are already in one family (the `*_channel_families` view, as `load_inventory` reads it), less the pairs with a live offer. Hidden pairs — no seed on a side — are not raised and need no mark: the same statement raises one the moment a side becomes a seed.

*Why not columns on the candidate row:* the bot would then hold `UPDATE` on the table whose `decision` column makes a family. A leaked token could confirm families in the hand-reviewed inventory. A table of its own makes the grant the boundary, as for rising offers.

*Why the candidate's review lives on the pair's row:* a shown pair holds at most one channel that is not a seed, so there is one review at most per pair, and the review exists only because the pair was confirmed. A rising offer row would do the same job only by breaking two of that table's rules (a day's selection; a channel offered once).

### 3. The card waits for a channel's identity by a predicate, not by a state column

A Telegram card is due when its row is raised, unsent, and neither channel has `resolved_at IS NULL AND resolve_attempts = 0` — the resolution queue's own predicate (`channels_awaiting_resolution`). A channel that was tried and failed makes the card due, named by its id. No column says "waiting": the inventory already does, and a second record could disagree with it. On YouTube nothing waits: the buy runs with the raising, and a channel still without a payload when the card is drawn is linked by its id.

**The poll loop's turn** (`resolve_rising_once`): after `_may_resolve` — the gap, the cap and every recorded wait, unchanged — it asks first for a channel of a live, unsent offer with that predicate, the strongest pair first, and resolves it by id with `resolve_channel` as it resolves the rising head; with none, the head as before. One resolution a turn, as now. The loop's log names the channel by its id.

**The YouTube buy**: the payload-less channels of the pairs a run raised, through `yt/channels.py::by_ids` — fifty to a call — under a new `YtCommand` value `offer-families` in the general pool, since the journal names the command that made a request. No key, a refusal or a spent pool loses only the titles; the pairs are raised as ever.

### 4. The bot's pass: claim, check, send, mark — then the sweep

`_deliver_family_cards` runs after the rising cards in `deliver_once`, for one destination. Telegram's cards go to Telegram's destination. A YouTube card goes to the Russian topic when a seed on a side has `lang = ru` and to the English one otherwise, so each topic claims its own — as the YouTube rising cards do by payload language, here by the operator's own label, since a pair always has a seed.

Claimed: raised, unsent, due (Decision 3), in order of score then pair, with no bound — there is no ceiling. For each, read again at the send: a pair that no longer awaits review, or whose channels are already in one family, is closed as sent without a message; a pair with no seed on a side is left for later. The rest go with «✅ Да» and «❌ Нет» and no link preview.

Then `_close_family_cards`: sent cards with no decision and no `lost_at` whose pair was decided some other way or became one family. Each is drawn again as it would be drawn now, the line is put under it — «Уже в одной семье», «Семья — размечено не в боте» or «Не семья — размечено не в боте» — and one edit sets that text and no keyboard; whatever the hour, as the top-comments button's edit is. `Edit.GONE` (the message deleted by hand) marks it as well, so it is not asked for again.

*Why drawn again:* the Bot API gives a bot no way to read back a message's text without a press on it. The evidence line may read slightly differently from the card as sent — a later run refreshed the numbers — under a line that says the question is closed.

### 5. A press is recorded on the row, shown on the card, and written into the inventory by the detection job

Button data: `tf:<id>:yes|no` and `yf:<id>:yes|no` for a pair; `tr:<id>:…` and `yr:<id>:…` for the candidate's card, with the rising review's grammar after the id. Four prefixes beside `rv:`, `yv:`, `tg:` and `yt:`, each with its own handler; who pressed is never read, as in every handler.

«Да» or «Нет» is one `UPDATE … WHERE decision IS NULL AND delivered_at IS NOT NULL … RETURNING`, so of two presses one lands; the card then gains «✅ Семья» or «❌ Не семья» and loses its buttons through `_show_decision`, as a rising card does. A press on a decided card answers «уже размечено»; on a withdrawn one, that the decision was withdrawn.

`itgraph apply-reviews` gains a step before the reviews, each platform's: every decided pair not yet applied, oldest first, a transaction each. The candidate row is taken `FOR UPDATE`; if it still awaits review, `confirm_affiliation` or `reject_affiliation` records the decision as the commands do; otherwise nothing is written. Either way `applied_at` and `applied` are set, once.

*Alternative — the bot writes the family at the press:* immediate, but it hands the bot's role the write that makes a family. Rejected for the reason the rising decisions wait.

### 6. The candidate's card goes at the press, and its decision travels the rising card's road

When «Да» lands and one of the pair's channels is a `candidate`, the handler sets `review_channel_id` and sends the card at once, as a reply to the pair's message (`Message.reply`, which keeps the topic), whatever the hour — the operator's own act, as a press on the top-comments button is. A send that fails counts an attempt; the pass sends it later, closing it unsent if the channel was reviewed some other way meanwhile.

Its text: «🌱 Канал из новой семьи», the channel linked by its username (Telegram) or by its title (YouTube) and by its id where it has neither, and the seed it is now a family with. Its buttons are the rising review's — `bot/tg_review.py`'s and `bot/yt_review.py`'s labels, second steps and decision mapping, built for the family row's id under the review prefix, not a second copy. On YouTube the kind press opens the languages where the offer's rising card would: where the payload's `defaultLanguage` is neither `en` nor `ru`.

The decision is recorded on the pair's row, applied by `itgraph apply-reviews` after the pairs' decisions, under the channel's row lock through `mark_channel`, only while the channel is still a candidate or a maybe — `apply_decision`'s rule for a rising offer, shared rather than restated.

### 7. A withdrawn pair withdraws its offer

`withdraw_affiliation` (both platforms) also sets `withdrawn_at` on the pair's live offer. The row stays — a record, never deleted — and no longer counts as an offer, so the next unattended run raises the pair again and a new card follows. The earlier card stays as sent.

### 8. Grants, the restore, the job

- **Grants.** `itgraph_bot`: `SELECT` on the two tables; `UPDATE` on the card's and the candidate card's delivery columns, `lost_at`, `review_channel_id`, and both decisions' columns — the rising offers' list, twice. To draw and check a card it also reads: the candidates' pair, score, evidence and decision; the channels' username, title, status, `resolved_at` and `resolve_attempts`; on YouTube `lang` and the channel payloads. Each column-listed, and a role test runs the statements as the bot — a list that missed a column passes every test that runs as the owner.
- **The restore.** `neutralise.sql`: an undelivered card of either kind is closed; a recorded message id of either is cleared; a decision of either not yet applied is closed unapplied. `readback.sql`: one check per statement; their tests remove each statement in turn.
- **The revision** creates the two tables with their checks and index, the grants, and `yt_command`'s new value (an `autocommit_block`, as `two_tracks_a_video` adds its values — nothing in the revision uses it).

## The Cards

Drafts on synthetic channels; the operator corrects the words.

A pair's card — the heading, then one sentence naming each signal that fired and what it measured, joined by semicolons:

```
🌳 Возможно, семья: @fake_podcast и @fake_notes
В описании @fake_podcast есть ссылка на @fake_notes, и наоборот.
```

```
🌳 Возможно, семья: @fake_a и @fake_b
@fake_a делает 62% своих репостов из @fake_b; репостят друг в друга: 13 и 7 раз.
```

| Signal | The clause |
| --- | --- |
| description, one way | «в описании @a есть ссылка на @b» |
| description, both ways | «в описаниях ссылаются друг на друга» |
| shared username token | «в юзернеймах общее слово „token“ — оно ещё у N каналов» |
| named handle | «@token подписан в описании одного из них; это слово носят N каналов» |
| concentration | «@a делает P% своих репостов из @b» |
| mutual density | «репостят друг в друга: A и B раз» |
| YouTube reference | «в описании A есть ссылка на B» |
| YouTube title token | «в названиях общее редкое слово „token“ — оно ещё у N каналов» |
| YouTube corroborated token | «в названиях слово „token“ (N каналов), и один из них ссылается в описании на другого — похоже на организацию или франшизу» |

The candidate's card:

```
🌱 Канал из новой семьи
@fake_candidate — «Fake Channel»
Теперь в одной семье с @fake_seed. Разметить?
```

## Risks / Trade-offs

- **[A group arrives as many cards, with no ceiling to space them]** → by the operator's decision. After the first «Да» the unsent pairs of the group close as sent and the sent ones lose their buttons (Decision 4); a press on a card whose channels are already one family records a confirmation and changes nothing.
- **[A burst meets Telegram's own limit on messages to a chat]** → a refusal counts an attempt on its card and ends that pass's try, as for rising cards; the next pass goes on. Nothing is lost. Not exercised above a few cards in one pass — the e2e block sends three.
- **[A hand run with wide thresholds raises a flood]** → the operator's decision: a hand run's pairs are offered like any other. `--reject-all` closes the unsent ones on the next pass and retires the sent ones' buttons.
- **[The loop spends its capped resolutions on pairs before rising heads]** → the same gap and cap hold; 53 resolutions in the last 30 days against 300 allowed. A pair's channel waits for the cap when it is spent, as a rising head does.
- **[A card drawn again at the sweep differs from the card as sent]** → under a line saying the question is closed; accepted.
- **[The bot's role reads more]** → reads alone: the candidates' decision, the channels' identity columns. The writes stay on the two tables.
- **[Rollback]** → the revision down drops the two tables and the grants; `yt_command`'s value stays (Postgres cannot drop one) and harms nothing. Cards already in the chat keep their buttons, which then answer that there is no such offer.

## Migration Plan

1. Tag a release; deploy to the test environment; the role renders the new CronJob and the migration creates the tables.
2. On the copy: one run by hand (`kubectl create job --from=cronjob/itgraph-offer-families`), one pair raised by the e2e block, «Да» pressed, the review card, `apply-reviews` — the e2e does this.
3. Production: at the first run every pair awaiting review with a seed on a side is raised — none today, both lists having been labelled by hand — and from then on a pair is told within about fifteen minutes of appearing.
4. Rollback: the previous tag, after `alembic downgrade` of the one revision.

## Not Covered By The Requirements

The choices of the proposal's list, and these made while designing:

- The job's minute (`9-59/15`), chosen after the derivation run.
- The card's columns as grouped above, and the partial unique index in place of a plain unique one.
- The review card's heading and lines as drafted; the card's clauses as drafted.
- The order of the passes and of the apply steps.
- The log lines name the offer's id and the platform, as the rising offers' do.
