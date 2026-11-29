# Design

## Context

See proposal.md — Why. What shapes the approach:

- **The route.** The namespace holds one xray proxy, `itgraph-proxy`: SOCKS5 on 1080, password-protected, exactly one outbound and no routing section, so that an unreachable exit fails a connection instead of sending it from the host's own address (`vars/main.yml`, `__itgraph_proxy_config`). The pods that may reach it carry the label `itgraph/telegram: true` (`__itgraph_may_reach_proxy`), and its settings reach a pod from Secret `itgraph-telegram` as `PROXY_*`, beside the Telegram API credentials. `tasks/exit_check.yml` reads the address the internet sees through the proxy and fails a deploy where it is the host's own; `tasks/route.yml` reads the route line the collector logs.
- **YouTube jobs.** Every CronJob is one entry in a list in `vars/main.yml` and rendered by one template; the YouTube ones exist only where a key is configured (`__itgraph_has_youtube`), and what has left the templates is deleted by name (`__itgraph_retired_youtube`). A test environment has no key, so none of them is rendered there, and `deploy/ansible/e2e.sh` runs without a key.
- **What the probes of 2026-11-29 showed.** From the operator's exit, yt-dlp 2026.10.26 returned the track of three seed videos with "PO Token Providers: none", no plugin and no sign-in; requests of our own to the same endpoints were refused with "Sign in to confirm you're not a bot", and on two videos of three the `web` client was too. By default yt-dlp made seven requests a video: the watch page (1.5–2 MB), the player answer of `tv_samsung` and then of `visionos`, the player script, an HLS manifest, then the tracks. The script challenge failed on all three and the tracks came anyway. The automatic track was there at 31 hours as at thirteen months. json3 is about 20 bytes to a character; the track's plain XML is about seventeen times smaller and holds just the lines. Three seed videos had an automatic track and no other; `--sub-langs "en,en-orig"` saved the same file twice.
- **What the engine offers, read from its source.** Extractor arguments `player_skip` (`configs`, `js`, `webpage`, `initial_data`) and `skip` (`hls`, `dash`, `translated_subs`) cut requests; with neither `writesubtitles` nor `writeautomaticsub` set, the result lists each track's address per format and downloads nothing. When every client is refused it raises YouTube's reason, marked as expected; a failure to parse is raised unmarked. Its debug banner prints the proxy map with whatever credentials the URL carries. Its retries default to ten.
- **The rules that bind.** AGENTS.md's Architecture invariants name the three rules of this collection (`7a2634a`). `collection-monitoring` lets the exporter read of a run only its moments and its outcome. Each workload holds only its own secrets; egress is denied unless a label names it. The image has a read-only root and no `uv`. `tests/test_deploy_role.py` holds the schedule, the secret and the label of every workload in tables. The restore's read-back and `files/neutralise.sql` concern notes and what would act on restored data; subtitles are neither.

## Goals / Non-Goals

**Goals:**

- One track a video, stored as lines with timings, through a route that can be dropped without touching the collector's.
- A pass whose every request is deliberate: counted, paced, bounded by a ceiling and a budget, and stopped for good by the first sign that YouTube objects.
- Nothing of the collector's objects changes: not its proxy, its labels, its Secret, its checks.
- Everything the role can prove without a key is proven by its tests; what needs the exit is proven once, by hand, in production, before the schedule reads anything.

**Non-Goals:**

- Embeddings or search over the lines.
- Removing the watch page from a video's cost, or a minimum length for the videos read: both are measured first (Open Questions).
- A phase of the end-to-end suite with a key.
- Any retry, by the pass or by the engine on its behalf.

## Decisions

### Decision 1: A second proxy as a second Deployment, each with one outbound

`itgraph-proxy-youtube` is a Deployment and a Service rendered by the same template as the collector's proxy, from a list of two: the template states "exactly one outbound and no routing" once, and each proxy gets its own Secret for the configuration (`itgraph-proxy-youtube`), its own password and its own outbound. Pods that may reach it carry `itgraph/youtube: "true"` (`__itgraph_may_reach_youtube`); two network policies open it to them and to nobody else, beside the collector's two, which do not change.

The job's `PROXY_*` come from a Secret of its own, `itgraph-youtube-exit`. The collector's Secret `itgraph-telegram` keeps `PROXY_*` where they are, and the collector's spec is not touched: the job would otherwise need the Telegram API hash, and splitting the collector's Secret would change its pod for this change's sake.

- *One proxy with two inbounds and a routing rule?* Rejected: a routing section is what the role forbids on purpose — one mistake and a workload leaves by the other's exit, or by the host's own address.
- *The collector's proxy as it is?* Rejected by the operator; it also could not be changed or dropped alone.

**Inputs.** `itgraph_proxy_outbound_youtube` (a dict, required, `no_log`) and `itgraph_proxy_password_youtube` (required, `no_log`, 20 or more letters and digits). `tasks/inputs.yml` checks the second password's form and the second outbound as it checks the first: `blackhole` exactly where the environment does not collect, never empty and never `freedom`. With defaults: `itgraph_subtitles_daily_videos` (0), `itgraph_subtitles_run_videos` (150), `itgraph_subtitles_monthly_gigabytes` (250), `itgraph_subtitles_backfill_enabled` (off); and the schedule `itgraph_yt_subtitles_schedule`, `7 * * * *`.

**Where no key is configured**, the second proxy, its two Secrets and the job are not rendered, and `__itgraph_retired_youtube` deletes them by name if a run finds them. Their network policies are rendered everywhere, like `itgraph-reach-internet`: a policy selects by label and selects nothing where nothing carries it.

**The exit check** reads the address seen directly once, then through each proxy that exists; the second is checked where a key is configured, and nowhere else. No address is printed, as now. The run follows the second proxy's rollout as it follows the first's, and the lists of Deployments a run reads name it only where it is rendered.

### Decision 2: A CronJob of its own, hourly, where a key is configured

`itgraph-yt-subtitles` runs `itgraph yt subtitles` at seven minutes past every hour — a minute no other job takes — with `starting_deadline` 1800 (a run missed while the host was off starts within the half hour) and `active_deadline` 3300. It carries the labels `itgraph/database` and `itgraph/youtube`, and no `itgraph/internet`: the Data API is not its to reach. It reads the configuration, the database's Secret and `itgraph-youtube-exit`.

- *A step at the end of `yt refresh`?* Rejected: the refresh has the Data API's route and the general pool; it would need the second Secret and label, and a halt of the subtitles would stop the late readings and the comments.

**The arithmetic of the bounds.** A trimmed video is four requests about three and a half seconds apart, so about 14 seconds; 150 videos are about 35 minutes, inside the deadline with room for a slower exit. Twenty-four runs of 150 are 3,600, above the agreed ceiling of 3,000, so the ceiling can be raised to that without another release. A run that dies at the deadline leaves no record, as any run that dies; what it read is recorded video by video, so the ceiling — counted from the reads, not from the runs — stays exact, and only its bytes are lost.

### Decision 3: The engine does the handshake; the track is fetched by the project's own client

yt-dlp is used as a library, for one video at a time, in a thread (`asyncio.to_thread`), to work out which tracks a video has and where they are. Its parameters: `skip_download`, neither `writesubtitles` nor `writeautomaticsub` (so nothing is written), `noplaylist`, `quiet` and `no_warnings`, a logger of ours that passes warnings and nothing below (Decision 10), no cache directory, every retry count at zero, `sleep_interval_requests` at the gap, the socket timeout already a setting for the Data API, an output template under `/tmp` that is never used, `proxy` as `socks5h://` with the credentials — the engine has a SOCKS implementation of its own — and `player_skip=js`, `skip=hls,dash,translated_subs`.

The pass then picks the track (the generated one's language is the video's; a track written by hand in it wins; without a generated one, the first in YouTube's order), takes its address, drops `fmt` and `xosf` as the engine does when it builds its own, and fetches it with httpx through the same proxy, with the client's own `User-Agent`. The answer is XML: one `<text>` to a line, with `start` and `dur` in seconds. A track whose address carries `exp=xpe` or `exp=xpv` marks a token as required and is not asked for.

- *A client of our own for the handshake?* Rejected on the evidence: three clients asked bare were refused or asked for a page reload.
- *The engine as a subprocess?* Rejected: the proxy's credentials would be an argument, visible to a process listing, and its output would be the CLI's.
- *Letting the engine download the track?* Rejected: it writes files, in json3 at twenty bytes a character, with retries of its own, and the status of that one request — the one whose answer is stored — should be the pass's to read.
- *The engine's own downloader for the track, in the library?* It would do; httpx is the project's one client, and counting its bytes needs no private attribute.

**Dependencies.** `uv add yt-dlp` asks for no extra: the track needs none of what `[default]` brings — the challenge scripts are for the player script, which is skipped. Whether the bare package fetches through SOCKS in the image is checked at the image's build and by the first run by hand; if an extra is needed, exactly it is added. `uv add "httpx[socks]"` brings `socksio`, the one thing httpx lacks for a SOCKS proxy.

### Decision 4: Three tables, keyed by the video

- `yt_raw_subtitles`: `video_id`, the primary key and a foreign key onto `yt_raw_videos` with `ON DELETE CASCADE`; `language`; `kind` (`yt_subtitle_kind`: `manual`, `asr`); `lines`, a JSONB array of `{"start": <ms>, "duration": <ms>, "text": …}`; `fetched_at`. Replaced by a later reading only with a better track or where there was none, and gone with its video, as `remove_videos` already takes everything keyed to one.
- `yt_subtitle_reads`: `video_id`, the primary key and the same cascade; `first_read_at` and `first_outcome`, `second_read_at` and `second_outcome` (`yt_subtitle_reading`: `found`, `none`, `unreadable`); `failures`, a count; `last_attempt_at`, the last time YouTube was asked for it, whatever came of it; `reason`, YouTube's reason for an unreadable one or the operator's, 200 characters at most. A reading taken at or past the second age fills both stages, as a comment reading does. The shape is `yt_comment_reads`', with the two columns the ceilings count from.
- `yt_subtitle_runs`: `started_at`, `finished_at`, `outcome` (`yt_subtitle_run_outcome`: `complete`, `halted`, `failed`), `videos_due`, `videos_read`, `found`, `none`, `unreadable`, `requests`, `bytes`, `error`, `resumed_at`. Written once, at a run's end.

The halt is a fact of this table: the newest row that ended `halted` and has no `resumed_at`. A run that finds one records itself as halted, having made no request, and exits zero — the schedule raises nothing, and the monitoring says it (`collection-monitoring`).

`GRANT SELECT (started_at, finished_at, outcome, resumed_at) ON yt_subtitle_runs TO itgraph_metrics`: the exporter reads moments and the outcome, as it does of a refresh. The reader takes the three through its default privileges.

- *The reading's columns on `yt_raw_videos`?* Rejected: that row is YouTube's payload and the loop's schedule, replaced by every fetch.
- *`yt_pass_outcome` for the runs?* It has no `halted`, and a value added to a type other tables share is a change to the poll loop's vocabulary.
- *A short-keyed JSONB (`t`, `d`)?* Rejected: the row is read by hand and by the embedding pass to come; compression takes most of the difference.

### Decision 5: What is due, and in what order

A video of a seed channel, joined to its reading row. Its ages count from `actualEndTime` where the payload has one — a broadcast — and from `publishedAt` otherwise; a broadcast without an end is not due. The first reading is due at `youtube_subtitles_first_age_hours` with no `first_read_at`; the second at `youtube_subtitles_second_age_days` with a first reading and no second. While the backfill is off, a video is due only inside the poll loop's horizon (`youtube_watch_horizon_days`), as a comment reading is.

The order: those that have never failed before any that has; then longest first, the duration read from `payload.contentDetails.duration` in the query, in the one expression the exploration used; then the newest. One list serves the schedule and the backfill, under one ceiling; the switch only widens the age.

The pass asks for `min(run videos, daily ceiling less those of the last 24 hours)` rows, and before each video re-reads both that and the budget, so that a run by hand and the schedule do not overshoot together, and stops complete when either is spent.

- *Newest first, as the comments?* Rejected by the operator: the hours are in the long videos, and the short ones come last, by which time their yield is known.
- *A minimum length now?* Rejected: nothing is measured; the first days measure it.

### Decision 6: What each answer costs

What the engine raises is read by its cause, not by its text alone.

| What comes | How it is told | What it costs |
|---|---|---|
| YouTube's bot check, or the engine's "Your IP is likely being blocked" | an expected error whose message carries YouTube's phrase | the run ends **halted**; the video stays due; nothing is retried |
| a 429 or a 403, from the engine or from the track | an HTTP error with that status | the same |
| a connection that cannot be made, a timeout, a proxy that does not answer | a transport error | the run ends **failed**; `failures` and `last_attempt_at` move; the video stays due |
| an answer the engine cannot parse | an error raised unmarked | the same |
| private, removed, age-restricted, blocked, members-only | an expected error with any other reason | recorded **unreadable**, with the reason; never asked again |

Nothing is marked by a failure. A video that has failed goes behind every one that has not, so a route down for an evening costs no video; one that keeps failing ends each run after the clean ones, and the failed runs are what the monitoring sees. `itgraph yt subtitles --skip <id>` records it by hand.

Three refusals in a row end the run as failed, and the reading each of the three had just been given is taken back — a first reading's row removed, a second's columns cleared — so that a changed page cannot run down the list marking everything unplayable.

- *Three failures mark a video?* Rejected: an exit down for three hourly runs would have marked the head of the list for good.
- *Refusals never stop a run?* Rejected for the reason above.

### Decision 7: Two windows, two ceilings

The daily ceiling counts rows whose `last_attempt_at` is in the last 24 hours, not videos "read": a video asked for and refused cost the exit as much as one answered. The budget sums `bytes` of the runs of the last 30 days. Both are rolling windows: no time zone to choose, and stricter than a calendar period. A run that reaches either ends complete and says which.

`--limit N` by hand overrides the daily ceiling — the first run is made with the ceiling at 0 — is bounded by N alone, and counts towards both like any run.

### Decision 8: Bytes are counted where the engine reads them

The engine's responses are read through one method; a wrapper over its request director counts what that method returns, and the track's own client counts its body. The request director is a private attribute of the pinned version: the pass checks for it before the first request and fails closed without it, a unit test drives the wrapper over a fake response, and a bump of the engine re-measures by hand (runbook).

- *Estimating from the videos?* Rejected: the budget is counted, and the operator reads the number.
- *The proxy's own statistics?* Rejected: an API on a proxy that is deliberately the dumbest part of the namespace.

### Decision 9: The watch page stays, for now

`player_skip=webpage` with a visitor data passed once a run would remove 1.5–2 MB a video, but the engine does not expose the visitor data it used, and whether a configuration request replaces the page I could not read from its source. The first run by hand reports the requests and bytes of a video; if the page dominates, Open Question 1 is taken up with numbers. The budget covers the untrimmed shape at the agreed ceiling — 3,000 videos at 2 MB for 30 days is 180 GB.

### Decision 10: What the pass logs, and what it never does

One line a run: due, read, found, none, unreadable, requests, bytes, and how it ended; a video by id; a halt with the time and nothing else. The engine's logger passes warnings alone, and never the debug line that prints the proxy map unmasked. The proxy's URL is built in memory for the one call that needs it. A test runs the pass against a fake engine that emits the password in a debug line, a warning and an error, and finds it in none of what was logged.

### Decision 11: What the role proves, and what production does

Without a key a test environment renders none of the new objects, so the role's unit tests render both inventories — the one that collects with a key and the one that does neither — and hold to tables the second proxy, the job's schedule, its secrets and its labels; `tests/test_deploy_role_run.py` covers the new refusals; the end-to-end suite checks that without a key the proxy, the job and the Secret are absent. The exit check and the pass itself are proven once, by hand, in production, by the runbook's first run — as the collector is.

### Decision 12: The documents

- `src/itgraph/README.md`: the Proxy section's table gains the subtitles pass, through the second proxy, and its paragraph says why there are two; "the bot and YouTube connect directly" names the Data API. The YouTube section's "no session, no session lease, and no proxy here" says which of the three changed.
- `docs/PLAN.md`: the paragraph "from the server YouTube is reached direct" gains the exception, with what was measured.
- `docs/privacy.html`: "Only public data, read with an API key" says that the subtitles are read from the site, as a viewer who is not signed in sees them, with no key and outside the API Services; the list gains the track; the retention paragraph says how a track is replaced and when it goes.
- `deploy/runbook.md`: the inputs, the first run by hand, the resume, the skip, and where the ceiling is raised.
- The provider of the exit is named nowhere; the reason for the care is AGENTS.md's and is not spelled out further.

## Risks / Trade-offs

- [The exit's address draws YouTube's check] → the first sign halts everything until a person resumes it; the second config is changed alone, and nothing of the project shares it.
- [The account's standing with the provider] → the operator's, decided knowingly; the load is the smallest a subtitle allows, bounded by a ceiling and a budget that are hers.
- [A private attribute of the engine] → pinned by `uv.lock`, checked before the first request, held by a test, re-measured by hand on every bump.
- [The engine's behaviour changes under a bump] → the runbook runs `--limit` by hand before the schedule is trusted again.
- [The bare package lacks something in the image] → the build's own check and the first run; an extra is added exactly if needed.
- [jsonb larger than estimated] → measured on the first day; lines are stored, never json3.
- [A run killed at its deadline loses its bytes] → the deadline has room; the ceiling is counted from the reads and stays exact.
- [No keyed end-to-end phase] → the render tests and the by-hand run; a keyed phase is its own change if wanted.
- [The watch page is most of the traffic] → the budget stops the pass; Open Question 1, on numbers.
- [Three of a deleted channel's videos in a row stop a run] → the next reading of each removes it from the inventory; `--skip` meanwhile.
- [The pass is slow: about 14 seconds a video] → 3,000 a day fits in 24 runs of 150; the ceiling is the operator's to move.

## Migration Plan

1. **The server's repository** (the operator, after the tag): the vaulted outbound and password, the inputs of the production inventory — the ceiling at 0 — the example inventory, the pin; a panel of runs by outcome; two alert rules (the hand-over task names them).
2. **Test, then production**, each a role run at the tag: the dump, the migration's three empty tables and the grant, the second proxy and its exit check, the job scheduled. In production it records complete empty runs: the ceiling is 0.
3. **The first run by hand**: `scripts/on-host.sh --subtitles yt subtitles --limit 3`; then the stored tracks by id, the requests and bytes a video cost, the two series, that the collector's proxy was not restarted.
4. **The ceiling**: set in the inventory and deployed — 500 for the first days; read: refusals, failures, bytes a video, the size on disk; raised to 3,000; the backfill switched on.
5. **Back**: a release without the pass leaves the tables; `itgraph_subtitles_daily_videos: 0` stops every reading without one. The downgrade drops three tables and three types; on the first deploy they hold nothing.

## Not covered by the requirements

Chosen here, told to the operator with the artifacts:

- `itgraph yt subtitles` prints a stored track when given a link or an id.
- The defaults: ceiling 0, 150 a run, a budget of 250 GB, 3 seconds.
- Rolling windows of 24 hours and 30 days.
- A failure marks nothing; a video that failed is read after the others; `--skip` records one by hand.
- Three refusals in a row end a run and are taken back.
- Lines keyed by their full names; three enum types of their own.
- The track is fetched by httpx from the address the engine worked out, in XML.
- The page stays until measured.
- The provider's name appears nowhere in the repository.

## Open Questions

1. **Can the watch page go?** Answered by the first run's numbers, then by trying `player_skip=webpage` with a visitor data passed once a run, by hand. Changes a request count, not a requirement.
2. **A keyed phase for the end-to-end suite?** Worth its own change if the second proxy's policies are ever reworked; until then the render tests hold them.
3. **Bare `yt-dlp` or an extra in the image?** Answered at the build.
4. **The short videos' yield.** Read from the first days; a minimum length would be a setting of a later change.
