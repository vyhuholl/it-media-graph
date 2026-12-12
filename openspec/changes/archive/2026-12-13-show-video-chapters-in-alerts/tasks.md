# Tasks

Tasks marked **(operator)** reach a server, Telegram or the test environment, and are the operator's. The agent sends no request to Telegram, runs no collector, scoring pass or CronJob, and points nothing at the production database.

Rules for every task:

- Every task that changes code ends on a green `make validate`. Every task that changes the role, the restore's files or `deploy/ansible/e2e.sh` also ends on a green `make test-e2e`.
- Fixtures are synthetic: fake ids are spelled as obviously fake, and no real channel, video, title, chapter or count is used. Logs name ids only.
- No value from the production database enters a file, an artifact or a commit. Aggregates only.

## 1. The List Is Read From A Payload

- [x] 1.1 In `derive/yt_videos.py`: `Chapter` — the seconds, the timestamp as written, the title — and `chapters_of(payload)`, the longest run of consecutive chapter lines of at least three, ties to the first, in the description's order (design.md, Decision 3); the module's docstring names a fourth reading of a payload. Verify in `tests/test_derive_yt_videos.py`, on synthetic payloads, a test per scenario of "An Alert Carries The Chapter List Of Its Video's Description" (youtube-alerts) that names the reading: "No list" — two lines that open with a timestamp and a third holding one inside; "A list and another time elsewhere"; "A list that starts past zero"; "The forms a list takes", each line's seconds and title as given; "A chapter without a title"; and that a payload with no description yields no list — and, for Decision 3's own rule, that of two runs the longer is carried and the first where they are as long.

## 2. The Message Carries It

- [x] 2.1 `YtEvidence` in `db/yt_alerts.py` carries the list, filled by `video_evidence` from the payload it already selects, and `YoutubeQueue.render` hands it to `render_youtube` (design.md, Decision 2). Verify a test that the evidence of a stored video carries the list of its description and none where the description lists none. The bot reads the payload's column already, so no grant changes and the e2e's block (5.1) is what runs this under the bot's own role.
- [x] 2.2 `render_youtube` in `bot/render.py` draws the list after the link and before the note on folded alerts — «🕐 Таймкоды», a timestamp linked to `watch?v=<id>&amp;t=<seconds>` and its title to a line — cut at `CHAPTER_LINES`, `CHAPTER_CHARS` (as the reader sees it) and `CHAPTER_TITLE`, and then at the room the message has under `ENTRY_LIMIT`, the last line of a cut list counting what is left out (Decisions 4 and 5); `_fit`'s docstring and `SUMMARY_CHARS`' comment say what they now keep. Verify in `tests/test_bot_yt.py` a test per scenario: "A video that lists chapters", "Chapters and a summary", "Chapters and a fold", "A title with markup characters", "Past the bound of lines", "Past the bound of length", "A long title", "A list and a long summary" — each an exact string — and one test that the longest message an alert can be, with a summary at `SUMMARY_CHARS`, a list cut at each bound and a fold note, carries its link and its note uncropped and stays under `ENTRY_LIMIT`; the wording tests that pass no list are untouched.
- [x] 2.3 Delivered as the scenarios say, through `deliver_once` with a recorder that notes every send and every edit (Decision 4): verify in `tests/test_bot_yt.py` the scenario "Each entry of a digest" — two alerts held, each about a video that lists chapters: one message, each entry with its own list after its own link, every timestamp linking the video of its entry; in `tests/test_alert_summaries_delivery.py` the scenarios "A list added after the message was sent" — one `editMessageText`, its text carrying «🕐 Таймкоды» and the summary — and "An entry of a daily summary" — the recap's entry has no chapter, beside its test of a recap after an edit.

## 3. No Message Carries More Than Sixty Entities

- [x] 3.1 `message_parts` in `bot/render.py` starts a new part when the next entry would take the part past `ENTITIES_PER_MESSAGE`, an entry's entities counted from its text (design.md, Decision 6). Verify in `tests/test_bot_yt.py` a test per scenario of "No Message Carries More Than Sixty Entities" (alert-delivery): "Two long lists in one digest" — two rendered alerts of thirty chapters each make two parts, each one entry whole and neither past sixty; "A digest that fits" — one part; and — since the length divides the first by itself — a test that thirty-one short alerts, no one carrying a list, sixty-two entities within one message's length, make two parts by the bound alone; and that the tests of `digest_parts`, `summary_parts`, the weekly lists' parts and the second wind's pass unchanged.

## 4. Documents

- [x] 4.1 `src/itgraph/README.md`, under Alerts and bot: one sentence on the list and its cut and the bound on a message (design.md, Decision 9); the docstrings of `derive/yt_videos.py`, `db/yt_alerts.py`, `bot/render.py` and `bot/queues.py`. Verify nothing in the document contradicts a spec; `docs/privacy.html` and `docs/terms.html` are untouched and still read true, since no field is collected more; `make validate` is green.

## 5. Integration

- [x] 5.1 `deploy/ansible/e2e.sh`: a block after "a summary written into an alert sent without one". With the bot stopped, a seed channel of the suite's own and three videos whose payloads carry a description listing chapters: the first alerted about directly, the other two held for the digest, each of thirty chapters. When the bot starts, one `sendMessage` to the topic carries «🕐 Таймкоды» and each timestamp as a link to that video's `&amp;t=<seconds>`, after the video's link and with no `editMessageText`; the digest arrives as two `sendMessage`s, each one entry with its list. Verify `make test-e2e` is green and that the block fails with the list left out of the renderer; the digest's two parts are the length's, so the block proves nothing of the bound of sixty — 3.1's test does; the seeds of the other blocks carry no description, so their checks keep their sizes.
- [x] 5.2 `make validate` and `make test-e2e` are green with everything above.

## 6. The Operator's

- [x] 6.1 Read the "Not Covered By The Requirements" list of `design.md` — above all two: the bound on a message counts bold, italics and bare links beside the timestamps, where a bound on the timestamps alone was offered; and a message redrawn for a summary carries the list its description has at that moment. — The word to commit and apply.
- [x] 6.2 Tag the release; deploy to the test environment, then to production.
- [x] 6.3 On a real device: a timestamp of an alert opens the video at its moment; the preview under the message is still the video's; a digest of two long lists arrives as two messages; the bot's line counts no alert failing. Verify each is seen.
- [x] 6.4 Read the first weeks against `design.md`'s open questions: how many alerts carried a list and how many were cut; whether YouTube's own chapters are missed where the author listed none; whether sixty to a message split a digest that would better go whole. Verify each is answered, bring whatever it changes as a change of its own, bring `README.ru.md` in step, and archive this change.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
