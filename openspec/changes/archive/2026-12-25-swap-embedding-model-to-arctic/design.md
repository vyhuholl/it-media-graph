# Design

## Context

Every vector in production is `intfloat/multilingual-e5-small`'s, 384 wide, under the one key `multilingual-e5-small-o4`: 259,653 posts', 73,171 videos', 14,833 summaries' (1,616 with a Russian text beside them) and 39,159 tracks' 781,640 chunks (2026-12-22). `embed/model.py` loads the model's ONNX export straight from the image, puts e5's `query: ` or `passage: ` before a text, pools the mean of the masked tokens and writes float16 bytes; `db/embed.py`'s job finds what is missing, of another model or changed, embeds it and upserts, one commit a batch. **The vector tables hold one row a text** — `tg_post_embeddings` by channel and message, `yt_video_embeddings` by video, a summary's two vectors on the summary row, a video's chunks under its one row in `yt_subtitle_embeddings` — and the upserts rewrite `model_key` and `vec` where they are: a vector of a new model replaces the old one, never lies beside it. Search, the words channel, the radar and `🔎 Похожее` read rows of their own `model_key` alone (`embed/search.py`, `embed/rank.py`, `embed/words.py`, `yt/radar.py`, `bot/handlers.py`).

The job's loop takes one batch of each of the four selections a turn — posts, videos, summaries, tracks — so that a large backfill of one kind does not hold another's day behind it; a turn's tracks are four videos' chunks, about half a minute under the new model. The tracks are taken oldest-read first. The role's CronJob gives a run twelve hours (`activeDeadlineSeconds: 43200`, a literal in its variables) under `concurrencyPolicy: Forbid`, with `backoffLimit: 0`. A console Job lives four hours, save `scripts/on-host.sh embed`, which creates a Job from the CronJob's template and so takes its deadline and resources.

What was measured, and where:

- **Her marks** (550 rows, 34 queries, graded nDCG@6 with an exponential gain, inside the labelled pools; 2026-12-21, played again on 2026-12-22): the search as shipped with words 0.776; arctic alone 0.874, and 0.875 played again; arctic with the words channel's production rules at its bound of one in fifty 0.846.
- **The collection host** (2026-12-22, both as ONNX int8, like for like, at four threads): e5-small 7.1 long texts a second, arctic 2.9 — 2.5× slower; on titles 375 against 136. A night's increment is 120 minutes of the model's time against 47, in a run measured at 62–161 minutes: 2.6–6.8 hours inside the twelve. **Memory is the run's:** 1.9 GiB at eight long texts, 3.1 at sixteen, 5.7 at thirty-two, over ten at sixty-four (OOMKilled under a 10 GiB limit); the speed does not depend on it (2.9, 2.8, 2.7).
- **Tokens, on samples of production** (arctic's tokenizer, by attention mask): a post 182 on average (p50 128, p75 263, p90 481), a video's title with description 237 (p50 211, p90 512), a summary 104 in English and 114 in Russian. **Time follows padded tokens**, ≈3,000 a second on this Mac at four threads and ×0.48 of that on the host by the long-text anchor; a batch is padded to its longest, so an unsorted batch of posts costs nearly what full chunks do (6.9 against 6.0 texts a second here) and the same posts sorted by length 16.1 (videos 5.1 against 10.0, summaries 15.1 against 30.4); at every length the smaller run was the faster (eight above sixteen above thirty-two).
- **What the lab never scored:** subtitle fragments. A video counted by the best of its title with description and its summary (`combo.py`); no chunk was in any pool. So everything the marks measured returns with the texts, and the fragments' quality under arctic is unmeasured.

## Goals / Non-Goals

**Goals:**

- Every vector is made by arctic's int8 export under its own key, and search ranks by it.
- The re-embed costs the search as little as the order of work allows: the texts the marks were made on return first, and subtitle fragments return newest first.
- The nightly job, the radar, the bot and the console's `itgraph search` run the one model with no setting to keep in step.
- The radar keeps its meaning on the new model's scale: its two thresholds are derived again from thirty days.
- The words channel keeps its place for rare terms and stops competing with the better model on broad ones.

**Non-Goals:**

- No schema change. Vectors of two models never lie side by side, and nothing is added to clean up afterwards.
- No window longer than 512 tokens; chunks are cut as before.
- No shorter vector by Matryoshka truncation.
- No change to the radar's blend (`0.7` summary, `0.3` title), its window of fourteen days or its one family.
- No second run of the job beside the CronJob's own, and no locking between two runs.
- The translation of the query — the release before this one.

## Decisions

### 1. What the operator decided (2026-12-21 and 2026-12-22)

- The model is arctic, over `bge-m3` and over no change (2026-12-21).
- «Меняем, 4 потока»: the swap, and the re-embed at four threads (2026-12-22, on the host's numbers).
- The re-embed is made **in place after the deploy** — not on a copy of the database with the vectors moved across at the switch, and not behind a migration to two models side by side (2026-12-22).
- The test environment gets the role's run alone; production follows the same day (2026-12-22).
- The words channel's bound is raised now, in this change (2026-12-22).
- The translation releases first, the model in the following release (2026-12-22).

### 2. The model, its files and its key

`embed/model.py` names the model in three constants, and the Dockerfile fetches two files:

- `MODEL_KEY = "snowflake-arctic-embed-m-v2.0-int8"`. The name carries the weights, not the architecture: the Hub ships fp32, fp16 and int8 exports of the same model, and they give different vectors.
- `WEIGHTS_FILE = "model_int8.onnx"`, `TOKENIZER_FILE = "tokenizer.json"`.
- The Dockerfile's fetch step: `repo_id='Snowflake/snowflake-arctic-embed-m-v2.0'`, `revision='95c2741480856aa9666782eb4afe11959938017f'`, `allow_patterns=['onnx/model_int8.onnx', 'tokenizer.json']`, into `/app/models/snowflake-arctic-embed-m-v2.0`; its two `-s` checks name them; `settings.embed_model_dir`'s default is that path. The image grows by 76 MB (311 against 235) and carries e5-small no more — nothing reads it after this change.
- Why int8: it is what e5-small runs today (its own O4 export), it needs nothing the job's database-only egress forbids, and its vectors hold — on her marks 0.882 against fp32's 0.874 inside the pools, the top six agreeing on 0.966, a cosine of 0.994 between a text's two vectors.
- The revision is the one every measurement of 2026-12-21 and 2026-12-22 ran on.
- No migration, and none needed: every reader derives a vector's width from its bytes, and the columns have no length to change.

### 3. The wrapper: the model's recipe, a run of eight, sorted

- **Pooling:** the CLS token (`hidden[:, 0]`), made unit — the model's own (`1_Pooling/config.json`: `pooling_mode_cls_token`), equal to the graph's `sentence_embedding` output to a cosine of 1.000000. The masked mean goes.
- **Prefixes:** `QUERY_PREFIX = "query: "`, `PASSAGE_PREFIX = ""` — the model was trained with a prompt on queries and bare passages.
- **The graph's inputs:** `input_ids` and `attention_mask`, and no `token_type_ids`. The feed is built from the names the session declares, so the fakes in the tests declare theirs.
- **The tokenizer file carries truncation at 512 and padding to the longest built in**, where e5-small's `onnx/tokenizer.json` carries neither. The wrapper sets both for the embedding tokenizer — as it does today — and switches both off for the counting one; a count past the window must be a count and never the window's edge.
- **`passage_budget()` counts the whole frame** — `<s>`, the prefix and `</s>` — as its docstring already said. Today it counts the bare prefix, which for e5-small comes to the same room by accident; under arctic a full chunk of 512 tokens would lose its last two to truncation.
- **`RUN = 8`: the texts of one inference run.** A call of `embed_passages` counts its texts' tokens, sorts them by it, runs them eight at a time and returns the vectors in the order they came. Memory is the run's (Context), and the sort makes a run's padding its own: a selection of 64 posts in key order holds texts of 20 and of 512 tokens, and unsorted each run is padded to nearly a full chunk.
- `db/embed.py`'s `BATCH = 64` stays what it is — the rows of one selection and one commit — and its comment no longer claims the memory: that is `RUN`'s, stated once, in the wrapper. `MAX_TOKENS = 512` and `THREADS = 4` stay.

### 4. A re-embed puts the texts before the tracks

`run_embed` drains the three text selections in their order — posts, videos' texts, summaries — and then chunks tracks until nothing is due. The tracks' selection orders by `track_read_at` descending.

- **Why:** one batch of each a turn is fair between kinds while every kind is small, as a night's increment is, and ruinous when all four are the whole corpus. A turn is four tracks' chunks, about 28 seconds under arctic; 259,653 posts at 64 a turn is 4,057 turns with a track's work in each — about thirteen days before Telegram is searchable again, channel by channel. Drained first, the texts are 14–31 hours of the model's time.
- **Why the newest track first:** a night brings about 2,100 tracks; a run that takes the newest due has a track read a moment ago embedded in its next turn, so nothing waits behind the backlog. The oldest-first order came from a task line of `embed-youtube-subtitles` (2026-12-03) that gives no reason, and no test states it.
- **What it costs on a burst day:** a day that adds a seed's history — thousands of posts — embeds them before that day's videos' texts and summaries: an hour or two at 8–16 posts a second. The radar makes the vectors it compares itself (`embed_recent_posts`, `embed_video(chunks=False)`), so it waits for none of it.
- The scenarios of `The Embedding Job` that are there stay true: a long track among the day's texts has every chunk embedded and the posts too; a run that dies inside a track leaves nothing half of it; a burst is spread over runs.

### 5. The long run is the CronJob's own, and its deadline an input

- **`itgraph_embed_active_deadline`**, 43200 by default — the twelve hours the role writes today as a literal — into `activeDeadlineSeconds`. For this release the inventories set it to 1209600, fourteen days.
- **The re-embed is the 04:00 run:** one pod for as long as the work takes. `Forbid` keeps each next firing off it; a pod that dies — a node's reboot — is not retried (`backoffLimit: 0`), and the next firing continues from what the last commit covered. So the deploy wants to land before 04:00 Moscow, and the first hours of the search are the deploy's own.
- **`scripts/on-host.sh embed` is not the way, at a model change.** It starts a run at any hour with the same deadline and resources, but the Job it makes is not the CronJob's own: the controller finds a CronJob's jobs by a controller owner reference (`pkg/controller/cronjob/cronjob_controllerv2.go`, the one controller left in the tree), and a Job made by hand carries an owner reference without `controller: true`. The 04:00 firing would start a second run beside it. Two runs corrupt nothing — a batch is one transaction, and the second to write a video's track fails on its row and dies — but a crashed Job is the last thing these days need; the runbook says the evening deploy and the 04:00 run.
- **After the run completes** — its one line, `embedded … (snowflake-arctic-embed-m-v2.0-int8)`, and the Job `Complete` — the deadline returns to the default with the next role run.
- **Why not a Job of its own:** an input that renders a second workload for one release — its template, its tests, its removal afterwards — beside a CronJob that already resumes, is bounded and restarts by itself.

### 6. What the days after the deploy look like

The model's time at four threads, from the tokens of each kind and the host's anchor:

| kind | rows | as the job pads a batch today | with a call sorted by length |
|---|---|---|---|
| summaries (both texts) | 16,449 texts | under an hour | under an hour |
| a video's title with description | 73,171 | 8 h | 4 h |
| posts | 259,653 | 22 h | 9 h |
| subtitle chunks | 781,640 | 60–75 h | 60–75 h |

With the overhead the nightly runs have shown (15–114 minutes beside 47 of the model, a night) the whole run is **4–8 days**.

- **The search ranks what is remade.** A query before its rows are back reads as a short or empty list; the words channel finds its rare terms by text alone, as it always did. No copy is added for it: the bot has nothing true to say beyond «ничего не нашлось» about a list that is about to fill.
- **The radar depends on none of it.** Its window is small — 6,795 posts of the comparison set in fourteen days, 552 in the last one — about 35 minutes of the model at the posts' pace, so its first passes are about an hour late, inside the forty-eight hours a candidate may wait.
- **Storage:** the vector tables grow from ≈1.06 GB to ≈2.0 GB as their rows are rewritten, the database (6.26 GB) by ≈0.9 GB, and every dump after it by as much. A search reads 1.7 GB of vectors a query instead of 0.85 — ≈1.4 s against 0.7, inside its 30-second statement timeout.
- **A rollback is the same days in reverse:** reverting the pin to the previous tag lets its first run remake the old vectors the same way, in two to three days (e5-small is 2.5 times faster), and its thresholds and words bound return with it.

### 7. The radar's thresholds, derived again

The comparison stays what it is — the video's blend and the posts, both embedded as the stored texts they are: embedding the video's texts as a query instead moved the thirty days by nothing (the blend's best likenesses a median of 0.493 against 0.481, the same counts at every threshold). **What moves is the scale.** Arctic's cosines sit lower and closer together than e5-small's: on synthetic pairs a Russian post on the video's own subject reads 0.47–0.51 against the video's texts, a post on the same tool and another question 0.33–0.36, an unrelated one 0.09–0.21, and a post that is a dot 0.03–0.20 — where e5-small read a true match at 0.87–0.92 and a dot close to a quarter of the candidates.

The replay — `replay_alerts`' selection, `window_posts`' comparison set, the blend and the one family, every vector made by the int8 export the image will run (`radar_replay8.py`, 2026-12-22) — over the thirty days to 2026-12-22: 108 first alerts of long English videos, 107 with a summary, 21,392 posts of the comparison set in their windows. The blend's best likenesses: a maximum of 0.787, a tenth of the candidates above 0.626, a median of 0.481, a minimum of 0.285; none of the best posts is junk. Read pair by pair, what is covered from 0.58 up is true coverage — the same news written in Russian Telegram — and the first post that is merely related counts from 0.57:

| threshold | passed / covered | what the covered are |
|---|---|---|
| 0.69 | 104 / 3 | true coverage |
| 0.66 | 103 / 4 | true coverage |
| 0.63 | 100 / 7 | true coverage |
| 0.62 | 99 / 8 | true coverage |
| **0.60** | **99 / 8** | **true coverage** |
| 0.58 | 98 / 9 | the ninth a note on the video's subject |
| 0.57 | 97 / 10 | the tenth merely related |
| 0.55 | 95 / 12 | |
| 0.50 | 73 / 34 | |
| 0.46 | 55 / 52 | |

- **`0.6` by the blend.** It catches the eight the month's Russian Telegram had really written about, passes 99 of 107 — 3.3 a day, where e5-small's 0.87 passed 93 of 101 — and stands 0.03 above the first post that is only related. Higher, true coverage slips through from 0.63 on; lower, nothing false is counted until 0.57. It is her decision, on this table.
- **`0.63` by a title alone.** The month gives the title basis nothing to derive from — one candidate, at 0.387 — so the fallback keeps the three hundredths' margin the e5-small pair had, the same caution the spec records: a title with its description does not tell a digest from the same topic. To be read again when a month has more than one.
- The role's defaults (`itgraph_yt_radar_threshold`, `itgraph_yt_radar_fallback_threshold`), `config.py`'s, the spec's, the runbook's, the README's and the two tests that state them follow her decision. The blend stays `0.7`/`0.3`.
- The caveats of the last derivation stand — one month, 108 candidates, a reading of what was and not a calibration — and one has gone: the posts that say nothing no longer read close to anything. The reading of the pairs is one person's, on titles and the first hundred characters of a post; `itgraph yt radar --replay --listing` in the test environment shows the whole of them.

### 8. The words channel's bound: one row in five hundred

She chose to raise the bound in this change. Its value is measured, on her marks, with the channel's own production rules — a lexeme held by at most `rows // bound + 1` rows of a kind, a row ranked by the words it holds and the rarer the better, fused by rank with the meaning — every lexeme, every row holding one and every candidate's own lexemes asked of PostgreSQL itself, the meaning arctic's (`bars.py`, 2026-12-22; graded nDCG@6 on the lab's scale, inside the labelled pools):

| the words channel beside arctic | nDCG@6 | against arctic alone: win / lose / tie |
|---|---|---|
| none — arctic alone | 0.875 | — |
| one in fifty (as shipped) | 0.846 | 9 / 12 / 13 |
| one in a hundred | 0.834 | 7 / 15 / 12 |
| one in two hundred | 0.846 | 4 / 12 / 18 |
| **one in five hundred** | **0.866** | 1 / 7 / 26 |
| one in a thousand | 0.858 | 1 / 5 / 28 |
| no bound at all | 0.848 | 7 / 14 / 13 |

- **One in two hundred buys nothing** — 0.846, as at fifty. Between one in two hundred and one in five hundred fall the words that cost: broad English ones (`program`, `develop`, `lead`, `run`, `search`, `job`, `set`) and general Russian ones (`настройка`, `будущее`, `память`, `переезд`), held by 440 to 1,100 posts. The lab's «the words cost arctic ≈0.05» was this, with no bound at all.
- **One in five hundred is the loosest bound that removes most of the cost** — 0.009 against 0.029 — and keeps the rare terms among posts (at most 442 rows): `kafka` 328, `ansibl` 136, `nat` 130, `salari` 37, `vector` 271, `monitor` 304, `interview` 356, `pipelin` 393. `ci/cd` (730) and `postgresql` (755) fall out of it.
- **What it gives up:** the bounds of the three video kinds become small — a title held by 147 rows, a summary by 30, a track by 83 — and a word like `ansibl` (156 titles, 237 tracks) no longer lifts a video by its title or its track, only by its summary and among posts. Under arctic that is the measured trade: on her three rare-term queries the model finds the rare words itself.
- **A thousand is no better** (0.858): the seven queries it still loses are not about common words.
- **Thirty-four queries, three of them rare-term ones**, decide a bound the whole corpus lives with; the differences between bounds are not statistically decided (one in five hundred against fifty: 8 / 12 / 14, p = 0.50). The bound is to be read again on her marks against production once the re-embed is done, with the fragments in the pools this time.

### 9. What stays

`MAX_TOKENS = 512`, `THREADS = 4`, the job's `TRACKS = 4` and its resources (requests of 1 CPU and 2Gi, limits of 4 CPU and 4Gi — 1.9 GiB at a run of eight leaves 2 GiB of headroom), `SUMMARY_WEIGHT = 0.7`, the radar's window and its one family, the words' `WORDS = 8`, the words' ranking and its fusion, `rank_against`, `🔎 Похожее`, the search's reading of a vector's width from its bytes, and the chunker — the two tokenizers share XLM-R's vocabulary of 250,002, so chunks fall where they did.

### 10. The suite

- `tests/test_embed_model.py`: the key; CLS pooled, by a fake session whose hidden states make the mean and the CLS differ; the feed built from the inputs the session declares; the prefixes; `passage_budget` two short of the window; a counting tokenizer on which truncation and padding are switched off — a real tokenizer file saved with both on, as arctic's comes — which counts past the window while the embedding one truncates and pads as the wrapper says; `embed_passages` of more than eight texts — runs of eight, each sorted by length, the vectors returned in the order they came.
- `tests/test_embed_db.py`: the order at `run_embed` — a model change writes posts, videos and summaries before the first track; the newest track is taken first; a track read while the run is among the tracks goes next; a night's increment as before. The key literal in the files that pin it (`test_embed_search.py`, `test_embed_cli.py`, `test_embeddings_schema.py`).
- `tests/test_embed_rank.py`: the bound of one in five hundred, at `rank` — a word held by four of a thousand is not searched, one held by three is. The other tests of words are seeded to the new scale, since a word held by three needs a thousand rows to be searched; and `test_more_words_first` runs at the bound it was written for, fifty, because only where the line is some dozens can the count and the weight disagree.
- `tests/test_config.py`, `tests/test_deploy_role.py`: the radar's defaults and the deadline's input.
- `tests/test_embed_search.py`: the console's search holds one matrix of a kind and never a copy of it (Decision 12).

### 11. What the documents say

`src/itgraph/README.md` names the model, the fetch a developer machine makes once, the run of eight and the job's order; `src/itgraph/AGENTS.md` its line on `embed/`; `deploy/runbook.md` the input, the thresholds, the CronJob's table line, and a section «A model changes» with the sequence of Decision 5 and Decision 6.

### 12. The console's search holds one matrix, never two

Found at apply, on 2026-12-25, and hers: reading the code for the change showed what Decisions 6 and 9 had not weighed. The console's `itgraph search` holds a kind's whole matrix, and the subtitle chunks' is the largest — 781,640 rows × 768 × 4 bytes is 2.24 GiB under arctic — which `_unit_rows` made unit through `np.linalg.norm` over the axes, a call that allocates a second matrix of the same size for a moment (measured on numpy 2.5.1: the peak is 2.00 times the matrix). 4.48 GiB beside the model, under the heavy profile's 4Gi limit: the operator's console would have been OOM-killed on the chunks once they were back, from about 595,000 of them. At 384 wide the same path peaks near 3 GiB, which is why nothing showed before.

- **The rows are made unit a row at a time** — the squared norms by `np.einsum("ij,ij->i", v, v)`, divided in place — and the peak is one matrix and the model again, about 3 GiB: the headroom the profile has today. The bot's three kinds read whole (titles, summaries, the Russian texts) lose their copies too, about 0.2 GiB at the videos'.
- **The limit stays where it is.** Raising the heavy profile to 8Gi was the other way, and was not taken: the console is one operator's door on a host other services share.
- **Pinned** by `test_a_kind_read_whole_is_made_unit_without_a_copy_of_itself` (`tests/test_embed_search.py`): ten thousand chunks of 768 through `search`, the peak under two matrices by `tracemalloc` — 48 MiB as it is and 77 MiB with the copy, against a line of 58.6.

## Risks / Trade-offs

- **Days of a partial search, in production.** Posts, titles and summaries return over the first day (partly before that, channel by channel), subtitle fragments over 4–8 days, newest first. Chosen with the numbers in view, over a copy of the database or a migration to two models.
- **A rollback costs the same days in reverse** — shorter, the old model being the faster, and without a threshold to re-derive.
- **The fragments are unmeasured under arctic.** The lab scored none; if they read worse than e5-small's, the first days show it, and a bound or a prompt for chunks is a change of its own.
- **The bot pod's memory.** Its limit is 1.5Gi and the model file grows from 235 to 311 MB; a query's run is one short text, so the session is far under the job's. Watched on the first day (`kubectl top pod`); the limit is one variable in the role.
- **The words bound rests on 34 queries.** One in five hundred is the best of the bounds measured, and no bound makes the words a gain beside arctic on these queries. Read again after the re-embed.
- **The thresholds rest on 108 candidates of one month**, as the last ones did on 101, on a scale where a true match and a merely related post are 0.6 and 0.57 apart. The clean band of this month — 0.58 to 0.72 — is one month's; a replay is a reading of what was, not a calibration. The posts that said nothing and read close under e5-small no longer do, which is one risk fewer.
- **Two runs at once** — a Job started by hand beside the CronJob's own — end in one of them dying on a video's row. Nothing is corrupted; the runbook names the one way.
- **A night's run is 2.6–6.8 hours instead of 1–2.7.** A burst day of walks may not fit one run, and is finished by the next, as the spec says.

## Migration Plan

The operator's, in the infrastructure repository, after the translation's release:

1. Both inventories: `itgraph_embed_active_deadline: 1209600` for this release. The thresholds are the role's defaults and the bound is in the code; nothing is set for them.
2. Tag the release; deploy to the test environment — the role's run, its pods up and its embed job started on its own database.
3. Deploy to production the same day, **in the evening before 04:00 Moscow**: the 04:00 run is the re-embed.
4. The first day: the embed Job's log (`embedded …` lines come at its end; until then its absence is the run), the bot pod's memory, a search or two as the posts return channel by channel.
5. When the Job is `Complete` — 4–8 days — set the deadline back to the default by the next role run, and read her marks again against production: the bound, and the fragments.
6. To go back: revert the pin; the previous tag's first run remakes the old vectors in two to three days.

## The Operator's Decisions

Of design.md's Decisions 1–11, hers: everything of Decision 1; Decision 7's two numbers, on the replay's tables; Decision 8's bound, on its table.

## Not Covered By The Requirements

Chosen here and for her to confirm before the apply:

- The key's literal (`snowflake-arctic-embed-m-v2.0-int8`) and the model directory's name (`/app/models/snowflake-arctic-embed-m-v2.0`).
- A run of eight, and the sort by length inside a call of `embed_passages` (Decision 3).
- `passage_budget()` counting the whole frame (Decision 3).
- The tracks due taken newest first (Decision 4).
- The input's name (`itgraph_embed_active_deadline`), its default of 43200, and fourteen days for this release (Decision 5).
- The deploy's hour — the evening before 04:00 Moscow — and `scripts/on-host.sh embed` left out of a model change (Decision 5, Decision 11).
- The words bound's value, one in five hundred (Decision 8).
- The two thresholds' values, 0.6 by the blend and 0.63 by a title alone, and the fallback's margin of three hundredths kept without a month to derive it from (Decision 7).
- The bot pod's memory limit left as it is, to be watched on the first day (Risks).
