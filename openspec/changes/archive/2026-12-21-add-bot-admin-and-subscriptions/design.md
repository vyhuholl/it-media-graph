# Design

## Context

See `proposal.md` for motivation and scope. Facts shaping the implementation:

- **Database state (production, 2026-12-21):** `alembic_version` is `89088ecce922` (repository head is `1fee5fa05968_search_finds_words_too.py`). `bot_subscribers` holds 2 active hash-only rows (`started_at` non-null, no `chat_id`); `bot_search_trials` holds 2 rows (both `used > 0`, 0 `access_requested_at`); `yt_radar_deliveries` holds 5 `direct` rows; `tg_rising_offers` holds 8 sent cards awaiting decision in the alert group (other review queues have 0 pending/undelivered).
- **Split source of truth today:** Membership lives in `BOT_SUBSCRIBER_IDS` (env var from the deploy role), while `yt_radar` CronJob generates `yt_radar_deliveries` from `bot_subscribers WHERE stopped_at IS NULL`. Removing an ID from env without stopping its DB row caused `ItgraphRadarAlertsStuck` alerts.
- **Telegram Bot API limit:** `getChat("@username")` works only for public supergroups/channels, not private users. The bot can map `@username` to `chat_id` only from incoming updates. The MTProto collector session is never used by the bot.
- **Existing isolation:** `itgraph_bot` writes only delivery state, offer decisions, `bot_subscribers`, and `bot_search_trials`, and holds no privileges on channel inventories, raw layers, alerts, or embeddings.

## Goals / Non-Goals

**Goals:**

- Make PostgreSQL the single source of truth for subscription membership, lifecycle, and expiry across both `itgraph-bot` and `yt-radar`.
- Route every manual-review card, early-access application, `/status`, and admin action strictly to `BOT_ADMIN_ID` while keeping alerts, digests, day summaries, and weekly lists in the alert group.
- Bootstrap existing subscribers from `BOT_SUBSCRIBER_IDS` idempotently without losing `started_at`/`stopped_at` or resurrecting revoked/expired rows on restart.
- Keep `itgraph_bot`'s database privileges tightly scoped to bot/delivery tables and keep `neutralise.sql`/`readback.sql` complete.

**Non-Goals:**

- Multi-admin permissions or payment webhooks.
- Resolving unseen `@username` values or querying Telegram via MTProto.
- Dropping `itgraph_bot_subscribers` in this release (retired in a follow-up after production migrates).

## Decisions

### 1. Schema and database grants

One Alembic migration on top of `1fee5fa05968`:

```text
bot_subscribers (extended)
  subscriber            text         PK     -- unkeyed blake2b(chat_id, 16B hex), unchanged
  chat_id               bigint       UNIQUE NULL  -- NULL only until bootstrap fills legacy rows
  username              text         NULL   -- lowercased without '@', refreshed from updates
  added_at              timestamptz  NOT NULL DEFAULT now()
  started_at            timestamptz  NULL   -- altered nullable; NULL until user sends /start
  stopped_at            timestamptz  NULL   -- set when Telegram says user blocked the bot
  expires_at            timestamptz  NULL   -- NULL = unlimited; UTC instant of 00:00 MSK expiry
  revoked_at            timestamptz  NULL   -- set on manual removal by admin
  last_day_notified_at  timestamptz  NULL   -- 10:00 MSK reminder sent marker
  expired_notified_at   timestamptz  NULL   -- 00:00 MSK expiry notice sent marker

bot_known_chats (new)
  chat_id               bigint       PK
  username              text         NULL   -- lowercased without '@', indexed (NON-UNIQUE)
  seen_at               timestamptz  NOT NULL
```

- **Why keep `subscriber` as PK?** `yt_radar_deliveries.subscriber` references the same hash without an FK, so existing delivery history and `itgraph_metrics` queries stay untouched.
- **Why `NON-UNIQUE` index on `bot_known_chats.username`?** Telegram users can drop and recycle usernames; if user A changes away from `@alice` without messaging the bot again and user B claims `@alice`, a unique constraint would fail the upsert. Instead, lookup returns all matches; if `> 1`, the admin sees the candidate IDs with `seen_at` dates and picks by ID.
- **Single active predicate (`src/itgraph/db/bot_subscriptions.py`):**
  - Entitled (unlimited search, listed in admin): `chat_id IS NOT NULL AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now)`.
  - Radar-eligible (`yt_radar.make_copies` and `claim_copies`): entitled AND `started_at IS NOT NULL AND stopped_at IS NULL`.
- **Grants for `itgraph_bot`:**
  - `bot_subscribers`: keep `SELECT, INSERT`; widen column `UPDATE` to `(chat_id, username, added_at, started_at, stopped_at, expires_at, revoked_at, last_day_notified_at, expired_notified_at)`. Still no `DELETE`, no updating PK `subscriber`.
  - `bot_known_chats`: `SELECT, INSERT` and `UPDATE (username, seen_at)`. No `DELETE`.
  - `bot_search_trials`: existing `UPDATE (used, ...)` already suffices for resetting `used = 0`.
  - `yt_radar_deliveries`: existing `UPDATE (..., delivered_at, outcome, ...)` already suffices for closing undelivered copies.
- *Alternative:* Store `@username` inside `bot_search_trials`. Rejected: keeps trial counts decoupled and pseudonymous under the keyed hash, with zero link between `bot_known_chats` and query counts.

### 2. One-time idempotent startup bootstrap

At bot startup (after DB pool init, before delivery/update intake), `bootstrap_subscribers(session, settings.bot_subscriber_ids, now)`:

```sql
INSERT INTO bot_subscribers (subscriber, chat_id, added_at, started_at, stopped_at, expires_at, revoked_at)
VALUES (:subscriber, :chat_id, :now, NULL, NULL, NULL, NULL)
ON CONFLICT (subscriber) DO UPDATE
SET chat_id = EXCLUDED.chat_id
WHERE bot_subscribers.chat_id IS NULL;
```

- Existing hash-only row (`chat_id IS NULL`) gains its `chat_id`, keeping `started_at`/`stopped_at` and unlimited `expires_at = NULL`.
- ID from `BOT_SUBSCRIBER_IDS` with no row yet (e.g., never sent `/start`) becomes an active unstarted unlimited subscriber immediately.
- Row that already has `chat_id IS NOT NULL` (even if later revoked or expired via admin) is untouched, so restarts never undo admin changes.
- In a follow-up release after production verifies the migration, `itgraph_bot_subscribers` / `BOT_SUBSCRIBER_IDS` and this helper are removed.

### 3. Routing, destinations, and access control

```text
+--------------------+     +---------------------------+     +--------------------+
| Alert group topics |     | Admin DM (BOT_ADMIN_ID)   |     | Private chats      |
| (tg, yt_en, yt_ru) |     |                           |     | (subscribers/all)  |
+--------------------+     +---------------------------+     +--------------------+
| alerts             |     | rising offers (tg, yt)    |     | /start, search     |
| digests            |     | family pairs (tg, yt, x)  |     | about, request acc |
| day summaries      |     | candidate review cards    |     | radar alerts (sub) |
| weekly lists       |     | early-access applications |     | similar / comments |
| top comments btn   |     | admin menu + /status      |     | expiry notices     |
+--------------------+     +---------------------------+     +--------------------+
```

- `bot/destinations.py` gains `admin_destination(settings)` returning `Destination(key="admin", platform=Platform.TELEGRAM, chat_id=settings.bot_admin_id, topic_id=None, daily_cap=0, quiet_from=settings.alert_quiet_from_hour, quiet_to=settings.alert_quiet_to_hour, digest_hour=0, zone=settings.watch_timezone)`.
- `deliver_once` separates:
  - Group destinations (`telegram`, `youtube_en`, `youtube_ru`): `_deliver_due`, `_maybe_digest`, `_put_top_comments_buttons`, `_write_summaries_in`, `maybe_summary`, `_deliver_weekly`.
  - Admin destination: `_deliver_offers` (TG rising), `_deliver_yt_offers` (iterating both `EN` and `RU` routes in rank order), `_deliver_family_cards` (TG pairs, cross pairs, and YT pairs for both `EN` and `RU` routes), `_close_family_cards` (all three sources, ignoring quiet hours).
  - `Applications` worker sends early-access cards to `admin_destination` with button `✅ Выдать доступ` (`ea:<chat_id>`).
  - `deliver_radar` queries active started subscribers directly from `bot_subscribers` (`chat_id` is in the row), dropping reads of `settings.bot_subscriber_ids`.
- **Router ordering and filters:**
  1. Private-chat outer middleware (on `public` + `configured` or dispatcher level, scoped to `chat.type == "private"` and `from_user` present): upserts `bot_known_chats(chat_id, username, seen_at)` and updates `bot_subscribers.username` if a row exists. Reads no message text.
  2. **`admin` router** (requires `F.from_user.id == admin_id`):
     - `/status` (in private chat or alert chat).
     - Callbacks `rv:`, `yv:`, `tf:`, `yf:`, `cf:`, `tr:`, `yr:`, `ct:`, `cy:`, `ea:` (in private chat or alert chat, so the 8 existing cards in the alert group remain actionable only by the admin).
     - Private-chat-only admin UI: `🛠️ Админка`, `📋 Управление подписками`, `🔄 Сбросить поисковые запросы`, `↩️ Назад`, `adm:*` callbacks, and stateful admin text prompts (including `↩️ Отмена` when in admin input mode).
  3. **`configured` router** (alert chat or active subscriber private chat, checked dynamically against DB): `sm:` (`🔎 Похожее`) and `tg:`/`yt:` (`👄 Топ комментариев`).
  4. **`public` router** (`F.chat.type == "private"`): `/start`, `🔍 Поиск`, `ℹ️ О боте`, `↩️ Отмена`, plain text, `q:*`, `ea:ask`. Default reply keyboard helper appends the `🛠️ Админка` row when `chat_id == admin_id`.
- **Startup check:** `check_chats` still verifies `ALERT_CHAT_ID` and its forum/topic requirement. It does **not** fail startup if `BOT_ADMIN_ID` has never sent `/start` yet; any send refusal logs a warning and retries on the next pass.

### 4. Duration math and subscription lifecycle worker

Single pure helper module (in `src/itgraph/db/bot_subscriptions.py`):

- **Calendar boundary (`Europe/Moscow`):**
  - Setting `N` days on an unlimited/new/expired subscription: `today_msk = now.astimezone(MSK).date()`, `expires_at = datetime.combine(today_msk + timedelta(days=N + 1), time(0, 0), tzinfo=MSK).astimezone(UTC)`. Granting `1` day late at 23:00 MSK still gives one full next day plus tonight's remainder, so the `10:00 MSK` warning fires on the last active day and expiry fires at `00:00 MSK` the next day.
  - Extending an active dated subscription: `expires_at + timedelta(days=N)` (aligned to `00:00 MSK`).
  - Display format: `last_active_date(expires_at) = (expires_at.astimezone(MSK) - timedelta(microseconds=1)).date()`, shown as `до 28 дек` (adding year for non-current years).
- **Renewal clears markers:** Adding/extending/re-activating sets `revoked_at = NULL`, `last_day_notified_at = NULL`, `expired_notified_at = NULL` (keeping `started_at` and `stopped_at` as they were).
- **Per-pass lifecycle sweep (`process_subscription_lifecycle` inside `deliver_once`, runs even if no radar copies exist):**
  1. Close undelivered `yt_radar_deliveries` rows whose subscriber is revoked or has `expires_at <= now` (`outcome = 'closed'`, `delivered_at = now`).
  2. Outside quiet hours (02:00–07:00 MSK, via radar destination's quiet check):
     - Last-day warning: rows with `revoked_at IS NULL`, `expires_at > now`, `last_day_notified_at IS NULL`, `stopped_at IS NULL`, where `local_now.date() == last_active_date(expires_at)` and `local_now.hour >= 10`. Send DM and set `last_day_notified_at = now`; on `Blocked`, set both `last_day_notified_at = now` and `stopped_at = now`.
     - Expiry notice: rows with `revoked_at IS NULL`, `expires_at <= now`, `expired_notified_at IS NULL`, `stopped_at IS NULL`. Send DM and set `expired_notified_at = now`; on `Blocked`, set both `expired_notified_at = now` and `stopped_at = now`.
- **Manual removal:** Immediately sets `revoked_at = now`, closes undelivered radar copies in the same transaction, and attempts to send the cancellation DM immediately (catching `Blocked`/errors cleanly so removal always succeeds).
- **Early-access `✅ Выдать доступ` (`ea:<chat_id>`):**
  - If already active → answer alert saying already active, remove button.
  - Otherwise activate unlimited row (`expires_at = NULL`, `revoked_at = NULL`). If outside quiet hours, send access-opened DM (catching `Blocked` and informing admin); if inside quiet hours, inform admin that access is active without sending the welcome DM. Remove button.

### 5. Admin UI state machine and callback data

In-memory state per admin (cleared on restart, matching `search_mode`):

- `admin_mode`: `None | "menu" | "reset_confirm" | "add_subscriber" | ("duration", chat_id)`.
- Entering any admin input prompt discards `search_mode`; pressing `🔍 Поиск` discards `admin_mode`; `↩️ Назад` / `↩️ Отмена` clears the active prompt.
- Reset confirmation checks `(message.text or "").strip() == "Сбросить поисковые запросы"`. Any mismatch cancels immediately and clears `admin_mode`.
- Reset SQL: computes `excluded = [trial_key(cid) for cid in active_chat_ids]` and runs `UPDATE bot_search_trials SET used = 0 WHERE used > 0 AND account <> ALL(:excluded)` (omitting the `ALL` clause when `excluded` is empty). `access_requested_at` is never touched.
- Inline callbacks (all ≤ 64 bytes):
  - `adm:list:<page>` (10 active subscribers per page; clicking a subscriber or compact button row opens `adm:sub:<chat_id>`)
  - `adm:add`
  - `adm:sub:<chat_id>`
  - `adm:term:<chat_id>`
  - `adm:ext:<chat_id>:<7|30|inf>`
  - `adm:del:<chat_id>`
  - `adm:delyes:<chat_id>`
- Note: `adm:*` callbacks carry `chat_id` directly so inline buttons stay usable even after a bot restart.

### 6. Config, deploy role, restore, and docs

- **Config (`src/itgraph/config.py`):** add `bot_admin_id: int | None = Field(default=None, gt=0)`. `itgraph bot` exits non-zero naming `BOT_ADMIN_ID` if unset.
- **Deploy role (`deploy/ansible/itgraph/`):**
  - `meta/argument_specs.yml`: required `itgraph_bot_admin` (`type: int`).
  - `tasks/inputs.yml`: assert `itgraph_bot_admin | int > 0`.
  - `vars/main.yml`: add `BOT_ADMIN_ID: "{{ itgraph_bot_admin | string }}"` to `itgraph-bot` Secret alone.
  - Keep `itgraph_bot_subscribers` optional (`default: []`) for this release's one-time bootstrap.
  - `tests/test_deploy_role*.py`, `deploy/ansible/e2e.sh`, `deploy/ansible/e2e_telegram.py`: supply synthetic `itgraph_bot_admin` and assert `BOT_ADMIN_ID` is absent from all non-bot Secrets/pods.
- **Restore (`deploy/ansible/itgraph/files/`):**
  - `neutralise.sql`: add `DELETE FROM bot_known_chats WHERE true;` beside `bot_subscribers` and `bot_search_trials`.
  - `readback.sql`: add `['known bot chats', $q$SELECT count(*) FROM bot_known_chats$q$]`.
- **Public & project docs:**
  - `docs/privacy.html`, `docs/terms.html` (EN and RU): document storage of subscriber `chat_id`/`username`/expiry and `bot_known_chats` (`chat_id`, lowercased `@username`, `seen_at`), reiterating that query text and links to `bot_search_trials` are never stored.
  - `src/itgraph/README.md`, `deploy/runbook.md`: document `BOT_ADMIN_ID` / `itgraph_bot_admin`, DB tables/grants, and legacy bootstrap note for `itgraph_bot_subscribers`.
- **Infrastructure repository (separate operator change, outside this repo):**
  - Add `vault_itgraph_bot_admin` and bridge `itgraph_bot_admin` in `group_vars/all/main.yml`.
  - Update subscriber Secret verification and `ItgraphRadarAlertsStuck` alert text to reflect DB-managed subscriptions.

## Risks / Trade-offs

- **[Admin has not pressed `/start` in a fresh environment]** → Bot still starts cleanly; sends log a warning and retry until the admin opens the bot.
- **[`bot_known_chats` holds non-subscribers' `chat_id` and `@username`]** → Explicitly disclosed in `privacy.html` and `terms.html`; wiped by `neutralise.sql` and verified empty by `readback.sql`; contains no message text, query text, or link to `bot_search_trials`.
- **[Username recycling causes two rows with the same cached username]** → Lookup detects ambiguity and displays candidate IDs with `seen_at` dates instead of granting access to the wrong person.
- **[Existing 8 review cards remain in the alert group]** → Restricted to `from_user.id == admin_id` so the admin can finish them while other group members cannot trigger decisions.
- **[Production migration gap: `89088ecce922` → `1fee5fa05968` → new revision]** → `alembic upgrade head` runs automatically before the bot restarts during deploy; bootstrap fills `chat_id` for all IDs currently in `BOT_SUBSCRIBER_IDS`.
- **[Downtime across 10:00 or 00:00 MSK]** → Expiry stops entitlement and closes queued radar copies immediately upon wake; expiry DM waits until quiet hours end if woken between 02:00 and 07:00 MSK; last-day warning fires once if woken between 10:00 and 23:59 MSK on the last active day.
- **[Resetting trial queries on non-subscribers vs users who blocked the bot]** → `UPDATE bot_search_trials SET used = 0` resets counts cleanly without deleting `access_requested_at`.

## Migration Plan

1. Operator approves/edits `Target Bot Copy` in `proposal.md`.
2. Implement code, migration, role changes, docs, and tests; pass `make validate`.
3. In the infrastructure repository, add `vault_itgraph_bot_admin` (test first, then prod) and bridge `itgraph_bot_admin`.
4. Deploy to test environment first: verify migration, bootstrap, admin menu, review cards in admin DM, non-admin lock-down, add/extend/revoke/expiry, and query reset.
5. Promote to production. Verify all 3 bootstrapped subscribers appear in `📋 Управление подписками` (with `expires_at = NULL`, active/unstarted states matching reality).
6. In a follow-up release, remove `itgraph_bot_subscribers` / `BOT_SUBSCRIBER_IDS` and the bootstrap helper from both repositories.

**Rollback:** Revert to the previous pinned release before retiring `itgraph_bot_subscribers`. Existing `bot_subscribers` hashes and `bot_search_trials` rows remain intact; the previous release reads `BOT_SUBSCRIBER_IDS` again. (Do not downgrade Alembic on the working database; verify downgrade only on a `_test` scratch DB.)
