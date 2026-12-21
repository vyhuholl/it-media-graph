# Tasks

## 1. Schema, Config, And Data Layer

- [x] 1.1 Add `bot_admin_id: int | None = Field(default=None, gt=0)` to `src/itgraph/config.py`, enforce it in `itgraph bot` startup in `src/itgraph/cli.py`, and verify with unit tests in `tests/test_config.py` that positive integers pass while `0`/negative values fail.
- [x] 1.2 Extend `BotSubscriber` and add `BotKnownChat` in `src/itgraph/db/models.py`, create the Alembic migration on top of `1fee5fa05968` (making `started_at` nullable, adding `chat_id`, `username`, `added_at`, `expires_at`, `revoked_at`, `last_day_notified_at`, `expired_notified_at`, creating `bot_known_chats` with non-unique username index, and updating `itgraph_bot` grants), and verify upgrade/downgrade on a `_test` database.
- [x] 1.3 Add `src/itgraph/db/bot_subscriptions.py` containing the single active/radar-eligible predicates, `compute_expires_at` and `last_active_date` helpers (MSK 00:00 boundary), `bootstrap_subscribers` (idempotent fill of `chat_id` where null and insert where missing without resurrecting revoked rows), `upsert_known_chat`, `lookup_username`, CRUD for add/extend/revoke/list, and lifecycle queries (undelivered-copy closure, last-day/expiry notification selection and marking); verify all queries under `SET LOCAL ROLE itgraph_bot` in DB tests (including that PK edits, `DELETE`, and collection tables are refused).
- [x] 1.4 Add `reset_non_subscriber_trials` to `src/itgraph/db/bot_trials.py` using `UPDATE ... SET used = 0 WHERE used > 0` excluding active subscribers' `trial_key(chat_id)` while preserving `access_requested_at`, and verify under `SET LOCAL ROLE itgraph_bot`.
- [x] 1.5 Update `make_copies` and `claim_copies` in `src/itgraph/db/yt_radar.py` to require active, started, unblocked, non-revoked, non-expired rows in `bot_subscribers`, and verify in radar DB tests that unstarted, revoked, and expired subscribers receive no copies.

## 2. Copy, Destinations, And Delivery Routing

- [x] 2.1 Add approved Russian copy and buttons from `proposal.md` (`Target Bot Copy`) to `src/itgraph/bot/copy.py` (informal `ты` for external users, formal `вы` for admin messages, button style checks), update `all_buttons` / `all_prose` and `tests/test_bot_copy.py`, and verify style tests pass.
- [x] 2.2 Add `admin_destination(settings)` to `src/itgraph/bot/destinations.py`, route `Applications` to `admin_destination` with `✅ Выдать доступ` in `src/itgraph/bot/applications.py`, and update `src/itgraph/bot/app.py` so rising offers (TG and both YT routes), family pair cards (TG, cross, and both YT routes), candidate review cards, and closing sweeps go to `admin_destination` while alerts, digests, day summaries, and weekly lists stay in the alert group. Verify via delivery tests.
- [x] 2.3 Update `src/itgraph/bot/radar.py` to read active started subscribers directly from `bot_subscribers` and add `process_subscription_lifecycle` (immediate expiry copy closure, 10:00 MSK last-day warning, 00:00 MSK expiry notice respecting quiet hours and `Blocked`), wired into `deliver_once` and `itgraph bot` startup bootstrap. Verify with delivery tests covering daytime, downtime/quiet hours, blocked users, and renewal clearing markers.

## 3. Bot Admin UI, Middleware, And Access Control

- [x] 3.1 Create `src/itgraph/bot/admin.py` implementing the pure callback parser/keyboards (`adm:*`), input parser (`@username` or positive ID with optional positive days), subscriber list rendering, and admin router/state machine (`🛠️ Админка`, `📋 Управление подписками` list/add/duration/delete flows, and `🔄 Сбросить поисковые запросы` exact-phrase confirmation), and verify pure unit tests for parsing, rendering, and keyboards.
- [x] 3.2 Update `src/itgraph/bot/handlers.py` and `src/itgraph/bot/public.py` to: (a) upsert `bot_known_chats` and refresh `bot_subscribers.username` on private-chat updates without storing query text; (b) gate `/status` and `rv:`, `yv:`, `tf:`, `yf:`, `cf:`, `tr:`, `yr:`, `ct:`, `cy:`, `ea:` to `F.from_user.id == admin_id` (allowing admin to finish old cards in the alert group and answer `/status` in DM or alert chat); (c) switch `ea:<id>` (`✅ Выдать доступ`) to activate an unlimited DB subscription immediately and handle quiet hours / already-active / blocked outcomes; (d) read subscriber entitlement dynamically from PostgreSQL in `public.py` and `configured`; and (e) show `🛠️ Админка` on the admin's default reply keyboard alone while keeping `search_mode` and `admin_mode` mutually exclusive.
- [x] 3.3 Update and expand handler tests (`tests/test_bot_handlers.py`, `tests/test_bot_public_handlers.py`, `tests/test_bot_radar_handlers.py`, `tests/test_bot_family_handlers.py`, plus new admin handler tests) covering: admin who is also a subscriber, non-admin lock-down on `/status`/old group cards/`adm:*`, add by known/unseen/ambiguous `@username` and numeric ID, extend/unlimited/custom duration, revoke with confirmation and DM, reset exact-phrase confirmation/mismatch/cancel, and `✅ Выдать доступ` flows.

## 4. Deploy Role, Restore Safety, And Docs

- [x] 4.1 Add required `itgraph_bot_admin` to `deploy/ansible/itgraph/meta/argument_specs.yml`, validate `> 0` in `tasks/inputs.yml`, pass `BOT_ADMIN_ID` solely to `itgraph-bot` in `vars/main.yml` (keeping `itgraph_bot_subscribers` optional for one-release bootstrap), and update `tests/test_deploy_role*.py`, `deploy/ansible/e2e.sh`, and `deploy/ansible/e2e_telegram.py` to verify input validation and secret isolation.
- [x] 4.2 Update `deploy/ansible/itgraph/files/neutralise.sql` and `files/readback.sql` to delete and verify `bot_known_chats`, and verify restore mutation tests fail if the new statement is removed.
- [x] 4.3 Update `docs/privacy.html` and `docs/terms.html` (EN and RU), `src/itgraph/README.md`, and `deploy/runbook.md` to document `BOT_ADMIN_ID` / `itgraph_bot_admin`, `bot_subscribers` and `bot_known_chats` storage and retention, and the temporary bootstrap role of `itgraph_bot_subscribers`.

## 5. Final Verification

- [x] 5.1 Run `make validate` (ruff, mypy, pytest, ansible-lint) and confirm all checks pass green.

## Workflow follow-up

- Operator reviews and commits approved `Target Bot Copy` in `proposal.md` before implementation begins.
- In the infrastructure repository, add `vault_itgraph_bot_admin` (test environment first, then production), bridge `itgraph_bot_admin`, and update subscriber Secret verification and the `ItgraphRadarAlertsStuck` alert description.
- Deploy to the test environment first (and optionally run `make test-e2e`), then promote to production and verify all 3 bootstrapped subscribers appear in `📋 Управление подписками` as unlimited.
- In a follow-up release after production verifies the migration, remove `itgraph_bot_subscribers` / `BOT_SUBSCRIBER_IDS` and the startup bootstrap helper from both repositories.
- Archive `add-bot-admin-and-subscriptions` after verification.
