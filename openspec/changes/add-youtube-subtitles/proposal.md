# Proposal

## Why

The project can say what a video's title and description promise and how its counters moved, but not what was said in it. The text layer the embeddings read holds every Telegram post and, of YouTube, titles and descriptions alone. YouTube itself transcribes nearly every long video — automatically for most, by hand for some — and that track is the finished transcript, at about a thousand characters a minute.

The collection host cannot fetch it. YouTube's check on who is a bot is decided per address, and the host's own addresses drew it on two probes a week apart; an address YouTube accepts is the operator's VPN exit, the one the Telegram collector already leaves by. On 2026-11-29 a run of yt-dlp from that exit returned the track of three seed videos with no token and no sign-in, where requests of our own to the same endpoints were refused.

## What Changes

- **One track a video, kept as its lines with their timings.** The track in the video's own language, a manual one over an automatic one, and no translations: a second track is the same text again, and the embedding model is multilingual. Each line keeps its text, its start and its duration — they arrive in the same answer, and cannot be recovered later without asking for every video again. The row is kept the way YouTube's raw layer keeps everything: replaced only when a later reading brings a better track, and removed with its video.
- **Read through an exit of its own.** A second proxy in the namespace beside the collector's, with a config of its own — the same location, another address — so that the subtitles' route can be changed, blanked or dropped without touching the collector's. Each proxy keeps exactly one outbound and no fallback. The subtitles job is the only workload that reaches YouTube's site; the Data API stays on the host's own address.
- **The engine is yt-dlp**, pinned. What it does that a client of our own would have to repeat is the handshake — the visitor data and the order of clients — and that is the part YouTube keeps changing. No JavaScript runtime, no token and no account: on the probe the track came although the script challenge had failed.
- **A new video is read 48 hours after publication and checked at 28 days.** The second reading replaces the stored track only with a better one — a manual one over an automatic one — or fills one that was empty. Both ages are settings.
- **Nothing there paces the system but itself, so the pass paces itself.** One video at a time, after a gap, under a daily ceiling of videos and a monthly budget of traffic that are inputs of the role; it fetches nothing a subtitle needs. The first bot check, 429 or 403 ends the run and keeps every later one from starting until the operator resumes it by hand, and the monitoring says so. The rules are in AGENTS.md's Architecture invariants since `7a2634a`.
- **A backfill, off until it is switched on.** One list of due videos, longest first: videos longer than three minutes are 57% of the number and 98% of the hours. The daily ceiling covers the list itself, so the videos already past their first age at a deploy spread over days rather than arriving at once.
- **`itgraph yt subtitles`** runs the pass, with `--limit` for a first run by hand, `--resume` after a halt and `--skip` for a video that keeps failing; given a link or an id it prints what is stored, timings included, and reaches nothing beyond the database.
- **Every run is recorded, and two series are served of it:** when the newest run of each outcome ended, and whether collection is halted.
- **Documents follow.** `docs/privacy.html` says subtitles are read, and no longer that everything from YouTube is read with an API key; PLAN.md and `src/itgraph/README.md` no longer say that YouTube is reached from the host's own address alone.
- **Not in this change:** embeddings and search over subtitles; translations; a second track; skipping the watch page or the short videos — both to be measured first; anything about who wrote a video or a comment.

## Capabilities

### New Capabilities

- `youtube-subtitles`: which track of a video is read and when, what is stored of it, how the pass is paced and stopped, what ends collection until a person resumes it, how the backfill is switched on and ordered, the command that runs the pass and the one that reads a stored track, and what is recorded of a run.

### Modified Capabilities

- `collection-deploy`: a second proxy with an outbound, a password and a label of its own; the subtitles job, its schedule, its secrets and its egress; the deploy verifies the second exit; an environment that does not collect refuses a real second outbound; a console variant for running the pass by hand.
- `youtube-api-access`: the outbound route — the Data API stays direct, and the exit configured for subtitles is never used by a Data API request.
- `youtube-data-retention`: a video's subtitle row joins what stays until YouTube stops returning the video and goes with it, and is among what is stored once.
- `collection-monitoring`: the subtitles' two series, and what the exporter may read of a subtitles run.

## Impact

- **Code**: the pass and its engine under `yt/`, the due list and the writers under `db/`, two CLI commands' worth in one, the settings and their validators, the two series in the exporter.
- **Dependency**: `yt-dlp`, pinned in `uv.lock`. By its own metadata it has no dependency unless an extra is asked for; whether the bare package is enough for a subtitle is checked against the image.
- **Schema**: one Alembic migration creating three tables — the track, keyed by video and cascading from it; the record of a video's readings; the record of a run — with two enum types of their own, and granting the exporter the run's moments and outcome.
- **The role**: two required inputs (the second proxy's outbound and its SOCKS password), four with defaults (the daily ceiling, a run's bound, the monthly budget, the backfill switch), a schedule; a second proxy's Deployment, Service, Secret and network policies; the subtitles CronJob; the exit check covers the second proxy; a console variant reaches it.
- **The server's repository**: the vaulted outbound and password, the inventory's inputs and the pin; a graph and two alert rules. Named in `design.md` and handed over by a task.
- **Database**: about 40 bytes over the text for each line — a line of automatic captions lasts about two seconds — so about 3.5 GB of JSONB for the whole corpus against 1.5 GB of text, before compression; measured on the first day of the backfill.
- **Traffic on the exit**: as yt-dlp runs by default for a subtitle, about 2 MB a video; the backfill of 67,575 videos is about 270 thousand requests and 135 GB at most, and the budget stops it sooner if that is wrong.
- **Documents**: `docs/privacy.html`, `docs/PLAN.md`, `src/itgraph/README.md`, `deploy/runbook.md`, `.env.example`.

## Assumptions

**Not covered by the requirements.** Chosen here rather than by the operator, to be settled in `design.md`:

- `itgraph yt subtitles` prints a stored track when given a link or an id, as `itgraph comments` does; it was proposed and not objected to.
- The daily ceiling's default is zero: a deployment reads no subtitle until the operator says how many a day.
- The ceiling counts the last 24 hours and the budget the last 30, rather than a calendar day and month.
- A run reads at most 150 videos — about what an hour holds at a request every three seconds — an input of the role like the ceiling, so that a ceiling is spread over the day and never spent in one run.
- Three videos refused as unplayable in a row end the run and are asked again, since a refusal is rare and a row of them means the route or the page has changed.
- A failure that is not YouTube's answer marks nothing: the video is read after every one that has not failed, so that a route down for an evening costs no video, and `--skip` records by hand one that keeps failing.
- A budget of 250 GB in 30 days, with room for the backfill at the agreed ceiling.
- The track is fetched by the project's own client from the address yt-dlp worked out, in YouTube's plain format, rather than downloaded by yt-dlp.
- The pass runs hourly.
