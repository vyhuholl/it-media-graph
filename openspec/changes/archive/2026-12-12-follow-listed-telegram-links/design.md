# Design

## Context

See `proposal.md` for why. What shapes the how — read on 2026-12-11 unless dated:

- **How a username becomes a channel today.** A name mentioned in a post and held by no channel is a row of `tg_pending_mentions`, keyed lowercased, with its first-seen time, its attempts and its last error; who mentioned it is in `tg_pending_mention_sources`, a pair set of the username and a Telegram channel id with the publication times. The derivation writes both (`derive/tg_edges.py::derive_graph`, additive unless `--rebuild`, which empties the three derived tables), the pending row `ON CONFLICT DO NOTHING`, so a row keeps its attempts. It runs in the detection job's first container every fifteen minutes, in a pod that reaches the database alone and holds no Telegram credential.
- **In what order names are resolved.** `pending_mentions_to_resolve` orders by how many channels mention a name, then by its first-seen time; it leaves out a name whose channel exists, and one that failed unless `--retry-failed`. Every name costs one public lookup. On 2026-12-11 the queue held 8 233 names, the oldest from 2026-07-26, 6 592 of them mentioned by one channel.
- **Who resolves.** `itgraph tg resolve` by hand, with the session. And the poll loop's turn (`tg/rising.py::resolve_rising_once`): a pair's channel that has no identity yet goes first — its card is waiting — then the head of the rising ranking; one request a turn, twenty minutes apart (`rising_resolve_gap_minutes`), at most ten in 24 hours (`resolution_cap`, every command counted), journaled and named nothing in the log.
- **What a resolution writes.** `resolve_pending` asks Telegram for the name; `channel_identity` says `None` of a user or a bot, and the name is then marked not a channel and asked for no more. A channel or a chat is created by `create_resolved_channel` — a `candidate`, its identity stored — under `DiscoverySource.MENTION`.
- **The link signal.** `affiliation/signals.py::description_links` reads a YouTube description with `extract_text_links` and resolves a username through `tg_by_username`, lowercased, an id through `tg_channels`: one way `0.5`, both ways `1.0`, one `LinkSignal` a pair with its direction. The inventory is loaded in `db/affiliation.py`; `affiliation/detect.py` stores the direction in `affiliation_candidates.description_direction`. The card words it in `bot/family.py`: «в описании YouTube-канала есть ссылка на …».
- **A pair names its Telegram side by its id.** The requirement "A Pair May Name A Channel The Inventory Does Not Hold" lets the YouTube side alone be outside the inventory. A Telegram channel the inventory lacks cannot be a pair's side until it has a record.
- **What a card decides.** "A Candidate Of A Confirmed Pair Is Reviewed At Once": a pair with a candidate on one side and a seed on the other is one card, and «Да» decides both. Detection and offers run every fifteen minutes.
- **The reader.** Due are the channels with no reading, seeds first and by id among each; a failure ends the run, stores nothing and leaves the channel due. It runs by hand from the console's `subtitles` variant, which holds no Telegram credential.
- **The role.** `__itgraph_cronjobs` is the jobs that always run, the YouTube ones where a key is configured, and the walk's. The subtitles' job reaches the database and the second proxy alone, with no API key. The quiesce and the resume read the namespace's CronJobs, so one more is suspended and put back with the rest, named nowhere; `tests/test_deploy_role.py` holds each job's schedule and deadlines to a table.

## Goals / Non-Goals

**Goals:**

- A link a YouTube channel of the inventory wrote, to a Telegram channel or chat the inventory lacks, ends as a candidate and a card, with nobody in the loop before the card.
- A listed link to a channel the inventory holds proposes the pair, as a description's does.
- New YouTube channels are read without a person remembering to.

**Non-Goals:**

- A channel read a second time.
- A Telegram channel proposed as a pair's side with no record of it.
- Following an invite link or a bare id.
- Changing the cap, the gap or the order of the mentioned names.

## Decisions

### 1. Two places, read one way, by the rule the description signal already has

The derivation reads two places of a YouTube channel: the links its stored reading lists, the address as the page gave it, and the `t.me` links of its stored description. Each is read by `parse_tme_link`, as the description signal reads one — a username, or `t.me/c/<id>`; an invite and a service path refused. Only a username is followed: it is what the pending queue is keyed by. The YouTube channels read are those with status `seed` or `candidate`, as the Telegram derivation reads its own channels in scope.

*Why the status:* a candidate is a row in a hand-reviewed inventory, and a channel out of scope should add nothing to what is reviewed. *Why not a bare id:* none was seen in eleven links, and an id the inventory does not hold needs the by-id path, which works on rows the inventory already has. It is counted and dropped, as the description signal drops one.

### 2. The derivation parks the name; the reader stores the page alone

At the end of `derive_graph`: the pending rows, `ON CONFLICT DO NOTHING` as mentions are, and a row of a new table for each pair — `tg_pending_link_sources`, `username` a foreign key to `tg_pending_mentions` with `ON DELETE CASCADE` and `yt_channel_id`, the two a primary key. A pair set, for the idempotence the mention sources are one: a second run over unchanged data writes nothing. `truncate_derived` names the new table, so a rebuild derives it again from the readings and the descriptions. The derivation's line counts how many names the links newly parked.

*Why not the reader:* it runs where no Telegram credential is held, and it stores what a page said. What a link names is derived from that, and every derivation is re-runnable from the raw layer. *Why not `tg_pending_mention_sources`:* its `channel_id` is a Telegram channel, which the rising ranking joins on to count families. A YouTube channel is not one, and a linked name has no Telegram evidence.

### 3. Ahead of the queue, wherever a name is taken

`pending_mentions_to_resolve` orders first the names that have a link source, the earliest parked among them, then by mentions as now. The loop's turn resolves a linked name before the rising head and after a pair's channel, one a turn, under the same gap and the same cap, with its name kept out of the log — the loop's log is kept, and a name may be a person's.

*Why ahead:* a link is a channel of the inventory saying where to look. A name mentioned by one channel is a guess, and 6 592 of those are ahead of a linked one today. *What it costs:* at ten a day the names of the readings stored on 2026-12-11 and of the rest, once read, take about ten days, during which the loop's ten go to them and the rising head waits. `itgraph tg resolve --limit N` by hand takes them first, in one sitting.

### 4. The candidate's source is the link's

`resolve_pending` asks whether the name has a link source, and creates the record under `DiscoverySource.YOUTUBE_LINK`, `youtube_link`, or under `MENTION` where it has none. A name both mentioned and linked is created under the link's. The value is added to `tg_discovery_source` in an autocommit block, as the subtitle kinds were to theirs.

*Why a value of its own:* `DiscoverySource` holds what an import path produces, and this is one; a reader of the inventory can tell a channel a YouTube channel linked to from one a post mentioned.

### 5. The signal reads the listed links as it reads a description's

`description_links` takes each YouTube channel's listed links beside its description: the references of both are one set of targets, of the same strength — one way `0.5`, both ways `1.0` — and one signal a pair. The inventory loads them from `yt_raw_channel_links`. Every channel with a reading counts, as every channel with a description counts today; a card still goes only to a pair with a seed.

The evidence stores where the YouTube channel's link was: a nullable column `affiliation_candidates.youtube_link_place`, an enum of `description`, `listed` and `both`, null where the YouTube channel names the Telegram one nowhere; `description_direction` stays as it is. The bot's grant on the table is column-listed, so the revision grants the column.

*Why the same strength:* a link in the list is the channel saying where it is, in the place YouTube made for it. Nothing measured says it surer than the same link in a description. *Why the column:* the card says «в описании», and for a listed link that would be false.

### 6. What the card says

The clause of the link signal by `description_direction` and `youtube_link_place`, `{X}` the Telegram channel linked. The words are the operator's to review.

| Direction | Place | Clause |
| --- | --- | --- |
| YouTube to Telegram | `description` | «в описании YouTube-канала есть ссылка на {X}» — as now |
| YouTube to Telegram | `listed` | «в ссылках YouTube-канала есть {X}» |
| YouTube to Telegram | `both` | «в описании и в ссылках YouTube-канала есть ссылка на {X}» |
| Both | `description` | «в описаниях ссылаются друг на друга» — as now |
| Both | `listed` | «{X} ссылается на YouTube-канал в описании, а тот указывает {X} в своих ссылках» |
| Both | `both` | «в описаниях ссылаются друг на друга, и в ссылках YouTube-канала есть {X}» |
| Telegram to YouTube | null | «в описании {X} есть ссылка на YouTube-канал» — as now |

### 7. The reader runs daily, bounded

A CronJob `itgraph-yt-channel-links`, among the YouTube jobs of the role, so only where a key is configured: `itgraph yt channel-links --limit N`, with `N` the input `itgraph_yt_channel_links_limit`, 50 by default, on `itgraph_yt_channel_links_schedule`, `20 3 * * *` by default — a minute and an hour no other job takes. It reaches the database and the subtitles' proxy alone, with the labels and the environment of the subtitles' job and no API key; no retry; thirty minutes to end a stuck run, since fifty pages at six seconds are five; twenty-three hours to start, as the day's other jobs, so a run missed while the host was off overnight starts when it is back, the same day. (Designed first as half an hour, which would meet a short outage alone.)

*Why fifty a day:* sixteen YouTube channels arrived in the first eleven days of December. Fifty reads a day's arrivals and a backlog of the schedule's own in a sitting; the whole stock is read by hand first, under a limit a person sets. *Why a job of its own and not a turn in the subtitles pass:* a page of an unseen shape would fail the subtitles pass every hour and its "not completing" alert with it. The two readers share the exit, the engine, the budget and the halt, not a run.

### 8. A page that fails three runs in a row is shelved

A failure is counted for the channel it names, in `yt_channel_link_failures` — `channel_id`, a foreign key to `yt_channels` with `ON DELETE CASCADE`, `attempts`, `last_attempt_at`, `last_error` — written in a transaction of its own before the run ends. A channel with three attempts is shelved: not due; counted in every run's line as `shelved N`; said by the print by id, with the error. Un-shelving is an owner's statement deleting the row, as a wrong reading is dropped. A refusal and a halt are not failures: one is YouTube's answer and is recorded as it, the other ends collection on the exit.

*Why:* the channels due are read seeds first and by id, so the one that failed today is the first due tomorrow; without a shelf one page of a shape not yet seen ends every run for good. *Why three:* a day's transient failure passes, and a shape that stays fails three Jobs, which is what makes a person look. *Why a table and not a third state of the reading:* a reading is what YouTube said. A failure is what the reader could not read, and neither `links` nor `refused` is its place.

### 9. What the documents say

`AGENTS.md`'s paragraph on the exit: the pass hourly, the reader daily and by hand, one budget, one halt. `src/itgraph/README.md`: the schedule under "Channel links", and the derivation's parking of the names under the Telegram derive. `deploy/runbook.md`: the job, its two inputs, and the pace of the first names.

## Risks / Trade-offs

- **[The cap makes the first names slow]** → ten a day, ahead of the rest; or one `itgraph tg resolve` by hand, which takes them first. The runbook says both.
- **[A linked name is a person's or a bot's]** → refused by `channel_identity`, the answer stored nowhere. The username itself stays in the reading YouTube published, as a description's link stays in its description.
- **[A YouTube channel lists a channel and its chat]** → two candidates and two cards; confirming both puts the chat in the family, as a description's two links do today.
- **[A page of an unseen shape]** → three failed Jobs, then shelved and counted in every line until a person looks.
- **[The list moves on the page]** → as in the first change: a reading of no links, for good.
- **[The schedule reaches the rejected channels last]** → their links park nothing and are offered never.
- **[A listed link to a chat proposes the chat]** → as a description's link does; no new rule.

## Migration Plan

0. `read-channel-links-from-the-site` is archived, on 2026-12-11: this change modifies the spec that its delta becomes.
1. Deploy to the test environment first. There the job is not scheduled, since no key is configured; the derivation parks nothing, since no reading is stored; the e2e's check of the reader says that nothing schedules it there.
2. In production, after the deploy: the derivation parks the names of the readings stored within fifteen minutes. The loop then resolves ten a day; or once, by hand: `scripts/on-host.sh --loop stop`, `scripts/on-host.sh --session tg resolve --limit N`, `scripts/on-host.sh --loop start`, which takes the linked names first. A card follows each resolution within fifteen minutes. Where the stock was not read by hand, the job reads fifty a day.
3. Check on the host: the CronJob `itgraph-yt-channel-links` exists with its schedule, and its first Job ran, its line saying how many channels it read.
4. Rollback: the previous tag. The two tables, the value and the column can stay; a channel recorded under `youtube_link` cannot — a release from before cannot read the row — and is put under `mention` first, by the statement the runbook gives.

## The Operator's Decisions

Taken on 2026-12-11, after the first 53 channels were read:

1. **A link to a Telegram channel or chat the inventory lacks makes a candidate at once.** Followed as far as the card: the name resolved, the record created, the pair proposed.
2. **The reader runs daily, beside the command by hand.**
3. **A link in a description takes the same route as a listed one.**
4. **A channel is read once.** «Вряд ли набор ссылок часто меняется.»
5. **The first names are resolved by hand, once.** «Имена из ссылок тогда зарезолвлю один раз руками.» — the loop's ten a day is not waited for.
6. **The two readers may run at once.** (2026-12-12, on the report that the pass — hourly at :07, for up to 55 minutes — and the reader, at 03:20, share the exit with nothing holding their runs apart.) «Темп через один выход — переформулируй тогда» — each keeps the pace of one request at a time on its own, no lock is added, and `AGENTS.md`'s paragraph on the exit says so.

## Not Covered By The Requirements

Made while designing; each is for the operator to confirm:

- Only links of YouTube channels with status `seed` or `candidate` park a name.
- A linked name goes ahead of the rising head and after a pair's channel.
- A listed link weighs as a description's: `0.5`, and `1.0` with the return link.
- Where the link was is stored as `affiliation_candidates.youtube_link_place`; the card's six clauses.
- The discovery source is `youtube_link`; a name both mentioned and linked is created under it.
- The job is `itgraph-yt-channel-links`; the inputs are `itgraph_yt_channel_links_schedule`, `20 3 * * *`, and `itgraph_yt_channel_links_limit`, 50; twenty-three hours to start, thirty minutes to run.
- Three failures shelve a channel; `shelved N` is in every line; un-shelving is an owner's statement.
- Invite links and bare ids are not followed.
- The derivation parks the names at the end of `derive_graph`, and its line counts how many the links newly parked.
- The signal reads the reading of every channel that has one, a rejected channel's too, as descriptions are read; a card still goes only to a pair with a seed.

Made while applying, on 2026-12-12; each is for the operator to confirm:

- **The job has twenty-three hours to start, not the half hour designed first.** The requirement's scenario says a run missed while the host was off starts when the host is back; half an hour meets a short outage alone, and the day's other jobs have twenty-three.
- **The report `affiliates --source cross` says where the link was**, as the card does: its link signal's column is `links:<direction>` for a listed link and `description+links:<direction>` for both, `description:<direction>` as before otherwise. The column said «description» of a listed link, which was false.
- **A run's `shelved` count is as the run ends:** the channel the run itself shelved is counted in its line.
- **The role refuses a limit under one** at the deploy, naming the input: its Job would fail so every night.
- **The reader's job is among the workloads "Egress Is Denied Unless Named" names**, on the subtitles job's labels.
- **The print by id says nothing of a channel with fewer than three failures:** it is due still, and its failures are in the Job's log.
