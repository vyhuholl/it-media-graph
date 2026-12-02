# Design

## Context

See proposal.md — Why. What v0.22.0 does today, in `yt/subtitles.py`: `keep` returns up to two tracks, and the English one is the first candidate of `_english` that needs no token — a track written by hand in English, the video's own generated one where the original is English, the captions of an English dub, and last a translation built on the original's own address with `tlang=en`. The pass fetches each wanted track after the gap, and `fetch_track` takes `empty_is_none` for a translation alone. `PREFERRED`, in `db/yt_subtitles.py`, orders four kinds with a translation last.

In production, collection is halted since 21:07 on 2026-12-02: every scheduled run records itself as halted and asks for nothing.

## Goals / Non-Goals

**Goals:**

- The pass makes no request for a translation, and nothing is stored as one.
- Every other track is chosen, fetched, stored and read back as it is today.
- The spec and the documents say what is kept, and nothing else.

**Non-Goals:**

- A revision. No row holds a translation.
- A wait before a translation, cookies of any kind, a browser's fingerprint, or another source of translation.
- The halt rule, the readings' ages, the due order, the ceilings and the budget.
- The Russian original.

## Decisions

### Decision 1: Where the cut is

`_english` ends at the captions of a dub. `_translated` goes, and with it the parameter `original` of `_english`: its one use was the base of a translation where the video had no generated track. `keep` passes `own` alone. The entries of the engine's listing that are translations — the track's own address with `tlang` — are still passed over by `tracks_of`, as they were: a listing names them for every track, and the skip of `translated_subs` stays.

**Why not build the track and let the pass skip it.** Code that makes a track for a rule nobody has explains that rule to the next reader.

### Decision 2: An empty answer is a failure

`fetch_track` loses `empty_is_none`. An empty body reaches `parse_track`, which fails it as it did before v0.22.0: "the track's answer is empty". The pass's loop goes back to one sleep and one fetch for each wanted track, and its docstring loses the sentence about a translation.

**Why.** The exception was made for a translation alone: an empty translation said the video had none. No other track comes empty without something being wrong.

### Decision 3: The kind `translation` stays in the model

`YtSubtitleKind.TRANSLATION` stays, and its docstring says what is true of it now: nothing is written as it, and it stays because the column's type in the database holds the value — PostgreSQL cannot take a value from an enum — and `env.py` compares types when a revision is generated, so a model without it would have every autogenerate propose a change that cannot be made. Everything that reads or writes the kind loses it: `PREFERRED` is three kinds, and the read-back has no word for it.

**Why not a revision that rebuilds the type.** A new type, the column moved onto it, the old one dropped — for a value no row holds. The risk is the migration's, the gain a name.

**Why not drop the member and leave the type as it is.** `compare_type=True`.

### Decision 4: No revision, and nothing skipped by hand

Nothing changes in the database. The 232 stored videos that hold a Russian track and no English are read once more at their turn, by the pass as it is: the listing says whether YouTube dubbed the video, and the reading is recorded either way — found with the dub's captions, or found with the Russian track alone. The video the halted run stopped on is not skipped: with no translation to ask for, it reads like any other.

**Why not a revision that marks the 232 read.** Their readings have to be recorded from what YouTube names now, not from what it named on 2026-11-29.

**Why not `--skip` on the halted video.** A skip records a video YouTube will not serve. This one it serves.

### Decision 5: The tests

Each goes or is rewritten in the same commit as the code it tested.

`tests/test_yt_subtitles_engine.py`: the cases of `test_the_tracks_kept` that expected a translation — a dub that needs a token, a Russian video with no dub, a track by hand in Hebrew with nothing generated, a track by hand in Russian beside a generated one — expect no English track. The `Translation` class and the branch of `_expected` that built one go. `test_a_translation_s_address_is_the_original_s_own_with_one_parameter_more` and `test_a_translation_answered_with_nothing_is_no_track` go; an empty answer stays a failure in `test_a_track_that_is_not_one_is_a_failure`, which already says so.

`tests/test_yt_subtitles_pass.py`: `test_a_russian_video_with_no_dub_keeps_a_translation_of_its_own_track` becomes `test_a_russian_video_with_no_dub_keeps_its_russian_track_alone` — the Russian track stored, no English row, one track asked for, and no address asked with `tlang`. `test_a_video_with_a_track_by_hand_and_nothing_generated_keeps_a_translation` becomes `test_a_video_in_another_language_keeps_nothing` — none, and the listing alone. `test_a_translation_answered_with_nothing_is_no_english_track` goes. `test_what_a_video_costs` keeps its two-track case with a Russian video YouTube dubbed; the Russian video with no dub costs one track, and `test_a_russian_video_with_no_dub_keeps_its_russian_track_alone` shows it. `test_a_video_with_a_track_stored_and_no_reading_is_completed` finds the stored Russian track as it is and adds nothing, at the cost of the listing — what the 232 meet. `test_at_the_second_reading_a_missing_track_is_filled` is filled by a dub that appears; `test_a_dub_appearing_after_a_translation_replaces_it` goes, being that case now. `test_at_the_second_reading_a_worse_track_is_not_taken` finds the dub gone. `FakeEngine.bodies` goes with the tests that used it.

`tests/test_yt_subtitles_db.py`: `test_two_tracks_are_stored_and_only_a_better_kind_replaces_one` stores the dub's captions as the English track and replaces them with one written by hand.

### Decision 6: The spec

A MODIFIED requirement replaces the whole block, and the validator refuses one that leaves a scenario out; a RENAMED one is held to the same. So the three requirements that lose a scenario are REMOVED and return under names that say what they hold: `A Track Is Kept As Its Lines, And Nothing Else Of The Answer`, `A Video's Second Reading`, `A Failure Ends The Run And Leaves The Video Due`. `An English Track For Every Video` is replaced by `An English Track Where YouTube Has One`. The Purpose of `youtube-subtitles` still said "the one caption track in the video's own language", stale since the previous change; a delta cannot carry a Purpose, so it is edited in the spec itself.

**Why not keep the names and the scenarios.** A scenario of a stored translation describes what the code can no longer do.

### Decision 7: The documents

`src/itgraph/README.md`, "Subtitles": the paragraph of which track is kept names three tiers and no translation, and names three kinds; "When" orders three kinds. The runbook's by-hand step says what to look for at this release. AGENTS.md's invariant — no track beyond the two kept — is still true. `README.ru.md` has no section on subtitles and is not touched.

## Risks / Trade-offs

- [About four Russian videos in ten have no English dub and keep no English track] → Accepted by the operator: no translations and no cookies. Each is asked again at its second reading, where a dub may have appeared.
- [`better` and the read-back fail on a row of the kind `translation`] → No row holds one and nothing writes it: the only run that asked for a translation halted before storing anything. A dump of those hours holds none either.
- [The dub's captions as a stored English track have not been written in production by v0.22.0, whose one run halted] → Their addresses were fetched by the pass before the repair, which stored 327 of them; and the by-hand run after the deploy reads them again before the schedule is trusted.
- [A run resumed on v0.22.0 asks the same translation and halts again] → The runbook's order: the release first, then `--resume`.

## Migration Plan

No revision runs.

1. A release tag; the pin moved and deployed in the test environment first, then in production. The halt is the brake meanwhile: no run asks for anything.
2. `scripts/on-host.sh --subtitles yt subtitles --resume`.
3. `scripts/on-host.sh --subtitles yt subtitles --limit 3`, then `scripts/on-host.sh yt subtitles <id>` for each video read. What to look for: the line of the run says `halted` nowhere; a video costs at most four requests — the listing and two tracks; the pod's log names no address with `tlang`; and the first video is the one the halt stopped on, whose read-back says its Russian track and no English.
4. The schedule goes on by itself; the ceiling and the backfill stay as they are.

**Rolling back** is the pin of v0.22.0 with the ceiling at 0: its pass asks for a translation at the first video that lacks a dub and halts there.

## Not covered by the requirements

Chosen here rather than by the operator:

- The kind `translation` stays in the model (Decision 3).
- The three requirements return under new names (Decision 6), and the spec's Purpose is corrected in the same change.
- The halted video is not skipped (Decision 4).
- Which tests are rewritten and which go (Decision 5).

## Open Questions

None.
