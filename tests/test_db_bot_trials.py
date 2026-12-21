"""A stranger's trial searches and its early-access marker, on the trial
table.

What is pinned: ten spends count one to ten and the eleventh is refused;
two sessions spending the last query at once are answered once, by the
row; an account with no row has the whole limit; and the marker of an
application is written once, and a second press finds it there.

The count is kept under whatever key a test names: the hash itself is
`test_bot_search`'s.
"""

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from itgraph.db.bot_trials import (
    mark_requested,
    remaining,
    spend,
    was_requested,
)
from itgraph.db.models import BotSearchTrial
from itgraph.db.session import Database

AT = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
LATER = AT + timedelta(minutes=5)
ACCOUNT = "test-account-key-one"


async def _spend(
    database: Database, account: str, *, limit: int
) -> int | None:
    async with database.session() as session:
        return await spend(session, account, limit=limit, at=AT)


async def _row(database: Database, account: str) -> BotSearchTrial:
    async with database.session() as session:
        return (
            await session.execute(
                select(BotSearchTrial).where(BotSearchTrial.account == account)
            )
        ).scalar_one()


async def test_ten_spends_count_one_to_ten_and_the_eleventh_is_refused(
    database: Database,
) -> None:
    spent = [await _spend(database, ACCOUNT, limit=10) for _ in range(11)]

    assert spent == [*range(1, 11), None]
    row = await _row(database, ACCOUNT)
    assert (row.used, row.first_used_at, row.last_used_at) == (10, AT, AT)
    assert row.access_requested_at is None


async def test_the_last_query_spent_by_two_sessions_is_spent_once(
    database: Database,
) -> None:
    """Two devices at the last query: one statement settles both."""
    assert await _spend(database, ACCOUNT, limit=2) == 1

    async with database.session() as first:
        # Spent, and holding the row until this session commits.
        assert await spend(first, ACCOUNT, limit=2, at=LATER) == 2
        second = asyncio.create_task(_spend(database, ACCOUNT, limit=2))
        await asyncio.sleep(0.2)
        assert not second.done()  # waiting on the row the first holds
    assert await second is None
    row = await _row(database, ACCOUNT)
    assert (row.used, row.last_used_at) == (2, LATER)


async def test_an_account_with_no_row_has_the_whole_limit(
    database: Database,
) -> None:
    async with database.session() as session:
        assert (
            await remaining(session, "test-account-key-none", limit=10) == 10
        )
        await spend(session, ACCOUNT, limit=10, at=AT)
        await spend(session, ACCOUNT, limit=10, at=AT)
        assert await remaining(session, ACCOUNT, limit=10) == 8
        # A limit lowered under a count already spent reads as none left,
        # not as a debt.
        assert await remaining(session, ACCOUNT, limit=1) == 0


async def test_the_marker_is_written_once(database: Database) -> None:
    async with database.session() as session:
        assert not await was_requested(session, ACCOUNT)
        assert await mark_requested(session, ACCOUNT, at=AT)
        assert not await mark_requested(session, ACCOUNT, at=LATER)
        assert await was_requested(session, ACCOUNT)
    row = await _row(database, ACCOUNT)
    # The first moment stands, and an application alone spends nothing.
    assert (row.access_requested_at, row.used, row.first_used_at) == (
        AT,
        0,
        None,
    )


async def test_an_application_leaves_a_spent_count_as_it_is(
    database: Database,
) -> None:
    await _spend(database, ACCOUNT, limit=10)
    async with database.session() as session:
        assert await mark_requested(session, ACCOUNT, at=AT)
    row = await _row(database, ACCOUNT)
    assert (row.used, row.access_requested_at) == (1, AT)
