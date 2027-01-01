# Design

## Context

See `proposal.md` — Why. What shapes the approach:

- **One predicate decides who gets hot topics.** `radar_eligible_filter` in `src/itgraph/db/bot_subscriptions.py` (active, started, not blocked) is read by three callers: `make_copies` in `src/itgraph/db/yt_radar.py`, run by the `yt-radar` Job that makes a copy of a passed video for each eligible subscriber; and `claim_copies` and `radar_subscribers`, read by the bot's delivery pass (`src/itgraph/bot/radar.py`). The last-day and expiry notices are selected by `due_last_day_notices` / `due_expiry_notices`, which look at `stopped_at` alone.
- **The row speaks in stamps.** `bot_subscribers` holds `started_at`, `stopped_at` (Telegram said the chat blocked the bot), `expires_at`, `revoked_at` and two notice markers. `stop_subscriber` in `db/yt_radar.py` is the existing "stop and close the copies" write: one transaction, `outcome = closed` on every undelivered copy. `start_subscriber` sets `started_at`, clears `stopped_at` and names no other column; `grant_subscription` (the admin's add, `✅ Выдать доступ`) keeps `started_at` and `stopped_at`.
- **The keyboard is built from a boolean.** `reply_default(chat_id, *, admin_id, is_subscriber)` in `src/itgraph/bot/public.py` puts `(🔍 Поиск, 🤖 MCP, ℹ️ О боте)` on one row for an active subscriber and `(🔍 Поиск, ℹ️ О боте)` for everyone else. Its callers learn the boolean from `is_active_subscriber`: `_default_kb` in the public router, and the admin router's `↩️ Назад` through the `default_reply_markup` lambda in `src/itgraph/bot/handlers.py`.
- **A label is never a query.** In the public router the exact-label handlers (`/start`, `🔍 Поиск`, `↩️ Отмена`, `ℹ️ О боте`) are registered before `plain_text`. A reply keyboard stays on the client until the bot sends another.
- **Grants.** `itgraph_bot` holds table-level `SELECT, INSERT` and column-level `UPDATE` on `bot_subscribers` (the column list is in migration `5e511321daeb`); the `yt-radar` Job connects as `itgraph_bot` as well. `itgraph_mcp` holds a column-level `SELECT` on `subscriber`, `expires_at`, `revoked_at` and nothing else of the row.
- **Restore.** `deploy/ansible/itgraph/files/neutralise.sql` deletes `bot_subscribers` whole and closes every undelivered copy; `files/readback.sql` counts both.
- **A copy nobody receives is watched.** `itgraph_radar_alerts_oldest_undelivered_seconds` (`src/itgraph/metrics/series.py`) is the age of the oldest copy with `delivered_at IS NULL`, whoever it is for.
- **The e2e suite quotes the copy.** `deploy/ansible/e2e.sh` waits for a stranger's `/start` to contain «10 запросов»; the new onboarding (proposal, *Target Bot Copy*) says «10 поисковых запросов». Nothing else in the script quotes a string this change edits: `«Осталось запросов: N из 10»` and `«Доступ открыт»` stay as they are.
- **Production on 2027-01-01** (aggregates read as `itgraph_reader`): 3 active subscribers, all started, none blocked, no undelivered copy. The migration rewrites no row.
- **Already decided by the operator** (2027-01-01; in `proposal.md`, *What Changes*): the toggle works for an unstarted subscriber and `/start` keeps the opt-out; the opted-out `/start` text; renewal keeps the opt-out.

## Goals / Non-Goals

**Goals:**

- One cell and one predicate, so the `yt-radar` Job and the bot cannot disagree on who gets hot topics.
- The opt-out behaves as one more stamp of the row: written by the toggle alone, kept by `/start` and by renewal.
- Every surface that shows the default keyboard reads the subscriber row once.
- Every new string lives in `copy.py` and is covered by the style tests that exist, with no new check.
- The e2e suite keeps proving the stranger's onboarding and gains the toggle at its widest seam.

**Non-Goals:**

- No re-check of eligibility between a copy's claim and its send (Risks).
- No change to how `stopped_at` is written or read, to the notices, to the lifecycle sweep, or to MCP access.
- No new table, view or index; no rename of "radar" inside the code.
- What the proposal lists: the admin labels that exist, the admin-only strings, `DESCRIPTION_PROFILE`, `docs/*.html`.

## Decisions

### 1. A nullable stamp: `bot_subscribers.hot_topics_off_at`

`NULL` means the topics are on; a timestamp records when the subscriber turned them off. `SubscriberView` gains `hot_topics_off_at`.

- *Why:* the row already answers "since when" for every other state, and a nullable column asks nothing of the rows that exist or of the inserts that do not name it (`bootstrap_subscribers`, `start_subscriber`).
- *A boolean `hot_topics_enabled`:* says nothing of when, and is the row's only boolean.
- *A table of its own:* the proposal would then owe `neutralise.sql`, `readback.sql` and their tests an edit, and the predicate a join, for one value.
- *`stopped_at`:* forbidden by the specs — the admin would read a block.

### 2. The predicate, not a second one

`radar_eligible_filter` gains `BotSubscriber.hot_topics_off_at IS NULL`. From that alone `make_copies` makes no copy for an opted-out subscriber, `claim_copies` claims none, and `radar_subscribers` leaves them out of `destinations`. The notices and `close_inactive_radar_copies` do not read the predicate and are not touched.

- *A separate predicate for the two copy makers:* two places to keep in step, and `radar_subscribers` would still need it.

### 3. Two writes beside `start_subscriber` and `stop_subscriber`

In `src/itgraph/db/yt_radar.py`, the module that owns closing copies:

- `turn_hot_topics_off(session, *, subscriber, at) -> int` sets `hot_topics_off_at` and closes the subscriber's undelivered copies (`delivered_at = at`, `outcome = CLOSED`) in one transaction, as `stop_subscriber` does, and touches no other column. Returns how many closed.
- `turn_hot_topics_on(session, *, subscriber, at) -> int` closes whatever is still undelivered for the subscriber, then sets `hot_topics_off_at` to `NULL`, in one transaction. The close comes first because a copy can be made for a subscriber who is already opted out — by a Job on the previous image during a rollout, or by an `INSERT … SELECT` whose snapshot predates the press — and such a copy is not "a video that passes after re-enabling". Returns how many closed.
- Neither reopens anything: a closed copy has `delivered_at` set, and `claim_copies` reads `delivered_at IS NULL`.
- `start_subscriber` and `grant_subscription` are not edited. Neither names the column, so the opt-out survives `/start` and renewal by construction; an unstarted subscriber who never opted out has `NULL` there, so "an active unstarted subscriber starts … hot-topic alerts become enabled" holds as the spec says.

*Clearing the opt-out in `start_subscriber` when `started_at` was `NULL`:* contradicts the operator's decision that a later `/start` leaves the topics off.

### 4. The handler: a label before `plain_text`

Two message handlers in the public router (`src/itgraph/bot/public.py`), on the exact labels, registered with the other label handlers and before `plain_text`:

- `BTN_TOPICS_ON = "🔥 Темы: вкл"` — the button **shown while on**; pressing it turns them off.
- `BTN_TOPICS_OFF = "🔕 Темы: выкл"` — the button **shown while off**; pressing it turns them on.

A press: read the row (`get_subscriber`, `is_active(now)`); leave search mode and clear a pending admin prompt, as `🤖 MCP` does.

- **No active row** — a stranger, or a subscriber revoked or expired whose client still shows the keyboard they were given: write nothing, answer `PLAIN_TEXT_OUTSIDE_MODE` with the non-subscriber keyboard, which replaces the stale button.
- **An active row:** write in the direction the pressed label names, then answer with that direction's confirmation (`TOPICS_TURNED_OFF`, `TOPICS_TURNED_ON`) and the keyboard with the other label.

The write is idempotent and the reply follows the label pressed, since the write makes the row match it: a double press, or a press on a keyboard older than the row, ends on a true screen. One read and one write per press.

- *Registered after `plain_text`:* a non-subscriber in search mode pressing the stale button would spend a trial query on the words of a button. This is how `ℹ️ О боте` is placed today.
- *A callback button:* the proposal fixes a reply-keyboard toggle; a callback needs a message to hang under.

### 5. The keyboard from the row

`reply_default(chat_id, *, admin_id, is_subscriber=False, topics_off=False)`: for a subscriber `(BTN_SEARCH, BTN_MCP)` and then `(BTN_TOPICS_OFF if topics_off else BTN_TOPICS_ON, BTN_ABOUT)`; `(BTN_SEARCH, BTN_ABOUT)` for everyone else; `(BTN_ADMIN,)` last for the admin. `DEFAULT_REPLY_BUTTONS` — the non-subscriber row — is unchanged, so `bot/search.py` needs no edit.

The callers stop passing a boolean and hold the row instead: `_is_subscriber` in the public router becomes a helper returning the active `SubscriberView` or `None` (`get_subscriber` by the unique `chat_id`: one read where the boolean cost one), and `exit_admin` in the admin router the same. `/start` reads the row once, calls `start_subscriber` — which changes `started_at` and `stopped_at` alone — and answers from the row it already holds: `START_SUBSCRIBER_TOPICS_OFF` with `topics_off=True` where `hot_topics_off_at` is set, else `START_SUBSCRIBER`.

- *A second query for the flag at each keyboard:* a round trip per message for a value the first read already held.

### 6. `ℹ️ О боте`: the status line, opt-out first

The select adds `hot_topics_off_at`. It set → `STATUS_SUBSCRIBER_TOPICS_OFF`; else `started_at` null or `stopped_at` set → `STATUS_LISTED_UNSTARTED`; else `STATUS_SUBSCRIBER`. `about_text(status_line=…, is_subscriber=…)` keeps its signature.

- *Unstarted first:* would tell a subscriber who is both that the messages "start after `/start`" — false, since the toggle works before `/start`.

### 7. The admin label: `темы выключены`

`radar_status_label`: `stopped_at` set → `бот заблокирован`; else `hot_topics_off_at` set → `темы выключены`; else `started_at` null → `ждёт /start`; else `радар включён`. The block stays first: it is the stronger state and the label's established meaning. A subscriber both unstarted and opted out reads `темы выключены` — the more useful of the two, since nothing will flow after `/start` either. The one function feeds the list, the card and the grant line.

- *`радар выключён`, pairing with `радар включён`:* the admin reads the word the subscriber's button uses (`Темы: выкл`), so «я нажал Темы: выкл» maps onto the label without a translation.

### 8. Migration and grants

`op.add_column("bot_subscribers", sa.Column("hot_topics_off_at", sa.DateTime(timezone=True), nullable=True))`, then `GRANT UPDATE (hot_topics_off_at) ON bot_subscribers TO itgraph_bot`; the downgrade revokes, then drops. Nothing else:

- **No read grant.** `itgraph_bot`'s `SELECT` is table-level and the `yt-radar` Job connects as `itgraph_bot`. `itgraph_mcp`'s column-level `SELECT` needs no more: MCP access does not depend on the opt-out.
- **No index.** The predicate filters a table of a handful of rows.
- **No change to `neutralise.sql` or `readback.sql`.** The row goes whole, and closing undelivered copies is what the first already does.
- The revision is run up and down on a scratch database (`db/guard.py` refuses the downgrade elsewhere), `uv run alembic check` is clean against the model, and the column list and the grants sentence in `src/itgraph/README.md` gain the column.

### 9. The delivery loop is not edited

`deliver_radar` reads the predicate three times and decides nowhere else. One consequence is kept: an opted-out subscriber is out of `destinations`, so the top-comments button is not put under the alerts they already have until they opt back in. That is an edit of an old message, not an alert, and it resumes by itself.

- *Keeping them in `destinations` for the button pass:* two lists to tell apart, for a button under an old message.

### 10. Copy, in one place

Every string is in `proposal.md` (*Target Bot Copy*). New: `BTN_TOPICS_ON`, `BTN_TOPICS_OFF`, `START_SUBSCRIBER_TOPICS_OFF`, `STATUS_SUBSCRIBER_TOPICS_OFF`, `TOPICS_TURNED_OFF`, `TOPICS_TURNED_ON`. The rest are rewritten in place; `BTN_REQUEST_ACCESS` is renamed. `APPLICATIONS_FULL` and `quota_exhausted` interpolate `BTN_REQUEST_ACCESS` instead of repeating its label, so the two cannot drift again — they had to be found by search for this change.

`all_buttons()` and `all_prose()` take the new constants; the style tests in `tests/test_bot_copy.py` cover them as they are.

- *The label spelled out inside the two strings:* what the module does today, and the reason the rename had to be searched for.

### 11. What is asserted where

| Result | Widest seam that can fail for it |
| --- | --- |
| The stranger's onboarding text and keyboard; the three subscriber status lines; `/start` of an opted-out subscriber | `tests/test_bot_public_handlers.py`, at the dispatcher |
| Off, on, an unstarted subscriber, a stranger and a revoked subscriber pressing the label (nothing written, no query spent) | `tests/test_bot_public_handlers.py`, at the dispatcher |
| `reply_default`'s rows | `tests/test_bot_mcp.py`, where it is asserted today |
| The queued copy closes on opt-out and is not sent when quiet hours end; a video passed after re-enabling is delivered and the closed one is not; the notices still reach an opted-out subscriber | `tests/test_bot_radar_delivery.py`, through `deliver_radar` |
| `make_copies` makes none for an opted-out row | `tests/test_yt_radar_db.py`, where `make_copies` is exercised today |
| `itgraph_bot` may turn the topics off and on (the grant) | `tests/test_yt_radar_roles.py`, as the bot role |
| The admin label in the list, the card and the grant line; the admin-subscriber's three rows on `↩️ Назад` | `tests/test_bot_admin.py` |
| The toggle on a cluster: the press, the flipped keyboard on the wire, the column under the real grant, no copy for the next passed video | `deploy/ansible/e2e.sh` |

In `tests/test_launch_copy.py`, `mcp_bullet` reads the line after `• 🤖 <b>MCP</b>`, and `test_about_says_what_is_kept_of_the_token_and_the_requests` is deleted with the sentence it asserted — not flipped to assert the absence.

### 12. The e2e suite

- The stranger's `/start` wait is re-seeded to «10 поисковых запросов»; without it the suite goes red on a copy change.
- The radar block gains the toggle: the subscriber presses `🔥 Темы: вкл` and is answered once, with `🔕 Темы: выкл` on the second row of the keyboard sent, `hot_topics_off_at` set and `stopped_at` empty; a second passed video then leaves `yt_radar_deliveries` where it was. It runs the real image under `itgraph_bot` in the cluster, which pytest cannot: the grant as the migration gave it, and the keyboard as it goes over the wire.
- A full run takes the operator's go-ahead, as always — and this change needs the run either way, because of the re-seeded wait.

- *Only the re-seed:* cheaper, and leaves the toggle proven at the dispatcher and the database alone.

## Risks / Trade-offs

- [A copy claimed and being rendered when the press lands still arrives] → the window is one render and send, and is the one `revoke_subscription` has today; the write and the close are one transaction, and the next pass claims nothing of theirs. No per-copy re-read.
- [A copy made for a subscriber who is already opted out] → never claimed and never sent; closed at opt-in by decision 3. Until then it counts in `itgraph_radar_alerts_oldest_undelivered_seconds`, as a copy of a subscriber blocked in the same window does today. The windows are the rollout's own minutes and two transactions within milliseconds.
- [A revoked or expired subscriber's client keeps the toggle until the bot sends a keyboard] → the first press is answered with the non-subscriber keyboard and spends nothing.
- [`SUBSCRIPTION_LAST_DAY`, `SUBSCRIPTION_EXPIRED` and `SUBSCRIPTION_REVOKED` tell a subscriber who turned the topics off that the messages "will stop" / "stopped"] → one text for every state, as the proposal fixes it; the part that changes for them — the search limit — is true.
- [`ACCESS_OPENED` asks a renewed subscriber for `/start` "to receive hot-topic messages"] → `/start` then answers `START_SUBSCRIBER_TOPICS_OFF`, which names the button, and the admin reads `темы выключены` on the grant line at the same moment.
- [The top-comments button waits under an opted-out subscriber's old alerts] → an edit, not an alert; it resumes when they opt back in.
- [The admin presses the toggle while one of their own text prompts is open] → the prompt takes the text, as it does for `🤖 MCP` today; the prompt's keyboard replaces the default one meanwhile.
- [`docs/index.html` still offers «заявку на ранний доступ» beside a button that reads `🙋 Хочу подписку`] → the proposal's non-goal; both name the same act.
- [BotFather's `About` drifts from `ABOUT_PROFILE`] → a manual step after the release, as `deploy/runbook.md` says.

## Migration Plan

1. **Deploy.** One release carries the migration and the code, and the role runs `alembic upgrade` before the bot starts, as it does. The column is nullable with no default rewrite; production held 3 rows on 2027-01-01.
2. **Rollback.** Redeploying the previous pin is safe: the old code never reads the column. An opted-out subscriber would get alerts again until the new release returns. The downgrade migration drops the column and every opt-out with it, and is for a scratch database alone.
3. **After the release — the operator's.** BotFather `About` from `ABOUT_PROFILE`; `README.ru.md`.

## Open Questions

None that would change the specs, the approach or the tasks.
