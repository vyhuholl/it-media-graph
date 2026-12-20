# Proposal

## Why

The topic radar's messages and the Russian topic's alerts quote a video's summary in English to readers who write in Russian and do not all read English quickly. A summary is written in the language of the track it was made from; the radar takes only English channels, so every message of its carries an English summary; and of the summaries of Russian channels' videos 1,605 of 3,416 are English too, because a video is summarized from its English track wherever one is stored. A Russian text beside the English summary costs one paragraph more of a request's output — the output is under one per cent of a request's tokens — and leaves the number of requests as it is, which is what the pass's exposure to the provider's failures and rate limits follows.

## What Changes

- **A summary made from an English track is asked for twice, in one request.** The request that asks for the English summary, as now, also asks for a text in Russian saying the same, of at most the same words, written after it and separated from it by a line holding a divider alone. The Russian text is stored beside the English summary, in the summary's own row. A summary made from a Russian track is asked for as before and has no second text.
- **The English summary keeps every rule it has.** It is what the answer is refused or stored by, what the embedding job makes the summary's vector from, and what the radar compares by. The Russian text is shown and is not embedded: a vector of it and a search over it are a change of their own, to follow on the operator's word.
- **An answer is split at its divider.** An answer with no divider is the English summary alone, as before this change. A Russian text that cannot be stored — longer than three times the word limit — is left out and never refuses the video. A run's line says how many videos it stored in English alone.
- **The radar's message quotes the Russian text** where one is stored, and the English summary otherwise.
- **The Russian topic of the alert chat quotes the Russian text** where one is stored, and the English summary otherwise — in an alert, in an entry of a digest and in the edit that writes a summary into a message sent without one. The English topic quotes the English summary.
- **The read-back prints both texts.** One revision adds the column and the bot's grant on it.
- **Not in this change:** a Russian text for the summaries stored before it — they stay in English alone, and the radar stops meeting them within days of the release, every alert of the last 30 days having come within eight days of its video's publication; which track a video is summarized from; the pass's request count, ceilings, budget and pacing; the radar's thresholds and what it compares.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `youtube-summaries`: a summary made from an English track gains a Russian text written by the same request; how an answer is split and what is stored; the read-back prints the Russian text.
- `youtube-alerts`: an alert to the Russian topic quotes the Russian text where one is stored beside the summary.
- `youtube-radar`: a subscriber's message quotes the Russian text where one is stored beside the summary.

## Impact

- **Code:** `yt/summaries.py` (the instruction of an English track, the answer split), `yt/summaries_pass.py` (stores the Russian text, counts the videos stored in English alone), `db/yt_summaries.py` (`store_summary`), `db/models.py` and one Alembic revision (`yt_video_summaries.text_ru`, the bot's grant on the column), `db/yt_alerts.py` (which text an alert quotes), `bot/queues.py` and `bot/radar.py`, `cli.py` (the read-back).
- **Database roles:** `itgraph_bot` gains `SELECT` on `yt_video_summaries.text_ru` in the revision, its grant on the table being by column; `itgraph_reader` reads the column by the default privilege.
- **Deploy:** `deploy/ansible/e2e.sh` — the radar's block stores a Russian text beside the passed video's summary and finds it in the message. The role's inputs, templates and schedules are unchanged: no setting is added.
- **Docs:** `src/itgraph/README.md`, `deploy/runbook.md`, and the purpose of `youtube-summaries`.
- **Unchanged:** the embedding job and `itgraph search`; the subtitles pass and the urgent queue; what a dump holds and what a restore neutralises — the Russian text is derived from a public track, as the summary is.
