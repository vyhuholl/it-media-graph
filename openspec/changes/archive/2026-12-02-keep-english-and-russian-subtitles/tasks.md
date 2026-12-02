# Tasks

Tasks marked **(operator)** reach a server, YouTube or the test environment, and are the operator's. The agent sends no request to YouTube, runs no pass and no CronJob, and points nothing at the production database.

Rules for every task:

- Every task that changes code ends on a green `make validate`.
- Migrations are verified on a scratch database whose name ends in `_test`.
- Fixtures are synthetic: fake ids are spelled as obviously fake, and no real channel, video, title or line of a subtitle is used. The listings under `tests/fixtures/` are written for the tests, shaped as the engine builds them.
- No value from the production database enters a file, an artifact or a commit. Aggregates only.
- The engine is never run in a test: a fake stands behind the seam of task 1.1, and no request leaves for a track either.

## 1. The engine's seam

- [x] 1.1 In `yt/subtitles.py` the choice of tracks, as design.md's Decisions 1 and 2 say: the original's own track with its language — what `choose` returns today — and from it the English track, the first of a track by hand in English, the original's generated one, the dub's captions and a translation that needs no token; and the Russian one where the original is Russian. A translation's address is the original's own with `tlang=en`, asked of the original's generated track where there is one and of its track by hand only where there is none. Verify: `tests/test_yt_subtitles_engine.py` answers every scenario of "An English Track For Every Video", "The Russian Original Beside It, Never A Translation" and "Nothing In Another Language Is Kept" over synthetic listings written for them — a Russian video with an English dub, one with none, a video with a track by hand in Hebrew and nothing generated, an English video on a Russian channel with a Russian dub, a dub whose address marks a token — beside the repair's `tests/fixtures/subtitles_listing_dubs.json`; a translation's address is the original's own with one parameter more; and `test_the_engine_is_given_only_what_a_subtitle_needs` reads the engine's parameters unchanged. The tests of "One Track A Video" go with the requirement, and are not flipped to assert the new rule.

- [x] 1.2 `fetch_track` is told, per request, whether an empty body is no track (design.md, Decision 3). Verify: `tests/test_yt_subtitles_engine.py`: an empty body with it set is no line; without it, the failure of today stays.

## 2. The database side

- [x] 2.1 `db/models.py`: `YtSubtitleKind` gains `DUB` and `TRANSLATION`; `YtRawSubtitle` gains `lang`, of a new `YtSubtitleLang` with `EN` and `RU`, in the key with `video_id`; the docstrings say what a row is. Verify: `make typecheck` is clean, and `tests/test_subtitles_schema.py` stores both tracks of one video, takes them with the video, and refuses a second of a language.

- [x] 2.2 A revision after `f9276034de5d` does what design.md's Decision 7 lists, in its order — the kinds in an autocommit block, committed before they are written — and its downgrade what the same decision says; its docstring says what it deleted and why one revision, as `f9276034de5d` and `eccc180aac8e` say theirs. Verify: `tests/test_subtitles_two_tracks_migration.py`, on a database of its own brought to the revision before it and sown as the pass stored tracks before this release — a track by hand in Hebrew and a generated one in Spanish, each with its video's readings at both ages; a generated English track on a video of a Russian channel and a track by hand in English on another, read at both ages; a Russian track read at its first age; a Russian track whose video is recorded as unplayable; an English track on an English channel, a Russian track on another video of that channel, and a video with no track, each read at its first age. After `upgrade head`: the Hebrew and Spanish tracks and their readings are gone; the generated English track is kept and marked as a dub's captions and the one by hand is kept as by hand, both without their readings; the Russian track read once is kept without its reading, on either channel; the unplayable video's track and readings are as they were; the English channel's video and the one with no track are untouched, readings and all; every row's `lang` is its primary subtag and the key is `(video_id, lang)`. What the new pass stores afterwards a second `upgrade head` leaves alone. `downgrade` to the revision before leaves one row a video and nothing marked as a dub's captions or a translation, and `upgrade` again ends clean. And `tests/test_subtitles_reread_migration.py` stops at its own revision: the one after is no longer its to run.

- [x] 2.3 `db/yt_subtitles.py`: `store_track` writes by `(video_id, lang)`; what a reading reads of what is stored is the kind stored per language, in place of `stored_kind`; `load_subtitles` returns the video's tracks, the English one first. Verify: `tests/test_yt_subtitles_db.py`: two tracks stored for one video, one replaced by a better kind and the other's time as it was; the loaded order.

## 3. The pass

- [x] 3.1 `yt/subtitles_pass.py`: `_read_video` asks for the English track and then the Russian one, each after the gap, and stores both by the rules of design.md's Decision 4 in one transaction with the reading; a translation answered with nothing stores no English track. Verify: `tests/test_yt_subtitles_pass.py`, at the pass's seam with the engine and the track's client faked, answers "A Russian video", "A Russian video dubbed into English", "A Russian video with no dub", "No generated track", "An English video on a Russian channel", "A translation that answers nothing" and "What a video costs" — three requests for an English video, four for a Russian one, two for one with no track — and, at the second age, "The missing track appears", "A dub appears after a translation", "A worse track is not taken" and "The same track again". `test_a_track_by_hand_at_the_second_reading_replaces_a_generated_one` passes as it is.

- [x] 3.2 A video with a track stored and no reading row — what the revision leaves — is read at its first age: the stored track is kept, the missing one added, at the cost of the listing and the missing track. Verify: a pass test seeds a Russian track and no reading row for a video that is due, runs, and reads two rows with the Russian one's time as it was; the fake counts three requests.

## 4. The read-back

- [x] 4.1 `cli.py`: given a link or an id, prints each stored track — the English one first — with which it is, its language, how it came to be and when it was read, then its lines; says why where nothing is stored, as it does. Verify: `tests/test_yt_subtitles_cli.py` answers "By link", "A video with two tracks", "Nothing read yet" and "None, and unplayable", and makes no request.

## 5. Documents

- [x] 5.1 `src/itgraph/README.md`, "Subtitles: `yt subtitles`": the paragraph of which track is kept says English for every video and the Russian original beside it, and how each is chosen; the paragraph of when says the second reading fills a missing track and replaces one only with a better kind; the paced paragraph says what a video costs now, and no longer that no translation is asked for. Verify: a read-through finds no sentence that still says one track a video, the video's own language or no translation.

- [x] 5.2 `deploy/runbook.md`, "Subtitles": the first sentence says what the pass reads; the by-hand step says what to look for at this release, as design.md's Migration Plan does. Verify: the same read-through.

- [x] 5.3 AGENTS.md, the invariant of the subtitles: "no second track" becomes the tracks kept — the English one, and where the video is Russian the Russian one — and the sentence still says why. Verify: the sentence is there and names no provider.

- [x] 5.4 The docstrings that say what is kept: `YtRawSubtitle`, `YtSubtitleKind`, the engine's module and the pass's. Verify: `grep -rn "one track\|the video's own language\|no translation" src/itgraph/yt/subtitles.py src/itgraph/yt/subtitles_pass.py src/itgraph/db/models.py src/itgraph/db/yt_subtitles.py` finds none that still says it.

## 6. Integration

- [x] 6.1 `make validate` green on the final code. Verify: its output.

## 7. Operator steps

- [x] 7.1 **(operator)** Before the release, through the tunnel: how many stored videos the revision will read again — every one that lacks an English track, or, of a Russian channel or with a Russian track, lacks a Russian one, and that is not recorded as unplayable. The query is the revision's own rule. For the traffic estimate, at about 1.9 MB a video: 595 at half past seven on 2026-12-02.

  ```sql
  WITH per_video AS (
      SELECT s.video_id, c.lang AS channel_lang,
             r.first_outcome, r.second_outcome,
             bool_or(split_part(s.language, '-', 1) = 'en') AS has_english,
             bool_or(split_part(s.language, '-', 1) = 'ru') AS has_russian
      FROM yt_raw_subtitles s
      JOIN yt_raw_videos v ON v.video_id = s.video_id
      LEFT JOIN yt_channels c ON c.channel_id = v.channel_id
      LEFT JOIN yt_subtitle_reads r ON r.video_id = s.video_id
      GROUP BY s.video_id, c.lang, r.first_outcome, r.second_outcome
  )
  SELECT count(*)
  FROM per_video
  WHERE first_outcome IS DISTINCT FROM 'unreadable'
    AND second_outcome IS DISTINCT FROM 'unreadable'
    AND NOT (has_english AND (channel_lang IS DISTINCT FROM 'ru' OR has_russian));
  ```

- [x] 7.2 **(operator)** A release tag; the pin moved and deployed in the test environment first, then in production, with the ceiling at 0 for the deploy. The revision runs at the upgrade. Through the tunnel: no track in `yt_raw_subtitles` outside English and Russian, `lang` filled on every row, and the videos of 7.1 due at their first age.
- [x] 7.3 **(operator)** `scripts/on-host.sh --subtitles yt subtitles --limit 3`, then `scripts/on-host.sh yt subtitles <id>` for each video read — the first time a translation is asked for. Read by hand until a Russian video is among them: two rows, the English one a dub's captions where YouTube dubbed the video and a translation where not. A video with no English row, the ceiling at 0 and the reading's and the run's error read, before anything else is asked.
- [x] 7.4 **(operator)** The ceiling back to 3,000; the backfill as it was. Over the first days, through the tunnel: of the Russian videos read again that have no dub, how many hold two rows — design.md's Open Question 2.
