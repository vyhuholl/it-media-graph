"""The channel-links tables and their statements, on real rows of a
`_test` database.

The checks are the reading's shape — the page's links or YouTube's
reason, and never both or neither: a refusal and an empty list both say
"no links", and only the first says never to ask again — and a failure
that counts a run at least. The foreign keys are the retention rule: a
channel that goes takes its reading and its failures. What a run
stores and what it counts are asserted through the run.
"""

from datetime import timedelta

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from yt_channel_links_seed import LINKS, NOW, seed_channel
from ytfakes import channel_id

from itgraph.db.models import (
    ChannelStatus,
    YtChannel,
    YtChannelLinkFailure,
    YtRawChannelLink,
    YtSubtitleRunOutcome,
)
from itgraph.db.session import Database
from itgraph.db.yt_channel_links import (
    SHELF_ATTEMPTS,
    count_failure,
    due_channels,
    load_shelved,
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
        first = await due_channels(session, limit=3)
        next_three = await due_channels(session, limit=5)
        nothing = await due_channels(session, limit=0)

    assert first.total == 5
    assert first.shelved == 0
    assert first.channel_ids == [channel_id(3), channel_id(9), channel_id(1)]
    assert next_three.channel_ids == [
        channel_id(3),
        channel_id(9),
        channel_id(1),
        channel_id(5),
        channel_id(7),
    ]
    assert nothing.channel_ids == []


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
        due = await due_channels(session, limit=10)

    assert (due.total, due.channel_ids) == (0, [])


async def test_a_shelved_channel_is_not_due_and_is_counted(
    database: Database,
) -> None:
    """Four channels: two shelved, one that failed twice and is due still,
    and one never tried. The due are the last two; the shelved are two."""
    for number in (1, 2, 3, 4):
        await seed_channel(database, number)

    async def fail(number: int, times: int) -> None:
        for attempt in range(times):
            async with database.session() as session:
                shelved_now = await count_failure(
                    session,
                    channel_id=channel_id(number),
                    error=f"fake failure {attempt}",
                    at=NOW,
                )
            # Shelved by the third failure, and shelved still by a fourth.
            assert shelved_now is (attempt >= SHELF_ATTEMPTS - 1)

    await fail(1, SHELF_ATTEMPTS)
    await fail(2, SHELF_ATTEMPTS + 1)
    await fail(3, SHELF_ATTEMPTS - 1)

    async with database.session() as session:
        due = await due_channels(session, limit=10)
        rows = {
            row.channel_id: (row.attempts, row.last_error)
            for row in (
                await session.scalars(select(YtChannelLinkFailure))
            ).all()
        }
        shelved = await load_shelved(session, channel_id=channel_id(1))
        tried = await load_shelved(session, channel_id=channel_id(3))
        never = await load_shelved(session, channel_id=channel_id(4))

    assert (due.total, due.shelved) == (2, 2)
    assert due.channel_ids == [channel_id(3), channel_id(4)]
    # One row a channel: the fourth failure is the fourth attempt, and
    # each row says what the last run ended with.
    assert rows == {
        channel_id(1): (SHELF_ATTEMPTS, "fake failure 2"),
        channel_id(2): (SHELF_ATTEMPTS + 1, "fake failure 3"),
        channel_id(3): (SHELF_ATTEMPTS - 1, "fake failure 1"),
    }
    assert shelved is not None and shelved.attempts == SHELF_ATTEMPTS
    assert tried is None
    assert never is None


async def test_a_channel_that_goes_takes_its_failures(
    database: Database,
) -> None:
    channel = await seed_channel(database, 1)
    async with database.session() as session:
        await count_failure(
            session, channel_id=channel, error="fake failure", at=NOW
        )

    async with database.session() as session:
        await session.execute(
            delete(YtChannel).where(YtChannel.channel_id == channel)
        )
        await session.commit()
        assert await session.get(YtChannelLinkFailure, channel) is None


async def test_a_failure_row_counts_a_run_at_least(database: Database) -> None:
    """The check ``counted``: a row with no run behind it is refused."""
    channel = await seed_channel(database, 1)

    with pytest.raises(
        IntegrityError, match="ck_yt_channel_link_failures_counted"
    ):
        async with database.session() as session:
            session.add(
                YtChannelLinkFailure(
                    channel_id=channel,
                    attempts=0,
                    last_attempt_at=NOW,
                    last_error="",
                )
            )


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
