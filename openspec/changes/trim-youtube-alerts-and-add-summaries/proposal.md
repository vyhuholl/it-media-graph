# Proposal

## Why

A YouTube alert reads as a report: a header naming the platform and its topic, the video's counts with the time they were read, and itgraph's score inside a sentence saying whose score it is and when it was calculated. A Telegram alert about the same kind of event is three lines — the signal and how far past the usual it went, the channel and the post's age, the link — and its reader decides from those whether to open the post. The operator asked for a YouTube alert to read the same way, and for the rest to go.

She asked for one thing to be added. Since `summarize-youtube-subtitles` a video's subtitles are summarized and the summary is stored, and an alert is the moment a reader decides whether to watch. Where a summary is stored when the alert is sent, the alert quotes it.

## What Changes

- **BREAKING — the wording of a YouTube alert.** An alert on views, likes or comments, sent alone or as an entry of a digest, opens with its signal — the count of the reading it was scored on and about what is usual for comments, how far past the usual for views and likes — then names the video by its title and channel with its age, and links to it on YouTube. The header «▶️ YouTube · EN», the counts with the time they were read and the sentence that framed itgraph's score go, and so does «для канала» from the headline of views and likes. The video's title stays bold and the note on folded videos stays.
- **A stored summary is quoted in the alert.** Where the video has a summary stored at the moment the message is rendered, the alert carries it between the video and the link: «📝» and the text in italics. It is read at sending, never stored on the alert and never sent apart from it.
- **The bot's database role reads the summary's text.** One revision grants `itgraph_bot` the selection of `video_id` and `text` of `yt_video_summaries`, and nothing else of that table.
- **The site and the READMEs say what an alert holds now.** The site's three pages promise counts and a labelled score in every YouTube alert; they are corrected in the same change, and the README's sentences on what the bot reads and on the weekly list follow.
- **Not in this change:** a message that answers an alert with a summary made after the alert was sent; anything in the weekly list or the second wind, which keep their counts and the labelled score; the entries of a daily summary, which stay three lines.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `youtube-alerts`: what an alert shows. The requirement that dated YouTube's counts and itgraph's score is replaced by one that reads as a Telegram alert does; the requirement that an alert copies nothing gains the summary among what it reads at sending; a new requirement says when an alert quotes a summary.

## Impact

- **Code**: `bot/render.py` (`render_youtube`), `bot/queues.py` (`YoutubeQueue.render`), `db/yt_alerts.py` (the reading of a stored summary), one revision under `db/migrations/versions/`.
- **Tests**: `tests/test_bot_yt.py` — the wording and the digest, rewritten, and the summary; one assertion in `tests/test_yt_scoring.py`; a test of the revision's grant under the bot's role.
- **Documents**: `docs/index.html`, `docs/privacy.html`, `docs/terms.html`, `src/itgraph/README.md`, `src/itgraph/README.ru.md`, `docs/PLAN.md`.
- **Untouched**: the queue, the cap, quiet hours, the digest, the entries of a daily summary, the top-comments follow-up, the weekly list, the second wind, Telegram's wording, the summaries pass, and the schema — the revision is a grant alone.
- **What a reader will see.** A track is first read 48 hours after a video is published, so an alert on a younger video carries no summary: 82 of the 156 head alerts of the month read were raised on one. Of the other 74, few will carry one until the summaries pass catches up — 5,665 videos with a track and no summary waited inside the horizon on 2026-12-07, and the queue goes longest first.
