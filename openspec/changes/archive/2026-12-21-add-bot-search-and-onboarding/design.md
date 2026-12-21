# Design

## Context

See `proposal.md` for why and for what the operator decided. What shapes the implementation:

- **What the bot is today.** One process, `itgraph bot`: a delivery loop over the alert queues, the HTTP listener and aiogram's handlers, run as siblings under `supervise`. A filter on the dispatcher drops every message and every press from a chat that is neither the alert chat nor a listed subscriber's before any handler runs. The handlers reply through aiogram's own `Message` objects; everything the delivery loop sends goes through `Sender`, the one seam above the Bot API, where a refusal is read — `Blocked` for a chat that blocked the bot, anything else a failed attempt. What the bot has done is counted in `BotStats` and printed when the process ends. It holds no Telegram session, reaches the database and the internet alone, and runs in a pod that requests 256Mi and is limited to 512Mi, with no limit on CPU.
- **What the search is today.** `embed/search.py` ranks for the console: every vector of a kind is read into one float32 matrix, then scored. It already takes a source, a language and a range of instants, and lists a video once, by the best of its four vectors. It knows nothing of a channel's status or kind, nor of a text's length.
- **What is measured** (production, 2026-12-21):
  - The corpus is 1,127,524 vectors of the configured model: 781,640 subtitle chunks (575 MB), 259,130 Telegram posts (191 MB), 73,166 titles with descriptions (54 MB), 13,586 summaries (10 MB) — 830 MB as stored, 1.73 GB as the one float32 matrix the console holds. The loaded model takes 675 MiB.
  - Through the reader tunnel the whole corpus reads in 100 s at about 9 MB/s, parsing included. In the cluster the same read is bounded by the pod network and by the database; neither is measured yet.
  - Telegram posts with vectors: 34,786 in vacancy feeds (13.42 %), 3,910 in rejected channels (1.51 %), 325 in seed channels without a username (0.15 %); 1,263 with a text under 10 characters.
  - No cosine tells a topic from a non-topic — the best hit lies at 0.816–0.957 for every group of queries — which is why the spec has two shape rules and no floor.
  - `itgraph_bot` holds no `SELECT` on `tg_post_embeddings`, `yt_video_embeddings`, `yt_subtitle_chunk_embeddings`, `yt_subtitle_embeddings` or `yt_raw_subtitles`, and four columns alone of `yt_video_summaries`.
  - Telegram's own limits (the Bot API FAQ): about one message a second in a chat, and twenty a minute in a group. Every topic of the alert chat shares the second.
- **What the role does with secrets.** It makes none. The bot's Secret is rendered whole from inputs — the token, the database password, the subscriber list, the webhook's token — and `tasks/inputs.yml` refuses an input outside its form. A change in the Secret changes the pod's checksum annotation, which restarts the bot.
- **Alembic head** is `31947c9a5de9`. Production stood before it on 2026-12-21 (`tg_channels.lang` was absent there); the search's language filter reads that column, so this ships no earlier than that revision.
- **The end-to-end stand-in**, `deploy/ansible/e2e_telegram.py`, answers by name `getUpdates`, `getMe`, `getChat`, `sendMessage` and the three webhook calls. An edit of a message and the answer to a callback it does not answer as Telegram does.

## Goals / Non-Goals

**Goals:**

- Alerts keep their timing whatever strangers do: no search, application or onboarding reply holds back a send, and nothing of the bot touches the collection account.
- A search fits the bot's pod: the model and one block of the corpus, never the whole matrix.
- Every press under a results message is answered from memory, with no second read of the corpus and no second charge.
- Nothing a stranger types or is named reaches the database: a keyed hash and a count.
- The console's `itgraph search` reads and prints as it does today.

**Non-Goals:**

- A resident index in the bot, a vector index in PostgreSQL, a reranker, a search service of its own.
- Listing a post once however many channels reposted it.
- The bot's counters as series: the bot exports none today, which is a change of its own.
- Looking up an `@username` set after the application.

## Decisions

### 1. What the operator decided

`proposal.md` holds all of it under *Assumptions*. What the rest of this document builds on:

1. Ten lifetime queries for a chat not in `bot_subscriber_ids`; unlimited for a listed one, started or not.
2. A query's text is never written to the database.
3. The Telegram posts ranked are seed channels' alone — no vacancy feed, no channel without a username — and none under 10 characters; a query under two words is refused.
4. The trial count is keyed by a keyed hash; the secret is the bot's alone.
5. An application carries the applicant's name as a mention, an `@username` where one is set and the chat id, asks for nothing more, and never keeps an alert waiting. `✉️ Доступ открыт` under it tells the applicant.
6. `🔎 Похожее` ranks the corpus against the video as the radar represents it, with no model run.
7. A period counts back from the search; a date is Moscow's.

### 2. One ranking serves every filter and page — not covered by the requirements

A query is ranked once, into every list its rows could ask for: nine for Telegram posts and nine for videos — three periods by three languages — twenty at most in each. `All` sources merges the two lists of a pair, which is exact: the best twenty of a union lie among the best twenty of its parts.

What is ranked is held in memory as a **record**, keyed by the chat id and the message id of the results: the query's text, the moment of the search, and the lists. A press under that message is answered from its record, and the corpus is not read again for it. At most 500 records are kept, the oldest dropped first, and one lives no longer than a day. After a restart there is none: a press is answered «Эти результаты устарели…» and nothing is spent, as `bot-search` says.

The lists need each row's publication moment and, for a post, its channel's language and its text's length. They are read once per search, before the vectors: `tg_channels` (status, kind, whether a username is set, `lang` — some 4,500 rows); the posts' moments and lengths from `tg_raw_messages` joined to the embeddings (one scan; 1.2–1.5 s measured through the tunnel); the videos' moments and their channels' `lang` from `yt_raw_videos` joined to `yt_channels` (0.25 s).

*Alternative:* rank for the default filters only and rank anew on a press. Rejected: a press would cost what a query costs — the whole corpus read again. *Alternative:* an hourly cache of the moments and lengths. Left out of v1: it saves two seconds on a query, not on a press, and is one more thing to invalidate.

### 3. The search runs on a thread of its own, one at a time

A search is seconds of synchronous work — reading, decoding, matrix products. On the bot's event loop it would hold back the webhook's answers and the delivery of every alert for that long. So `bot/searching.py` owns one worker thread, and a search is a job on it.

- **One job runs and one may wait.** A third is refused with «Поиск сейчас занят…», and nothing is spent. A stranger has ten queries and a listed chat is the operator's, so the queue cannot grow by strangers alone.
- **The model is loaded on the first search, inside the thread,** and stays loaded. Until then the pod is what it is today, and alerts never wait on the model. A model that fails to load is logged, counted, and tried again on the next search; the user is told «Не получилось выполнить поиск…».
- **Each job runs under an event loop of its own, inside the thread,** with a `Database` of the bot's URL made for that job and disposed with it: an engine is bound to one loop, and the role's URL is the bot's. The statements of a job run under `statement_timeout` of 30 s, so a hung read ends as an error and not as a thread that never returns.
- **A handler waits at most 60 s** for its job, then answers the error copy. `🔎 Похожее` is a job on the same thread, and a press waits as a search does.

*Alternative:* the work left on the event loop. Rejected, as above. *Alternative:* a second Deployment for the search. Rejected: a daemon more to run, to police and to chart, for one thread's work.

### 4. The corpus is read by blocks — not covered by the requirements

`embed/search.py` gains `blocks()`: the statements `_scored` reads become a generator yielding one block of 20,000 rows at a time, and a block shorter than that ends the kind, so no count is read first. The console's `_scored` is written on top of it and keeps its one matrix and its output; `tests/test_embed_search.py` stays as it is.

`embed/rank.py` consumes a block and drops it. Per block the rows are made unit and scored against the one vector; then:

- **Posts:** a row whose text is under 10 characters is dropped, and each of the nine lists keeps its best twenty. Each list remembers its weakest kept score, and after the first blocks most rows are passed over by one comparison.
- **Chunks:** the best chunk of each video. A video's chunks are contiguous, and one cut by a block's edge is settled across the two.
- **Titles and summaries** (127,000 rows together) are read whole, as the console reads them.

At the end a video is one candidate, by the best of its four vectors, as in the console; the lists are trimmed; and `lines()` — the console's reader of what a line prints, made public, carrying a video's title for a chunk hit too, and asked for the chunk numbers named rather than a video's every chunk — is read once for the union of the lists' keys, 360 at most.

What a job holds at its peak is the model and one block: about 1 GiB in all, against the console's 2.5 GB.

*Alternative:* `COPY … (FORMAT BINARY)`, one buffer per block and no object per row. Held back as the first lever if the measured time wants it (Open Questions).

### 5. What the ranker leaves out, and where

- **Before the posts are read:** the channels kept — `seed`, not `vacancies`, a username set — are listed from `tg_channels`, and the posts' blocks are read with `channel_id` among them. Fifteen per cent of the posts' bytes are never read.
- **As a block is scored:** a post under 10 characters goes, by the length read with the moments.
- **A video's language** is its channel's `lang`, a post's its channel's `lang`, as the console narrows them.
- **`🔎 Похожее`** ranks through the same ranker with a single list — every source, language and period — and its video left out.

The console's search is untouched by all three: it lists what it listed.

### 6. The query's shape

A word is a stretch of text, split on whitespace, holding a letter or a digit — so «C++» and «3.14» are words and «—», «?» and an emoji are not. Fewer than two words, and the query is refused before the searcher is asked: «Напиши тему подробнее…», search mode stays, nothing is spent. The same for a subscriber: one word is not a topic for anyone.

*Alternative:* letting one long technical word through («Kubernetes»). Rejected: a rule in two parts, for eight queries in seventy-seven.

### 7. Two audiences, two routers

`build_dispatcher` keeps its one place where an outsider is first seen, and splits it by audience:

- **`configured`** — the alert chat and the listed subscribers' private chats. Every handler the bot has today moves into it, each behind the filter the dispatcher had for it all.
- **`public`** — private chats alone: `/start`, `🔍 Поиск`, `ℹ️ О боте`, `↩️ Отмена`, a query, plain text, and the presses on a results message's rows and on `🙋 Хочу ранний доступ`. Its filter is `F.chat.type == "private"`: in a group nothing of it matches.

The dispatcher includes `configured` first. A listed subscriber's chat is in both; a press on `👄 Топ комментариев` or `🔎 Похожее` is answered by the configured router, and a press on a filter row, matched by none of its handlers, falls through to the public one. A stranger's press on an operator's button never leaves the configured router's filter.

A command no handler knows — `/status` from a stranger, `/foo` — is not answered: the plain-text handler takes text that opens with no slash.

**Reply keyboards.** The default one is `🔍 Поиск` and `ℹ️ О боте`, resized and persistent. In search mode it is `↩️ Отмена` alone, with «Тема или вопрос» for the input's placeholder. Search mode is a set of chat ids in memory: a restart empties it, and a query typed after one gets the prompt to press `🔍 Поиск`; nothing is spent. `/start` ends search mode.

*Alternative:* one router, a filter on each new handler. Rejected: the docstring's own reason for the filter was that a handler added later inherits it instead of having to remember.

### 8. A results message begins as «🔍 Ищу…» — not covered by the requirements

A message carries one keyboard, a reply one or an inline one, never both. So the search does this: the query's answer is sent at once as «🔍 Ищу…» with the default reply keyboard — which is how the keyboard is restored the moment the query is taken — and when the ranking is back, that message is edited in place: into the results with their inline rows, into the empty copy with the filter rows when nothing matched, into the error copy when the search failed. A message the user deleted meanwhile has the results sent anew.

The spend follows the ranking, not the sending: one query is counted when the default list — every source, language and period — holds a hit.

*Alternative:* the chat action «typing» and a second message to restore the keyboard. Rejected: two messages for every search. *Alternative:* leaving `↩️ Отмена` standing after a search. Rejected: the spec restores the default keyboard.

### 9. Rendering

**A page** is HTML, one message, within 4096 characters and sixty entities, counted as every message of the bot is (`render.units`, `render.entities`). It opens with «🔍 <b>the query</b>», escaped and cut at 80 characters, and for a non-subscriber «Осталось запросов: N из 10»; then five items, two entities each:

- a Telegram post — `✈️ <a href="the channel">Channel</a> · 16 дек`, 160 characters of the post, «Открыть пост»;
- a video by its title or summary — `▶️ <b>Title</b>`, `Channel · 16 дек 2025`, «Открыть видео»;
- a video by a chunk of its subtitles — the same head, `⏱ 12:34 · Channel`, 200 characters of the chunk, «Смотреть с 12:34», which opens the video there.

Dates are Moscow's, the month as `янв`…`дек`, the year where it is not this one's. Titles, excerpts and names are escaped with the renderer's `_escape`; link previews are off.

**The rows** sit under the page: source, language, period, then pages where there are more than five results (`⬅️ Назад` · `📄 X/Y` · `➡️ Дальше`), then `🔍 Новый поиск`. An inactive «everything» choice carries `♾` and the active choice of a row `✅`. `📄 X/Y` is a button whose data is `q:x`, answered with nothing. A press's data is `q:s:<all|tg|yt>`, `q:l:<all|ru|en>`, `q:p:<all|7|30>`, `q:n:<page>` or `q:new` — within the 64 bytes the Bot API allows, and enough only with the record under the message it was pressed on.

**`ℹ️ О боте`** carries an inline keyboard and no reply one: «📄 Условия» and «🔒 Приватность», opening the `?lang=ru` pages, and for a non-subscriber `🙋 Хочу ранний доступ` on a row of its own. The default reply keyboard stands from `/start`, which brings it back for anyone who hid it. Its status line reads «подписка активна · поиск без лимита» for a started subscriber, and «поиск без лимита · радар начнётся после /start» for a listed chat that has not started.

The quota message carries `🙋 Хочу ранний доступ`, and a results message that brings a non-subscriber to 0 gains a row with it.

**No commands are set** with BotFather beyond what exists — not covered by the requirements: the reply keyboard is persistent and `/start` restores it.

### 10. Trial storage — not covered by the requirements

One revision after `31947c9a5de9`:

```
bot_search_trials
  account             text         PK       -- keyed blake2b of the chat id, 16 bytes as hex
  used                smallint     NOT NULL -- queries spent; never reset
  first_used_at       timestamptz  NULL
  last_used_at        timestamptz  NULL
  access_requested_at timestamptz  NULL     -- the application reached the operator
```

`db/bot_trials.py` reads and writes it:

- `trial_key(chat_id)` — blake2b of the chat id keyed with the secret, where `radar.subscriber_key` is the same hash unkeyed. `bot_subscribers` is not touched.
- `remaining(account)` — the limit less `used`, the limit where there is no row.
- `spend(account)` — one statement: a row with `used = 1`, or on conflict one more where `used` is under the limit, returning the new count. No row returned means refused, which is two devices at the last query.
- `was_requested(account)`; `mark_requested(account, at)` — sets the moment where it is null, and says whether it did.

The limit is a setting, `bot_search_trial_queries` (10), so that the copy's «10» is printed from one place.

**Grants.** `SELECT, INSERT` on the table and `UPDATE` on `used` and the three moments; `SELECT` on `tg_post_embeddings`, `yt_video_embeddings` and `yt_subtitle_chunk_embeddings`; and the columns the ranker and `lines()` name of `yt_subtitle_embeddings`, `yt_raw_subtitles` and `yt_video_summaries` — the last gaining `model_key`, `vec` and `vec_ru` beside its four. The metadata's tables the bot selects already.

*Alternative:* a column on `bot_subscribers`. Rejected: a stranger is not a subscriber, and the radar's claim reads that table.

### 11. The secret of the hash is an input — not covered by the requirements

`itgraph_bot_search_hash_key`: letters and digits, twenty to sixty-four — blake2b takes a key of 64 bytes at most — required, in the vault, `no_log`. `tasks/inputs.yml` refuses any other form with the passwords' rule. It reaches the bot's Secret as `BOT_SEARCH_HASH_KEY`, and `itgraph bot` refuses to start without it, as it does without its token. The synthetic input sets `a`, `b` and `e2e` each gain one, spelled fake. The inventories of the infrastructure repository gain it for the test environment, then for production: the operator's step, on the deploy.

*Alternative:* the role makes a key once and keeps it. Rejected: the role makes no secret today, and a value kept across runs is one more thing to carry. *Alternative:* deriving it from the bot's token. Rejected: the token turns over on its own schedule, and the hash would then be the token under another name.

### 12. Applications — not covered by the requirements

`bot/applications.py` holds a queue of at most 100 and a worker, which runs as a sibling of delivery and the listener under `supervise`.

- **Rate.** The worker sends one application each five seconds at most — twelve a minute, leaving the rest of Telegram's twenty to the chat's alerts — to the Telegram topic of the alert chat, through `Sender`. `Sender` turns Telegram's `RetryAfter` into `TooFast(wait)` as it turns a block into `Blocked`; the worker waits that long and offers the same application again, three times in all. An application whose third try fails is dropped with a warning.
- **Confirmed when delivered, not when pressed.** The user's «Заявка отправлена!» and the marker are written when the application has gone out. A restart empties the queue, and nobody is to be told of an application the operator never received. The worker is one task, so two presses of one account queue two applications and the second finds the marker and is dropped.
- **The press** is acknowledged at once, the callback answered with nothing. A queue already full is answered «Заявок слишком много…» and nothing is queued.
- **The text:** «Заявка на ранний доступ: <a href="tg://user?id=ID">Имя Фамилия</a> · @username · ID 123456789», and «без @username» where none is set — the name, the username and the id read off the update. The button `✉️ Доступ открыт` carries `ea:<id>`. The id is in the text to copy and in the button to press, and in no table. After delivery the button is taken off the message that carried `🙋 Хочу ранний доступ`.
- **Nothing is looked up.** The Bot API is asked for nothing a press does not already carry, and the collection account is never asked at all.

*Alternative:* sending in the handler. Rejected: a flood would be a herd of waiting handlers, all retrying into the one chat.

### 13. `✉️ Доступ открыт`

A handler of the configured router, on `ea:<id>`.

- **The chat is listed:** «Доступ открыт…» is sent to it, and the button is taken off the application — one message, and a second press finds nothing to press.
- **Not listed:** the callback is answered «Этот чат ещё не в списке — сначала добавь его ID в `itgraph_bot_subscribers`», and nothing is sent.
- **Telegram refuses** (the applicant blocked the bot): the callback says so.
- **Inside the radar's quiet hours** (02:00–07:00 Moscow by default) the press sends nothing and is answered so — not covered by the requirements: `bot-subscriptions` sends a subscriber nothing in those hours, and this is a message nobody asked for at that hour. The operator presses again after seven.

No `getChat`: nothing in v1 needs an `@username` the application did not carry.

### 14. `🔎 Похожее`

A handler of the configured router, on `sm:<video id>`. The video's vectors come by `db.yt_radar.video_vectors`; the query is the radar's blend (`yt.radar.SUMMARY_WEIGHT`, `embed.radar.blend`), or the title's alone where no summary is stored. The ranker runs on the searcher's thread with one list, the video itself out, and five results are replied to the alert's message, with no filter rows; nothing similar gets the short copy.

The radar's message is sent with the keyboard `🔎 Похожее`, and `_put_radar_buttons` edits it to `🔎 Похожее`, `👄 Топ комментариев` on one row. A message sent before this release keeps the keyboard it has: its copy is marked, and no pass edits it again.

### 15. The pod — not covered by the requirements

The bot's container requests `memory: 1Gi, cpu: 100m` and is limited to `memory: 1.5Gi, cpu: 2`, and carries `OPENBLAS_NUM_THREADS=1` and `OMP_NUM_THREADS=1`: the matrix product over 1.1 million rows is a third of a second on one core, and a BLAS pool of the node's every thread under a quota of two is the slow case. The probes and the network policies stay as they are — the bot reaches what it reached. The values are starting ones, measured on the test environment at apply (Open Questions).

### 16. What is counted

`BotStats` gains `searched`, `spent`, `refused`, `failed_searches`, `similar`, `applications` and `applications_dropped`, printed with the rest when the process ends. A search's duration is logged at info. Every failure is a warning in the log, naming a chat by its keyed hash alone — never its id, its name or what it typed.

### 17. The restore and the documents

- `files/neutralise.sql` deletes `bot_search_trials` beside `bot_subscribers`: a copy's trials are no one's. `files/readback.sql` counts the table among what must be empty.
- `docs/privacy.html`, both languages: the bot answers anyone; it keeps a keyed hash of the chat id and the number of trial queries spent, and nothing of what was typed; on `🙋 Хочу ранний доступ` it sends the chat id, a mention of the profile and the `@username` where one is set to the operator's private group. `docs/index.html`: the closing paragraph that says itgraph is no public service and has no sign-up, in both languages. `docs/terms.html`: as the proposal lists.
- `src/itgraph/README.md`: the public part in the bot's section — the table, the grants, the two settings. `deploy/runbook.md`: the input, and the step by hand at BotFather.
- **BotFather, by hand,** before the release is promoted: About and Description from `proposal.md` (*Target Bot Copy*). No command is set.

### 18. How it is tested

- **The pure modules** — the query's shape, the lists and the paging, the rows, the rendering, an application's text, `trial_key` — directly.
- **The ranker:** `embed.rank` on a `_test` database with a dozen texts whose vectors `tests/embedfakes.FakeEmbeddingModel` makes. The coverage rules and the nine lists are asserted there, once.
- **The trial table:** under `SET LOCAL ROLE itgraph_bot`, with `has_column_privilege` for every column the ranker names, as `tests/test_alert_summary_added_role.py` does.
- **The handlers:** through `build_dispatcher`, with the offline session, a fake `Searcher` answering prepared rankings and an `Applications` whose clock is the test's. Every scenario of `bot-search` and `bot-subscriptions`, once, at the dispatcher.
- **The role:** the input's form refused; the Secret carrying the key; the env and the resources rendered — by the whole-run tests the other inputs have.
- **The suite:** the stand-in learns `editMessageText`, `editMessageReplyMarkup` and `answerCallbackQuery`, and `e2e.sh` a block — a `/start` from an unlisted chat, a query posted through the webhook and answered with a hit the real model finds among the block's embedded texts, a press on a filter row editing the message, the count written under `itgraph_bot`'s grants, an application reaching the topic.
- **The console:** `tests/test_embed_search.py` untouched and green.

## Risks / Trade-offs

- **[A search takes seconds — four to eight expected in the cluster, unmeasured]** → «🔍 Ищу…» stands in its place; measured on the test environment. The first lever is reading a block as one `COPY` buffer, the second a resident index, 1.2 GB more in the pod.
- **[A flood of searches]** → one at a time and one waiting; a third refused, nothing spent; a stranger has ten.
- **[830 MB read from the database per search]** → one at a time; a read, which blocks nobody; the nightly job reads the same tables for its own reasons.
- **[The model does not load]** → the bot is up and alerts go; searches answer the error copy; a warning and a counter.
- **[Memory: 0.7 GB more on the first search, in a pod limited to 512Mi today]** → 1.5Gi, measured; an OOM restarts the pod, and alerts resume with it.
- **[A restart forgets every results message]** → the stale answer, nothing spent. The same words typed anew are a new query and are charged as one: honest, and rare — a restart is a deploy.
- **[A mention may not open the profile of a user outside the chat]** → checked once on the real bot before release; where it does not, the application shows the `@username` and the id, as the proposal says.
- **[Under a flood a confirmation is late]** → the user waits; nobody is told of what was not sent.
- **[The index is a day old]** → as it is for the console; a period counts from the search.
- **[Reposts of one post take neighbouring places]** → not solved here.
- **[No series, no alert on a search that always fails]** → as for every counter of the bot today.
- **[Production's database before `31947c9a5de9`]** → `alembic upgrade` runs before the bot starts, in the same deploy.

## Migration Plan

1. In the infrastructure repository, before the deploy: `itgraph_bot_search_hash_key` in the test environment's inventory, thirty-two random letters and digits; then in production's, its own.
2. Deploy to the test environment. `alembic upgrade` creates the table and the grants; the bot restarts with the key. A search is run by hand from an unlisted account, with the pod's memory and the logged duration watched.
3. BotFather, by hand: About and Description.
4. Promote. The next day, the first searches' durations and the pod's memory settle the limit.

**Rollback:** the previous release again. The table stays with its rows, unread; strangers are ignored again; the key stays in the Secret, unused.

## Open Questions

- **The pod's memory limit and a search's time**, measured on the test environment at apply. The approach does not turn on them: under 1.5Gi the limit comes down, near it, it goes to 2Gi.
- **Whether a block is read as one `COPY` buffer:** yes if a search measures above eight seconds there.
