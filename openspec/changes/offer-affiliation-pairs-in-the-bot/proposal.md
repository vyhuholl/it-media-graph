# Proposal

## Why

A potentially affiliated pair is seen only when the operator runs `itgraph tg affiliates` or `itgraph yt affiliates` by hand: no scheduled job runs either, so a pair can sit for days before anyone is asked about it, and the answer is then typed in a terminal. The operator wants each new pair with a seed on a side told at once and decided at once, in the bot, so that no pair waits in "family or not" — and a candidate that joins a family by that decision marked in the same breath.

## What Changes

- **Detection runs unattended.** A new platform-agnostic command, `itgraph offer-families`, runs both platforms' detection on their documented defaults every 15 minutes and prints counts only. The hand commands keep their parameters and their report; a hand run's new pairs are offered the same way.
- **A pair is offered once.** A pair that awaits review, has a seed on a side and was never offered is raised for the bot: one card per pair, «🌳 Возможно, семья: @a и @b», with one line in words on why the signals proposed it, to the platform's place in the chat, with «✅ Да» and «❌ Нет». No ceiling on a day; outside quiet hours; neither counted against the alert cap nor held for a digest.
- **An unresolved channel is resolved first.** On Telegram the poll loop resolves it at its turn, ahead of the rising head and under the same gap and cap; on YouTube one `channels.list` call buys its payload. The card waits for that; a resolution that failed does not hold it, and it goes naming the channel by its id.
- **A press decides the pair.** «✅ Да» and «❌ Нет» record the decision at the press, and the card then says it and carries no button. `itgraph apply-reviews` writes it into the inventory within fifteen minutes, as `itgraph tg family` and `itgraph yt family` record it, unless the pair was decided some other way first.
- **A candidate is reviewed at once.** After «Да», a channel of the pair still a `candidate` gets a card of its own, a reply to the pair's, with the buttons of the rising cards: «🌱 В сиды», «🤔 Может быть», «🚫 Отклонить», the kinds, the reasons, «↩️ Назад», and on YouTube the languages where the rising cards ask for one. Its decision reaches the inventory as a rising card's does.
- **A card that lost its question says so.** A card already sent whose pair was decided some other way, or whose channels became one family through another pair, loses its buttons by a silent edit and gains a line saying which.
- **A withdrawn pair is offered again.**
- **A job, grants and a restore.** A CronJob `itgraph-offer-families` of its own; the bot's database role reads what a card shows and updates the two offer tables alone — it still writes no family and no review; a restored copy forgets the cards' message ids and open decisions; the role's e2e gains a block.

Not in scope: a card per group rather than per pair, a ceiling on a day, any change to the detector or its thresholds, the daily selection of the rising channels, and exporter series for the new cards (the rising offers have three each; they would change `collection-monitoring`).

## Capabilities

### New Capabilities

- `affiliation-offers`: how a pair with a seed reaches the operator in the bot — the unattended detection, raising a pair once, the card and its line of evidence, the resolution that comes first, the buttons that decide the pair as the family commands do, the review of a candidate in a confirmed pair, a card that lost its question, and how both decisions reach the inventory.

### Modified Capabilities

- `youtube-affiliation`: "The Report Is An Operator Command" gives way to a detection that also runs unattended and says counts only; logs keep naming ids alone.
- `telegram-rising-candidates`: the poll loop's turn at resolution also resolves a channel of a pair awaiting its card, still after every poll and walk and under the same gap and cap.
- `alert-delivery`: "The Bot Writes Only Delivery State And Offer Decisions" takes in an affiliation offer's delivery and the decisions recorded on it.
- `database-backups`: "A Restored Copy Clears Alert Message Ids And Open Decisions" takes in an affiliation card's message id and the decisions not yet applied on it.

## Impact

- **Schema** (Alembic): tables `tg_affiliation_offers` and `yt_affiliation_offers`; grants to `itgraph_bot` — `SELECT` on them and on the columns a card reads, `UPDATE` on their delivery and decision columns; a value of `yt_command` for the YouTube payload buy; `neutralise.sql` and `readback.sql`.
- **Code**: `cli.py` (the command), a `derive/` module for raising and applying, `db/` modules for the two tables, `tg/rising.py` (the turn's second queue), `bot/` (two cards, four button prefixes, the sweep), `db/tg_channels.py` and `db/yt_channels.py` (`withdraw` drops the offer).
- **Deploy**: a CronJob in `deploy/ansible/itgraph/vars/main.yml` holding the database's URL and, where a key is configured, the YouTube key; `deploy/runbook.md`.
- **Tests**: the role's grants, the two tables, the raising, the rendering, the handlers, the sweep, the apply pass, the loop's turn, the restore; an e2e block.
- **Operator**: after the release every pair awaiting review with a seed on a side is told once — both lists are empty today.

## Decisions Of The Operator (2026-12-08)

Detection every 15 minutes with counts in the log only; one card per pair; no ceiling on a day; the same quiet hours as the rising cards, and never a digest; the pair's decision recorded at the press and written by the detection job within fifteen minutes; the candidate's card a reply to the pair's, sent at the press whatever the hour, its decision kept and applied the same way, and only for a `candidate`; a YouTube pair to the Russian topic when a seed on a side is `ru`, otherwise to the English one; a hand run's new pairs offered like any other; a sent card that lost its question edited to say so; a pair offered again after `--withdraw`; the first run's whole backlog offered.

## Not Covered By The Requirements

Choices made while capturing, for the operator to confirm or veto:

- The command is `itgraph offer-families`, with `--source <tg|yt|all>` as the naming rule asks of a command that serves either platform; it runs alone in a CronJob of that name at `9-59/15 * * * *`, seven minutes after each derivation run, and not inside `itgraph-detect` — that job's pod holds no secret but the database's URL, and the YouTube buy needs the key.
- The tables are `tg_affiliation_offers` and `yt_affiliation_offers`; the candidate's review is kept on the pair's own row, since a shown pair holds at most one channel that is not a seed.
- A withdrawn pair is offered again by withdrawing its offer with the decision it answered: the row stays, marked withdrawn, and no longer counts as an offer; the card already in the chat stays as sent, and its buttons then answer that the decision was withdrawn.
- A card shows no link preview: two links a card, and a group arrives as many cards.
- A raised pair that lost its seed on both sides before its card went waits rather than closes, and is sent when a side is a seed again; a sent card in that state is left alone.
- The lines a card gains: «✅ Семья», «❌ Не семья», and for a card that lost its question «Уже в одной семье», «Семья — размечено не в боте», «Не семья — размечено не в боте».
- The YouTube payload buy is booked in the request journal under a command of its own, since the journal names the command that made a request.
- The cards go after the rising cards in a pass, strongest first; the family decisions are applied before the reviews of the candidates.
- The wording of the line of evidence, drafted in `design.md`.
