# Tasks

Tasks marked **(operator)** reach a server, Telegram or the test environment, and are the operator's. The agent sends no request to Telegram, runs no collector, scoring pass or CronJob, and points nothing at the production database.

Rules for every task:

- Every task that changes code ends on a green `make validate`.
- Fixtures are synthetic: fake ids are spelled as obviously fake, and no real channel, video or title is used.
- No value from the production database enters a file, an artifact or a commit. Aggregates only.
- No test reaches a model: the translator's client is wrapped around `httpx.MockTransport`, as the summaries' tests do.
- A scenario is asserted once, at its widest seam — `rank` for the lists, the search job for a search that is answered — and no test is added below it, beyond what that seam cannot see: the shape of a request, a refusal, a boundary.

## 1. The Translator

- [ ] 1.1 In `src/itgraph/bot/translation.py`: `Translator` — the cache, the minute of quiet, one request within five seconds, the answer refused where it is empty, too long or written in the query's script; the instruction names the direction by the query's language, read by the Cyrillic rule of `db/tg_channels.py`'s `CYRILLIC`. In `config.py`: `bot_translation_api_key` — a `SecretStr`, unset when blank — `bot_translation_base_url` and `bot_translation_model`, with the summarizer's endpoint and model as their defaults (`design.md`, Decisions 2, 3 and 4). Verify in `tests/test_bot_translation.py`: a test per scenario of "A Search Balances The Languages By Translation" (bot-search) the translator alone can fail — "The translation is kept in memory alone" (the same query asked again within the hour is not sent again, and a copy in another case or padding is the same query) and "After a failure the model is left alone" — and what a search cannot show: the request's shape (the path, the model, `temperature` 0, `max_tokens` 200, the instruction and the query alone in the messages); an answer in the query's script, an empty one and one too long are refused; a status other than 200, a timeout and an unreadable body are refused; an entry older than an hour is asked again; the thousand-and-first query evicts the first.

## 2. The Ranker Ranks A Lane A Language

- [ ] 2.1 In `embed/rank.py`: `rank` takes `translated` beside the query; the vectors are read once and each row is scored against both phrasings; a lane a language — the rows of a channel labelled with it by that language's phrasing, the rows without a label by the query's; each lane's lists by meaning and by its phrasing's words; the lists of `Все языки` fused by rank with 60 over the two lanes, a tie to the query's lane, cut to twenty; with no translation one lane and today's lists (`design.md`, Decisions 5 and 6). `rank_against` is untouched. Verify in `tests/test_embed_rank.py` a test per scenario the ranker can fail — "A Russian query finds English texts", "Both languages, one list", "The other language's filter", "The query's own language's filter", "Each language's words are its own" — with a fake model answering a query by its text; and that "A Russian query finds English texts" fails where every row is scored by the query alone, "The other language's filter" where the two lanes are fused inside a filter's list, and "Each language's words are its own" where the query's words are offered to both lanes. The tests of today's lists pass unchanged.

## 3. The Search Job

- [ ] 3.1 In `bot/searching.py`, `cli.py` and `bot/app.py`: the searcher takes a translator or none; the job translates, then ranks with the translation; a translator that raises is as one that returned nothing; the bot builds no translator without a key; `BotStats` counts the searches answered with a translation, without one by the model's refusal, and without one by the quiet minute or for want of a key, and its line names the three (`design.md`, Decisions 2 and 9). Verify in `tests/test_bot_searching.py`: "No translation in time" — a translator returning nothing, one raising, and one slower than the job will wait each still answer a search whose lists are those without a translation; "No key, no translation" — no key, and no request is made; and `test_bot_stats_line_carries_new_names` rewritten for the three counters in the same commit.

## 4. The Role And The Suite

- [ ] 4.1 In `deploy/ansible/itgraph/`: the input `itgraph_bot_translation_api_key` into the bot's Secret as `BOT_TRANSLATION_API_KEY`, empty by default; the input `itgraph_bot_translation_api_url` into the bot's ConfigMap, empty by default; the variables' list of what each pod reaches names the model's host under the bot; the synthetic inputs under `deploy/ansible/inputs/` carry an obviously fake key where the suite's stand-in is used. Verify in the role's whole-run tests: the bot's Secret carries the key where the input is set and the setting is absent where it is not; a run that changes nothing writes nothing (`run.calls` on the stub); `make ansible-lint` is green.
- [ ] 4.2 In `deploy/ansible/e2e.sh`: the language-model stand-in — a ConfigMap of a small script answering `/chat/completions` with a fixed translation, a Deployment and a Service in the stub's namespace, a policy letting the bot reach it — on the Bot API stand-in's pattern (`design.md`, Decision 10); the search block seeds English posts on a topic and asserts that the Russian query's page holds one of their links, then presses `🇺🇸 Английский` and asserts their list. Verify the block alone on a kept cluster first; after the edit `bash -n`, `head -1` and the executable bit as the script asks; then `make test-e2e` on the operator's word (7.2).

## 5. Documents

- [ ] 5.1 `src/itgraph/README.md`: the "Public search & onboarding" paragraph — the translation, the lanes, the balance of `Все языки`, what happens without a translation, the three settings. `deploy/runbook.md`: the input, and that a test environment may hold the bot's own key (`design.md`, Decision 11). Verify nothing in the repository still says a query reaches no model — a search for `query` over `docs`, `src` and `deploy` finds the privacy page's two languages and the README in step — and `make validate` is green.
- [ ] 5.2 **(operator)** `docs/privacy.html`, both languages: the sentence of `design.md`'s Decision 12, in her words.

## 6. Integration

- [ ] 6.1 `make validate` is green with everything above; the role changes by its two inputs alone — `git diff --stat` names under `deploy/ansible/itgraph/` only the variables, the bot's Secret and ConfigMap templates, and the tests.

## 7. The Operator's

- [ ] 7.1 Confirm the choices made after her reading of the artifacts (`design.md`, Not Covered By The Requirements): five seconds and one attempt; the cache's hour and thousand entries, and the minute of quiet; the Cyrillic rule for a query's language; the fusion by rank with 60; the names of the settings and of the two inputs; the stand-in and the search block; the sentence of the privacy page. — The word to commit and apply.
- [ ] 7.2 `make test-e2e` — about forty-five minutes, once for the change — green.
- [ ] 7.3 Set `itgraph_bot_translation_api_key` in the test environment's vault, then in production's (its own key); tag the release; deploy to the test environment first, then to production.
- [ ] 7.4 In the bot: a Russian query's `Все языки` page holds English rows; `🇺🇸 Английский` under it ranks English channels; the same topic asked in English gives the same page; `BotStats`'s line counts the translations. Verify each is seen, and read the share of translated searches in the first weeks.
- [ ] 7.5 Bring `README.ru.md` in step, and archive this change.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
