"""The channel-links table and its statements, on real rows of a `_test`
database.

The check is the reading's shape: the page's links or YouTube's reason,
and never both or neither — a refusal and an empty list both say "no
links", and only the first says never to ask again. The foreign key is
the retention rule: a channel that goes takes its reading. What a run
stores and what it counts are asserted through the run.
"""

from datetime import timedelta

import pytest
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from yt_channel_links_seed import LINKS, NOW, seed_channel
from ytfakes import channel_id

from itgraph.db.models import (
    ChannelStatus,
    YtChannel,
    YtRawChannelLink,
    YtSubtitleRunOutcome,
)
from itgraph.db.session import Database
from itgraph.db.yt_channel_links import (
    due_channels,
    store_links,
    store_refusal,
)
from itgraph.db.yt_subtitles import bytes_in_last_month, record_run

DAY = timedelta(days=1)


async def test_the_due_are_the_unread_seeds_first_and_by_id(
    database: Database,
) -> None:
    """Five channels none of which has a reading: the seeds come first,
    whatever their ids, and each group by id."""
    for number in (9, 3):
        await seed_channel(database, number)
    for number in (7, 1, 5):
        await seed_channel(database, number, status=ChannelStatus.CANDIDATE)

    async with database.session() as session:
        total, first = await due_channels(session, limit=3)
        _, next_three = await due_channels(session, limit=5)
        _, nothing = await due_channels(session, limit=0)

    assert total == 5
    assert first == [channel_id(3), channel_id(9), channel_id(1)]
    assert next_three == [
        channel_id(3),
        channel_id(9),
        channel_id(1),
        channel_id(5),
        channel_id(7),
    ]
    assert nothing == []


async def test_a_channel_with_a_reading_is_not_due_whatever_it_says(
    database: Database,
) -> None:
    """Read to links, read to none, and refused: none of the three is
    asked for again."""
    for number in (1, 2, 3):
        await seed_channel(database, number)
    async with database.session() as session:
        await store_links(
            session, channel_id=channel_id(1), links=LINKS, bytes=1, at=NOW
        )
        await store_links(
            session, channel_id=channel_id(2), links=[], bytes=1, at=NOW
        )
        await store_refusal(
            session,
            channel_id=channel_id(3),
            reason="YouTube answered 404",
            bytes=1,
            at=NOW,
        )

    async with database.session() as session:
        total, due = await due_channels(session, limit=10)

    assert (total, due) == (0, [])


async def test_a_reading_is_links_or_a_reason_and_never_both_or_neither(
    database: Database,
) -> None:
    """The check ``reading`` is what refuses each: a reason written onto a
    page's links, and a row with no reading in it."""
    channel = await seed_channel(database, 1)
    empty = await seed_channel(database, 2)
    async with database.session() as session:
        await store_links(
            session, channel_id=channel, links=LINKS, bytes=1, at=NOW
        )

    # Both: a reason written onto a page's links.
    with pytest.raises(
        IntegrityError, match="ck_yt_raw_channel_links_reading"
    ):
        async with database.session() as session:
            row = await session.get(YtRawChannelLink, channel)
            assert row is not None and row.links == LINKS
            row.refused = "gone"

    # Neither.
    with pytest.raises(
        IntegrityError, match="ck_yt_raw_channel_links_reading"
    ):
        async with database.session() as session:
            session.add(
                YtRawChannelLink(channel_id=empty, bytes=0, fetched_at=NOW)
            )

    async with database.session() as session:
        row = await session.get(YtRawChannelLink, channel)
        # The refused write left the reading as it was stored.
        assert row is not None and row.links == LINKS and row.refused is None


async def test_a_channel_that_goes_takes_its_reading(
    database: Database,
) -> None:
    channel = await seed_channel(database, 1)
    async with database.session() as session:
        await store_links(
            session, channel_id=channel, links=LINKS, bytes=1, at=NOW
        )

    async with database.session() as session:
        await session.execute(
            delete(YtChannel).where(YtChannel.channel_id == channel)
        )
        await session.commit()
        assert await session.get(YtRawChannelLink, channel) is None


async def test_the_month_s_bytes_count_the_readings_beside_the_runs(
    database: Database,
) -> None:
    """One budget for the exit: a run of the pass and a reading of the
    reader are summed alike, and each leaves the month at thirty days."""
    channel = await seed_channel(database, 1)
    other = await seed_channel(database, 2)
    async with database.session() as session:
        await record_run(
            session,
            started_at=NOW - 5 * DAY,
            finished_at=NOW - 5 * DAY,
            outcome=YtSubtitleRunOutcome.COMPLETE,
            videos_due=1,
            videos_read=1,
            found=1,
            none=0,
            unreadable=0,
            requests=3,
            bytes=1_000,
            error=None,
        )
        await store_links(
            session, channel_id=channel, links=[], bytes=300, at=NOW - DAY
        )
        await store_refusal(
            session,
            channel_id=other,
            reason="YouTube answered 404",
            bytes=50,
            at=NOW - 40 * DAY,
        )

    async with database.session() as session:
        spent = await bytes_in_last_month(session, now=NOW)

    assert spent == 1_300
