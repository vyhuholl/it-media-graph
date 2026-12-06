# Design

## Context

See proposal.md — Why. What shapes the approach, measured on production on 2026-12-06 as aggregates and with the vendors' own vocabularies on the developer's machine:

- **The stock.** 69,214 videos of 27,820 hours; with a track about 67,000. Searchable tracks stored that evening: 6,522, of 136 million characters and 2,733 hours — English 117.6 million characters, Russian 18.9 million. An English track is p50 6,900 characters, p90 50,000, p99 122,000; the longest is 1.67 million, and 13 tracks are over 600,000 — 0.2 % of them. About 82 hours of video arrive a day, about 220 videos with a track.
- **Tokens.** GLM-4.7-Flash's vocabulary on lowercased text without punctuation: 4.72 to 5.72 characters a token in English, 3.42 to 4.53 in Russian. The real tracks are about 10 % denser than the reference texts — 74,720 chunks over about 136 million characters is about 4.0 characters an e5 token, against 4.25 to 4.96 on the English reference — so the stock is about 290 to 330 million input tokens, the increment about a million a day, and at 300 tokens a summary the output about 20 million for the stock.
- **The window.** The embedder's 507 usable tokens hold, with an allowance for punctuation, about 270–300 Russian or 350–390 English words of prose. A summary of 120 words is never cut by the rule that embeds a long text from its head.
- **The model.** GLM-4.7-Flash: free for input, cached input and output; a context of 200K; concurrency 1 on the operator's account, its other limits published nowhere. Its error table names the answers: `1302` a rate limit on requests, `1305` an overload, `1308` and `1310` a usage limit that names when it resets, `1113` no balance, `1313` an account flagged under the Fair Usage Policy — all answered as 429. Thinking is on by default for the series. The address is OpenAI-compatible, `https://api.z.ai/api/paas/v4/`, and a Standard API Key spends no Coding Plan quota.
- **What exists.** The subtitles pass: one video at a time, a run's bound, a daily ceiling and a monthly budget read afresh before each video, a halt that only `--resume` ends, a run row written once at the end. `db/embed.py` works out a video's searchable track — English first, one row kept a video — and selects by a missing row or a row of another track, reading or model. `embed/search.py` reads each kind in blocks and lists a video once, by its title or its best chunk. The role renders a job where its key is, a Secret a workload, a console variant a route, and refuses a key where nothing collects. The exporter may select four columns of a run.
- **The language bias.** Measured on 2026-12-03: a passage in the query's language scores 0.011 to 0.032 above the same passage in the other one, against a margin of 0.04 to 0.06. A summary in its track's language inherits it, as a chunk does.

## Goals / Non-Goals

**Goals:**

- Every stored track summarized once, in its language, as prose one vector holds whole.
- The summary searchable as the video's own text, beside what finds the video today.
- The stock taken slowly, under ceilings that start at zero, and stoppable by one answer.
- Nothing of the operator's leaving the host; the provider changed by inputs alone.
- The pass watched by the shared monitoring like every regular job.

**Non-Goals:**

- A summary split in parts for the longest tracks, or one of a video without a track.
- A summary in the bot, in a weekly list, or of a Telegram post.
- A measure of quality other than the pilot's reading; a correction of the cosine between a short summary and a long chunk.
- One run at a time across a scheduled run and one by hand.

## Decisions

### 1. What the operator decided (2026-12-06)

- The summary is for search, and is written in the language of its track.
- GLM-4.7-Flash first, with the provider, the model and the key as inputs; a paid model only under a monthly budget, and the free routes first.
- Videos the poll loop still tracks are summarized before the stock; the stock is switched on by an input.
- A video is summarized again when its track changes, as it is chunked again.
- The format, on my recommendation, which she took as proposed: connected prose of a few sentences, at most 120 words, with no JSON and no bullet points. e5 ranks a query against a natural passage; a list of keywords is nearer a title, which already has its vector. One text is all search reads, so fields nobody reads would be ballast, and structured output is not on every free model — with the provider in configuration the transport is the least common denominator. Longer than 120 words dilutes the subject; the chunks carry the detail.

### 2. What a request carries — **not covered by the requirements**

The video's title, its description and its track's lines joined in order without their timings: one system message with the instruction, one user message with the three. The description is sent because it spells names as the creator wrote them and carries the chapters, for about 250 tokens a video — 5 % of the input. No timing is sent: one a line would be a third of the text for nothing a summary needs. Sound tags stay as they stand. The channel's title is not sent: a summary of what a video says does not need whose it is, and a result line prints the channel.

The instruction asks for the track's language by name, three to five connected sentences, the limit in words, the subject and the conclusion with things named as the text names them, and no list, heading, greeting, restated title or verdict on the video. `temperature` is 0.2, so that one track gives much the same summary twice; `max_tokens` is four times the word limit, since Russian spends near two tokens a word. The instruction's wording lives in the code and is what the pilot calibrates.

### 3. The provider is three inputs and an extra body — the operator's decision; the extra body **not covered by the requirements**

`youtube_summaries_base_url`, `youtube_summaries_api_key` and `youtube_summaries_model`, sent as an OpenAI-compatible chat completion with a bearer key. Any provider with that shape is one change of inputs away: Z.AI, OpenRouter, DeepSeek, Alibaba. GigaChat is out: an OAuth handshake, one stream and a blacklist of topics are code of their own for a fallback.

`youtube_summaries_request_extra` is added to the body, for a switch of the provider's own. The role's default for the default provider is `{"thinking": {"type": "disabled"}}`: thinking is on by default, and reasoning is output tokens — time at a concurrency of one, money on a paid model — that the summary does not use. The first three videos of the pilot say whether the switch is taken; an unknown parameter is a 400 on every request, and three refusals in a row end a run at once.

Rejected: a setting a switch, one per provider — a new field for every quirk, where one JSON object serves all of them.

### 4. Three tables and one type — **not covered by the requirements**

```
yt_video_summaries                       one row a video: the summary a model wrote
  video_id        text          PK
  lang            yt_subtitle_lang       FK (video_id, lang) -> yt_raw_subtitles, ON DELETE CASCADE
  track_read_at   timestamptz            the reading the summary was made from
  summarizer_key  text
  text            text
  input_tokens    integer
  output_tokens   integer
  summarized_at   timestamptz
  vec             bytea        NULL      384 float16 little-endian, once embedded
  model_key       text         NULL      the embedding model
  embedded_at     timestamptz  NULL

yt_summary_reads                         one row a video: its attempts under one track and one model
  video_id        text          PK, FK -> yt_raw_videos ON DELETE CASCADE
  lang            yt_subtitle_lang   \
  track_read_at   timestamptz          > the track and the model its counts are about
  summarizer_key  text             /
  failures        integer       0      the route's: a timeout, a connection, a 5xx
  refused_at      timestamptz   NULL
  reason          text          NULL   the provider's or the pass's, never a person's
  last_attempt_at timestamptz   NULL   what the day's ceiling counts; indexed

yt_summary_runs                          one row a run
  id                        bigint PK
  started_at, finished_at   timestamptz
  outcome                   yt_summary_run_outcome   complete | rate_limited | halted | failed
  videos_due, videos_summarized, videos_refused      integer
  requests                  integer
  input_tokens, output_tokens                     bigint
  error                     text
  wait_until                timestamptz   NULL
  resumed_at                timestamptz   NULL
  started_at indexed
```

**Why the vector is on the summary's row.** A summary is one text that changes only by being replaced, whole, in one write — so that write clears the vector in the same transaction, and the embedding job selects the rows whose vector is missing or of another model. No hash, as a title needs because a refresh may change it; no table of its own. The vector is written onto the row by the moment the summary was written — `summarized_at`, which every replacement moves — so a summary replaced between the job's selection and its write is left for the next run, never given a vector of the text it replaced. The two models on one row are named apart: `summarizer_key` wrote the text, `model_key` embedded it — the name every embedding table gives the model of its vector.

**Why a read row names the track and the model.** A failure made against one track says nothing about the next, nor about another model's chances. The selection joins on the three, so a row of another track or model counts as no row and nothing has to be reset when a track is replaced.

**Why the tokens are counted on the run.** The monthly budget needs the tokens of the last thirty days, which is a sum over moments; a run holds its spend as a subtitles run holds its bytes. A run killed before its end leaves no row and its tokens uncounted — at most one run's bound of requests, 150, which the budget's headroom carries.

**Why `reason` is no note.** The restore clears what a person wrote, by a column's name ending `_note`. This one holds what the provider or the pass said, as `yt_subtitle_reads.reason` holds YouTube's.

Both keys cascade: a video YouTube stops returning takes its summary and its record, a track removed on its own takes the summary made from it and the video is due again from its other track. The reader takes the three through its default privileges. The downgrade drops three tables and one type no other table uses; what they held is derived, and costs quota to make again, so the dump taken before the migration matters here more than it did for embeddings.

### 5. What is due, and in what order — the fresh before the stock is the operator's decision; the rest mirrors the subtitles pass

Due is a video of a seed channel whose searchable track has no summary row of its language, its reading's time and the configured model, and no refusal under the same three. While the backfill is off, only a video the poll loop still tracks — inside `youtube_watch_horizon_days` of its publication or its broadcast's end, as the subtitles pass counts it. The order: inside the horizon before past it, never failed on the route before failed, longest first, newest first among one length. Longest first covers the most hours for a ceiling counted in videos, and leaves the short tail if the stock is ever abandoned.

Rejected: shortest first, which buys the most videos for a quota counted in tokens — it also puts the hardest videos, the ones nearest the window, in the very first run.

### 6. The ceilings — **not covered by the requirements**

`youtube_summaries_run_videos`, 150: about ten seconds a video at a concurrency of one — my estimate, not a measurement — so about 25 minutes, inside the Job's 55. `youtube_summaries_daily_videos` and `youtube_summaries_monthly_tokens`, both 0: nothing is asked until the operator sets both, and each is read afresh before every video. A run by hand with `--limit` ignores both, and what it asks for counts towards both, as the subtitles' ignores the day's: its limit alone bounds it. The budget's default of 0 would otherwise ask nothing by hand for ever, and the pilot is run under ceilings still at zero. A video counts as asked when a request was made for it, whatever came of it, and once; a track too long to send is not asked for and does not count.

At 2,400 videos a day the stock is about 28 days; at 1,000, about 67. Both are the operator's to choose, and the free tier's unpublished limits to allow.

### 7. The five ways a request can end — the wait and the halt are the operator's decision; the rest **not covered by the requirements**

| The answer | The run | The video |
|---|---|---|
| 200, an answer that can be stored | reads on | its summary stored, and its read row left with neither a failure nor a refusal |
| 429, none of the halting codes | ends `rate_limited`; `wait_until` is the later of 30 minutes and `Retry-After` | still due: only the moment it was asked for is written, for the day's ceiling — no failure, no refusal |
| 401, 403, or a 429 whose error code is in `youtube_summaries_halting_codes` | ends `halted`; nothing until `--resume` | the same: still due, only the moment written |
| any other 4xx answer, and a 3xx; a 408 is the route's failure | the first as a 400 is; the second as a 5xx is | as the row it follows |
| 400; an answer empty, cut off or over three times the limit; a track too long or with nothing to say | reads on, and the third refusal in a row ends the run `failed`, naming the three | refused, with the reason: not asked again while its track and model stay |
| a timeout, a connection that fails, a 5xx | the first on a video ends the run `failed`; the second reads on | the first: one failure, still due, after those that never failed; the second: refused |

A run that starts inside the wait asks for nothing and is recorded as the last one was, with the same `wait_until`: the series then says the pass is waiting, not that it completed.

**The statuses the spec does not name — not covered by the requirements.** A 4xx that is not 401, 403 or 429, and a 3xx left unfollowed, are a request this provider will not take, as a 400 is: refused, and three in a row end the run — a wrong address or a wrong model's name is mended by the inputs and costs three videos, which `--retry` brings back. A 408 is the provider's own timeout: the route's failure. A 2xx that is not an answer — not JSON, no choice, no text — is an answer that cannot be stored.

**Why a 429 is waited out and not halted.** The subtitles pass halts on one because YouTube's 429 is a verdict on an exit that is one of a kind. A provider's 429 is how it says a cap is reached: it names no fault, and under a free tier it will come every day that the cap is below the stock. Halted is for what waiting cannot mend — the key refused, the account flagged (`1313`), the balance spent (`1113`), which is what the two default halting codes are.

**Why a fixed wait.** With an hourly schedule, 30 minutes skips one run. A cap that resets once a day costs about sixteen requests a day to learn; doubling would save a dozen of them and cost a chain of runs to keep it straight. A `Retry-After` is honoured where it is longer.

**Why a refusal is final and a failure is not.** A provider's refusal of a request, or an answer the pass cannot store, would come again for the same text; asked every run, a few hundred such videos would spend the day's ceiling on nothing. A route's failure may be the provider's bad minute, so it is counted and not held — and from the second on one video the video is refused and the run reads on, so that no one video ends run after run, as one video ended every subtitles run on 2026-12-05 and 2026-12-06.

**Why three refusals in a row fail the run and do not halt it.** What is refused whatever the video is the pass's own fault, in its request or in what it accepts; it is mended by a release, and the run after a release needs nobody to resume it.

**Why `--retry`.** A refusal belongs to a track, a model and a day. A prompt corrected or a limit moved should reach the videos refused before it, and the operator's own database role writes nothing.

### 8. A track too long for one request is refused — **not covered by the requirements**

`youtube_summaries_max_chars`, 600,000: the model's 200K tokens at three characters a token, the densest measured for Russian on its vocabulary. Today that is 13 of 6,576 tracks.

Rejected: a summary in parts, each summarized and their summaries summarized again — a second shape of request, a second place to fail and to pay, for a handful of videos that stay findable by their title and their chunks. A raised limit and `--retry` reach them if that changes.

### 9. The summary is a video's third vector — the operator's decision; where it lives **not covered by the requirements**

`db/embed.py` gains a fourth selection beside posts, videos and tracks: summaries whose vector is missing or made by another model, read in batches of `BATCH` and embedded as passages, interleaved with the other three. A summary written in the day is searchable from the next night's run.

`embed/search.py` gains a third YouTube kind, read in blocks by `video_id`, its row ranked only where `model_key` is the query's model. A video is one candidate by the best of its title, its summary and its best chunk; a candidate found by its summary has the title's key of one, so its line prints the title and a link without a time. The search's memory grows by one matrix of about 67,000 rows at the stock's end — 50 MB — inside the ceiling that holds to next year.

### 10. The role — **not covered by the requirements**

- **Inputs.** `itgraph_yt_summaries_api_key`, `itgraph_yt_summaries_base_url`, `itgraph_yt_summaries_model`, `itgraph_yt_summaries_request_extra` — the provider, four together; `itgraph_yt_summaries_daily_videos`, `itgraph_yt_summaries_run_videos`, `itgraph_yt_summaries_monthly_tokens`, `itgraph_yt_summaries_backfill_enabled` — the pacing; `itgraph_yt_summaries_schedule`.
- **Two objects, so that a change restarts nothing.** The provider's four are the Secret `itgraph-yt-summaries`, read by the summaries Job at each run it starts. The pacing's four are in the ConfigMap and left out of the long-running workloads' checksums, as the subtitles' are. The key is refused where collection is off, with the YouTube key — which is also what keeps a restored copy from the provider (`database-backups`, "A Restored Copy Acts On Nobody"): the role holds that requirement true, and the delta names the pass in it rather than adding a mechanism.
- **The CronJob `itgraph-yt-summaries`**: hourly at :27, a minute no other job takes; a starting deadline of 1800 and an active one of 3300, as the subtitles'; labels database and internet. A provider's addresses are neither few nor stable enough to name, so the label is the bot's: everything outside the private ranges. Rendered only where the key is; without one, no job, no Secret and no console variant, and both are retired by name.
- **The console variant `--summaries`**: `scripts/on-host.sh --summaries <command>` runs in a Job that reaches the database and the internet, holding the provider's Secret and no Telegram credential — the pilot's door. A long run by hand is left to its Job with `--detach`, as any other command's is.

A run by hand while the schedule's runs are active is two callers for a concurrency of one: the provider answers the second with a 429 and that run waits. The runbook says to run by hand while the day's ceiling is 0, which is its default.

### 11. What leaves, and what it names

The first workload to send what was collected to a party other than Telegram and YouTube in clear: public titles, descriptions and transcripts, over TLS from the host's own address, through neither proxy and with no cookie and no token of YouTube's. Nothing a person wrote into the database is read for a request.

A summary is text, and names no person in the sense the `personal-data` spec gives the words: an account, a mention by id, a name signed under a post or carried by a forward, a list of ids. A speaker's name inside a transcript stays as received, as a post's text does. So the summary joins neither the collector's rule nor the restore's read-back.

### 12. Two series, as the subtitles pass has — **not covered by the requirements**

`itgraph_youtube_summaries_last_run_timestamp_seconds{outcome}` over the four outcomes, and `itgraph_youtube_summaries_halted`, worked out at scrape time from a run's moments and outcome alone. The revision grants the exporter those four columns and no other, as the subtitles revision does. `rate_limited` is an outcome of its own, and not a note on a complete run, so that a pass waiting on the provider's cap is told from one that fails — on a graph, and by an alert's expression. The rule and the graphs are the infrastructure repository's, where every regular job's are.

### 13. Summaries stay in the dumps — **not covered by the requirements**

They are derived, and not free to make again: quota on a free model, money on a paid one. Every full dump carries them — about 100 MB at the stock's end — and a restore is not completed by a run. The off-site budget is read against that before the release.

## Risks / Trade-offs

- [Quality is unmeasured: preambles, a wrong language, a list despite the instruction, a hallucinated name] → the pilot: 3 videos by hand, then about 200 across the lengths and both languages, read through the tunnel; the instruction is calibrated, and `--retry` brings the refused ones back.
- [The free tier's other limits are unpublished] → concurrency 1 is honoured by never having two requests at once; every other cap arrives as a 429, which ends the run, is waited out and is written on the run with the provider's message.
- [`thinking` may not be the switch this model takes] → an unknown parameter is a 400 on the first three videos; `youtube_summaries_request_extra` is one input to blank.
- [The provider does not serve the host's country, or flags the account under its Fair Usage Policy] → a 403 and the code `1313` both halt until a person resumes; nothing is retried and no other key or address is tried.
- [A model change makes the whole stock due again] → it is what the operator chose, as with embeddings; the stock is redone only while the backfill is switched on, and the monthly budget bounds what it costs.
- [A short summary outscores a long chunk and a title on cosine] → read on real lists once some thousands are embedded; a normalisation within a kind is a later change's, as it was for chunks.
- [A Russian query against an English summary, and the reverse] → the measured bias, inherited from the track's language, which the operator chose; `--source` and SHIFT remain where they were.
- [Full dumps grow by about 100 MB] → the off-site tiers are read before the release.
- [Two runs at once, a scheduled one and one by hand] → the provider's 429 ends one, which waits; by hand is run with the day's ceiling at 0.
- [The test environment never runs the pass, having no key] → the pass is covered by its tests with a stand-in for the provider, and the role's rendering by the role's tests and the e2e; the first real requests are the pilot's, by hand.

## Migration Plan

One Alembic revision creates the three tables and the type and grants the exporter four columns; nothing is backfilled. Deploy order is the usual: the image, the role at the new tag in the test environment first — where no key is configured, so nothing of the pass is rendered and the migration is all that happens — then in production with the key and the provider's settings in the vault and both ceilings at 0. Rollback is a restore of the pre-migration dump; what the tables held costs quota to make again.

Operator steps after the release: the pilot by hand through `--summaries`, a reading of it, the day's ceiling raised, the backfill switched on; a panel and an alert for the two series in the infrastructure repository.

## Open Questions

- The instruction's wording, and whether 120 words is the right length — the pilot, then real lists.
- Whether GLM-4.7-Flash takes `thinking` disabled, and what else its free tier caps — the pilot and the first 429s.
- The alert's threshold for runs that are rate-limited, halted or failing for long, and the graphs — the infrastructure repository's.
