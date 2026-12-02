# Design

## Context

See proposal.md — Why. What the check of 2026-12-02 and the two probes of the same day established, and this design builds on:

- **A dubbed video's listing.** The engine keys its generated tracks by language in the order of YouTube's translation languages — alphabetical — and YouTube lists a dub's caption track before the original's. On an English video with twenty dubs the first key of the video's own was `ar`; under `en` the first 140 entries were translations made *from* the Arabic track, and the original's own seven came last. The pass read the first entry of a key and nothing else, so it kept `ar` and dropped `en` as a translation. Every dubbed language has an `-orig` twin, so `-orig` marks nothing.
- **Two marks of the original.** The engine gives the formats of the original audio's language the highest language preference (10; 5 for the default audio), read from YouTube's own "original" in an audio track's name; and the original's track address carries YouTube's mark of it (`variant=gemini`), where a dub's carries another (`timing-optimized`).
- **The chat replay.** For a video with a live chat the engine puts a `live_chat` entry under `subtitles`, whose address is the watch page's own. It is added whenever the page's data holds a live chat, for a past stream as for a live one.
- **What is stored wrong.** 1,448 generated tracks that speak neither English nor Russian: 1,306 Arabic, 114 Bengali, 28 in other languages; 1,413 to 1,419 on English channels, 19 on Russian, 16 on channels of another language. Nearly all of the videos lie inside the horizon. Seed channels by the reviewer's language: 652 English, 185 Russian, 57 other.
- **What a run costs.** Two requests a video for the listing and one for the track; a run of 150 takes about 35 minutes. The engine's version is pinned; the source read is that of the pinned one.

## Goals / Non-Goals

**Goals:**

- The track kept is in the video's own language, on a dubbed video as on any other.
- A former live stream with no captions is recorded as having none, at the cost of its listing.
- A run reads what the day has left, and a new video is read at its first age while the backfill runs.
- A changed route or page stops the pass on refusals, and a channel's own members-only videos do not.
- What was kept wrong is read again, and nothing else is.

**Non-Goals:**

- Storing more than one track, or a translation.
- A way to make one video due again by hand.
- A series or a rule per cause of a halt.
- Reading the short videos' yield; the watch page.

## Decisions

### Decision 1: Which generated track is the video's own

**Within a language, the first entry of the video's own.** A language's entries are read in order and the first without `tlang` is its track; a language whose entries are all translations is no track. The `-orig` listings are still left out.

**Across languages, in this order:**

1. Generated tracks in one language — the common case — name the video's, as before.
2. Where there are several: the original audio's language, as the engine names it from the video's formats — the languages of preference 10, and where no format has it, of 5 — matched on the primary subtag (`en-US` is `en`).
3. Where the formats name none of the languages: the first generated track that carries YouTube's mark of the original's.
4. Where nothing does: the channel's language, as Decision 2 says.

A track by hand in the language chosen wins over the generated one, and a track that needs a token is passed over, as before.

**Why not the alternatives.** The `-orig` label: every dub has one. YouTube's order of caption tracks: it lists a dub first. The channel's language alone: it is a reviewer's judgement of a channel, and a channel may speak two languages; it is kept for where nothing else names the video's, which is the operator's rule.

**Why the formats before the mark.** The formats' preference is the engine's reading of YouTube's own word "original" on an audio track; the mark is a value of an address that was read off one listing. Either is checked against every language the tracks come in, so a mark that names nothing falls through rather than guesses.

### Decision 2: The channel's language where nothing else names the video's

The operator's rule. `YtChannel.lang` — the reviewer's — is read with the due list, and the first track in that language is taken, by hand or generated, where the language is English or Russian. Where it is another, or no track is in it, `choose` raises a failure naming the languages it found: the run ends failed, the video is counted as having failed and stays due, so it is read after every one that has not failed. A channel with no language is treated as any other than English and Russian.

**Why "by hand or generated".** The operator's words were "лучше неидеальные субтитры, чем никакие": a track by hand in the channel's language is the best there is, and the rule that a track by hand wins needs no exception here.

### Decision 3: The chat replay is left out

`tracks_of` leaves out `subtitles["live_chat"]` — the engine's own name for it. A former stream with no caption track then has no track, is recorded as having none, and costs two requests. The guard on an answer that declares entities stays: it is what kept an HTML page from being parsed as a track.

### Decision 4: The ceiling counts a video once

`_day_spent` compares what the day has left *now* with what the run has read — and the day's count already holds the run's reads. It adds them back: the run stops when what the day had, less this run's reads, is gone. The allowance is still read afresh before each video, so a run may read on as videos older than 24 hours leave the window, up to the list it took at its start.

**Why not freeze the allowance at the start.** Under the ceiling of 500 a run that began as the window moved read on lawfully; a frozen allowance would stop it early for no reason.

### Decision 5: Inside the horizon before the backfill

The due list gains a first key: a video the poll loop still tracks — its moment no older than `youtube_watch_horizon_days` — before any past it, wherever the backfill is on. The other keys follow: never failed before failed, longest first, newest first. With the backfill off every due video is inside the horizon, and the order is as it was.

**Why not two lists.** One list is what the spec says, and the ceiling and the budget are counted against one.

### Decision 6: Refusals halt when three channels are behind them

The pass keeps the videos refused in a row. After each it counts the channels among them; at three the run ends **halted** — the state a bot check leaves — with an error naming the three ids. The three stay recorded as unplayable, with YouTube's reason, as any refused video is. No later run makes a request until `itgraph yt subtitles --resume`, which resumes a halt whatever caused it. The reading is not taken back any more.

**Why a halt and not a failed run.** A failed run left the three first in the queue, and each later run failed on them the same way. To record them and go on would, on a route that had really changed, mark three videos unplayable every hour and ask six times an hour against a closed door. A halt asks nothing after the first six requests and is said by the existing rule in five minutes.

**Why channels and not a higher threshold.** What YouTube refuses whatever the channel is the route or the page; what it refuses by content clusters by channel — two members-only streams of one channel came in a row on 2026-11-29. A channel with ten members-only episodes of one length would trip a threshold of ten as it trips three.

**Why the three stay recorded.** Taken back, they would be first again after a resume, refused again, and halt the pass again: one false halt would ask for a resume an hour. Recorded, the pass moves on; the error names them, and the readings keep YouTube's reason, so a person can tell a changed route from three members-only videos.

**Alternatives left.** Two stops in a row before a halt: more state for one saved resume. A threshold of ten: above.

### Decision 7: A revision reads again what was kept wrong

One Alembic revision deletes every `yt_raw_subtitles` row that is generated and not in English or Russian, and with each the `yt_subtitle_reads` row of its video. The video is then one never read: due at once where it is past its first age, read at stage one, and — old enough — that reading counts for both, as for any video. Its `last_attempt_at` goes with the row, so the re-reading is not held back by what the wrong reading cost. The revision is idempotent, changes no table, and its downgrade does nothing: what it deleted cannot be put back, and the pass reads it again.

**Why not a command by hand.** 1,448 invocations, or a filter written for one evening. **Why not read them again without deleting.** The videos are marked read, and a second reading replaces a generated track only with one by hand.

**By language, as the operator's rule says** — the primary subtag of it, so that a track stored as `en-US` stays. Tracks by hand stay: a track by hand was kept only where the generated track's language was its own, which a dub's never was. The 16 generated tracks on channels of another language are read again too; a few videos read once more costs nothing.

### Decision 8: One alert, its text naming both causes

The series and the rule's expression are unchanged. The text of `ItgraphSubtitlesHalted` in the server's repository is the operator's to change; tasks.md carries the wording:

> **Summary:** Субтитры it-media-graph остановлены
>
> **Description:** Последний прогон yt subtitles остановил бот-чек YouTube (429 или 403) либо три отказа подряд с трёх разных каналов, и с тех пор ничего не читается: расписание по-прежнему запускает прогоны, и каждый лишь записывает, что остановлен. Чем и когда — самая новая строка yt_subtitle_runs; причины отказов — в yt_subtitle_reads. Возобновляет только человек: scripts/on-host.sh --subtitles yt subtitles --resume. После бот-чека сперва стоит проверить состояние второго выхода и менять, если нужно, конфиг itgraph-proxy-youtube, а не коллекторского. itgraph_subtitles_daily_videos: 0 останавливает чтение без релиза.

### Decision 9: The documents

`src/itgraph/README.md` — the three paragraphs of "Subtitles: `yt subtitles`" that say which track is kept, in what order videos are read, and how the pass stops — and the row of the halted series. `deploy/runbook.md` — the halt paragraph and the backfill's step. AGENTS.md's invariant of the bot check gains one sentence for the refusals. The docstrings that say what `halted` means.

## Risks / Trade-offs

- [The two marks were read off one listing] → The first re-reading says whether they hold: the languages stored for the more than 1,400 videos of English channels. Where they do not, the channel's language answers for an English or Russian channel, and the rest fails visibly.
- [A former stream with no captions is recorded as having none] → It is what YouTube says; 5,632 former streams are in stock, and each costs two requests once.
- [A video nothing names ends its run] → Expected never; the video is read after those that never failed, and `--skip` is there for one that keeps failing.
- [A false halt on refusals costs a resume] → Three channels in a row, none readable between; one Lookout message and one command.
- [The revision deletes 1,448 tracks] → They are the wrong ones by the operator's rule; the upgrade takes its dump first, and the pass reads them again for about 1 GB.
- [`halted` means one thing more] → The rule's text says so; the run's error says which.

## Migration Plan

1. A release tag; the pin moved and deployed in the test environment, then in production, with the ceiling at 0 and the backfill off — the state of 2026-12-02. The revision runs at the upgrade, after the dump the upgrade takes first; nothing is read.
2. Through the tunnel: `yt_raw_subtitles` holds no generated track outside English and Russian, and the videos inside the horizon that were read again are due.
3. `scripts/on-host.sh --subtitles yt subtitles --limit 3`: the three first due, longest first, and `scripts/on-host.sh yt subtitles <id>` shows a track in the channel's language for each.
4. The ceiling to 3,000 and the backfill on, as the runbook's step 4 says.

**Rolling back** is the pin of the release before. What the revision deleted stays deleted: at the old release the pass would read those videos again as it read them the first time, so a rollback goes with the ceiling at 0.

## Not covered by the requirements

As proposal.md lists them, and:

- A failure on an unnamed original names the languages found and counts against the video like any failure.
- The error of a halt on refusals names the three videos' ids, and the reasons stay in the readings.
- The revision deletes the readings of its videos as well as their tracks, so that neither stage is marked.

## Open Questions

1. **Do the two marks hold on every video?** Read from the first re-reading: a language stored that the channel does not speak says no. Changes no requirement; a mark that fails leaves the channel's rule.
2. **A command to make a video due again by hand?** Not asked for. Three videos at most per halt are concerned; if the operator wants one, it is a small change of its own.
