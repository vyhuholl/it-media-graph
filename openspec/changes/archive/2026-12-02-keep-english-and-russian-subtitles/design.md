# Design

## Context

See proposal.md — Why and What Changes. What the sources established on 2026-12-02, and this design builds on:

- **How the engine lists tracks.** For every caption track YouTube names and every language in the page's list of translation languages, the engine adds an entry under that language: the track's address with `tlang=<language>`. The track's own language gets the track itself and an `-orig` twin. One entry per output format, seven, the track's own last. Entries for a track written by hand are built only when the engine is asked for them, and the pass does not ask (`_video.py`, 4253–4371, of the pinned version).
- **Two kinds of English for a video that does not speak it.** A: the captions of YouTube's English dub — a generated track of the video's own under `en`, no `tlang`, carrying a dub's mark; this is what the 328 stored tracks on Russian channels are. B: YouTube's translation of the video's own captions — what a viewer's auto-translate shows, the original's address with `tlang=en`. B has never been fetched: the operator chose no probe.
- **How the original is named**, as the repair settled it: by the audio tracks — the engine's preference 10, then 5 — by YouTube's mark on the track (`variant=gemini`), and where neither says, by the channel's language. It held on 288 of the 291 English-channel tracks read after the repair.
- **What is stored**, 2026-12-02 at half past seven: 1,643 videos with a track. 1,048 hold an English track and want no more. 595 lack one: 328 Russian-channel videos with an English track and no Russian, 232 with the Russian and no English, 35 with a track in a language that is neither. Of the 595, 45 will never be read again. The pass is running: the count grows by a few an hour now, and by about a quarter of what it reads once the backfill reaches the stock past the horizon.
- **A video older than 28 days is read once, and that reading counts for both.** Every video the backfill reads past the horizon is never read again: under the old rule a Russian one stays without English for good.
- **What a video costs**: two requests for the listing — the page and a player answer, 1.9 MB — and one for a track.

## Goals / Non-Goals

**Goals:**

- An English track for every video that has any caption track, and the Russian original beside it for a Russian video.
- Nothing in another language stored, and what is stored read again as little as possible.
- The pass's pace, ceilings and stops as they are.

**Non-Goals:**

- Embedding or searching subtitles: a change of its own.
- The original of a video in a third language.
- A Russian dub or a translation into Russian for a video that speaks English.
- More than two tracks a video, or two in one language.
- Changing what the engine is asked for.
- An outcome per track in the readings.

## Decisions

### Decision 1: Which tracks are kept

**English** — the first of these that YouTube names and that needs no token:

1. A track written by hand in English.
2. The video's own generated English track, where the original is English.
3. **A**, the English dub's own captions: a generated track in English that is no translation, where the original is not English.
4. **B**, the translation of the original's own track (Decision 2).

**Russian** — where the original is Russian: a track written by hand in Russian, else the generated one. Never otherwise.

The original is named as `choose` names it today — `_own_language`, then `_in_the_channel_s` — and where that raises a `Failure`, the run fails as it does now.

**Why not B over A.** The operator's choice: the dub's captions are a track YouTube made once, a translation one it makes at each request.

**Why B of the original alone.** A translation of a dub is a translation of a translation.

**Why the first that needs no token.** As today: the pass has no token to offer, and the next in the order is taken.

### Decision 2: A translation's address and its base

B's address is the original's own track's plain address with `tlang=en` added — what the engine builds for every generated track, and what the viewer's auto-translate asks for. The engine is asked for nothing more: no flag, and `translated_subs` stays skipped.

B is asked of the original's generated track where the video has one, and of its track written by hand only where it has none. The listing names the former's translation, under `en`; of a track by hand it says nothing.

**Why not take the address from the listing.** Under `en` the entries made from the dubs' tracks come first — 140 on the listing the repair read — and the original's own last; matching an entry to the original's address is more work than adding one parameter to an address the pass already holds.

**Why not ask the engine for the translations of tracks by hand.** The two switches that build them do more: one makes the engine write what it downloads, the other print a listing, and both act on every video the pass reads for the sake of the few that have a track by hand and no dub. The pass holds the engine to what a subtitle needs (AGENTS.md).

**Why the generated track first as the base.** Its translation is named by the listing, so the request has something to answer; a track by hand is translated only where nothing generated exists.

### Decision 3: An empty answer to a translation

`fetch_track` raises a `Failure` on an empty body. For a translation an empty body is YouTube's answer that it has none: nothing is stored for the English track, the reading is recorded like any other, and the run carries on. Every other answer — not XML, rooted at something else, another status — is what it is today. The pass asks for a translation through the same `fetch_track`, told that an empty answer is no track: the rule is read where the request is made and nowhere else.

The operator's decision.

**Why not a failure.** A video whose translation is answered with nothing would end run after run, for an answer that says nothing is wrong with the route. Whatever the cause — no translation, or a token the pass cannot offer — there is nothing to ask again.

### Decision 4: What a reading stores

A reading asks for every track the rule wants and the video lacks, and for a better kind where one is offered. The kinds in order: for English, written by hand, the original's generated, a dub's captions, a translation; for Russian, written by hand, generated. A track is stored where the video has none in that language, or where the one offered is of a better kind than the stored one; otherwise the stored track and its time stay as they were.

The reading record is unchanged: a video is `found` where a track of it is stored after the reading, `none` where none is. A track that is missing is asked for again at the second reading, as a video with none is today.

**Why no outcome per track.** The ages already bring the second reading, and after it a video is never read again whatever is missing. A column saying "English: none" would be read by nobody.

### Decision 5: Both tracks in one transaction, English first

The English track is asked for first and the Russian second, each after the gap; both are stored in one transaction with the reading. A failure or a halt on the second request leaves the video due with nothing stored, as a failure on the only track does today.

**Why not store each as it arrives.** One commit a video is the pass's shape, each committed before the next. What a failure on the second request costs is the page, asked for again at the re-read — and no halt came in production's first eight thousand requests.

### Decision 6: The schema

`yt_raw_subtitles` gains `lang` — an enum of two values, `en` and `ru`: the rule that nothing else is kept, in the table — and the key becomes `(video_id, lang)`. `language` stays as YouTube named the track (`en-US`, `en-j3PyPqV-e1s`). `kind` gains `dub` and `translation`. `yt_subtitle_reads` and `yt_subtitle_runs` are unchanged.

**Why `lang` beside `language`.** The key has to be the track's place in the rule, not YouTube's label: two labels share a primary subtag, and the upsert needs the row of the English track however YouTube spelled it.

**Why an enum.** Two values that are the rule itself; a third is never stored.

**Why four kinds and not a flag.** A row says what the track is — `manual`, `asr`, `dub`, `translation`. That a translation was made from a track by hand rather than a generated one is a distinction nobody reads.

### Decision 7: One revision, the kinds committed before they are written

One revision, `029cdddf15c6`, after `f9276034de5d`, in this order:

1. Adds `dub` and `translation` to `yt_subtitle_kind`, in an autocommit block.
2. Deletes every track whose language's primary subtag is neither English nor Russian, and the readings of those videos — the rule of `f9276034de5d`, once more.
3. Adds `lang`, filled from each row's primary subtag — English or Russian for every row that remains — and makes `(video_id, lang)` the key.
4. Marks as `dub` every English track recorded as generated on a video of a Russian channel (Decision 8).
5. Deletes the readings of every stored video that lacks a track the rule asks for: one without an English track; one of a Russian channel, or with a Russian track, without a Russian one. A video recorded as unplayable is left alone, so that a skip by hand stays. A video with no track is left alone too: nothing was had for it, and its second age asks again.

The revision changes no row where there is nothing to delete or mark.

**Why one revision, and not two.** `eccc180aac8e` adds its values in a revision of their own because Postgres will not let a value be used until the transaction that added it has committed, and Alembic wraps a revision in one. That holds only where the *next* revision is the one to use the value, in a deploy of its own: `upgrade head` runs every revision it lacks in one transaction here, and a second revision that writes `dub` in the same upgrade is refused — "unsafe use of new value "dub" of enum type yt_subtitle_kind … New enum values must be committed before they can be used", as a scratch database answered on 2026-12-02. The autocommit block commits the two `ADD VALUE`s before the rest runs. `IF NOT EXISTS` makes a re-run after a half-applied upgrade a no-op: the kinds are in, every row is as it was — the rest is one transaction still, rolled back whole.

**Why the readings go and not a flag.** With no reading row a video is one never read — due at once, first among those inside the horizon — and the pass fills what is missing and keeps what is stored. A column saying "incomplete" would need the due list to learn it, and a rule for when it clears.

**Why not wait for the second reading.** 550 of the 595 would get it within a month; but every video past the horizon is read once, and the backfill reaches that stock in about a day.

**The count is taken at the upgrade**, as the operator asked. At half past seven on 2026-12-02 it was 595: about 1.1 GB and two hours of the pass.

**The downgrade** deletes every Russian row of a video that has an English one, marks `dub` and `translation` as `asr` — what the old pass wrote for a generated track — drops `lang` and restores the key of one row a video. The kinds' values stay: Postgres has no `DROP VALUE`.

### Decision 8: The old pass's label on dub captions

The old pass recorded the English dub's captions as `asr`, the original's own kind: on a Russian video, a generated track in English could only be a dub's. The revision marks them `dub` — by inference, and only where the evidence is: a Russian channel and an English track recorded as generated. No video holds another track, the key having been one row a video. 327 on the evening of 2026-12-02.

Where the inference is wrong — a video that speaks English on a Russian channel, and the track is the original's own — the re-read finds the original English, and the better kind replaces the mislabelled row with the original's own.

**Why not leave them as `asr`.** A row that says "the original's" of a dub's captions is the defect the repair found, in the metadata this time; and the kind decides what a later reading replaces.

**Why not read them all again.** 327 small requests for a label the inference gets right on all but the few videos that speak English on a Russian channel — and those heal themselves.

### Decision 9: The documents

`src/itgraph/README.md`, "Subtitles: `yt subtitles`": the paragraph of which track is kept, the sentence of what the second reading does, and the paced paragraph's "no translation". AGENTS.md's invariant: "no second track" becomes the tracks kept. `deploy/runbook.md`, "Subtitles": what the pass reads, and this release's step. The retention spec's rows. The docstrings of `YtRawSubtitle`, `YtSubtitleKind`, the engine's module and the pass's.

## Risks / Trade-offs

- [A translation's answer was never seen] → The first run by hand after the deploy asks for one, and the Migration Plan's step 3 reads back what came. An empty answer ends nothing: it is recorded as no English. An answer that is not a track ends the run as failed, the video due and nothing marked; a 403 halts, as for any request.
- [A translation may be poor] → It is kept only where there is nothing better: no track by hand in English, no dub. For a Russian video the original is beside it. The operator judged it worth having without a probe.
- [YouTube makes a translation at each request] → What is stored is what it answered then, as the raw layer keeps everything; a later reading replaces it only with a better kind.
- [The revision makes 595 videos due, and more by the day of the release] → Nearly all are inside the horizon and are read first: about two hours of the pass at the count of the evening, before the backfill's stock.
- [The release before cannot write to the new table] → A rollback goes with the ceiling at 0, and the downgrade returns the table to one row a video.
- [The inference of Decision 8 is wrong on some videos] → Those are read again, and the better kind replaces the row.
- [A track by hand is not translated] → An empty answer is no English. For a video with no generated track and such a track by hand nothing is stored, as the rule says: nothing in another language is kept.

## Migration Plan

1. Before the release, through the tunnel: count the videos the revision will read again (tasks.md, 7.1), for the traffic estimate.
2. A release tag; the pin moved and deployed in the test environment first, then in production, with the ceiling at 0 for the deploy. The revision runs at the upgrade, after the dump the upgrade takes first.
3. `scripts/on-host.sh --subtitles yt subtitles --limit 3`, then `scripts/on-host.sh yt subtitles <id>` for each video read: the first time a translation is asked for is here. Read by hand until a Russian video is among them — a Russian video shows two tracks: where YouTube dubbed it, the English one is a dub's captions; where not, a translation. If a video the listing has a track for shows no English one, the ceiling stays at 0 until the reading and the run's error say why.
4. Through the tunnel: no track in `yt_raw_subtitles` outside English and Russian; the videos the revision made due are being read; of the Russian videos read again, how many have two rows.
5. The ceiling back to 3,000; the backfill as it was.

**Rolling back** is the pin of the release before, with the ceiling at 0: that pass cannot write to the new table. The downgrade of Decision 7 returns the table to one row a video.

## Not covered by the requirements

As proposal.md lists them, and:

- English first, then Russian, both in one transaction.
- The reading record stays as it is, with no outcome per track.
- `lang` is an enum of two values.
- The downgrade's shape.
- Where the original cannot be named, the run fails as today — although an English track that is no translation might then be had without the original. Such a listing says something the marks do not, and a person should look.

## Open Questions

1. **How good is a translation of a track by hand?** Read from the videos of the 57 channels of other languages once they are read again. Changes no requirement.
2. **How often does YouTube answer a translation with nothing?** Read through the tunnel after the first days: of the Russian videos without a dub that were read, the share with two rows. If it is near none of them, the plain address is not how a translation is asked for, and that is a change of its own.
