"""The comments schedule: what is due, what a read recorded, what a poll wrote.

Every scenario of the schedule is answered on real rows of a `_test`
database, with publication times and counts that spell out the case. The
read stages are the schedule's memory of what was asked for: a post is
due at its first age, again at its second, and never after — and a
reading taken late is one reading, not two.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from itgraph.db.models import (
    Channel,
    ChannelStatus,
    CommentThread,
    DiscoverySource,
    RawMessage,
)
from itgraph.db.session import Database
from itgraph.db.tg_comments import (
    due_posts,
    mark_unreadable,
    note_readings,
    record_attempt,
    record_read,
    seed_into_schedule,
    seeding_page,
)

# Patterned, small, beyond any real id: channel 3, posts 10 and 20.
CHANNEL = 3
POST = 10
OTHER_POST = 20
NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


async def _seed_channel(database: Database) -> None:
    async with database.session() as session:
        session.add(
            Channel(
                tg_id=CHANNEL,
                username="fake_channel_3",
                status=ChannelStatus.SEED,
                discovered_via=DiscoverySource.MANUAL,
            )
        )
        await session.flush()
        session.add(
            RawMessage(channel_id=CHANNEL, msg_id=POST, payload={"id": POST})
        )


async def _post(
    database: Database,
    msg_id: int,
    *,
    published_at: datetime,
    comments: int,
) -> None:
    """A schedule row, as the poll's upsert writes one."""
    async with database.session() as session:
        await note_readings(
            session,
            channel_id=CHANNEL,
            readings={msg_id: (published_at, comments)},
        )
        await session.commit()


async def _row(database: Database, msg_id: int) -> CommentThread:
    async with database.session() as session:
        return (
            await session.execute(
                select(CommentThread).where(
                    CommentThread.channel_id == CHANNEL,
                    CommentThread.msg_id == msg_id,
                )
            )
        ).scalar_one()


async def _due(database: Database, *, limit: int = 10) -> list[int]:
    async with database.session() as session:
        return [
            post.msg_id
            for post in await due_posts(session, now=NOW, limit=limit)
        ]


async def test_a_post_is_due_at_its_first_age_and_not_before(
    database: Database,
) -> None:
    await _seed_channel(database)
    await _post(
        database,
        POST,
        published_at=NOW - timedelta(hours=40),
        comments=4,
    )
    assert await _due(database) == []


async def test_a_post_is_due_once_its_first_age_passes(
    database: Database,
) -> None:
    await _seed_channel(database)
    await _post(
        database,
        POST,
        published_at=NOW - timedelta(hours=49),
        comments=4,
    )
    assert await _due(database) == [POST]


async def test_a_first_read_sets_the_second_age_and_no_third(
    database: Database,
) -> None:
    await _seed_channel(database)
    published = NOW - timedelta(days=3)
    await _post(database, POST, published_at=published, comments=4)
    async with database.session() as session:
        await record_read(
            session,
            channel_id=CHANNEL,
            msg_id=POST,
            published_at=published,
            read_at=NOW - timedelta(days=2),
            stored=4,
        )
        await session.commit()

    assert await _due(database) == []

    async with database.session() as session:
        await record_read(
            session,
            channel_id=CHANNEL,
            msg_id=POST,
            published_at=published,
            read_at=NOW,
            stored=6,
        )
        await session.commit()
    assert await _due(database) == []
    row = await _row(database, POST)
    assert (row.first_stored, row.second_stored) == (4, 6)
    assert row.second_read_at == NOW


async def test_a_reading_taken_late_is_one_reading_not_two(
    database: Database,
) -> None:
    await _seed_channel(database)
    published = NOW - timedelta(days=9)
    await _post(database, POST, published_at=published, comments=12)
    async with database.session() as session:
        await record_read(
            session,
            channel_id=CHANNEL,
            msg_id=POST,
            published_at=published,
            read_at=NOW,
            stored=12,
        )
        await session.commit()
    row = await _row(database, POST)
    assert (row.first_read_at, row.second_read_at) == (NOW, NOW)
    assert await _due(database) == []


async def test_an_empty_reading_is_recorded_like_any_other(
    database: Database,
) -> None:
    await _seed_channel(database)
    published = NOW - timedelta(hours=50)
    await _post(database, POST, published_at=published, comments=3)
    async with database.session() as session:
        await record_read(
            session,
            channel_id=CHANNEL,
            msg_id=POST,
            published_at=published,
            read_at=NOW,
            stored=0,
        )
        await session.commit()
    row = await _row(database, POST)
    assert row.first_stored == 0
    assert await _due(database) == []


async def test_a_failed_attempt_holds_the_post_for_an_hour(
    database: Database,
) -> None:
    await _seed_channel(database)
    published = NOW - timedelta(days=2)
    await _post(database, POST, published_at=published, comments=4)
    async with database.session() as session:
        await record_attempt(
            session,
            channel_id=CHANNEL,
            msg_id=POST,
            at=NOW - timedelta(minutes=5),
        )
        await session.commit()
    assert await _due(database) == []
    async with database.session() as session:
        await record_attempt(
            session,
            channel_id=CHANNEL,
            msg_id=POST,
            at=NOW - timedelta(hours=2),
        )
        await session.commit()
    assert await _due(database) == [POST]


async def test_a_refused_channel_is_never_due(database: Database) -> None:
    await _seed_channel(database)
    await _post(
        database,
        POST,
        published_at=NOW - timedelta(days=2),
        comments=4,
    )
    async with database.session() as session:
        assert await mark_unreadable(
            session, channel_id=CHANNEL, reason="FakeRefused", at=NOW
        )
        await session.commit()
    assert await _due(database) == []
    async with database.session() as session:
        assert not await mark_unreadable(
            session, channel_id=CHANNEL, reason="FakeRefused", at=NOW
        )
        await session.commit()


async def test_a_post_past_the_horizon_is_not_due_until_the_backfill(
    database: Database,
) -> None:
    await _seed_channel(database)
    await _post(
        database,
        POST,
        published_at=NOW - timedelta(days=60),
        comments=9,
    )
    assert await _due(database) == []


async def test_a_newest_count_of_zero_leaves_no_row(
    database: Database,
) -> None:
    await _seed_channel(database)
    async with database.session() as session:
        assert (
            await note_readings(
                session,
                channel_id=CHANNEL,
                readings={POST: (NOW - timedelta(hours=50), 0)},
            )
        ) == 0
        await session.commit()
    async with database.session() as session:
        rows = (await session.execute(select(CommentThread))).scalars().all()
    assert rows == []


async def test_a_grown_count_wins_over_the_stored_one(
    database: Database,
) -> None:
    await _seed_channel(database)
    await _post(
        database,
        POST,
        published_at=NOW - timedelta(days=2),
        comments=4,
    )
    await _post(
        database,
        POST,
        published_at=NOW - timedelta(days=2),
        comments=9,
    )
    row = await _row(database, POST)
    assert row.newest_comments == 9


async def test_due_posts_run_newest_first(database: Database) -> None:
    await _seed_channel(database)
    await _post(
        database,
        POST,
        published_at=NOW - timedelta(days=3),
        comments=4,
    )
    async with database.session() as session:
        session.add(
            RawMessage(
                channel_id=CHANNEL,
                msg_id=OTHER_POST,
                payload={"id": OTHER_POST},
            )
        )
        await session.commit()
    await _post(
        database,
        OTHER_POST,
        published_at=NOW - timedelta(days=2),
        comments=2,
    )
    assert await _due(database) == [OTHER_POST, POST]


async def test_the_seeding_page_finds_posts_no_poll_scheduled(
    database: Database,
) -> None:
    await _seed_channel(database)
    old = NOW - timedelta(days=60)
    async with database.session() as session:
        session.add(
            RawMessage(
                channel_id=CHANNEL,
                msg_id=OTHER_POST,
                payload={
                    "id": OTHER_POST,
                    "date": old.isoformat(),
                    "replies": {"replies": 7},
                },
            )
        )
        await session.commit()
    async with database.session() as session:
        page = await seeding_page(session, limit=10)
        assert [post.msg_id for post in page] == [OTHER_POST]
        assert (await seed_into_schedule(session, page)) == 1
        await session.commit()
    row = await _row(database, OTHER_POST)
    assert row.newest_comments == 7
    assert row.first_read_at is None
    # Seeded once, never again: the next page has moved past it.
    async with database.session() as session:
        page = await seeding_page(session, limit=10)
    assert page == []


async def test_the_seeding_page_skips_posts_the_schedule_holds(
    database: Database,
) -> None:
    await _seed_channel(database)
    old = NOW - timedelta(days=60)
    async with database.session() as session:
        session.add(
            RawMessage(
                channel_id=CHANNEL,
                msg_id=OTHER_POST,
                payload={
                    "id": OTHER_POST,
                    "date": old.isoformat(),
                    "replies": {"replies": 7},
                },
            )
        )
        await session.commit()
    await _post(database, OTHER_POST, published_at=old, comments=7)
    async with database.session() as session:
        page = await seeding_page(session, limit=10)
    assert page == []


async def test_the_seeding_page_reaches_a_recent_post_of_a_busy_channel(
    database: Database,
) -> None:
    """Inside the horizon, but in no poll window: the backfill's to reach."""
    await _seed_channel(database)
    recent = NOW - timedelta(days=10)
    async with database.session() as session:
        session.add(
            RawMessage(
                channel_id=CHANNEL,
                msg_id=OTHER_POST,
                payload={
                    "id": OTHER_POST,
                    "date": recent.isoformat(),
                    "replies": {"replies": 7},
                },
            )
        )
        await session.commit()
    async with database.session() as session:
        page = await seeding_page(session, limit=10)
    assert [(post.msg_id, post.comments) for post in page] == [(OTHER_POST, 7)]
