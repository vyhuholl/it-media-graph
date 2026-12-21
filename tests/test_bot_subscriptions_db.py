"""Tests for `db.bot_subscriptions`, `reset_non_subscriber_trials`,
and revision `5e511321daeb` grants on a migrated `_test` database.
"""

import asyncio
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from conftest import alembic, as_role, run_as, scalar_at
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db.bot_subscriptions import (
    bootstrap_subscribers,
    close_inactive_radar_copies,
    compute_expires_at,
    due_expiry_notices,
    due_last_day_notices,
    ensure_unlimited_subscription,
    grant_subscription,
    is_active_subscriber,
    last_active_date,
    list_active_subscribers,
    lookup_username,
    mark_expired_notified,
    mark_last_day_notified,
    revoke_subscription,
    set_duration,
    set_subscriber_username,
    subscriber_key,
    upsert_known_chat,
)
from itgraph.db.bot_trials import (
    mark_requested,
    remaining,
    reset_non_subscriber_trials,
    spend,
    trial_key,
    was_requested,
)
from itgraph.db.models import BotSubscriber, YtRadarDeliveryOutcome
from itgraph.db.session import Database

BOT = "itgraph_bot"
READER = "itgraph_reader"
BEFORE = "1fee5fa05968"
MSK = ZoneInfo("Europe/Moscow")

LEGACY_ID = 700001
UNSTARTED_ID = 700002
REVOKED_ID = 700003
STRANGER_ID = 700004
VIDEO = "fakeSubV001"
SECRET = "FakeTestSecretKeyForTrials123456"

NOW = datetime(2026, 12, 21, 20, 0, tzinfo=UTC)  # 23:00 MSK

SEED = f"""
INSERT INTO bot_subscribers (subscriber, started_at, stopped_at)
VALUES ('{subscriber_key(LEGACY_ID)}', '2026-12-10 10:00+00', NULL);
INSERT INTO yt_raw_videos
    (video_id, payload, fetched_at, discovered_at, discovered_via)
VALUES ('{VIDEO}', '{{}}', '2026-12-20 00:00+00', '2026-12-20 00:00+00', 'count');
INSERT INTO yt_raw_video_stats (video_id, observed_at, views)
VALUES ('{VIDEO}', '2026-12-20 00:00+00', 100);
INSERT INTO yt_alerts (kind, video_id, scored_at, band, value)
VALUES ('views_spike', '{VIDEO}', '2026-12-20 00:00+00', 1, 3.5);
INSERT INTO yt_radar_candidates (video_id, alert_id)
SELECT '{VIDEO}', id FROM yt_alerts WHERE video_id = '{VIDEO}';
"""


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    yield migrated_database("bot_subs_role", SEED)


def test_duration_math_uses_moscow_midnight_boundary() -> None:
    # 2026-12-21 23:00 MSK + 1 day -> full day 2026-12-22, expires 2026-12-23 00:00 MSK
    expires = compute_expires_at(1, now=NOW)
    assert expires.astimezone(MSK) == datetime(2026, 12, 23, 0, 0, tzinfo=MSK)
    assert last_active_date(expires) == date(2026, 12, 22)

    # Extending an active dated subscription adds days past its current boundary.
    extended = compute_expires_at(7, now=NOW, current_expires_at=expires)
    assert extended.astimezone(MSK) == datetime(2026, 12, 30, 0, 0, tzinfo=MSK)
    assert last_active_date(extended) == date(2026, 12, 29)

    with pytest.raises(ValueError, match="at least 1"):
        compute_expires_at(0, now=NOW)


async def test_bootstrap_is_idempotent_and_never_resurrects(
    database: Database,
) -> None:
    async with database.session() as session:
        session.add(
            BotSubscriber(
                subscriber=subscriber_key(LEGACY_ID),
                chat_id=None,
                started_at=NOW,
                stopped_at=None,
            )
        )
        session.add(
            BotSubscriber(
                subscriber=subscriber_key(REVOKED_ID),
                chat_id=REVOKED_ID,
                started_at=NOW,
                revoked_at=NOW,
            )
        )

    async with database.session() as session:
        touched = await bootstrap_subscribers(
            session, [LEGACY_ID, UNSTARTED_ID, REVOKED_ID], at=NOW
        )
        assert touched == 2

    async with database.session() as session:
        active = await list_active_subscribers(session, now=NOW)
        assert {(s.chat_id, s.started_at, s.expires_at) for s in active} == {
            (LEGACY_ID, NOW, None),
            (UNSTARTED_ID, None, None),
        }
        assert not await is_active_subscriber(session, REVOKED_ID, now=NOW)

    # Second run changes nothing.
    async with database.session() as session:
        assert (
            await bootstrap_subscribers(
                session, [LEGACY_ID, UNSTARTED_ID, REVOKED_ID], at=NOW
            )
            == 0
        )


def test_bot_role_exercises_subscriptions_known_chats_and_reset(
    migrated: URL,
) -> None:
    async def exercise(session: AsyncSession) -> None:
        assert (
            await bootstrap_subscribers(
                session, [LEGACY_ID, UNSTARTED_ID], at=NOW
            )
            == 2
        )
        await upsert_known_chat(
            session, chat_id=STRANGER_ID, username="@DevUser", at=NOW
        )
        await upsert_known_chat(
            session, chat_id=UNSTARTED_ID, username="devuser", at=NOW
        )
        matches = await lookup_username(session, "@DEVUSER")
        assert len(matches) == 2
        assert {m.chat_id for m in matches} == {STRANGER_ID, UNSTARTED_ID}

        # Username refresh updates bot_subscribers.username too.
        await upsert_known_chat(
            session, chat_id=UNSTARTED_ID, username="@Renamed", at=NOW
        )
        active = await list_active_subscribers(session, now=NOW)
        by_id = {s.chat_id: s for s in active}
        assert by_id[UNSTARTED_ID].username == "renamed"

        # set_subscriber_username updates bot_subscribers alone without touching bot_known_chats.
        await set_subscriber_username(
            session, chat_id=LEGACY_ID, username="@LegacyUser"
        )
        active = await list_active_subscribers(session, now=NOW)
        by_id = {s.chat_id: s for s in active}
        assert by_id[LEGACY_ID].username == "legacyuser"
        assert await lookup_username(session, "legacyuser") == []

        # Grant dated subscription & ensure_unlimited leaves active untouched.
        view = await grant_subscription(
            session, chat_id=STRANGER_ID, days=1, at=NOW
        )
        assert view.expires_at is not None
        kept, created = await ensure_unlimited_subscription(
            session, chat_id=STRANGER_ID, at=NOW
        )
        assert not created
        assert kept.expires_at == view.expires_at

        # Last-day reminder due at 10:00 MSK on 2026-12-22.
        morning = datetime(2026, 12, 22, 6, 59, tzinfo=UTC)  # 09:59 MSK
        assert await due_last_day_notices(session, now=morning) == []
        ten = datetime(2026, 12, 22, 7, 0, tzinfo=UTC)  # 10:00 MSK
        assert [
            s.chat_id for s in await due_last_day_notices(session, now=ten)
        ] == [STRANGER_ID]
        await mark_last_day_notified(
            session, subscriber=view.subscriber, at=ten
        )
        assert await due_last_day_notices(session, now=ten) == []

        # Expiry notice due at 00:00 MSK on 2026-12-23.
        expired_at = datetime(2026, 12, 22, 21, 0, tzinfo=UTC)  # 00:00 MSK
        assert not await is_active_subscriber(
            session, STRANGER_ID, now=expired_at
        )
        assert [
            s.chat_id
            for s in await due_expiry_notices(session, now=expired_at)
        ] == [STRANGER_ID]
        await mark_expired_notified(
            session, subscriber=view.subscriber, at=expired_at
        )
        assert await due_expiry_notices(session, now=expired_at) == []

        # Setting duration to unlimited clears markers and re-activates?
        # Expired row is not active so set_duration returns None.
        assert (
            await set_duration(
                session, chat_id=STRANGER_ID, days=None, now=expired_at
            )
            is None
        )
        # Re-granting unlimited succeeds and clears markers.
        renewed = await grant_subscription(
            session, chat_id=STRANGER_ID, days=None, at=expired_at
        )
        assert renewed.expires_at is None
        assert renewed.last_day_notified_at is None
        assert renewed.expired_notified_at is None

        # Trial reset excludes active subscribers and preserves markers.
        sub_acc = trial_key(STRANGER_ID, SECRET)
        non_sub_acc = trial_key(700099, SECRET)
        await spend(session, sub_acc, limit=10, at=NOW)
        await spend(session, non_sub_acc, limit=10, at=NOW)
        await mark_requested(session, non_sub_acc, at=NOW)
        count = await reset_non_subscriber_trials(
            session, exclude_accounts=[sub_acc]
        )
        assert count == 1
        assert await remaining(session, sub_acc, limit=10) == 9
        assert await remaining(session, non_sub_acc, limit=10) == 10
        assert await was_requested(session, non_sub_acc)

        # Revoke works under bot role.
        revoked = await revoke_subscription(
            session, chat_id=STRANGER_ID, at=expired_at
        )
        assert revoked is not None
        assert not await is_active_subscriber(
            session, STRANGER_ID, now=expired_at
        )

    asyncio.run(as_role(migrated, BOT, exercise))

    # Persist a revoked row with an undelivered radar copy, then close it as bot.
    async def close_and_check(session: AsyncSession) -> tuple[int, object]:
        from sqlalchemy import text

        closed = await close_inactive_radar_copies(session, at=NOW)
        outcome = await session.scalar(
            text(
                "SELECT outcome FROM yt_radar_deliveries "
                f"WHERE subscriber = '{subscriber_key(700088)}'"
            )
        )
        return closed, outcome

    asyncio.run(
        run_as(
            migrated,
            "INSERT INTO bot_subscribers (subscriber, chat_id, started_at, revoked_at) "
            f"VALUES ('{subscriber_key(700088)}', 700088, now(), now()); "
            "INSERT INTO yt_radar_deliveries (video_id, subscriber, passed_at) "
            f"VALUES ('{VIDEO}', '{subscriber_key(700088)}', now())",
        )
    )
    assert asyncio.run(as_role(migrated, BOT, close_and_check)) == (
        1,
        YtRadarDeliveryOutcome.CLOSED.value,
    )


@pytest.mark.parametrize(
    "script",
    [
        "UPDATE bot_subscribers SET subscriber = 'fake-overwrite'",
        "DELETE FROM bot_subscribers",
        "UPDATE bot_known_chats SET chat_id = 1",
        "DELETE FROM bot_known_chats",
        "DELETE FROM bot_search_trials",
    ],
)
def test_bot_role_cannot_delete_or_rewrite_keys(
    migrated: URL, script: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run_as(migrated, script, role=BOT))


def test_reader_selects_bot_known_chats(migrated: URL) -> None:
    asyncio.run(run_as(migrated, "SELECT * FROM bot_known_chats", role=READER))


def test_revision_goes_down_and_up_again(migrated: URL) -> None:
    # Ensure started_at is non-null before downgrade (the legacy seed row has it).
    asyncio.run(
        run_as(
            migrated,
            "DELETE FROM bot_subscribers WHERE started_at IS NULL",
        )
    )
    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    assert (
        asyncio.run(
            scalar_at(
                migrated,
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_name = 'bot_known_chats'",
            )
        )
        == 0
    )

    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    assert (
        asyncio.run(
            scalar_at(
                migrated,
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_name = 'bot_known_chats'",
            )
        )
        == 1
    )
