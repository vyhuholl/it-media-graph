# Design

## Context

See `proposal.md` for why. What shapes the implementation:

- **What the archived change left for this one.** `yt-urgent-enrichment` queues a video for the hourly `:07` subtitles and `:27` summaries passes and exposes the single-video entry points `fetch_video_subtitles`, `summarize_video`, `embed_video` and `fetch_video_comments`, each documented as what the radar calls. The queue drains by `queued_at`, a video leaves it when its summary or refusal is recorded or when YouTube gave no track, and the scheduled passes keep a queued video under their day's ceiling, the month's budget, an open halt and a 429's wait.
- **What the bot is today.** One alert chat and its three topics; every update from another chat is dropped before a handler runs, and there is no `/start`. Delivery state sits on the alert's own row — one route, one message — and `bot/queues.py` assumes a digest and a daily cap per destination. `Destination` is "a topic of the one alert chat".
- **What is measured on the data** (production, aggregates, December 2026):
  - In 30 days, 82 long videos of English channels raised an alert: 78 with a stored summary, 4 without.
  - The Russian comparison set — 563 of the 582 seed channels that are not vacancy feeds — wrote 9,568 posts in a fortnight, 6,853 of them with text; 4,172 of those posts belong to 392 families, which is why families and not channels are counted.
  - Telegram texts are embedded once a night at 04:00. At a check at 15:00, 47 % of the day's posts have no vector; at 23:00, 94 %. Running the job twice a day halves that and no more: 47 % at 15:00 either way, 39 % at 23:00.
  - The collector reads a channel in proportion to how often it posts, from half an hour to twelve hours (`watch_idle_*`). Half of the daytime posts of that set are in the database within an hour, the median in 40–60 minutes; the nine most active channels are read within the hour 95 % of the time, 301 quiet ones 16 %. The operator chose to leave the collector as it is.
- **Alembic head** is `1d12cbc01f18`; production was brought to it before this change was written.

## Goals / Non-Goals

**Goals:**

- A passed video reaches a subscriber about 35–80 minutes after its alert, through the passes that already exist.
- A topic Russian Telegram covered in the last hours is seen: the check embeds what the night has not.
- No chat id in the database and no chat id outside the bot's Secret; the bot's role writes delivery state and nothing more.
- The thresholds and the window are calibrated from the data, by a replay that shows what each candidate matched.

**Non-Goals:**

- The collector's pacing, the nightly embedding schedule, the alert chat's topics.
- A digest, a daily cap, a `/stop`, payments, a `/status` line for the radar.
- Vectors for the posts a replay's window held that were never embedded: a replay judges by what is stored.

## Decisions

### 1. What the operator decided

Taken during explore for this change:

1. **The scoring pass records the candidate**, in the transaction that writes the alert, and queues the video.
2. **A candidate is judged once.** By the summary where one is stored; by the title with description where the video left the queue without one or has waited 48 hours.
3. **The radar run embeds the window's missing posts itself.** The nightly job's schedule and the collector are not touched.
4. **Two jobs.** The radar's reaches the database alone; the comments job holds the YouTube key, so the key never sits in the pod that runs the model.
5. **Subscribers' messages** keep the YouTube topic's quiet hours, go out one by one when they end, with no digest and no cap.
6. **The list of subscribers** is an input of the deploy role; the database keeps a hash of each chat id. `/start` from a listed chat starts a subscription; there is no `/stop`; a block stops it until the next `/start`.
7. **The defaults:** 14 days, 1 family, 0.85, 0.86, 48 hours; the replay runs over 30 days and prints each candidate's best match.

### 2. Schema: one revision after `1d12cbc01f18` — **not covered by the requirements**

```
bot_subscribers
  subscriber        text         PK   -- blake2b of the chat id, 16 bytes as hex
  started_at        timestamptz  NOT NULL
  stopped_at        timestamptz  NULL -- Telegram said the user blocked the bot

yt_radar_candidates
  video_id          text   PK, FK -> yt_raw_videos(video_id) ON DELETE CASCADE
  alert_id          bigint NOT NULL, FK -> yt_alerts(id) ON DELETE CASCADE
  checked_at        timestamptz  NULL
  basis             yt_radar_basis    NULL   -- summary | title
  similarity        real             NULL
  families          integer          NULL
  verdict           yt_radar_verdict NULL   -- passed | covered

yt_radar_deliveries
  video_id          text  FK -> yt_radar_candidates(video_id) ON DELETE CASCADE
  subscriber        text  NOT NULL          -- a bot_subscribers key; no foreign key
  passed_at         timestamptz NOT NULL    -- the candidate's check, carried on the copy
  attempts          integer NOT NULL DEFAULT 0
  last_error        text NULL
  delivered_at      timestamptz NULL
  outcome           yt_radar_delivery NULL  -- direct | closed
  message_id        bigint NULL
  comments_button_at timestamptz NULL
  PRIMARY KEY (video_id, subscriber)
```

- **Three tables, not the two the first sketch named.** A candidate with a verdict is the alert: `yt_radar_candidates` and `yt_radar_alerts` would be one table split in two. The copies are a table of their own because a copy's state is a subscriber's, and the regular queue cannot hold it: its state sits on the alert's row, one route and one message to an alert.
- **A hash, not the id, and not a label.** A chat id is a user's id, and by this project's rule one that must be kept is kept hashed. An index or a label would have done too, but a reordered list would then address a waiting copy to someone else; a hash follows the id. It is a plain hash of a small space — reversible only by someone holding the database and enumerating Telegram's ids — which is what "hashed" means everywhere else here.
- **`passed_at` is carried on the copy** so the exporter reads one table under its grant, as it reads the alert queues'. It is itgraph's own moment, not a copy of what YouTube said.
- **Both keys cascade.** A video YouTube stops returning takes its alerts, its candidate and its copies; a trigger alert that goes alone takes its candidate, whose message could no longer be drawn.
- **Indexes:** on the candidates, `verdict IS NULL`; on the copies, `delivered_at IS NULL` and `delivered_at IS NOT NULL AND comments_button_at IS NULL` — the three questions the passes ask.
- **The downgrade** drops the three tables, their enums and the grants.

### 3. The candidate is recorded where the alert is

`raise_yt_spikes` returns the rows it wrote — today it returns counts — and `run_yt_scoring` hands the long-form videos of channels labelled `en` among them to the radar's enqueueing in the same transaction: one `INSERT … ON CONFLICT DO NOTHING` on `yt_radar_candidates`, then `enqueue_urgent` for each. The format is `prepared.formats`'s and the label `load_languages`'s, both already read by the pass or its replay.

- **Why here and not in the radar job.** An alert at `:06` is in the queue before `:07`; a radar job that discovered alerts would find it at `:11`, too late for that hour's subtitles, and every candidate would cost an hour more. The same transaction also makes an alert without its candidate impossible, which the spec asks for.
- **A candidate for a video already enriched** — alerted at three days old, its summary stored by the regular flow — is judged at the next radar run: the queue row it gains is removed by the next summaries pass as settled, and the readiness rule looks at the summary first.
- **The replay is untouched:** `sweep_yt_scoring` writes nothing and calls none of this.

### 4. The radar pass — `yt/radar.py`, with its queries in `db/yt_radar.py`

```
 ready candidates (verdict IS NULL AND a summary is stored
                   OR the video left the urgent queue
                   OR the alert is max_age old)       -- one statement, oldest first
        |
        none --> end; the model is never loaded
        |
        v
 load the model once
 embed the window's missing texts of the Russian channels   -- db/embed.py, narrowed
 embed each candidate's title, and its summary where stored  -- embed_video, no chunks
 load the window's posts: key, family, vector                -- one read, about 7k rows
 for each candidate: blend or title, cosines, close posts, families, verdict
 passed --> one copy per started subscriber, in the same transaction
```

- **"A summary is stored"** is the summaries pass's own rule — a row about the video's current track and the configured summarizer — read from `db/yt_summaries.py`'s selection rather than spelled again.
- **The Russian channels** are worked out once per run, by SQL: seed channels that are not vacancy feeds, of which at least half the stored texts that have text hold Cyrillic. The share is counted over all of a channel's stored texts, not the window's — **not covered by the requirements**: a channel with three posts in a fortnight would be labelled by noise, and a channel's language is a stable fact. It is a regex over those channels' messages, seconds, and it runs only when a candidate is ready.
- **The order of embedding** is the window first, so that a candidate is never judged against a set the run is about to change.
- **The window ends at the check**; the posts are those collected by then. A replay's ends at the alert.
- **All candidates ready in one run share one matrix**, so the window is read once however many are ready.

### 5. The likeness — a pure module under `embed/`

`blend(summary, title, weight)` returns `weight × summary + (1 − weight) × title`, made unit length; `cosines(query, matrix)` a row of dot products. Vectors come from the database as the model wrote them — float16, unit before rounding — and are decoded and made unit again as `embed/search.py` decodes them. Every text here is a passage, the video's and the posts', so no query prefix is applied to either side.

- **Why a module and not SQL.** No extension compares vectors in this database, `itgraph search` does the same in numpy, and the whole window is about seven thousand vectors: one matrix-vector product.
- **The weights and the thresholds are the operator's measurement** on real pairs, and are settings. The blend is of two unit vectors and is normalised, so a threshold means the same cosine it meant when it was measured.
- **Subtitle chunks are never read.** A video's track is not asked for at all: `embed_video` gains a switch that leaves the chunks to the nightly job, which will not embed them either unless the track is due.

### 6. The replay

`itgraph yt radar --replay` takes the alerts of the period itself — long-form videos of channels labelled `en`, raised in the last `--since` days — rather than the candidates table, so it runs on the data that exists before the first candidate and says what the hook would have recorded. Each is judged as the pass judges it, with its window ending at its alert's raising, under every `--threshold` given, beside `--fallback-threshold`, `--max-families` and `--window-days`. A missing vector is made in memory and written nowhere; a post of the window with no stored vector is skipped. `--list` prints, a candidate to a block, its basis, its best likeness, its families, its verdict under each threshold, and its best-matching post's channel, date, first words and link — the lines `itgraph search` prints, from the same reader.

- **It judges by what is stored now**, so a video that had no summary at its alert and gained one since is replayed by the summary where the pass would have judged it by the title. The listing shows the basis of each, which is what makes that visible.
- **Several thresholds in one run, as `yt score --replay` takes them,** so that the comparison is one command.

### 7. The comments job — `itgraph yt radar-comments`

One statement selects the passed candidates whose video has no row in `yt_comment_reads`; each is read by `fetch_video_comments`, which books a unit, records the reading as urgent and removes a video YouTube no longer returns. An error ends the run as it ends `yt comments --fetch`, and what was not read is selected by the next run. Three minutes after each radar run, on a minute no other job takes.

- **Any stored reading counts as read** — urgent, first or second, by hand or by schedule — so a video an operator read with `--fetch` is not asked for again.
- **A copy does not wait for the reading.** It is sent when it is passed; the button goes under it in the pass that sent it where the reading is already there, and by a later pass where it is not. That is how an alert in a topic gets its button, and it keeps the bot from depending on a second job's schedule.

### 8. The bot — `bot/radar.py`, and four places it is wired into

- **The list.** `bot_subscriber_ids` is a setting the role gives the bot's Secret alone, as `ALERT_CHAT_ID` is. Empty is the radar switched off for the bot: the delivery asks nothing of the database.
- **The key of a subscriber** is the hash of the chat id, so the bot finds a copy's chat by hashing its own list and the radar pass writes a copy by hashing what `bot_subscribers` holds; neither ever needs the other's id.
- **`/start`** is one handler: a private chat whose id is in the list upserts its row with `stopped_at` cleared and answers one line; any other chat never reaches it, because the dispatcher's filter — the alert chat's id today — becomes the alert chat's id and the listed ids, for messages and for presses alike.
- **The delivery loop** is the regular one's shape and not its code: `deliver_once` calls it once a pass, after the queues. Inside the quiet hours it returns; outside, it claims up to a batch of outstanding copies of started subscribers whose key is in the list, oldest first and `FOR UPDATE SKIP LOCKED`, renders each as it is sent and marks it with its message. A send refused because the user blocked the bot stops the subscriber and closes their outstanding copies; any other refusal counts an attempt. Then the copies due a button get it, by the edit every alert gets.
- **Why not a third `Queue`.** `Queue` carries a digest, a cap and a hold-until-the-summary into every destination; the radar has none of the three, and a subclass that overrode them all would be the loop below wearing the interface's name.
- **The rendering** is `render_youtube`'s with a heading: the heading becomes the message's first paragraph and is counted where the chapter list's room and the entity limit are counted. The callers in the topics pass none. The callback is the topics' own, `yt:<alert id>` of the trigger alert, so the press needs no handler of its own — only admission to the chat.

### 9. Settings and the role's inputs — **not covered by the requirements**

`config.py`: `bot_subscriber_ids` (a tuple, empty by default); `youtube_radar_window_days` 14, `youtube_radar_max_families` 1, `youtube_radar_threshold` 0.85, `youtube_radar_fallback_threshold` 0.86, `youtube_radar_max_age_hours` 48, `youtube_radar_replay_days` 30, `youtube_radar_quiet_from_hour` 2, `youtube_radar_quiet_to_hour` 7, `youtube_radar_timezone`. A validator refuses a fallback threshold below the threshold; equal quiet hours switch them off, as for a topic.

The role: `itgraph_bot_subscribers` (a list, empty by default — an environment without subscribers is not a misconfiguration), the six radar settings in `defaults/main.yml`, and two schedules, `itgraph_yt_radar_schedule` at `11-59/15` and `itgraph_yt_radar_comments_schedule` at `13-59/15`: minutes no other job takes, and the first after a `:27` summaries run has finished with its urgent videos.

- **What reads what.** The four judging settings go into the ConfigMap beside the subtitles pass's and leave the bot's checksum with them — the job reads them at each run and nothing restarts. The quiet hours stay in the bot's checksum; the subscribers, in its Secret's, so a changed list restarts the bot and nothing else.
- **`inputs.yml`** checks that every subscriber id is a positive whole number and that none repeats. A private chat's id is positive; the alert chat's, a group, is not, and a group's id in the list would be a message thread answered with `message_thread_id` unset.
- **Resources.** The radar job takes the embedding job's profile — the model is 675 MiB and a batch of texts grows from there — with a half-hour deadline; the comments job, the ordinary profile with ten minutes. Neither has a retry: the next run is fifteen minutes away.

### 10. Grants, in the revision — **not covered by the requirements**

- `itgraph_bot`: `SELECT` on `yt_radar_candidates`; `SELECT` on `yt_radar_deliveries` and `UPDATE` of its delivery columns — `attempts`, `last_error`, `delivered_at`, `outcome`, `message_id`, `comments_button_at`; `SELECT, INSERT` on `bot_subscribers` and `UPDATE` of `started_at, stopped_at`. It never inserts a copy and never deletes a row.
- `itgraph_metrics`: `SELECT` of `passed_at, attempts, delivered_at, outcome` on `yt_radar_deliveries`.
- `itgraph_reader`: by the default privilege, as every table.
- Verified on a migrated `_test` database with `has_column_privilege`, and by a `SET LOCAL ROLE itgraph_bot` test, as the earlier role revisions were.

### 11. What a restore neutralises — `files/neutralise.sql` and `files/readback.sql`

Three statements, each with its check in the read-back and each removed in turn by the tests: every copy not delivered is closed unsent; every subscriber row is deleted — the copy's bot holds its own list, and the rows are production's starts; every recorded message id of a copy is cleared. The read-back fails while an undelivered copy, a subscriber or such an id remains.

Neither table is a curation table: full dumps carry them, inventory dumps do not.

### 12. The series, the page and the documents

- `metrics/series.py` serves `itgraph_radar_alerts_oldest_undelivered_seconds` and `itgraph_radar_alerts_failing` from the copies' rows, closed ones left out, with the failure report's attempts as the queues' series do.
- The privacy page says the bot answers only in the chats it is configured for and keeps nothing about the people in them. It gains a paragraph: radar alerts go to the private chats of people the developer subscribes by hand, the bot holds each chat's identifier to write to it, and a hash of that identifier is all the database keeps.
- `README.md`, `src/itgraph/README.md` and `deploy/runbook.md` gain the two commands, the replay and the console variant it runs through.

## Risks / Trade-offs

- [The thresholds are one measurement on a month of data] → They are inputs, moved without a release; the replay prints each candidate's best match so the next move is made by eye.
- [A Russian post of the last hour may not be collected when a candidate is judged] → Stated in the spec as what the radar sees. The collector's pacing is the account's safety and is not touched; the half of a day's posts that a check would otherwise miss are embedded by the check itself.
- [A halt or a spent ceiling holds a candidate for hours] → At 48 hours it is judged by its title with description, under the stricter threshold, and never dropped; a halt that lasts days sends no burst of stale headings.
- [A subscriber who blocks the bot is stopped silently] → Logged on the pass that met the refusal, and a closed copy counts as neither failing nor waiting; a new `/start` starts them again.
- [The bot restarts when the list changes] → The list is in its Secret; a deploy that changes it restarts nothing else.
- [The scoring pass in a test environment records candidates nobody judges] → No radar job exists there and no subscriber is listed; the rows are inert, and a restore leaves them as they are.
- [The Cyrillic share scans a channel's whole history on each run that judges] → Seconds, and only on a run with a ready candidate; a stored label would be a column the inventory does not have.

## Migration Plan

1. One revision, verified up and down on a scratch `_test` database, with `alembic check` against the models.
2. Deploy to the test environment, then production. With no subscriber listed nothing changes for the bot; the two radar jobs appear where a YouTube key is, and candidates begin to be judged into copies for nobody.
3. Calibrate with `itgraph yt radar --replay` from a console before listing a subscriber, then list one and have them send `/start`.

## Open Questions

- The one line `/start` is answered with: proposed «Готово. Радар будет писать сюда.» for the operator to confirm or reword in review.
