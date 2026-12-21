# Proposal

## Why

ITGraph's bot currently serves only two roles: delivering alerts and review cards to the operator's private group, and sending English YouTube topic-radar alerts to a hardcoded list of started subscribers. Strangers are silently ignored, there is no user-facing search outside the CLI, and the bot's About, Description, and `/start` copy do not explain the product to Russian-speaking IT bloggers. To begin promoting the bot to real potential users before paid subscriptions exist, strangers need a clear onboarding flow, a capped semantic-search trial (10 lifetime queries), and a low-risk way to request early access, while subscribers get unlimited search and a one-tap bridge from radar alerts into related posts and videos.

## What Changes

- **BREAKING** (`bot-subscriptions`): **Strangers are no longer silently ignored.** Any private chat may now send `/start`, tap `ℹ️ О боте`, run up to **10 lifetime trial searches** via `🔍 Поиск`, and request early access via `🙋 Хочу ранний доступ`. Radar alerts themselves remain strictly limited to started chats listed in `bot_subscriber_ids`.
- **New user-facing bot search (`bot-search`):**
  - Persistent bottom reply keyboard with `🔍 Поиск` and `ℹ️ О боте` (swapping to `↩️ Отмена` while waiting for a query). Plain text sent outside search mode in a private chat does not run search or spend a query; it prompts the user to tap `🔍 Поиск`. In a group — the alert chat included — the bot answers none of it.
  - Query first, filters after: inline rows under search results map `source` (`✅ Всё` · `✈️ Telegram` · `▶️ YouTube`), `lang` (`✅ Все языки` · `🇷🇺 Русский` · `🇺🇸 Английский`), and `days` presets (`🕒 7 дней` · `🗓 30 дней` · `♾ Всё время`, defaulting to `All`, `All languages`, and `All time`), plus pagination (**5 results per page, up to 20 total**) and `🔍 Новый поиск`. `✅` marks a row's active choice and `♾` an inactive «everything» one. A period counts back from the moment of the search (the last 7×24 hours); `--start` / `--end` are omitted from v1.
  - Ranks the Telegram posts of `seed` channels alone, and among them neither a `vacancies` feed nor a channel without a username, whose post links open for its members only. Measured on the working database on 2026-12-21: `vacancies` are 13.42 % of embedded posts (54 channels), rejected channels 1.51 % (5), channels without a username 0.15 %. How the exclusion is implemented is left to `design.md`.
  - Raw cosine scores and `UTC` are never shown; dates use Russian human formatting by Moscow time (`18 дек`, adding year for prior years); link previews are disabled on search results.
  - Subtitle-chunk matches show the **video title**, **timestamp (`⏱ 12:34`)**, and a **short quote of the matching fragment**, linking to the video at that timestamp.
  - A query's text is never written to the database: it lives in the bot's memory, tied to the message that carries its results. After a restart the buttons under an earlier results message ask for a new search and spend nothing.
  - Trial quota: **10 lifetime queries** per non-subscriber account — a private chat not in `bot_subscriber_ids`; **unlimited** for a listed chat, started or not, and a chat taken off the list keeps its count. Switching filters or pages for the same query, empty results (0 hits), technical errors and queries refused as too short do **not** spend a query. The count is kept under a keyed hash of the chat id — made with a secret the bot alone holds — and not under the unkeyed hash `bot_subscribers` uses.
  - Two shape rules stand where a relevance floor cannot: **a query of fewer than two words is refused** before any search (the bot asks for at least two words; nothing is spent), and **a Telegram post under 10 characters is never a result** — 1,263 posts, 0.57 %, «.», «?», «ок». No cosine floor exists on this model: measured on 2026-12-21 on the whole corpus (1,127,524 vectors, 108 queries), the best hit lies at 0.861–0.924 for 58 on-topic queries, 0.816–0.929 for 16 off-topic ones and 0.846–0.957 for 15 non-queries, and the best hit's rise over the query's own spread separates nothing either.
- **Radar-to-search bridge (`🔎 Похожее`):**
  - Radar alerts sent to subscribers gain an inline button `🔎 Похожее` (using `🔎`, distinct from `🔍` on `🔍 Поиск`) alongside `👄 Топ комментариев`.
  - Pressing `🔎 Похожее` ranks the corpus against the alert video as the radar represents it (`youtube-radar`: its stored summary blended with its title and description, the title and description alone where no summary is stored), with no model run, across `All` sources, `All languages`, and `All time`. It replies with the **top 5 results** and no filter rows, excluding the alert video itself and covering channels as regular bot search does.
- **Onboarding, profile texts, and early access:**
  - Russian profile **About** (≤120 chars, no Terms link), **Description** (≤512 chars, includes `?lang=ru` Terms and Privacy links), **`/start`** (distinct copy for non-subscribers and subscribers; no early-access button in `/start`), and **`ℹ️ О боте`** (status/remaining quota, `?lang=ru` Terms and Privacy links, and `🙋 Хочу ранний доступ` for non-subscribers).
  - `🙋 Хочу ранний доступ` appears when the trial hits 0/10 and inside `ℹ️ О боте` (not in `/start`). Pressing it asks nothing more — a user without an `@username` may request all the same — and sends to the **Telegram topic** of the private alert group, at most once per account, the applicant's name as a mention that opens their profile, their `@username` where one is set, and their chat id: nothing else. The id stays in that message and in the button under it, `✉️ Доступ открыт`, and is stored nowhere; pressing that button tells the applicant the access is open.
  - Applications are sent on their own: a flood of them goes out at the rate Telegram allows a group and never keeps an alert of that chat waiting, and none of it touches the collection account.
  - All external-facing copy follows `AGENTS.md` `### Bot texts` (informal `ты`, plain Russian without internal jargon or promo fluff, limit/error messages name a clear next step, button labels 1–3 words with a leading emoji and no trailing punctuation).
- **Public docs updated:** `docs/index.html`, `docs/terms.html`, and `docs/privacy.html` (both EN and RU versions) updated to reflect that the bot answers strangers, offers 10 free trial searches, keeps a keyed hash of the chat id with the count of spent queries and no query text, and forwards to the operator's private group — when a user presses `🙋 Хочу ранний доступ` — that user's chat id, a mention of their profile and their `@username` where one is set.
- **Not in this change:** paid billing/subscriptions; automated anti-spam/scam screening of `@username` (future idea if abuse appears); custom date-range pickers (`--start`/`--end`); a relevance floor on cosine (none exists on this model — see the two shape rules); a mini-app; adding `🔎 Похожее` to operator topic alerts; changing the CLI `itgraph search` contract unless `design.md` chooses to share a helper — the CLI goes on answering one-word queries and listing caption-only posts; the unkeyed hash of `bot_subscribers`.

## Capabilities

### New Capabilities

- `bot-search`: Semantic search in the Telegram bot via reply keyboard, inline source/language/period filters, pagination, quota enforcement for non-subscribers, coverage of seed channels alone, a query kept in memory alone, the two shape rules (a query of two words at least; no caption-only post a result), subtitle-hit display, and the `🔎 Похожее` lookup from radar alerts.

### Modified Capabilities

- `bot-subscriptions`: Strangers may now `/start`, view `ℹ️ О боте`, run capped trial searches, and send a one-time early-access request (their name as a mention, their `@username` where one is set, and the chat id — stored nowhere) to the operator's Telegram topic, which the operator answers with `✉️ Доступ открыт`; applications never hold back an alert; a stranger's count is kept under a keyed hash; subscribers receive the updated `/start` copy and reply keyboard; radar alerts stay limited to started listed subscribers.
- `youtube-radar`: Radar alert messages sent to subscribers carry the `🔎 Похожее` bridge button alongside `👄 Топ комментариев`.
- `alert-comment-followups`: `The Button Under A Radar Alert Sent To A Subscriber` permits `🔎 Похожее` alongside `👄 Топ комментариев` and requires placing `👄 Топ комментариев` to preserve `🔎 Похожее`.
- `alert-delivery`: The bot now answers a stranger's private chat with onboarding and search alone and nothing else; its database writes may additionally track per-chat trial-search usage and one-time early-access request markers under a keyed hash; radar alerts to subscribers may carry `🔎 Похожее` while operator topic alerts still carry only `👄 Топ комментариев`.

## Impact

- **Bot handlers and UI:** `src/itgraph/bot/handlers.py` — its one chat filter for every chat becomes one per audience, and its module docstring says why a stranger is answered — `src/itgraph/bot/radar.py`, `src/itgraph/bot/queues.py`, and new bot modules for search formatting, keyboards, onboarding copy, and early-access handling. The tests that today prove a stranger is ignored (`tests/test_bot_handlers.py`, `tests/test_bot_radar_handlers.py`, `tests/test_bot_family_handlers.py`, `tests/test_bot_webhook.py`) are rewritten with it.
- **Search and model runtime:** `src/itgraph/embed/search.py` (covering seeds alone, returning the video title on subtitle-chunk hits, ranking by a stored vector for `🔎 Похожее`) and running the embedding model inside the bot workload. Measured on 2026-12-21: the corpus is 1,127,524 vectors — 830 MB as stored, 1.73 GB as the one float32 matrix `search()` holds — and the loaded model 675 MiB, against the bot pod's limit of 512Mi; a search is seconds of synchronous work, which on the bot's event loop would hold back the webhook's answers and the delivery of alerts. `itgraph_bot` holds no `SELECT` on either table of vectors, on `yt_subtitle_embeddings`, on `yt_raw_subtitles`, and four columns alone of `yt_video_summaries`. Memory, the thread a search runs on, the grants, and the read-only root filesystem belong in `design.md`, keeping `docs/INFRASTRUCTURE.md` constraints.
- **Schema and database role:** Trial-search counters and one-time early-access markers keyed by a keyed hash of the chat id (never the id, an `@username`, a name or a query's text in the database), the secret of that hash in the bot's Secret, an Alembic migration, bot grants, and `files/neutralise.sql` / `files/readback.sql`.
- **Applications' rate:** Telegram allows a bot about 20 messages a minute in a group, and every topic of the alert chat shares it; applications go from a queue of their own, each refused one waiting as long as Telegram says, so that an alert is never behind them.
- **Deployment / ops:** The bot pod's memory (the model and a search's corpus), BotFather About/Description/commands update step (manual or API), and Grafana/alerting check per `docs/INFRASTRUCTURE.md`.
- **Docs:** `docs/index.html` (it says today that itgraph is not a public service and has no sign-up), `docs/terms.html`, `docs/privacy.html` (EN and RU), `src/itgraph/README.md`, and `deploy/runbook.md` as needed.

## Target Bot Copy

Draft Russian strings following `AGENTS.md` `### Bot texts` (informal `ты`, plain language, clear next step on limits/errors, buttons 1–3 words with leading emoji and no trailing punctuation). Minor phrasing tweaks before release do not change behavior.

- **About** (102 chars, ≤120, no Terms link):
  «Радар тем для IT-блогеров: хиты YouTube, которые ещё не освещали в Telegram и поиск по постам и видео.»
- **Description** (410 chars, ≤512):
  > ITGraph помогает IT-блогерам находить темы и собирать фактуру.
  >
  > • Поиск по базе каналов (RU/EN): посты IT Telegram и видео YouTube, вплоть до момента в субтитрах. 10 пробных запросов.
  > • Радар: свежие хиты EN YouTube, о которых ещё молчит RU IT-Telegram.
  >
  > Условия: https://vyhuholl.github.io/it-media-graph/terms.html?lang=ru
  > Приватность: https://vyhuholl.github.io/it-media-graph/privacy.html?lang=ru
- **`/start` (non-subscriber, no early-access button):**
  > Привет! Это ITGraph — радар тем и поиск фактуры для IT-блогеров.
  >
  > Нажми `🔍 Поиск` внизу и опиши тему своими словами — на русском или английском. Бот поищет по смыслу среди постов IT Telegram и видео YouTube, а если совпадение внутри ролика, даст ссылку прямо на нужный момент.
  >
  > Без подписки доступно **10 запросов** на аккаунт. Фильтры, листание страниц, пустые результаты и запросы короче двух слов их не тратят.
  >
  > По подписке радар отдельно присылает свежие взлетевшие видео с EN YouTube, о которых ещё молчит RU IT-Telegram, и снимает лимит на поиск.
- **`/start` (subscriber):**
  > Готово. Сюда будут приходить свежие горячие темы с EN YouTube, о которых ещё молчит RU IT-Telegram *(ночью уведомлений нет)*.
  >
  > Чтобы собрать контекст по своей теме или углубиться в алерт, нажми `🔍 Поиск` внизу — или `🔎 Похожее` прямо под алертом. Поиск для тебя без лимита: ищет по смыслу по постам и видео (RU и EN), со ссылками на нужный момент в субтитрах.
- **`ℹ️ О боте` (non-subscriber includes `🙋 Хочу ранний доступ`; subscriber omits it):**
  > ITGraph помогает IT-блогерам находить темы и быстро собирать фактуру.
  >
  > • `🔍 Поиск` — поиск по смыслу по постам IT Telegram и видео YouTube (RU и EN), вплоть до момента в субтитрах.
  > • Радар — свежие хиты EN YouTube, о которых ещё молчит RU IT-Telegram *(для не-подписчиков: «(по подписке)»)*.
  >
  > Статус: · осталось **X из 10** запросов *(или: «подписка активна · поиск без лимита»; for a listed chat that has not sent `/start`: «поиск без лимита · радар начнётся после /start»)*
  >
  > Условия использования · Политика конфиденциальности *(links with `?lang=ru`)*
- **Search prompt (after `🔍 Поиск`):**
  > Напиши тему или вопрос — на русском или английском. Бот ищет по смыслу, а не по точным словам: русским запросом найдутся и английские видео.
  >
  > Например:
  > • `оптимизация памяти в Go`
  > • `почему компании уходят из облаков`
  > • `локальные LLM для кода`
  >
  > *Осталось запросов: X из 10* *(non-subscribers only)*
- **Plain text outside search mode:** «Чтобы найти посты и видео, нажми `🔍 Поиск` внизу — так сообщение не потратит твой запрос случайно.»
- **Query too short** (in search mode, fewer than two words): «Напиши тему подробнее — хотя бы два слова. Например: „оптимизация памяти в Go“.» *(non-subscribers, in addition: «Этот запрос не списался.»)*
- **Searching** (what a results message reads while the ranking runs): «🔍 Ищу…»
- **Search cancelled** (`↩️ Отмена`): «Ок — поиск отменён.»
- **Search busy** (one search running and one waiting): «Поиск сейчас занят — нажми `🔍 Поиск` через полминуту. Этот запрос не списался.»
- **Applications queue full**: «Заявок слишком много прямо сейчас — нажми `🙋 Хочу ранний доступ` позже.»
- **Empty result:** «За выбранный период по этому запросу ничего не нашлось. Попробуй сформулировать тему иначе, сменить период, источник или язык. Этот запрос не списался.»
- **Technical error:** «Не получилось выполнить поиск. Попробуй нажать `🔍 Поиск` ещё раз чуть позже — этот запрос не списался.»
- **Quota exhausted (with `🙋 Хочу ранний доступ`):** «Бесплатные 10 запросов закончились. Безлимитный поиск идёт вместе с подпиской на радар EN YouTube. Если хочешь попробовать дальше, нажми `🙋 Хочу ранний доступ` — передам твой `@username`, чтобы открыть доступ вручную.»
- **Early-access pressed:**
  - Operator Telegram topic (the applicant's chat id, a mention of their profile and their `@username` where one is set): «Заявка на ранний доступ: **Имя Фамилия** (@username) · ID 123456789» — the name is a mention that opens the profile, and reads «(без @username)» where none is set — with the button `✉️ Доступ открыт` under it
  - User confirmation: «Заявка отправлена! Когда открою доступ, напишу тебе.»
  - Repeat press: «Твоя заявка уже отправлена — повторно слать не нужно.»
  - `✉️ Доступ открыт` pressed before the chat is listed (said to the operator, in the topic): «Этот чат ещё не в списке — сначала добавь его ID в `itgraph_bot_subscribers`.»
- **Access opened** (sent to the applicant on `✉️ Доступ открыт`): «Доступ открыт: поиск уже без лимита. Отправь /start, чтобы получать и радар.»
- **Results the bot no longer remembers** (a press under them after a restart): «Эти результаты устарели. Нажми `🔍 Поиск`, чтобы найти их заново.»
- **`🔎 Похожее` empty:** «Похожих постов и видео пока не нашлось.»

## Assumptions

Confirmed by the operator on 2026-12-21:
- Informal `ты` across all external-facing bot copy; plain tone without internal jargon (`embeddings`, `vectors`, `z-score`, `chunks`, `UTC`) or promo fluff; limit/error messages state a clear next step (`AGENTS.md` `### Bot texts`).
- 10 lifetime trial searches per non-subscriber account; unlimited for a chat listed in `bot_subscriber_ids`, started or not; a chat taken off the list keeps its count.
- Inline rows for source (`All`/`Telegram`/`YouTube`), language (`All languages`/`Russian`/`English`), and period presets (`7 days`/`30 days`/`All time`), defaulting to `All` + `All languages` + `All time`. No `--start`/`--end` in v1. A period counts back from the moment of the search; a result's date is Moscow's.
- 5 results per page, up to 20 total; filters, pagination, empty results, technical errors, and queries refused as too short do not consume trial quota.
- **Two shape rules in place of a relevance floor** (no cosine floor exists on this model — measured): a query of fewer than two words is refused before any search and spends nothing — it catches 12 of 15 non-queries («привет», «спасибо», «ок», «?»), and 8 of 77 one-word topic queries («Docker», «Python», «Kubernetes», «оффер», «DevOps») get the nudge instead; a Telegram post under 10 characters is never a result — 1,263 posts (0.57 %), first for 4 of 19 off-topic queries and never for an on-topic one, where 20 characters would also drop real short titles («идеи для стартапа», 17). A well-formed off-topic query still returns the nearest posts and spends one.
- Plain text outside search mode does not spend a query; bot prompts the user to press `🔍 Поиск`. In a group the bot answers none of it.
- Subtitle-chunk hits include the video title, timestamp, and short subtitle quote.
- The bot ranks the Telegram posts of `seed` channels alone — neither a `vacancies` feed, nor a rejected channel, nor a channel without a username.
- `🙋 Хочу ранний доступ` (exact label) asks nothing more — with or without an `@username` — and sends to the Telegram topic of the private alert group the applicant's name as a mention, their `@username` where one is set, and their chat id, and nothing else; shown at 0/10 and in `ℹ️ О боте`, **not** in `/start`. The id is stored in no table; `✉️ Доступ открыт` under the application tells the applicant the access is open. An application never keeps an alert of that chat waiting.
- `🔎 Похожее` (using `🔎`, not `🔍`) is added to radar alerts, ranks the corpus against the video as the radar represents it — its summary blended with its title and description, the title and description alone without a summary — across `All` + `All languages` + `All time`, and shows top 5 results with no filter rows.
- A query's text is never written to the database; a stranger's count is kept under a keyed hash of the chat id (a secret the bot alone holds), where `bot_subscribers` keeps its own hash.
- Terms & Privacy links live in Description and `ℹ️ О боте` (with `?lang=ru`), **not** in About.
- `docs/index.html`, `docs/terms.html`, and `docs/privacy.html` updates are in scope.

**Not covered by the requirements (proposed defaults for `design.md` / review):**
- **A mention of a user outside the chat:** the application names the applicant by an inline mention of their id (the Bot API's `tg://user?id=` form). Whether Telegram opens the profile of a user who is not in the operator's chat is to be checked once on the real bot before release; where it does not, the application shows the `@username` and the id alone.
- **An `@username` set after the application:** the Bot API's `getChat` on a chat that has started the bot can give the current one when the operator presses `✉️ Доступ открыт` — one call by a human's press, so no flood reaches it, and the Bot API alone, so the collection account is never asked. Nothing in v1 needs it; the operator's to say.
- **Where in the application the chat id sits** — in its text, or in the data of `✉️ Доступ открыт` alone — is left to `design.md`.
- **Who gives the bot the secret of the keyed hash** — a value the role makes and keeps, or an input — is left to `design.md`. A missing one fails settings load; a lost one costs the counts and the markers alone.
- **Repeat presses on `🙋 Хочу ранний доступ`:** proposed to send the notification at most once per account so a user cannot spam the operator topic.
- **`🔎 Похожее` excluding the alert video itself:** assumed excluded so the top hit is not the video the subscriber just opened.
- **`🔎 Похожее` exact output wording:** assumed to reuse the search card format for the top 5 posts/videos, without pagination or filters.
- **Exact final Russian copy:** drafted verbatim in the delta specs for operator sign-off; minor phrasing tweaks do not change behavior.
- **Bot menu commands (`/start`, `/search`, `/about`):** optional convenience in case a user hides the reply keyboard; left to `design.md` / operator preference.
- **Anti-spam screening of `@username`:** flagged by the operator as a concern, not specified for v1; noted as a future option if abuse occurs (note: the bot reads `@username` off the update and forwards no typed text; external anti-spam services generally key on numeric user IDs rather than usernames, and this bot has no public chat).
- **Search mode after a query:** assumed single-shot per `🔍 Поиск` press, with `🔍 Новый поиск` inline under results, to avoid accidental quota loss.
