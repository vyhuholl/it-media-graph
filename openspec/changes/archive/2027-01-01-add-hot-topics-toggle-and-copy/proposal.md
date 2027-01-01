# Proposal

## Why

Hot-topic alerts (internally called "radar") used to be the bot's main subscriber feature, so every started subscriber received them unconditionally. With MCP access now included in the subscription, some subscribers only want search and MCP without alert notifications — and the internal term "Радар" confuses external users. Renaming user-facing copy to "Горячие темы", refreshing onboarding / `ℹ️ О боте` copy around search and MCP, renaming the request button to `🙋 Хочу подписку`, and adding a subscriber toggle solves both problems.

## What Changes

- **Subscriber hot-topics toggle (persistent reply keyboard):**
  - Default is **ON** for subscribers (after `/start`).
  - Shown only to active subscribers, on row 2 of the bottom reply keyboard directly before `ℹ️ О боте`:
    - Row 1: `🔍 Поиск` | `🤖 MCP`
    - Row 2: `🔥 Темы: вкл` (when enabled; pressing disables) or `🔕 Темы: выкл` (when disabled; pressing enables) | `ℹ️ О боте`
    - Row 3 (only if `chat_id == BOT_ADMIN_ID`): `🛠️ Админка`
  - Non-subscribers (including revoked/expired) keep the single-row `🔍 Поиск` | `ℹ️ О боте` keyboard (plus `🛠️ Админка` for admin) and cannot trigger the toggle.
  - Pressing the toggle flips the subscriber's preference, replies with the corresponding confirmation message and the updated reply keyboard (so the button label flips immediately).
- **Toggle semantics and state separation:**
  - Opting out of hot topics MUST be tracked separately from Telegram bot-block (`bot_subscribers.stopped_at`): turning hot topics off MUST NOT display as `бот заблокирован` in admin, and MUST NOT suppress subscription last-day or expiry reminders.
  - Turning hot topics off closes any undelivered queued hot-topic copies for that subscriber (for example, copies waiting for quiet hours to end) so nothing arrives after opt-out.
  - Turning hot topics back on only delivers new videos that pass after re-enabling; copies closed earlier stay closed.
  - Sending `/start` again while opted out preserves the opt-out choice instead of silently re-enabling hot topics.
  - An unstarted active subscriber (`started_at IS NULL`) sees the toggle too (the keyboard is also sent after cancelling or running `🔍 Поиск`) and it works the same: pressing it opts out, and a later `/start` keeps the opt-out (operator's decision of 2027-01-01).
  - An opted-out subscriber who sends `/start` is answered with `START_SUBSCRIBER_TOPICS_OFF`, which says the alerts are off and how to turn them on (operator's decision and text of 2027-01-01).
  - Renewing a revoked/expired subscription preserves a prior opt-out, consistent with `started_at`/`stopped_at` preservation in `grant_subscription` (operator's decision of 2027-01-01).
- **External-facing Russian copy updates (`Target Bot Copy` below):**
  - Replace "Радар" with "горячие темы" / "сообщения о горячих темах" across external-facing bot copy (`START_SUBSCRIBER`, `start_non_subscriber`, `about_text`, `STATUS_LISTED_UNSTARTED`, `ACCESS_OPENED`, `SUBSCRIPTION_LAST_DAY`, `SUBSCRIPTION_EXPIRED`, `SUBSCRIPTION_REVOKED`, `ABOUT_PROFILE`).
  - Rename `BTN_REQUEST_ACCESS` from `🙋 Хочу ранний доступ` to `🙋 Хочу подписку` and update references in `APPLICATIONS_FULL` and `quota_exhausted`.
  - Rewrite `start_non_subscriber` to lead with `1500+` channels, `🔍 Поиск`, unlimited subscription search, optional hot-topic alerts, and **ITGraph MCP** (fixing the draft's formal `вам`/`Вы` to comply with the informal `ты` rule).
  - Rewrite `about_text` (HTML formatting, no dash after `Поиск`, `1500+` channels, `IT-YouTube` and `русский IT-Telegram`, distinct subscriber vs non-subscriber bullets, status lines reflecting hot-topic state, keeping `?lang=ru` legal links).
  - **BREAKING (spec/test contract):** Remove the token-hash and daily-counter storage sentence from `ℹ️ О боте` (it remains in `docs/terms.html` and `docs/privacy.html`); update the matching requirement in `bot-subscriptions` and `tests/test_launch_copy.py`.
- **Explicit non-goals (unchanged in this change):**
  - Existing admin labels in `src/itgraph/bot/admin.py` (`"радар включён"`, `"ждёт /start"`, `"бот заблокирован"`) stay as-is; only the new opted-out state gets its own distinct label (exact wording chosen in design, must not say `"бот заблокирован"`).
  - Admin-only strings `"Заявка на ранний доступ: ..."` in `src/itgraph/bot/applications.py` and `reset_confirm_prompt` in `src/itgraph/bot/copy.py` stay unchanged.
  - `docs/index.html`, `docs/privacy.html`, and `docs/terms.html` stay unchanged (they keep existing "радар тем" wording and MCP privacy disclosures).
  - `DESCRIPTION_PROFILE` stays unchanged (already has no "радар").
  - BotFather `About` is updated manually by the operator; this change updates `ABOUT_PROFILE` in `copy.py` for review and tests.

## Target Bot Copy

All strings use Telegram `parse_mode="HTML"` (not Markdown), informal `ты`, no internal jargon, and follow `AGENTS.md` `### Bot texts`. `{limit}` comes from `settings.bot_search_trial_queries` (never hardcoded).

### Button Labels

- Hot topics currently ON (pressing turns OFF): `🔥 Темы: вкл`
- Hot topics currently OFF (pressing turns ON): `🔕 Темы: выкл`
- Subscription request button (renamed from `🙋 Хочу ранний доступ`): `🙋 Хочу подписку`

### `ABOUT_PROFILE` (BotFather `About`, <= 120 chars; 98 chars)

```text
Бот-обозреватель IT-блогосферы: хиты YouTube, поиск по постам и видео — здесь и в твоём AI-агенте.
```

### `START_SUBSCRIBER`

```html
Готово. Бот будет присылать горячие темы с англоязычного IT-YouTube, о которых ещё молчит русский IT-Telegram. Если они тебе не нужны — отключить можно кнопкой внизу.

Безлимитный <code>🔍 Поиск</code> и <code>🤖 MCP</code> уже работают — кнопки внизу.
```

### `START_SUBSCRIBER_TOPICS_OFF` (an opted-out subscriber sends `/start`)

```html
Готово. По кнопкам внизу доступны безлимитный <code>🔍 Поиск</code> и <code>🤖 MCP</code>.

Также бот может присылать горячие темы с англоязычного IT-YouTube, о которых ещё молчит русский IT-Telegram. Включить их можно кнопкой внизу.
```

### Toggle Replies

- Turning hot topics OFF:

```html
Сообщения о горячих темах выключены. Поиск и MCP работают как раньше — вернуть уведомления можно в любой момент.
```

- Turning hot topics ON:

```html
Готово. Теперь бот будет сообщать о горячих темах на Западе, которые ещё не освещали в русском IT-Telegram.
```

### `start_non_subscriber(limit)`

```html
Привет! Это ITGraph — бот-обозреватель IT-блогосферы.

В базе бота есть 1500+ IT-каналов в Telegram и YouTube. По их постам и видео можно искать кнопкой <code>🔍 Поиск</code>. Если нашлось совпадение внутри ролика, бот даст ссылку прямо на нужный момент.

Без подписки доступно <b>{limit} поисковых запросов</b>, с подпиской поисковые запросы безлимитные. Также по подписке бот может сообщать о горячих темах англоязычного IT-YouTube, которые ещё не освещали в русском IT-Telegram.

Но главное: по подписке доступен <b>ITGraph MCP</b>. Через MCP можно встроить <i>всю</i> базу IT-каналов в свой любимый ИИ-инструмент — не только тексты, но и метрики постов и видео, информацию о каналах и их семьях.
```

### `about_text` and Status Lines

- `STATUS_SUBSCRIBER` (active, started, hot topics ON):

```html
<b>Статус:</b> ✅ подписка активна · поиск без лимита · горячие темы вкл
```

- Active subscriber, hot topics OFF:

```html
<b>Статус:</b> ✅ подписка активна · поиск без лимита · горячие темы выкл
```

- `STATUS_LISTED_UNSTARTED` (active, `started_at IS NULL`):

```html
<b>Статус:</b> ✅ подписка активна · поиск без лимита · сообщения о горячих темах начнутся после /start
```

- `status_non_subscriber(left, limit)`:

```html
<b>Статус:</b> ⏳ осталось <b>{left} из {limit}</b> запросов
```

- `about_text` for **active subscriber**:

```html
ITGraph помогает IT-блогерам находить темы и быстро собирать фактуру.

• 🔍 <b>Поиск</b> по постам и видео из базы IT-каналов в Telegram и YouTube (1500+ каналов, регулярно пополняется).
• 🔥 <b>Горячие темы</b> — свежие хиты англоязычного IT-YouTube, о которых ещё молчит русский IT-Telegram.
• 🤖 <b>MCP</b> — та же база прямо в редакторе кода или агенте: нажми кнопку внизу, бот выдаст личный токен и инструкцию.

{status_line}

<a href="{TERMS_URL}">Условия использования</a> · <a href="{PRIVACY_URL}">Политика конфиденциальности</a>
```

- `about_text` for **non-subscriber** (inline markup continues to include `🙋 Хочу подписку` alongside `📄 Условия` and `🔒 Приватность`):

```html
ITGraph помогает IT-блогерам находить темы и быстро собирать фактуру.

• 🔍 <b>Поиск</b> по постам и видео из базы IT-каналов в Telegram и YouTube (1500+ каналов, регулярно пополняется).
• 🔥 <b>Горячие темы</b> — свежие хиты англоязычного IT-YouTube, о которых ещё молчит русский IT-Telegram (по подписке).
• 🤖 <b>MCP</b> — та же база прямо в редакторе кода или агенте (по подписке).

{status_line}

<a href="{TERMS_URL}">Условия использования</a> · <a href="{PRIVACY_URL}">Политика конфиденциальности</a>
```

### Other Updated External-Facing Copy

- `APPLICATIONS_FULL`:

```html
Заявок слишком много прямо сейчас — нажми <code>🙋 Хочу подписку</code> позже.
```

- `ACCESS_OPENED`:

```html
Доступ открыт: поиск уже без лимита. Отправь /start, чтобы получать и сообщения о горячих темах.
```

- `SUBSCRIPTION_LAST_DAY`:

```html
❗️ Сегодня последний день твоей подписки на ITGraph. С завтрашнего дня сообщения о горячих темах остановятся, а поиск вернётся к бесплатному остатку запросов.
```

- `SUBSCRIPTION_EXPIRED`:

```html
Подписка закончилась. 🙁 Спасибо, что с ITGraph! Сообщения о горячих темах остановились, а поиск вернулся к остатку пробных запросов — проверить его можно в <code>ℹ️ О боте</code>.
```

- `SUBSCRIPTION_REVOKED`:

```html
Твоя подписка на ITGraph отключена. 🙁 Сообщения о горячих темах остановились, а поиск вернулся к остатку пробных запросов — проверить его можно в <code>ℹ️ О боте</code>.
```

- `quota_exhausted(limit)`:

```html
Бесплатные {limit} запросов закончились. Безлимитный поиск доступен по подписке. Если хочешь попробовать дальше, нажми <code>🙋 Хочу подписку</code> — передам твой @username, чтобы выдать подписку вручную — пока бот в раннем доступе.
```

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `bot-subscriptions`: add per-subscriber hot-topics opt-out (default ON, separate from bot-block `stopped_at`, closing queued undelivered copies on opt-out, preserving opt-out on repeated `/start`, keeping last-day and expiry reminders active); update `ℹ️ О боте` copy/status lines, `/start` copy, `🙋 Хочу подписку` label, and remove the token-hash/daily-counters disclosure requirement from `ℹ️ О боте` (retaining it in Terms and Privacy Policy).
- `bot-search`: update default subscriber reply keyboard to 2 rows (`🔍 Поиск` | `🤖 MCP` and `🔥 Темы: вкл` / `🔕 Темы: выкл` | `ℹ️ О боте`, plus `🛠️ Админка` on row 3 for admin), rename `🙋 Хочу ранний доступ` to `🙋 Хочу подписку`, and point `External-Facing Bot Copy Follows Style Rules` to this change's `Target Bot Copy`.
- `bot-admin`: reflect the 3-row default reply keyboard when the admin is also an active subscriber, and distinguish a subscriber's hot-topics opt-out from `бот заблокирован` in the subscriber list and card.

## Impact

- **Bot modules:** `src/itgraph/bot/copy.py`, `src/itgraph/bot/public.py`, `src/itgraph/bot/admin.py` (new status label only; existing labels stay), and `src/itgraph/bot/search.py` (if button references move/update).
- **Database / migrations / restore:** storing opt-out separately from `stopped_at` likely requires an Alembic migration (and corresponding column-level grant updates for `itgraph_bot` if needed). `bot_subscribers` is already cleared whole by `deploy/ansible/itgraph/files/neutralise.sql` and checked by `files/readback.sql`; if `design.md` introduces a separate table instead, it must update both SQL files and their tests.
- **Radar delivery eligibility:** `src/itgraph/db/bot_subscriptions.py` (`radar_eligible_filter`) and `src/itgraph/db/yt_radar.py` (`start_subscriber`, opt-out/opt-in helpers) so both `yt-radar` and `itgraph-bot` honor the opt-out without touching `stopped_at`.
- **Tests:** `tests/test_bot_copy.py`, `tests/test_launch_copy.py` (removing the About-screen hash/counter assertion and updating its `mcp_bullet` selector from `<code>🤖 MCP</code>` to `🤖 <b>MCP</b>`), `tests/test_bot_public_handlers.py`, `tests/test_bot_mcp.py`, `tests/test_bot_radar_handlers.py`, `tests/test_bot_radar_delivery.py`, `tests/test_bot_admin.py`, and `tests/test_bot_subscriptions_db.py`.
- **Operator manual action:** update BotFather `About` to the new `ABOUT_PROFILE` text after release.
- **Note on `docs/terms.html` / `docs/privacy.html`:** unchanged; MCP privacy disclosures stay intact there.
