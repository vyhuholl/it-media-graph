# Proposal

## Why

Much of the Russian-language IT audience hears about an English engineering video one or two weeks after it was published, when a channel adapts it by hand. The project already watches English YouTube and Russian Telegram at once and keeps both in one vector space, so it can tell when a video that took off has no counterpart in Russian Telegram yet — and the urgent enrichment queue (archived `yt-urgent-enrichment`) now brings such a video's subtitles, summary and vectors within the hour. What is missing is the judgement, and a place to send it. That place is a direct message to a subscriber: the first direction of the analytics bot this project is becoming, sold by subscription.

Over the last 30 days, 82 long videos of English channels raised an alert (78 of them with a stored summary, 4 without); at the thresholds below roughly a half to two thirds of them would reach a subscriber, about one or two messages a day.

## What Changes

- **A long English video that alerts becomes a radar candidate.** In the same transaction that writes a YouTube alert, the scoring pass records the video as a candidate of the radar — once per video, whichever alert came first — and puts it in the urgent enrichment queue, so the hourly subtitles and summaries passes read it out of turn. A replay writes nothing, as now.
- **The radar pass, `itgraph yt radar`** (a new CronJob every 15 minutes, reaching the database and the model the image carries): each candidate is judged once, as soon as it can be —
  - where a summary of its video is stored, by `0.7 × summary + 0.3 × title with description`;
  - where its video left the urgent queue without a summary, or has waited `max_age` hours since the alert, by its title with description alone, under a threshold of its own.
- **What it is judged against:** Telegram posts of the last `window_days` days (14 by default) from seed channels that are not vacancy feeds and write at least half their texts in Cyrillic, as vectors of the configured model. A post counts as close from `threshold` (0.85; 0.86 for the title alone). Close posts are counted by independent family — `COALESCE(f.family_key, tg_id)` — and a video passes when at most `max_families` families (1) hold a close post.
- **The posts of the last day are embedded before the comparison.** Telegram texts get their vector once a night; a pass with a candidate to judge first embeds the texts of those channels inside the window that have none, so a topic Russian Telegram covered an hour ago is seen. The nightly embedding job and the collector's pacing are not changed.
- **`itgraph yt radar --replay`**: judges the last 30 days of candidates as they would be judged at given thresholds and windows, writing nothing, and lists each candidate's best match — to calibrate the thresholds by eye, as the alert thresholds were.
- **`itgraph yt radar-comments`** (a new CronJob, three minutes after each radar run, where a YouTube key is configured): reads the top comments of every video the radar passed, out of turn, one unit a video.
- **Subscribers.** The list of subscribers' chat ids is an input of the deploy role, held by the bot's pod alone; the database keeps only a hash of each id. A listed user's `/start` to the bot starts their subscription; a stranger's message is ignored as now. A subscription has no end; Telegram's refusal to a user who blocked the bot stops it until the next `/start`.
- **The message.** A passed video reaches every started subscriber as one message: the YouTube alert that triggered it, as it reads in the topic — signal, video, summary, link, chapters — under the heading «🔥 Горячая тема на Западе, о которой ещё молчит RU IT-Telegram». Sent directly, one message each, with no daily cap and no digest; inside the quiet hours (02–07 Moscow, as the YouTube topic's) it waits for their end. The top-comments button goes under it as under any alert, once the reading stored comments, and a press is answered in that chat.
- **Roles, restore and monitoring.** The bot's role gains the radar deliveries and the subscribers' start; the exporter's the deliveries' moments. A restored copy closes every radar delivery, clears their message ids and holds no subscriber. Two series report radar alerts not delivered and failing.
- **Not in this change:** the collector's pacing; the nightly embedding schedule; a digest, a daily cap or a `/stop` for subscribers; radar alerts in the alert chat; payments; any direction of the bot but this one.

## Capabilities

### New Capabilities

- `youtube-radar`: what becomes a candidate, when it is judged and by what, what it is judged against, the verdict, the pass and its schedule, the replay, the comments read for a passed video, the message a subscriber receives, and what the radar cannot see.
- `bot-subscriptions`: who a subscriber is, how a subscription starts and stops, how a radar alert is delivered to each subscriber — its own delivery state, the quiet hours, a refusal — and what the bot's role may write for it.

### Modified Capabilities

- `youtube-virality-scoring`: the scoring pass also records a radar candidate and queues the video for urgent enrichment, in the same transaction as the alert.
- `text-embeddings`: a video's vectors can be made without the chunks of its track, and the missing vectors of given channels' recent texts, as the radar needs them.
- `alert-delivery`: the bot sends to and answers a listed subscriber's private chat, and its writes extend to radar deliveries and the subscribers' start and stop.
- `alert-comment-followups`: the top-comments button under a radar alert sent to a subscriber.
- `collection-deploy`: two radar CronJobs, the subscriber ids in the bot's Secret, and the comments job among the workloads that reach the internet.
- `collection-monitoring`: the series of radar alerts not delivered and failing.
- `database-backups`: a restored copy closes radar deliveries, clears their message ids and holds no subscriber.
- `youtube-data-retention`: a video YouTube no longer returns takes its radar candidate and its deliveries.

## Impact

- **Code:** `db/models.py` and one Alembic revision (`bot_subscribers`, `yt_radar_candidates`, `yt_radar_deliveries`, their enums and grants); `scoring/yt_run.py` and `db/yt_alerts.py` (the alert rows a pass wrote); new `yt/radar.py`, `db/yt_radar.py` and a pure module under `embed/`; `db/embed.py` (`embed_video` without chunks, the recent texts of given channels); `cli.py` (`yt radar`, `yt radar-comments`); `bot/` (`app.py`, `handlers.py`, `destinations.py`, `render.py`, a radar delivery of its own); `metrics/series.py`; `config.py`.
- **Deploy:** `vars/main.yml`, `defaults/main.yml`, `meta/argument_specs.yml`, `tasks/inputs.yml`, `templates/console.yaml.j2` where a console variant is needed, `files/neutralise.sql` and `files/readback.sql`, `deploy/ansible/e2e.sh`.
- **Database roles:** `itgraph_bot` and `itgraph_metrics` gain named grants in the revision; `itgraph_reader` reads the new tables by default privilege.
- **Docs:** `README.md`, `src/itgraph/README.md`, `deploy/runbook.md`, and the privacy page, which today says the bot answers only in the chats it is configured for and keeps nothing about the people in them.
- **Unchanged:** the alert chat's topics and their queues; the subtitles and summaries passes; the nightly embedding job; the collector.
