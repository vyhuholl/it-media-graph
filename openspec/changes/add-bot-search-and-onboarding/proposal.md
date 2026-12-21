# Proposal

## Why

ITGraph's bot currently serves only two roles: delivering alerts and review cards to the operator's private group, and sending English YouTube topic-radar alerts to a hardcoded list of started subscribers. Strangers are silently ignored, there is no user-facing search outside the CLI, and the bot's About, Description, and `/start` copy do not explain the product to Russian-speaking IT bloggers. To begin promoting the bot to real potential users before paid subscriptions exist, strangers need a clear onboarding flow, a capped semantic-search trial (10 lifetime queries), and a low-risk way to request early access, while subscribers get unlimited search and a one-tap bridge from radar alerts into related posts and videos.

## What Changes

- **BREAKING** (`bot-subscriptions`): **Strangers are no longer silently ignored.** Any private chat may now send `/start`, tap `ℹ️ О боте`, run up to **10 lifetime trial searches** via `🔍 Поиск`, and request early access via `🙋 Хочу ранний доступ`. Radar alerts themselves remain strictly limited to started chats listed in `bot_subscriber_ids`.
- **New user-facing bot search (`bot-search`):**
  - Persistent bottom reply keyboard with `🔍 Поиск` and `ℹ️ О боте` (swapping to `↩️ Отмена` while waiting for a query). Plain text sent outside search mode does not run search or spend a query; it prompts the user to tap `🔍 Поиск`.
  - Query first, filters after: inline rows under search results map `source` (`✅ Всё` · `✈️ Telegram` · `▶️ YouTube`), `lang` (`✅ Все языки` · `🇷🇺 Русский` · `🇺🇸 Английский`), and `days` presets (`🕒 7 дней` · `🗓 30 дней` · `♾ Всё время`, defaulting to `All`, `All languages`, and `All time`), plus pagination (**5 results per page, up to 20 total**) and `🔍 Новый поиск`. `--start` / `--end` are omitted from v1.
  - Excludes Telegram channels whose `kind` is `vacancies` (~13.4% of embedded Telegram posts on the working database on 2026-12-21). How that exclusion is implemented is left to `design.md`.
  - Raw cosine scores and `UTC` are never shown; dates use Russian human formatting (`18 дек`, adding year for prior years); link previews are disabled on search results.
  - Subtitle-chunk matches show the **video title**, **timestamp (`⏱ 12:34`)**, and a **short quote of the matching fragment**, linking to the video at that timestamp.
  - Trial quota: **10 lifetime queries** per non-subscriber account; **unlimited** for listed subscribers. Switching filters or pages for the same query, empty results (0 hits), and technical errors do **not** spend a query.
- **Radar-to-search bridge (`🔎 Похожее`):**
  - Radar alerts sent to subscribers gain an inline button `🔎 Похожее` (using `🔎`, distinct from `🔍` on `🔍 Поиск`) alongside `👄 Топ комментариев`.
  - Pressing `🔎 Похожее` searches semantically using the alert video's existing summary/subtitle context (falling back to title and description when unavailable), across `All` sources, `All languages`, and `All time`, showing the **top 5 results** (excluding the alert video itself; vacancy channels excluded as in regular bot search).
- **Onboarding, profile texts, and early access:**
  - Russian profile **About** (≤120 chars, no Terms link), **Description** (≤512 chars, includes `?lang=ru` Terms and Privacy links), **`/start`** (distinct copy for non-subscribers and subscribers; no early-access button in `/start`), and **`ℹ️ О боте`** (status/remaining quota, `?lang=ru` Terms and Privacy links, and `🙋 Хочу ранний доступ` for non-subscribers).
  - `🙋 Хочу ранний доступ` appears when the trial hits 0/10 and inside `ℹ️ О боте` (not in `/start`). Pressing it sends **only `@username`** — no links and no free-text input — to the **Telegram topic** of the private alert group, at most once per account.
  - All external-facing copy follows `AGENTS.md` `### Bot texts` (informal `ты`, plain Russian without internal jargon or promo fluff, limit/error messages name a clear next step, button labels 1–3 words with a leading emoji and no trailing punctuation).
- **Public docs updated:** `docs/index.html`, `docs/terms.html`, and `docs/privacy.html` (both EN and RU versions) updated to reflect that the bot answers strangers, offers 10 free trial searches, and forwards `@username` to the operator's private group when a user presses `🙋 Хочу ранний доступ`.
- **Not in this change:** paid billing/subscriptions; automated anti-spam/scam screening of `@username` (future idea if abuse appears); custom date-range pickers (`--start`/`--end`); excluding non-`seed` Telegram channels that hold embeddings (~1.5% of embedded Telegram posts on 2026-12-21); a mini-app; adding `🔎 Похожее` to operator topic alerts; changing the CLI `itgraph search` contract unless `design.md` chooses to share a helper.

## Capabilities

### New Capabilities

- `bot-search`: Semantic search in the Telegram bot via reply keyboard, inline source/language/period filters, pagination, quota enforcement for non-subscribers, vacancy-channel exclusion, subtitle-hit display, and the `🔎 Похожее` lookup from radar alerts.

### Modified Capabilities

- `bot-subscriptions`: Strangers may now `/start`, view `ℹ️ О боте`, run capped trial searches, and send a one-time early-access request (`@username` only) to the operator's Telegram topic; subscribers receive the updated `/start` copy and reply keyboard; radar alerts stay limited to started listed subscribers.
- `youtube-radar`: Radar alert messages sent to subscribers carry the `🔎 Похожее` bridge button alongside `👄 Топ комментариев`.
- `alert-comment-followups`: `The Button Under A Radar Alert Sent To A Subscriber` permits `🔎 Похожее` alongside `👄 Топ комментариев` and requires placing `👄 Топ комментариев` to preserve `🔎 Похожее`.
- `alert-delivery`: The bot's database writes may additionally track per-chat trial-search usage and one-time early-access request markers; radar alerts to subscribers may carry `🔎 Похожее` while operator topic alerts still carry only `👄 Топ комментариев`.

## Impact

- **Bot handlers and UI:** `src/itgraph/bot/handlers.py`, `src/itgraph/bot/radar.py`, `src/itgraph/bot/queues.py`, and new bot modules for search formatting, keyboards, onboarding copy, and early-access handling.
- **Search and model runtime:** `src/itgraph/embed/search.py` (excluding `vacancies`, returning video title on subtitle-chunk hits, searching by a video's stored summary/subtitle representation) and running the embedding model inside the bot workload (memory, read-only root filesystem, and database/role implications belong in `design.md`, keeping `docs/INFRASTRUCTURE.md` constraints).
- **Schema and database role:** Trial-search counters and one-time early-access dedup markers (hashed chat id, never raw chat id or `@username` in the database), Alembic migration, bot grants, and `files/neutralise.sql` / `files/readback.sql` review if any new table holds mutable user state.
- **Deployment / ops:** Bot pod resource limits/image group (embedding dependencies), BotFather About/Description/commands update step (manual or API), and Grafana/alerting check per `docs/INFRASTRUCTURE.md`.
- **Docs:** `docs/index.html`, `docs/terms.html`, `docs/privacy.html` (EN and RU), `src/itgraph/README.md`, and `deploy/runbook.md` as needed.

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
  > Без подписки доступно **10 запросов** на аккаунт. Фильтры, листание страниц и пустые результаты их не тратят.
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
  > Статус: · осталось **X из 10** запросов *(или: «подписка активна · поиск без лимита»)*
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
- **Empty result:** «За выбранный период по этому запросу ничего не нашлось. Попробуй расширить период, сменить источник или язык либо сформулировать тему иначе. Этот запрос не списался.»
- **Technical error:** «Не получилось выполнить поиск. Попробуй нажать `🔍 Поиск` ещё раз чуть позже — этот запрос не списался.»
- **Quota exhausted (with `🙋 Хочу ранний доступ`):** «Бесплатные 10 запросов закончились. Безлимитный поиск идёт вместе с подпиской на радар EN YouTube. Если хочешь попробовать дальше, нажми `🙋 Хочу ранний доступ` — передам твой `@username`, чтобы открыть доступ вручную.»
- **Early-access pressed:**
  - Operator Telegram topic (only `@username`, no links): «Заявка на ранний доступ: @username»
  - User confirmation: «Заявка отправлена! Когда открою доступ, напишу тебе.»
  - Repeat press: «Твоя заявка уже отправлена — повторно слать не нужно.»
  - No `@username` *(proposed default, unconfirmed)*: «Чтобы отправить заявку, сначала укажи `@username` в настройках Telegram и нажми кнопку ещё раз.»
- **`🔎 Похожее` empty:** «Похожих постов и видео пока не нашлось.»

## Assumptions

Confirmed by the operator on 2026-12-21:
- Informal `ты` across all external-facing bot copy; plain tone without internal jargon (`embeddings`, `vectors`, `z-score`, `chunks`, `UTC`) or promo fluff; limit/error messages state a clear next step (`AGENTS.md` `### Bot texts`).
- 10 lifetime trial searches per non-subscriber account; unlimited for listed subscribers.
- Inline rows for source (`All`/`Telegram`/`YouTube`), language (`All languages`/`Russian`/`English`), and period presets (`7 days`/`30 days`/`All time`), defaulting to `All` + `All languages` + `All time`. No `--start`/`--end` in v1.
- 5 results per page, up to 20 total; filters, pagination, empty results, and technical errors do not consume trial quota.
- Plain text outside search mode does not spend a query; bot prompts the user to press `🔍 Поиск`.
- Subtitle-chunk hits include the video title, timestamp, and short subtitle quote.
- `vacancies` Telegram channels are excluded from user-facing bot search.
- `🙋 Хочу ранний доступ` (exact label) sends only `@username` (no links, no free-text input) to the Telegram topic of the private alert group; shown at 0/10 and in `ℹ️ О боте`, **not** in `/start`.
- `🔎 Похожее` (using `🔎`, not `🔍`) is added to radar alerts, searches by the alert video's summary/subtitles (falling back to title+description) across `All` + `All languages` + `All time`, and shows top 5 results.
- Terms & Privacy links live in Description and `ℹ️ О боте` (with `?lang=ru`), **not** in About.
- `docs/index.html`, `docs/terms.html`, and `docs/privacy.html` updates are in scope.

**Not covered by the requirements (proposed defaults for `design.md` / review):**
- **User without `@username` pressing `🙋 Хочу ранний доступ`:** proposed behavior is to send nothing to the operator topic and ask the user to set a `@username` in Telegram settings and press the button again (no raw chat ID or link forwarded).
- **Repeat presses on `🙋 Хочу ранний доступ`:** proposed to send the notification at most once per account so a user cannot spam the operator topic.
- **`🔎 Похожее` excluding the alert video itself:** assumed excluded so the top hit is not the video the subscriber just opened.
- **`🔎 Похожее` exact output wording & filters:** assumed to reuse the search card format for the top 5 posts/videos without pagination; whether inline source/lang/period filters also appear under `🔎 Похожее` is left to `design.md` or confirmation.
- **Exact final Russian copy:** drafted verbatim in the delta specs for operator sign-off; minor phrasing tweaks do not change behavior.
- **Bot menu commands (`/start`, `/search`, `/about`):** optional convenience in case a user hides the reply keyboard; left to `design.md` / operator preference.
- **Anti-spam screening of `@username`:** flagged by the operator as a concern, not specified for v1; noted as a future option if abuse occurs (note: external anti-spam services generally key on numeric user IDs rather than usernames, and this bot has no public chat or free-text forwarding).
- **Search mode after a query:** assumed single-shot per `🔍 Поиск` press, with `🔍 Новый поиск` inline under results, to avoid accidental quota loss.
- **Non-`seed` Telegram channels in `tg_post_embeddings` (~1.5%):** left included (only `vacancies` were requested to be excluded).
