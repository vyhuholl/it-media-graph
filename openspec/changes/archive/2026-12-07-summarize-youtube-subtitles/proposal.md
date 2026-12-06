# Proposal

## Why

`itgraph search` finds a YouTube video by its title and description, or by one 512-token fragment of its subtitles — never by what the video is about as a whole. Measured on production on 2026-12-06: 6,522 searchable tracks of 136 million characters, a median English track of 6,900 characters and the longest 1.67 million. A title is what a creator chose to call a video, and a fragment what is said in two and a half minutes of it; a summary of the track — a few sentences in the track's language — is the video's subject at a length one vector holds whole, which is what a search for videos about a subject ranks. The operator decided the same day: the summary is for search, is written in its track's language, and is made by a model reached over an API, free first — GLM-4.7-Flash, which its vendor lists as completely free and whose concurrency limit her account shows as one.

## What Changes

- **A new pass, `itgraph yt summarize`.** It sends a video's searchable track — its English one where one is stored, otherwise its Russian one — with its title and description to a chat model through an OpenAI-compatible API, and stores the answer: connected prose of a few sentences, in the track's language, at most 120 words, with no list, heading or preamble. The provider's address, the key and the model are inputs of the role.
- **It is paced and bounded like the subtitles pass.** One video at a time; a run's bound, a daily ceiling in videos and a monthly budget in tokens, each an input of the role, the last two zero by default; videos the poll loop still tracks before the stock, and the stock off until switched on. A 429 ends the run and is waited out; a refused key or a provider code that names the account halts until `--resume`; a failure on a video ends the run and, from the second, the video is refused and the run reads on.
- **A video is summarized again when its track changes**, as it is chunked again: a better track, the arrival of its English track, or another configured model. An unchanged track is left alone.
- **The summary is a video's third vector in search.** The embedding job embeds each summary, and `itgraph search` lists a video once by the best of its three vectors — title with description, summary, or its best chunk.
- **Deploy.** A CronJob hourly where a summaries key is configured, holding that key and nothing else of the secrets, and reaching the database and the internet; a console variant for a run by hand; two series for the shared monitoring.
- **Documentation.** A README section for `yt summarize`, the `text-embeddings` spec's Purpose, the runbook.
- **Not in this change:** a summary of a video with no track; a track too long for one request, which is recorded as refused and not split in parts; a summary shown by the bot; summaries of Telegram posts; the alert rule and the graphs, which live in the infrastructure repository.

## Capabilities

### New Capabilities

- `youtube-summaries`: how a video's subtitles are summarized by a model reached over an API — what is sent and what is kept, when a video is due and in what order, the ceilings, the 429 and the halt, failures and refusals, and what a run records.

### Modified Capabilities

- `text-embeddings`: a video's summary is embedded beside its title and description, and is the third vector a video is listed by; the embedding job embeds the summaries written since, and again those replaced.
- `youtube-data-retention`: summaries join the two enumerations — not removed by age, gone with their video.
- `collection-deploy`: the summaries job, its key, its schedule, its egress and its console variant; a summaries key refused where nothing collects.
- `collection-monitoring`: the summaries pass's two series, and what the exporter may read of its runs.
- `database-backups`: a restored copy makes no request to the summaries' provider — the requirement names it beside Telegram, YouTube and B2, and a scenario says no summaries job is there to make one.

## Impact

- **Code**: `src/itgraph/yt/` — a client for the provider and the pass; `db/yt_summaries.py`; `db/models.py`; `db/embed.py` and `embed/search.py`; `cli.py`; `config.py`; `metrics/series.py`; one Alembic revision after `c62f5d0c5021` creating three tables and one enum type, and granting the exporter four columns.
- **Deploy**: nine inputs of the role, a Secret, a CronJob, a console variant of `scripts/on-host.sh`.
- **A third party.** The first workload to send what was collected to a party other than Telegram and YouTube, in clear: public titles, descriptions and transcripts, and nothing of the operator's — no note, no subscription, no session. It leaves the host by its own address over TLS, through neither proxy.
- **Cost.** GLM-4.7-Flash is free. The stock is about 290 to 330 million input tokens and 20 million of output; on a paid model of the same vendor that is about $30 to $60 once and $3 to $6 a month, which is what the monthly budget bounds.
- **Database**: about 100 MB at the stock's end — 67,000 summaries of about 1.5 KB with their vectors — carried by every full dump.
- **Untouched**: both collectors, the raw layer, the subtitles pass, the chunker, the embedding model and its weights, the bot.
