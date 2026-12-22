# Proposal

## Why

The bot's search ranks everything by the query as written, and a small model's meaning keeps to the query's language. On her marks of 2026-12-21, 4.6 of the first six were in the query's language — with the words channel 5.3 — on a corpus where 198k of 219k posts are Russian channels' and 55k of 73k videos English channels'. A Russian query rarely meets the English videos on its topic, an English one the Russian posts, and one topic asked in the two languages gives two lists that share 0.4 of six rows. Translating the query and letting each language's channels rank by their own phrasing made the two lists one — 5.6 of six rows shared — and left the first page's relevance where it was on top of the words channel: by nDCG@6 inside the labelled pools 0.721 against 0.733, a difference the 34 queries cannot tell from none. She chose that balance at that price on 2026-12-21.

## What Changes

- **The bot's search asks the language model for a translation of the query into the other language** — GLM, the model the summaries use. One request a search, one attempt, five seconds. A translation that did not come in time leaves the list as it is today.
- **Each language's channels rank by the query written in their language** — the query's own language by the query, the other by its translation — by meaning and by words, as the words channel does.
- **`Все языки` fuses the two lists by rank**, three rows of each language in the first six. A language filter ranks by that language's phrasing.
- **A translation lives in memory alone, for an hour**; the same query asked again in that hour is not sent again. After a failure the model is left alone for a minute.
- **The bot counts** searches with and without a translation, so the first weeks show how often the model failed it.
- **Not in this change:** the console's `itgraph search` and `🔎 Похожее` — a vector, no text — which translate nothing; the embedding model; summaries by another provider.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `bot-search`: how a search ranks the two languages — the translation, the lists it makes, and what happens without one.

## Impact

- **Schema**: none. No migration.
- **Code**: `bot/translation.py` (new: the request, the cache, the pause); `bot/searching.py` (the job translates, then ranks); `embed/rank.py` (two phrasings, one lane a language, the fusion); `config.py` (the bot's translation settings); `cli.py` (the searcher's translator); `bot/app.py` (`BotStats` counts).
- **Deploy**: the role takes one new input, `itgraph_bot_translation_api_key`, into the bot's Secret — empty by default, and without it the search is as today; the bot pod already carries the `internet` egress label, and the variables' comment names the new destination. `deploy/ansible/e2e.sh` gets a language-model stand-in, on the Bot API stand-in's pattern, and its search block asserts a balanced page. The inputs under `deploy/ansible/inputs/` stay synthetic.
- **Tests**: `tests/test_bot_translation.py` (new: the request, every refusal, the cache, the pause); `tests/test_embed_rank.py` (the lanes, the fusion and the filters at `rank`); `tests/test_bot_searching.py` (a translation that fails still answers a search).
- **Documents**: `src/itgraph/README.md`; `deploy/runbook.md`; `docs/privacy.html`, both languages — a query is sent to the model for a translation.
- **Bot copy.** Nothing new: the prompt's sentence of 2026-12-22, «Бот ищет по смыслу: русским запросом найдутся и английские видео», becomes true as written.

## Assumptions

Her decisions of 2026-12-21 and 2026-12-22: `Все языки` is a balance made by translating the query; one provider, GLM — not Gemini — «но аккуратно — с таймаутом, запасным поведением и кэшем переводов». Chosen in `design.md` and for her to confirm: five seconds and one attempt; the cache's hour, thousand entries and the minute of quiet; the Cyrillic rule for a query's language; a translation is refused unless it is written in the other script; the stand-in in the suite; the sentence of the privacy page.
