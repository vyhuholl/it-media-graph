# Design

## Context

See `proposal.md` for why. What shapes the how — read on 2026-12-21 and 2026-12-22:

- **How a search runs now.** `Searcher.search` in `bot/searching.py` runs a job on a thread of its own, in a fresh event loop and with a connection of its own (`statement_timeout` 30 s); at most one job runs and one waits, and a caller waits 60 s. The job calls `rank(database, model, query, top=20, …)`, which embeds the query once and reads every vector in blocks, offering each row to nine lists — three periods by three languages — through `_Narrow`, by the row's moment and its channel's label. The words are probed before the vectors (`embed/words.py`) and fused into each list after them. The `Lists` the job returns are kept in the bot's memory under the results message for a day, and a filter press reads the list of its period and language.
- **How a row reaches a list.** A row is offered to the lists of its period and to those of its language — `Все языки`, and its own when its channel is labelled; a channel without a label belongs to `Все языки` alone. So today a Russian query's `🇺🇸 Английский` list is English channels ranked by a Russian sentence: for the bot's own three examples the filter showed 0, 0 and 1 English rows of the top 400.
- **The corpus is lopsided.** 198,266 of 218,846 posts are Russian channels', 55,372 of 73,165 videos English channels'. In the search's first six, 4.6 rows were the query's language; with the words channel 5.3.
- **What the translation measured**, on her marks and inside the labelled pools (`nDCG@6`, the same candidates ranked by every system): the search with words 0.733; with a hand translation on top 0.721 (the two are indistinguishable on 34 queries); Russian queries 0.759 against 0.756, English 0.672 against 0.703; the same topic in two languages shared 5.6 of six rows where the words alone shared 0.1; and exactly three of six rows came from the other language.
- **The model and its endpoint.** The summaries use `glm-4.7-flash` over an OpenAI-compatible endpoint at `https://api.z.ai/api/paas/v4`, with `httpx.AsyncClient` — base URL, a bearer key, `trust_env=False` — one request at a time and a second between them, and a timeout of 600 s. The free tier answered 429 with the overload code 1305 on 12–78 of 100 requests at some hours. A translation is about 150 tokens in and 30 out.
- **The bot pod.** Limits of 2 CPU and 1.5 GiB; the egress labels `database` and `internet`, the second letting everything out but the private ranges. Its Secret holds the token and the search's hash key; the hash key is the precedent for a bot secret — an input, a key in the bot's Secret, a `SecretStr` that is unset when blank.
- **The language of a text.** `db/tg_channels.py` labels a channel `ru` where at least half of its texts hold a Cyrillic letter, over `CYRILLIC = "[А-Яа-яЁё]"`.
- **The privacy page**, in both languages, says that texts are sent to «a configured OpenAI-compatible language model solely to generate short summaries for alerts and semantic search», and that a query lives in memory briefly and vanishes on restart.
- **The suite's stand-in.** The suite reaches no Telegram: a stub in a namespace of its own (`e2e-telegram`), built from a ConfigMap, a Deployment and a Service, reached by the bot through a policy of the suite's own and named to the role by an input (`itgraph_tg_api`). Without a summaries key the whole summaries pass is absent from a test environment, and the role builds neither its Job nor its Secret.
- **Test doubles.** `FakeEmbeddingModel` answers a query with one fixed vector; the summaries' tests wrap `httpx.AsyncClient` around `httpx.MockTransport` with a provider that records every request.

## Goals / Non-Goals

**Goals:**

- One topic gives one list whichever language it is asked in.
- A language filter ranks by the query in that language.
- A search is never lost to the model: without a translation in time it answers as it does today.
- No query and no translation leaves the bot's memory, beyond the one request to the model.
- The first weeks show how often the model failed.

**Non-Goals:**

- A second provider, or retries inside a search.
- Choosing a language by its share of the list — the balance is made by the fusion, not counted.
- Translating for the console or for `🔎 Похожее`.
- Storing translations, per query or per user.

## Decisions

### 1. What the operator decided (2026-12-21 and 2026-12-22)

1. **`Все языки` is a balance made by translating the query**, knowing its price.
2. **One provider, GLM** — not Gemini — «но аккуратно — с таймаутом, запасным поведением и кэшем переводов».
3. **The prompt's sentence** is «Бот ищет по смыслу: русским запросом найдутся и английские видео».

### 2. The translator: one request, one attempt, five seconds

`bot/translation.py` holds a `Translator` — called with a query, answering a translation or why there is none: `Missing.REFUSED`, asked and unanswered, or `Missing.QUIET`, not asked. The two are what Decision 9's counters are counted by.

```
translate(query)
  normalised = " ".join(query.split()).casefold()
  in the cache and an hour old or less  --> the cached translation, nothing sent
  a failure in the last minute          --> Missing.QUIET, nothing sent
  else  POST {base_url}/chat/completions
           {"model": "glm-4.7-flash", "temperature": 0, "max_tokens": 200,
            "thinking": {"type": "disabled"},
            "messages": [system: translate the query from <language> into <other>,
                                the translation alone, no quotes and no explanation;
                         user:   the query]}
         within five seconds, or Missing.REFUSED
  the answer is refused, and Missing.REFUSED returned, where it is empty, longer than
  three times the query and forty characters, or written in the query's own script
  accepted --> kept in the cache, returned
```

The settings are the bot's own — `bot_translation_api_key`, `bot_translation_base_url`, `bot_translation_model` — with the summarizer's endpoint and model as their defaults: the two passes hold their keys apart, as each workload holds only its own. **Without a key there is no translator**: nothing is built, nothing is sent, and the search is as today.

*Why one attempt:* a reader is waiting on «🔍 Ищу…»; the summarizer's nine pauses of twenty seconds are a background pass's patience, not a search's. *Why five seconds:* a translation of 150 tokens returns in one to three; five covers a slow hour and still leaves a search under the wait a caller has. *Why the answer is refused in the query's own script:* a model asked to translate «Настройка CI/CD» that answers «Я не могу перевести» has returned a sentence in Russian; as an English phrasing it would rank nothing well, and the list would be the poorer for half its rows. *Why `casefold`:* «Ansible» asked twice is one translation.

*Why `thinking` is disabled — a correction made at apply, on 2026-12-22, and not in the first draft:* GLM-4.7 thinks before it answers unless told not to. Z.AI's chat completion reference gives `thinking.type` the default `enabled` and says GLM-4.7 «will think compulsorily»; the thinking is output — seconds, and tokens of the bound — that a translation does not use, and the summarizer's provider is told the same by the role (`itgraph_yt_summaries_request_extra`, whose default is this very object). Without it the one request would likely outrun its five seconds or spend its 200 tokens before the translation, and every search would fall back.

### 3. The cache and the minute of quiet

The cache is an ordered dictionary of the last thousand normalised queries with their translation and its moment; an entry lives an hour; the oldest leaves first. After a failure — a timeout, a refusal, a status other than 200 — the translator remembers the moment and sends nothing for a minute.

*Why an hour:* the bot keeps a results message for a day, and a query's life is shorter: the same topic is asked again within minutes, by the same reader or another. *Why a thousand:* a translation is a few hundred characters; the bound is for a crawler of queries, not for readers. *Why the quiet minute:* at an overloaded hour every search would otherwise wait its five seconds and fall back — a minute without a request costs one untranslated search and saves the next ones their wait. Nothing of either reaches a table: the query was already in memory, and the translation goes where it goes.

### 4. The language of a query, and of its rows

A query with a Cyrillic letter is Russian; any other is English — the rule that labels the channels. The other language is the target. A row's language is its channel's label; a row of a channel without one has none.

*Why this rule and not the model's judgement:* it is one regular expression, it decides nothing the reader can disagree with twice, and it is the rule the lists already filter by — a query and the rows it is compared with are classed alike.

### 5. A lane a language, and the fusion of `Все языки`

`rank` takes the translation beside the query — `rank(database, model, query, translated=…)` — and reads the vectors once, scoring each row against both phrasings:

```
                     the query (Russian)              the translation (English)
                     "ИИ-агенты для Ansible"          "AI agents for Ansible"
                              |                                |
          Russian channels' rows, and rows            English channels' rows
          of channels without a label                 by the translation
          by the query                                       |
                              |                                |
        lane ru: lists of 7 days, 30 days, all time     lane en: the same
                 for `🇷🇺 Русский` and for `Все языки`          for `🇺🇸 Английский` and for `Все языки`
                 by meaning and by the query's words          by meaning and by the translation's words
                              |                                |
                              +------ fused by rank -----------+
                     the lists of `Все языки`: 1/(60 + place in lane ru) + 1/(60 + place in lane en)
                     best twenty first; a tie goes to the query's lane; posts and videos by one value
```

A filter's list is its lane's. Without a translation there is one lane, every row by the query, and the lists are today's — the fusion is not applied to one phrasing, which would force a half on a list that has none.

*Why by rank and not by score:* the two phrasings' cosines have no scale in common — the query's language lifts its own rows by 0.04 before the topic is read — where a place is a place. *Why the lanes are whole rankings over posts and videos:* `Lists.merged` orders a merged list by one value; a lane's fused value is that value for both platforms, so `✅ Всё` needs no second merge. *Why rows without a language stay with the query:* nothing says which phrasing fits them, and today they are ranked by the query.

### 6. Each phrasing's words are its own

The words of the query are probed once and offered to the query's lane; the words of the translation once, to the other lane. The three counts a search makes are the same for both and are read once.

*Why not one set of words for both:* a Russian query's lexemes are Russian stems, and an English row holds them rarely; the other language's rows are found by the words of the language they are written in.

### 7. What stays

- The console's `itgraph search` and `🔎 Похожее`: no text, no translation.
- The quota: a search spends one query, translated or not.
- The prompt's copy, the filters' copy and the rendering: a list is a list.
- `SearchRecord`: the lists kept for a day are the lists `rank` returned; a filter press reads them and sends nothing.
- The words channel's bound, the fusion and the lists of twenty.

### 8. The key, and the role

One new input, `itgraph_bot_translation_api_key`, into the bot's Secret as `BOT_TRANSLATION_API_KEY`; empty by default, and the role refuses nothing when it is — a test environment may hold the bot's own credentials, as it holds its token. The bot pod already carries the `internet` label, so the role's list of what each pod reaches gains the model's host under the bot and nothing else. For the suite's stand-in, one more input, `itgraph_bot_translation_api_url`, empty by default, on the pattern of `itgraph_tg_api`. **Where a key is given, the role also writes the summarizer's address and model into the bot's ConfigMap** — `BOT_TRANSLATION_BASE_URL`, the stand-in's address where one is given, and `BOT_TRANSLATION_MODEL` — and nothing where no key is. *Corrected at apply, on 2026-12-22, by her word (The Operator's Decisions, 5):* the first design had the code fall back on the summarizer's settings, but the bot's pod holds none of the summaries' Secret, where the role puts the summarizer's address and model, so the fallback reached the code's own defaults — right only while the vault names the same address and model, and a change of provider would have carried the new key to the default address.

### 9. What the bot counts

`BotStats` counts searches answered with a translation and without one, and among the second those the model refused and those it was not asked for — the quiet minute, no key. The line `BotStats.line()` carries the three.

*Why:* the first weeks decide whether the balance holds — a share of translations under a half says the model fails the search too often, and nothing would show it.

### 10. The suite's search block

A language-model stand-in beside the Telegram one: a ConfigMap of a small script answering `/chat/completions` with a fixed translation of whatever it is asked, a Deployment and a Service in the stub's namespace, a policy letting the bot reach it, and the role told its address. The search block seeds Russian and English posts on one topic — the English ones such that the Russian query as written ranks them below the first page — asks the Russian query through the bot and asserts the page holds an English post's link; then presses `🇺🇸 Английский` and asserts the list is the English ones.

*Why a stand-in:* the suite reaches no model, and the block is what proves the pod's path — the Secret, the address, the policy — which no test on this machine can.

### 11. What the documents say

`src/itgraph/README.md`: the "Public search & onboarding" paragraph says that a query is translated by the model the summaries use, that each language's channels rank by their own phrasing, that `Все языки` is balanced by it, what happens without a translation, and names the three settings. `deploy/runbook.md`: the input, and that a test environment may hold the bot's key. `docs/privacy.html`, both languages: a search query may be sent over HTTPS to the language model for a translation into the other language, and neither the query nor its translation is stored.

### 12. The sentence of the privacy page **not covered by the requirements**

Proposed, and hers to word — Russian: «Чтобы найти и на втором языке, поисковый запрос может отправляться по HTTPS в языковую модель для перевода. Текст запроса и его перевод нигде не сохраняются.» English: «To find results in the other language too, a search query may be sent over HTTPS to the language model for a translation. Neither the query nor its translation is stored.»

## Risks / Trade-offs

- **[The model is overloaded at some hours — 12–78 of 100 requests on the free tier]** → the list falls back to today's, after at most five seconds; the quiet minute keeps the next searches from waiting; `BotStats` counts it. Read the counters in the first weeks.
- **[A search waits up to five seconds more when the model is slow]** → «🔍 Ищу…» is already shown; the caller's wait is 60.
- **[The balance costs relevance]** → measured on her marks: none on top of the words channel over all 34 queries, −0.03 for English queries; three of six rows are the other language's whatever it holds.
- **[A wrong translation]** → one that keeps the query's script is refused; one that is plausibly wrong ranks the other language's rows off the topic — half a list, for one search, and the cache keeps it for an hour only for that same wording.
- **[A query is sent to the provider]** → the page says so in both languages; nothing is stored on either side by this code; the request carries the query and a fixed instruction and nothing of the reader — no id, no name.
- **[A reader types an instruction instead of a topic]** → the model's answer is used as a phrasing to rank by and for nothing else: no tool, no table, a bound of 200 tokens.
- **[The cache holds query texts for an hour]** → in memory, as the results message holds them for a day; a bound of a thousand; gone on restart.

## Migration Plan

No migration. The release carries the code and the role's input; the key is set in production's vault by hand, and a test environment holds none (The Operator's Decisions, 4). Rollback is the previous tag — the lists are as they were.

## The Operator's Decisions

Taken on 2026-12-21 and 2026-12-22:

1. **`Все языки` is a balance made by translating the query**, at the measured price.
2. **One provider, GLM, with a timeout, a fallback and a cache of translations.**
3. **The prompt's sentence**: «Бот ищет по смыслу: русским запросом найдутся и английские видео».
4. **A test environment holds no translation key** (2026-12-22): its deploy proves the role's path with the key empty — no translator, nothing sent, the lists as before — and the model is first asked from production, where `BotStats` counts it.
5. **The bot asks the model the summaries ask** (2026-12-22): where a translation key is given, the role writes the summarizer's address and model into the bot's ConfigMap, so that the key alone is what production's vault adds.

## Not Covered By The Requirements

Chosen for her to confirm:

- **Added at apply, on 2026-12-22:** the request tells the model not to think (`thinking: disabled`, Decision 2) — on the provider's reference and the summarizer's own setting. Hard-coded for the one model named; a provider that refuses the field would be a change of inputs *and* of code.
- Five seconds and one attempt; a translation longer than three times the query and forty characters, or in the query's script, is refused (Decision 2).
- The cache's hour and thousand entries; the minute of quiet (Decision 3).
- The Cyrillic rule for a query's language; rows without a language stay with the query (Decisions 4 and 5).
- The fusion by rank with 60; a tie goes to the query's lane (Decision 5).
- The names of the settings and of the role's two inputs; the bot's counters (Decisions 8 and 9).
- The stand-in and the search block (Decision 10).
- The sentence of the privacy page (Decision 12).
