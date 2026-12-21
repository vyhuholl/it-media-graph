# Proposal

## Why

After `add-bot-search-and-onboarding` opened the bot to private users, managing subscriptions through `vault_itgraph_bot_subscribers` in the infrastructure repository requires editing the vault and redeploying the entire bot just to add or remove one subscriber. At the same time, manual-review cards (`🌳 Возможно, семья`, `📈 Растёт`, `🌱 Канал из новой семьи`), early-access applications carrying applicant IDs and `@username`s, and `/status` all currently go to the private alert group — which cannot safely become a paid chat later while operator workflows live there.

## What Changes

- **Single bot admin configured via `itgraph_bot_admin` (`BOT_ADMIN_ID`):**
  - New positive integer input `itgraph_bot_admin` in the deploy role (bridged from `vault_itgraph_bot_admin` in the infrastructure repository) passed to `itgraph-bot` alone as `BOT_ADMIN_ID`.
  - If the admin's chat ID is also an active subscriber, the bot sends that user both admin messages and subscriber messages (radar alerts, unlimited search) in their private chat.
- **Manual-review workflows moved from the alert group to the admin's DM (`bot-admin`, `affiliation-offers`, `telegram-rising-review`, `youtube-rising-review`, `alert-delivery`, `bot-subscriptions`):**
  - **BREAKING**: `📈 Растёт` (Telegram and YouTube rising offers), `🌳 Возможно, семья` (Telegram, YouTube, and cross-platform pair cards), `🌱 Канал из новой семьи` (candidate review cards under confirmed pairs), and `Заявка на ранний доступ` (early-access applications) are sent to the admin's private chat instead of the alert group's topics. Quiet hours (02:00–07:00 Moscow by default) stay in effect for new review cards sent to the admin DM; candidate review cards triggered by a press and admin menu interactions ignore quiet hours.
  - **BREAKING**: `/status` and all review/family/early-access callbacks (`rv:`, `yv:`, `tf:`, `yf:`, `cf:`, `tr:`, `yr:`, `ct:`, `cy:`, `ea:`) are restricted to `from_user.id == admin_id`. Previously sent cards still sitting in the alert group remain actionable by the admin alone and cannot be pressed by other group members.
  - Alerts, digests, day summaries, `👄 Топ комментариев`, and weekly lists (with second wind) stay in the alert group's topics unchanged.
- **Database becomes the source of truth for subscribers and `@username` lookup (`bot-subscriptions`, `bot-admin`, `alert-delivery`):**
  - **BREAKING** (`bot-subscriptions`): Subscriber membership moves from the static `BOT_SUBSCRIBER_IDS` list into `bot_subscribers`, extended with `chat_id`, optional `username`, `added_at`, nullable `started_at`, optional `expires_at`, `revoked_at`, and notification markers (`last_day_notified_at`, `expired_notified_at`). A new `bot_known_chats` table records `chat_id`, lowercased `username`, and `seen_at` on private-chat updates so the admin can add subscribers by `@username` among users who have interacted with the bot. (Telegram Bot API cannot resolve `@username` to a private user's `chat_id`, and the collector's MTProto session is never used.) Query text and links to `bot_search_trials` are never stored in `bot_known_chats`.
  - One-time startup bootstrap seeds existing IDs from `BOT_SUBSCRIBER_IDS` into `bot_subscribers` with `expires_at = NULL` (unlimited/no expiry) without overwriting or re-activating rows that already have `chat_id` populated. Once migrated, `itgraph_bot_subscribers` can be retired in a follow-up release.
  - `yt_radar` creates `yt_radar_deliveries` copies only for active, started, unblocked, non-revoked, non-expired subscribers, eliminating the mismatch where removed vault IDs caused stuck-alert alarms.
  - Early-access applications gain a one-tap `✅ Выдать доступ` button (`ea:<id>`) that activates the subscription in PostgreSQL immediately and sends the access-opened message to the applicant (holding only the welcome DM until quiet hours end if pressed at night, or refusing inside quiet hours — see `design.md`).
- **Admin reply-keyboard menu in the admin's DM (`bot-admin`):**
  - The admin's default private reply keyboard gains `🛠️ Админка` alongside `🔍 Поиск` and `ℹ️ О боте`. Non-admins never see it, and admin buttons/callbacks from non-admins are ignored.
  - Inside `🛠️ Админка`: `📋 Управление подписками`, `🔄 Сбросить поисковые запросы`, and `↩️ Назад`.
- **Resetting non-subscribers' trial search queries (`bot-admin`, `bot-search`):**
  - **BREAKING** (`bot-search`): Trial queries are no longer permanently unresettable. From `🔄 Сбросить поисковые запросы`, the bot asks «Вы уверены?» and requires typing the exact phrase `Сбросить поисковые запросы` before resetting.
  - On confirmation, `used` is reset to `0` for non-subscribers only (`access_requested_at` is preserved so early-access markers are not wiped, and active subscribers' pre-subscription counts are left untouched).
- **Subscription management and optional duration in days (`bot-admin`, `bot-subscriptions`, `bot-search`):**
  - Inside `📋 Управление подписками`, the admin can list subscribers (showing status, `@username`/ID, start state, and last active day or `бессрочно`), add a subscriber by `@username` (resolved from `bot_known_chats`) or numeric `chat_id` (with optional duration in days, defaulting to unlimited), adjust duration (set/extend days or make unlimited), and delete/revoke a subscriber.
  - Subscriptions have an optional duration in days (`expires_at = NULL` by default, meaning no expiry). Expired subscriptions auto-cancel immediately (stopping unlimited search, preventing new radar copies, and closing undelivered copies unsent).
  - Expiration and cancellation DM notifications (keeping the requested `❗️` and `🙁` emojis, drafted below in `Target Bot Copy`):
    - At **10:00 Moscow** on the last active day: reminder that today is the last day.
    - At **00:00 Moscow** the following day: expiry notice.
    - On manual removal by the admin: cancellation notice.
- **Restore, docs, and deploy updates:**
  - `deploy/ansible/itgraph/files/neutralise.sql` and `readback.sql` wipe and verify `bot_known_chats` alongside `bot_subscribers` and `bot_search_trials`.
  - `docs/privacy.html` and `docs/terms.html` (EN and RU) updated to state that subscriber chat IDs/usernames and bot-user chat ID/username mappings (never query texts) are stored in PostgreSQL to manage subscriptions and resolve `@username`.
  - `deploy/ansible/itgraph` validates and passes `itgraph_bot_admin` (`BOT_ADMIN_ID`) to `itgraph-bot` alone (`collection-deploy`).
- **Not in this change:**
  - Multiple admins or role hierarchy (single `BOT_ADMIN_ID`).
  - Automated payment processing or billing webhooks.
  - Resolving `@username` for users who have never interacted with the bot (not supported by Telegram Bot API, and MTProto collector session is out of scope).
  - Removing `itgraph_bot_subscribers` completely in this release (kept as one-time bootstrap seed; retired in a follow-up after production migrates).

## Capabilities

### New Capabilities

- `bot-admin`: Single-admin DM panel (`🛠️ Админка`), access control restricted to `BOT_ADMIN_ID` (including `/status` and review/family/application callbacks), `📋 Управление подписками` (list, add by `@username` or ID, adjust duration in days, remove/revoke), and confirmation-gated `🔄 Сбросить поисковые запросы`.

### Modified Capabilities

- `bot-subscriptions`: Subscriber source of truth moves to PostgreSQL with optional duration (`expires_at`), auto-expiration, manual revocation, one-time startup bootstrap from `BOT_SUBSCRIBER_IDS`, `bot_known_chats` mapping for `@username` lookup, early-access applications routed to the admin DM with one-tap `✅ Выдать доступ`, and DM notifications for last day, expiration, and manual cancellation.
- `bot-search`: Entitlement reads active non-expired subscriptions from PostgreSQL instead of `BOT_SUBSCRIBER_IDS`; non-subscribers' trial counts can be reset by the admin while preserving `access_requested_at` and excluding active subscribers.
- `alert-delivery`: Manual-review cards and early-access applications go to the admin DM instead of alert-chat topics; `/status` and operator callbacks require `from_user.id == admin_id`; `itgraph_bot` may write `bot_subscribers` (including lifecycle/notification columns) and `bot_known_chats`, and still cannot touch collection, raw, alert-definition, or channel-inventory tables.
- `affiliation-offers`: Pair cards and candidate review cards are delivered to the admin DM instead of alert-chat topics; presses are restricted to `admin_id`.
- `telegram-rising-review`: Rising offer cards are delivered to the admin DM instead of the alert chat's Telegram topic; presses are restricted to `admin_id`.
- `youtube-rising-review`: Rising offer cards (both `en` and `ru` routes) are delivered to the admin DM instead of the alert chat's YouTube topics; presses are restricted to `admin_id`.
- `collection-deploy`: `itgraph-bot` receives `BOT_ADMIN_ID` from `itgraph_bot_admin` and no other workload receives it.

## Impact

- **Bot code:** `src/itgraph/config.py`, `src/itgraph/cli.py`, `src/itgraph/bot/destinations.py`, `src/itgraph/bot/handlers.py`, `src/itgraph/bot/public.py`, `src/itgraph/bot/app.py`, `src/itgraph/bot/radar.py`, `src/itgraph/bot/applications.py`, `src/itgraph/bot/copy.py`, `src/itgraph/bot/search.py`, plus new admin module(s) (e.g., `src/itgraph/bot/admin.py`, `src/itgraph/db/bot_admin.py` / `src/itgraph/db/bot_subscriptions.py`).
- **Radar job:** `src/itgraph/db/yt_radar.py` (`make_copies` filters out unstarted, revoked, stopped, and expired subscribers).
- **Database & Alembic:** One migration on top of `1fee5fa05968` extending `bot_subscribers`, creating `bot_known_chats`, and updating `itgraph_bot` grants (strictly scoped to bot tables).
- **Restore safety:** `deploy/ansible/itgraph/files/neutralise.sql` and `deploy/ansible/itgraph/files/readback.sql`.
- **Deploy role:** `deploy/ansible/itgraph/meta/argument_specs.yml`, `defaults/main.yml`, `tasks/inputs.yml`, `vars/main.yml`, `tests/test_deploy_role*.py`, `deploy/ansible/e2e.sh`, `deploy/runbook.md`.
- **Public & project docs:** `docs/privacy.html`, `docs/terms.html` (EN and RU), `src/itgraph/README.md`.
- **Infrastructure repository (separate follow-up by operator):** Add `vault_itgraph_bot_admin` and bridge `itgraph_bot_admin` in `group_vars/all/main.yml`; update subscriber verification and `ItgraphRadarAlertsStuck` alert description to match DB-managed subscriptions.

## Target Bot Copy

Draft Russian strings following `AGENTS.md` `### Bot texts` (informal `ты` for external users, formal `вы` for admin messages, plain language without internal jargon, clear next step on limits/errors, buttons 1–3 words with leading emoji and no trailing punctuation). Edit freely before implementation.

### Reply & inline buttons

- **Admin main reply keyboard:** `🔍 Поиск`, `ℹ️ О боте` (row 1), `🛠️ Админка` (row 2)
- **Admin menu reply keyboard:** `📋 Управление подписками`, `🔄 Сбросить поисковые запросы` (row 1), `↩️ Назад` (row 2)
- **Subscription management inline buttons:** `➕ Добавить`, `↩️ Назад`, `⏳ Срок`, `🗑 Удалить`, `➕ 7 дней`, `➕ 30 дней`, `♾ Бессрочно`, `✅ Да`, `❌ Нет`
- **Early-access card button (admin DM):** `✅ Выдать доступ`
- **Cancel prompt button (reply):** `↩️ Отмена`

### External-user notifications (informal `ты`, gender-neutral)

- **Last day of subscription (10:00 Moscow):**
  > ❗️ Сегодня последний день твоей подписки на ITGraph. С завтрашнего дня радар остановится, а поиск вернётся к бесплатному остатку запросов.
- **Subscription expired (00:00 Moscow next day):**
  > Подписка закончилась. 🙁 Спасибо, что с ITGraph! Радар остановился, а поиск вернулся к остатку пробных запросов — проверить его можно в `ℹ️ О боте`.
- **Subscription manually removed by admin:**
  > Твоя подписка на ITGraph отключена. 🙁 Радар остановился, а поиск вернулся к остатку пробных запросов — проверить его можно в `ℹ️ О боте`.
- **Access opened (sent on `✅ Выдать доступ`):**
  > Доступ открыт: поиск уже без лимита. Отправь `/start`, чтобы получать и радар.

### Admin messages (formal `вы`)

- **Admin menu greeting (`🛠️ Админка`):**
  > Админка ITGraph. Выберите раздел.
- **Reset queries — confirmation prompt (`🔄 Сбросить поисковые запросы`):**
  > Вы уверены? Это сбросит счётчик пробных запросов всем не-подписчикам снова до **{limit}** (отметки о заявках на ранний доступ и подписки не затронутся).
  >
  > Чтобы подтвердить, введите точно: `Сбросить поисковые запросы`
- **Reset queries — mismatch:**
  > Фраза не совпала, сброс отменён. Нажмите `🔄 Сбросить поисковые запросы`, если хотите попробовать снова.
- **Reset queries — success:**
  > Готово: счётчик сброшен у **{count}** не-подписчиков (теперь снова доступно {limit} запросов).
- **Reset queries — cancelled (`↩️ Отмена`):**
  > Сброс отменён.
- **Subscription list empty:**
  > Подписчиков пока нет. Нажмите `➕ Добавить`, чтобы выдать доступ.
- **Subscription list header & item format:**
  > **Подписчики ({total})** *(active count)*
  > • `@username` · ID `123456` · радар включён · бессрочно *(or `до 28 дек`, `ждёт /start`, `бот заблокирован`)*
- **Add subscriber — prompt:**
  > Отправьте `@username` (для тех, кто уже писал боту) или числовой ID пользователя.
  > При необходимости укажите срок в днях через пробел — например: `@alice 30` или `123456789 7`. Без числа подписка будет бессрочной.
- **Add subscriber — username not found:**
  > Пользователь `{username}` ещё не писал боту. Telegram Bot API не позволяет найти ID по юзернейму — попросите его нажать `/start` или добавьте по числовому ID.
- **Add subscriber — ambiguous username (rare collision):**
  > На `{username}` найдено несколько чатов. Укажите нужный числовой ID:
  > *(list of `ID` and last-seen date)*
- **Add subscriber — invalid input:**
  > Не удалось распознать ввод. Отправьте `@username` или положительный числовой ID (и при желании число дней, например `@alice 30`).
- **Add subscriber — success:**
  > Подписка выдана: `{target}` · {term} *(«бессрочно» or «до 28 дек»)* · {radar_status}.
- **Edit duration — prompt:**
  > Выберите продление для `{target}` или отправьте число дней (от 1; отсчёт от сегодня по МСК):
- **Edit duration — success:**
  > Срок обновлён для `{target}`: {term}.
- **Delete subscriber — confirmation:**
  > Удалить подписчика `{target}` и отключить ему подписку? Он получит уведомление в личку.
- **Delete subscriber — success:**
  > Подписка отключена для `{target}`.
- **Early-access card button — already active:**
  > У этого пользователя уже активна подписка.
- **Early-access card button — granted inside quiet hours:**
  > Подписка выдана (бессрочно). Сейчас тихие часы — приветственное сообщение не отправлялось; пользователь может сразу пользоваться поиском и `/start`.
- **Early-access card button — user blocked bot:**
  > Подписка выдана, но отправить сообщение не получилось: пользователь заблокировал бота.

## Assumptions

Confirmed by the operator on 2026-12-21:
- Single admin ID via `vault_itgraph_bot_admin` (integer); if also subscribed, receives both admin and subscriber DMs.
- Option A storage: `bot_subscribers` holds `chat_id` and `username`; `bot_known_chats` maps `chat_id` ↔ lowercased `username` for users who have interacted with the bot (no query text stored; both wiped on restore).
- Manual-review cards (`🌳 Возможно, семья`, `📈 Растёт`, `🌱 Канал из новой семьи`) AND `Заявка на ранний доступ` (with one-tap `✅ Выдать доступ`) move to the admin DM; alerts, digests, day summaries, and weekly lists stay in the alert group.
- `/status` and all review/family/application callbacks (including the 8 previously sent cards still in the alert group) are restricted to `from_user.id == admin_id`.
- Quiet hours (02:00–07:00 Moscow by default) stay in effect for new review cards sent to the admin DM.
- Existing subscribers from `BOT_SUBSCRIBER_IDS` migrate with unlimited duration (`expires_at = NULL`).
- Resetting trial queries uses exact-phrase confirmation (`Сбросить поисковые запросы`).
- Expiration/cancellation notifications go to subscriber DMs at 10:00 Moscow on the last active day and 00:00 Moscow the following day (keeping `❗️` and `🙁`), plus on manual removal. Drafts in `Target Bot Copy` are provisional for operator review before implementation.

**Not covered by the requirements (proposed defaults for `design.md`):**
- **Calendar boundary for duration `N` days:** `expires_at = (today_msk + timedelta(days=N + 1))` at `00:00 Europe/Moscow`, so even granting `1` day late in the evening yields one full calendar day plus the remainder of today, guaranteeing the `10:00 MSK` warning fires on the last active day and expiry fires at `00:00 MSK` the next day. Displayed as last active day inclusive (e.g., `до 28 дек`).
- **One-time bootstrap from `BOT_SUBSCRIBER_IDS`:** Runs on bot startup; fills `chat_id` where hash matches and `chat_id IS NULL`, inserts unstarted rows where missing, and never modifies rows that already have `chat_id IS NOT NULL` so restarts never undo admin changes.
- **Ambiguous `@username` collision in `bot_known_chats`:** Do not enforce `UNIQUE(username)`; on collision, show candidate IDs with `seen_at` dates and ask the admin to enter the numeric ID.
- **Resetting trial queries preserves `access_requested_at`:** Uses `UPDATE bot_search_trials SET used = 0 WHERE used > 0` excluding active subscribers' `trial_key(chat_id)` (never `DELETE`).
- **Manual removal notification timing:** Sent immediately on admin confirmation (admin's explicit action, like candidate review cards).
- **Duration editing shortcuts:** Buttons for `➕ 7 дней`, `➕ 30 дней`, `♾ Бессрочно`, plus free-text positive integer entry; extending an already-dated active subscription adds `N` days past its current last active day rather than resetting from today.
- **Missed notifications after downtime:** Expiry entitlement revocation and closing undelivered radar copies happen immediately once `now >= expires_at`; the `00:00` DM waits until quiet hours end if woken between 02:00 and 07:00 MSK; the `10:00` warning fires once if woken between 10:00 and 23:59 MSK on the last active day (never after expiry).
- **Admin startup reachability check:** Unlike `ALERT_CHAT_ID`, do not fail bot startup if the admin has never pressed `/start` (e.g., in a fresh test environment); log a warning and retry on delivery.
- **Sub-commands `/start` after expiry:** Returning expired users can still use remaining trial queries; existing `bot_search_trials.used` is untouched when subscribing or expiring.
