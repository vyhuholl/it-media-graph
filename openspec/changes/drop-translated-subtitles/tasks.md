# Tasks

## 1. The choice of tracks

- [x] 1.1 `yt/subtitles.py`: `_english` yields no translation and takes no `original`; `_translated` goes; `keep` passes `own` alone; the module's docstring, `Kept`'s and the comment on `SKIP` say what is kept now (design.md, Decisions 1 and 7). Verify: `tests/test_yt_subtitles_engine.py` — the cases of `test_the_tracks_kept` that design.md's Decision 5 lists expect no English track; `grep -n "translat\|tlang" src/itgraph/yt/subtitles.py` names only the engine's entries that are passed over.
- [x] 1.2 `fetch_track` loses `empty_is_none` (design.md, Decision 2). Verify: in the same file `test_a_track_that_is_not_one_is_a_failure` fails an empty body with "empty", and `test_a_translation_answered_with_nothing_is_no_track` is gone.

## 2. The database side and the read-back

- [x] 2.1 `db/models.py`: the docstring of `YtSubtitleKind` says of `translation` that nothing is written as it and why it stays, and `YtRawSubtitle`'s names three kinds; `db/yt_subtitles.py`: `PREFERRED` is three kinds and its comment says so; `cli.py`: the read-back has no word for a translation and the command's docstring says what is kept (design.md, Decision 3). Verify: `make typecheck`; `grep -rn "TRANSLATION" src/itgraph` names only the member itself.

## 3. The pass

- [x] 3.1 `yt/subtitles_pass.py`: `_read_video` asks for each wanted track after the gap, with no exception, and its docstrings say so (design.md, Decision 2). Verify: `tests/test_yt_subtitles_pass.py` as design.md's Decision 5 lists — the two rewritten to keep the Russian track alone and to keep nothing, the two that go, `test_what_a_video_costs` with its two-track case on a dubbed Russian video, the stored video completed at the listing alone, the second reading filled by a dub; `FakeEngine.bodies` gone with them.

## 4. The database tests

- [x] 4.1 `tests/test_yt_subtitles_db.py`: `test_two_tracks_are_stored_and_only_a_better_kind_replaces_one` stores the dub's captions and replaces them with a track written by hand (design.md, Decision 5). Verify: the test passes.

## 5. Documents

- [x] 5.1 `src/itgraph/README.md`, "Subtitles: `yt subtitles`": the paragraph of which track is kept names three tiers and no translation, and three kinds; "When" orders three kinds (design.md, Decision 7). Verify: `grep -n "translation" src/itgraph/README.md` finds no kept translation.
- [x] 5.2 `deploy/runbook.md`, "Subtitles": the sentence that says what the pass reads names no track for every video and no translation; the by-hand step says what to look for at this release. Verify: a read-through of the section.
- [x] 5.3 `openspec/specs/youtube-subtitles/spec.md`: the Purpose says what is kept now. Verify: it names no "own language".

## 6. Integration

- [x] 6.1 `make validate` green on the final code. Verify: its output.
- [x] 6.2 `uv run openspec validate drop-translated-subtitles --strict`. Verify: its output.

## 7. Operator steps

- [ ] 7.1 **(operator)** A release tag; the pin moved and deployed in the test environment first, then in production. No revision runs.
- [ ] 7.2 **(operator)** `scripts/on-host.sh --subtitles yt subtitles --resume`, then `--subtitles yt subtitles --limit 3`, then `yt subtitles <id>` for each video read — the first is the video the halt stopped on: its Russian track and no English (design.md, Migration Plan).
- [ ] 7.3 **(operator)** Over the first days: `yt_subtitle_runs` shows complete runs and no halted one after the resume; `itgraph_youtube_subtitles_halted` is 0.

## Workflow follow-up

- Archive the change after the release is deployed and the operator's steps are done.
