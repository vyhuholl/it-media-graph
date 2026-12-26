"""MCP tables, least-privilege role grants, and ``db.mcp`` behavior."""

import asyncio
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

import pytest
from conftest import alembic, run_as, scalar_at
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError

from itgraph.db.mcp import (
    McpBucket,
    active_token_status,
    hash_token,
    issue_or_rotate_token,
    msk_day,
    next_reset_at,
    record_busy_refusal,
    record_quota_refusal,
    resolve_token,
    spend_quota,
    today_usage,
    touch_token,
)
from itgraph.db.session import Database

MCP = "itgraph_mcp"
BOT = "itgraph_bot"
METRICS = "itgraph_metrics"
BEFORE = "5e511321daeb"
SUB = "fake-mcp-sub-0001"
SUB_REVOKED = "fake-mcp-sub-0002"
SUB_EXPIRED = "fake-mcp-sub-0003"
SUB_CONCURRENT = "fake-mcp-sub-0004"
SUB_DAY = "fake-mcp-sub-0005"

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)

SEED = f"""
INSERT INTO bot_subscribers (subscriber, chat_id, added_at, started_at, revoked_at, expires_at)
VALUES
  ('{SUB}', 900001, '2026-12-20 12:00+00', NULL, NULL, NULL),
  ('{SUB_REVOKED}', 900002, '2026-12-20 12:00+00', '2026-12-20 12:00+00', '2026-12-21 12:00+00', NULL),
  ('{SUB_EXPIRED}', 900003, '2026-12-20 12:00+00', '2026-12-20 12:00+00', NULL, '2026-12-21 21:00+00'),
  ('{SUB_CONCURRENT}', 900004, '2026-12-20 12:00+00', '2026-12-20 12:00+00', NULL, NULL),
  ('{SUB_DAY}', 900005, '2026-12-20 12:00+00', '2026-12-20 12:00+00', NULL, NULL);
"""


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    yield migrated_database("mcp_role", SEED)


def test_bot_issues_rotates_and_mcp_resolves_tokens(migrated: URL) -> None:
    url_str = migrated.render_as_string(hide_password=False)

    async def flow() -> None:
        db = Database(url_str)
        try:
            async with db.session() as session:
                await session.execute(text(f"SET LOCAL ROLE {BOT}"))
                issued = await issue_or_rotate_token(
                    session, subscriber=SUB, at=NOW
                )
                assert issued.raw_token.startswith("itg_")
                assert issued.raw_token != hash_token(issued.raw_token)
                status = await active_token_status(session, subscriber=SUB)
                assert status is not None
                assert status.created_at == NOW
                assert status.last_used_at is None
                first = issued.raw_token

            async with db.session() as session:
                await session.execute(text(f"SET LOCAL ROLE {MCP}"))
                resolved = await resolve_token(
                    session, raw_token=first, now=NOW
                )
                assert resolved is not None
                assert resolved.active is True
                await touch_token(
                    session,
                    token_id=resolved.token_id,
                    last_used_at=resolved.last_used_at,
                    now=NOW,
                )
                # Second touch inside throttle window leaves last_used_at at NOW.
                await touch_token(
                    session,
                    token_id=resolved.token_id,
                    last_used_at=NOW,
                    now=NOW + timedelta(seconds=30),
                )

            async with db.session() as session:
                await session.execute(text(f"SET LOCAL ROLE {BOT}"))
                status_after = await active_token_status(
                    session, subscriber=SUB
                )
                assert status_after is not None
                assert status_after.last_used_at == NOW
                second = (
                    await issue_or_rotate_token(
                        session,
                        subscriber=SUB,
                        at=NOW + timedelta(minutes=1),
                    )
                ).raw_token
                assert second != first

            async with db.session() as session:
                await session.execute(text(f"SET LOCAL ROLE {MCP}"))
                assert (
                    await resolve_token(session, raw_token=first, now=NOW)
                    is None
                )
                new = await resolve_token(session, raw_token=second, now=NOW)
                assert new is not None and new.active is True

            for sub in (SUB_REVOKED, SUB_EXPIRED):
                async with db.session() as session:
                    await session.execute(text(f"SET LOCAL ROLE {BOT}"))
                    tok = await issue_or_rotate_token(
                        session, subscriber=sub, at=NOW
                    )
                async with db.session() as session:
                    await session.execute(text(f"SET LOCAL ROLE {MCP}"))
                    res = await resolve_token(
                        session, raw_token=tok.raw_token, now=NOW
                    )
                    assert res is not None and res.active is False
        finally:
            await db.dispose()

    asyncio.run(flow())


def test_quota_concurrent_spend_and_msk_midnight_rollover(
    migrated: URL,
) -> None:
    url_str = migrated.render_as_string(hide_password=False)
    day = msk_day(NOW)
    asyncio.run(
        run_as(
            migrated,
            "INSERT INTO mcp_usage_days (subscriber, day, vector_calls) "
            f"VALUES ('{SUB_CONCURRENT}', '{day.isoformat()}', 49)",
        )
    )

    async def race() -> list[bool]:
        db = Database(url_str)
        try:

            async def attempt() -> bool:
                async with db.session() as session:
                    await session.execute(text(f"SET LOCAL ROLE {MCP}"))
                    spent = await spend_quota(
                        session,
                        subscriber=SUB_CONCURRENT,
                        bucket=McpBucket.VECTOR,
                        limit=50,
                        now=NOW,
                    )
                    if spent is None:
                        await record_quota_refusal(
                            session,
                            subscriber=SUB_CONCURRENT,
                            bucket=McpBucket.VECTOR,
                            limit=50,
                            now=NOW,
                        )
                        return False
                    return True

            return list(await asyncio.gather(attempt(), attempt()))
        finally:
            await db.dispose()

    outcomes = asyncio.run(race())
    assert sorted(outcomes) == [False, True]

    async def check_busy_and_rollover() -> None:
        db = Database(url_str)
        try:
            async with db.session() as session:
                await session.execute(text(f"SET LOCAL ROLE {MCP}"))
                await record_busy_refusal(
                    session, subscriber=SUB_CONCURRENT, now=NOW
                )
            async with db.session() as session:
                await session.execute(text(f"SET LOCAL ROLE {BOT}"))
                usage = await today_usage(
                    session, subscriber=SUB_CONCURRENT, now=NOW
                )
                assert usage.vector_calls == 50

            before_midnight = datetime(
                2026, 12, 22, 20, 59, tzinfo=UTC
            )  # 23:59 MSK
            after_midnight = datetime(
                2026, 12, 22, 21, 1, tzinfo=UTC
            )  # 00:01 MSK
            assert next_reset_at(before_midnight) == datetime(
                2026, 12, 22, 21, 0, tzinfo=UTC
            )
            async with db.session() as session:
                await session.execute(text(f"SET LOCAL ROLE {MCP}"))
                assert (
                    await spend_quota(
                        session,
                        subscriber=SUB_DAY,
                        bucket=McpBucket.VECTOR,
                        limit=1,
                        now=before_midnight,
                    )
                    is not None
                )
                assert (
                    await spend_quota(
                        session,
                        subscriber=SUB_DAY,
                        bucket=McpBucket.VECTOR,
                        limit=1,
                        now=before_midnight,
                    )
                    is None
                )
                after = await spend_quota(
                    session,
                    subscriber=SUB_DAY,
                    bucket=McpBucket.VECTOR,
                    limit=1,
                    now=after_midnight,
                )
                assert after is not None and after.used == 1
        finally:
            await db.dispose()

    asyncio.run(check_busy_and_rollover())


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT chat_id FROM bot_subscribers",
        "SELECT username FROM bot_subscribers",
        "SELECT discovered_via FROM tg_channels",
        "SELECT reject_note FROM tg_channels",
        "SELECT kind_note FROM tg_channels",
        "SELECT resolve_last_error FROM tg_channels",
        "SELECT discovered_via FROM yt_channels",
        "SELECT reject_note FROM yt_channels",
        "SELECT discovered_via FROM yt_raw_videos",
        "SELECT decision_note FROM affiliation_candidates",
        "SELECT decision_note FROM tg_affiliation_candidates",
        "SELECT decision_note FROM yt_affiliation_candidates",
        "SELECT account FROM bot_search_trials",
        "SELECT chat_id FROM bot_known_chats",
        "SELECT spent FROM yt_quota_days",
        "INSERT INTO mcp_tokens (subscriber, token_hash) VALUES ('x', 'y')",
        "DELETE FROM mcp_tokens",
        "UPDATE mcp_tokens SET revoked_at = now()",
        "DELETE FROM mcp_usage_days",
        "UPDATE tg_channels SET title = 'x'",
    ],
)
def test_mcp_role_cannot_read_private_or_write_tokens(
    migrated: URL, statement: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run_as(migrated, statement, role=MCP))


def test_mcp_role_reads_public_views_and_safe_columns(migrated: URL) -> None:
    asyncio.run(
        run_as(
            migrated,
            "SELECT tg_id, username, title, is_chat, status, kind, lang, linked_to FROM tg_channels; "
            "SELECT channel_id, status, kind, lang, gone_at FROM yt_channels; "
            "SELECT video_id, channel_id, payload, fetched_at FROM yt_raw_videos; "
            "SELECT subscriber, expires_at, revoked_at FROM bot_subscribers; "
            "SELECT platform, channel_id, family_key FROM channel_families;",
            role=MCP,
        )
    )


def test_metrics_role_cannot_read_mcp_token_hash(migrated: URL) -> None:
    asyncio.run(
        run_as(
            migrated,
            "SELECT token_revoked_at, subscriber_revoked_at, subscriber_expires_at "
            "FROM mcp_active_token_states; "
            "SELECT last_used_at FROM mcp_tokens; "
            "SELECT subscriber, day, vector_calls, busy_refusals FROM mcp_usage_days;",
            role=METRICS,
        )
    )
    for forbidden in (
        "SELECT token_hash FROM mcp_tokens",
        "SELECT subscriber FROM mcp_tokens",
        "SELECT subscriber FROM bot_subscribers",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            asyncio.run(run_as(migrated, forbidden, role=METRICS))


def test_migration_goes_down_and_up_again(migrated: URL) -> None:
    def count() -> object:
        return asyncio.run(
            scalar_at(
                migrated,
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_name IN ('mcp_tokens', 'mcp_usage_days')",
            )
        )

    assert count() == 2
    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    assert count() == 0

    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    assert count() == 2
