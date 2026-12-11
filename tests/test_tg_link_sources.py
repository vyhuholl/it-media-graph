"""The names that the links YouTube channels wrote park: what the
derivation reads, what it stores, and what it leaves alone.

On real rows of a `_test` database: a YouTube channel with a stored
reading or a stored description, the Telegram inventory beside it, and
the derivation — which is given no Telegram client at all, so nothing
could be asked of Telegram here.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, select
from yt_channel_links_seed import NOW, seed_channel, seed_telegram

from itgraph.db.models import (
    Channel,
    ChannelStatus,
    PendingLinkSource,
    PendingMention,
    YtRejectReason,
)
from itgraph.db.session import Database
from itgraph.db.tg_link_sources import linked_name_to_resolve
from itgraph.db.yt_channel_links import store_links
from itgraph.derive.tg_edges import derive_graph

LINK = {"title": "Fake Channel (Telegram)", "address": "t.me/fake_nobody"}


async def a_reading(database: Database, channel: str, *addresses: str) -> None:
    """A stored reading of the channel listing one link an address."""
    async with database.session() as session:
        await store_links(
            session,
            channel_id=channel,
            links=[
                {"title": "Fake Link", "address": address}
                for address in addresses
            ],
            bytes=0,
            at=NOW,
        )


async def parked(database: Database) -> dict[str, list[str]]:
    """The pending usernames a link parked, each with the YouTube channels
    that are its link sources."""
    async with database.session() as session:
        rows = (
            await session.execute(
                select(
                    PendingLinkSource.username, PendingLinkSource.yt_channel_id
                )
            )
        ).all()
    sources: dict[str, list[str]] = {}
    for username, channel in sorted(rows):
        sources.setdefault(username, []).append(channel)
    return sources


async def attempts_of(
    database: Database, username: str
) -> PendingMention | None:
    async with database.session() as session:
        return await session.get(PendingMention, username)


@pytest.mark.parametrize(
    "in_the",
    ["listed links", "description"],
)
async def test_a_link_a_youtube_channel_wrote_parks_its_name(
    database: Database, in_the: str
) -> None:
    """A seed's listed link and a candidate's description's link alike:
    the username is pending, the channel is its source, and the line
    counts it."""
    if in_the == "listed links":
        channel = await seed_channel(database, 1)
        await a_reading(database, channel, LINK["address"])
    else:
        channel = await seed_channel(
            database,
            2,
            status=ChannelStatus.CANDIDATE,
            description="Fake text; our Telegram is telegram.me/fake_nobody",
        )

    summary = await derive_graph(database)

    assert await parked(database) == {"fake_nobody": [channel]}
    assert summary.linked == 1
    assert "1 names parked by links" in summary.line()


async def test_a_link_to_a_channel_the_inventory_holds_parks_nothing(
    database: Database,
) -> None:
    """By its username and by its id: the inventory already holds it."""
    notes = await seed_telegram(database, 101, username="fake_notes")
    channel = await seed_channel(database, 1, description="t.me/fake_notes")
    await a_reading(database, channel, "t.me/fake_notes/12", f"t.me/c/{notes}")

    summary = await derive_graph(database)

    assert await parked(database) == {}
    assert summary.linked == 0


async def test_a_rejected_channel_s_link_parks_nothing(
    database: Database,
) -> None:
    channel = await seed_channel(
        database,
        3,
        status=ChannelStatus.REJECTED,
        reject_reason=YtRejectReason.NOT_IT,
        description="Fake text; our Telegram is t.me/fake_nobody",
    )
    await a_reading(database, channel, LINK["address"])

    summary = await derive_graph(database)

    assert await parked(database) == {}
    assert summary.linked == 0


async def test_a_link_that_names_no_username_parks_nothing(
    database: Database,
) -> None:
    """An invite, a sticker pack and a bare id the inventory does not
    hold: nothing that names a username."""
    channel = await seed_channel(database, 1)
    await a_reading(
        database,
        channel,
        "t.me/+fakeinvite00000000aa",
        "t.me/addstickers/fake_pack",
        "t.me/c/101",
    )

    summary = await derive_graph(database)

    assert await parked(database) == {}
    async with database.session() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(PendingMention)
            )
            == 0
        )
    assert summary.linked == 0


async def test_a_second_run_writes_nothing(database: Database) -> None:
    """The first run parks; a lookup fails on the name; the second run
    leaves the row as the failure left it and counts nothing."""
    channel = await seed_channel(database, 1)
    await a_reading(database, channel, LINK["address"], "t.me/fake_nobody/7")
    await derive_graph(database)
    row = await attempts_of(database, "fake_nobody")
    assert row is not None
    first_seen = row.first_seen_at
    row.attempts = 1
    row.last_error = "Fake failure"
    async with database.session() as session:
        await session.merge(row)
        await session.commit()

    summary = await derive_graph(database)

    kept = await attempts_of(database, "fake_nobody")
    assert kept is not None
    assert (kept.attempts, kept.first_seen_at) == (1, first_seen)
    assert await parked(database) == {"fake_nobody": [channel]}
    assert summary.linked == 0


async def test_a_rebuild_derives_them_again(database: Database) -> None:
    """The link sources are a derived table: emptied with the queue, and
    derived again from the reading. The inventory is not theirs to
    touch."""
    channel = await seed_channel(database, 1)
    await a_reading(database, channel, LINK["address"])
    await seed_telegram(database, 101)
    await derive_graph(database)
    async with database.session() as session:
        await session.execute(delete(PendingLinkSource))
        await session.commit()
        before = await session.scalar(
            select(func.count()).select_from(Channel)
        )
    assert await parked(database) == {}

    await derive_graph(database, rebuild=True)

    assert await parked(database) == {"fake_nobody": [channel]}
    async with database.session() as session:
        assert (
            await session.scalar(select(func.count()).select_from(Channel))
            == before
        )


async def test_the_reader_stores_the_page_alone(database: Database) -> None:
    """A reading just stored parks nothing until the derivation reads
    it."""
    channel = await seed_channel(database, 1)
    await a_reading(database, channel, LINK["address"])

    async with database.session() as session:
        assert await linked_name_to_resolve(session) is None
    assert await parked(database) == {}


async def test_the_loop_s_name_is_the_earliest_untried_one(
    database: Database,
) -> None:
    """Of the names parked together, the one parked first; one that was
    tried is not taken, and one is left alone once the inventory holds
    the channel it names."""
    channel = await seed_channel(database, 1)
    await a_reading(
        database,
        channel,
        "t.me/fake_late",
        "t.me/fake_early",
        "t.me/fake_held",
    )
    await derive_graph(database)
    late = await attempts_of(database, "fake_late")
    early = await attempts_of(database, "fake_early")
    assert late is not None and early is not None
    early.first_seen_at = datetime.now(UTC) - timedelta(days=1)
    late.attempts = 1
    async with database.session() as session:
        await session.merge(early)
        await session.merge(late)
        await session.commit()

    async with database.session() as session:
        assert await linked_name_to_resolve(session) == "fake_early"

    await seed_telegram(database, 101, username="fake_held")
    async with database.session() as session:
        await session.execute(
            delete(PendingMention).where(
                PendingMention.username == "fake_early"
            )
        )
        await session.commit()
        assert await linked_name_to_resolve(session) is None
