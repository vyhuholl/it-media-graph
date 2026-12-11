"""Which channels' links are due, what a reading stored, and what it reads back.

The companion of ``db/yt_subtitles.py`` for the links a channel's page
on YouTube's site lists: a reading is a ``YtRawChannelLink``, one row a
channel. Nothing here asks YouTube — the engine lives in
``yt/subtitles.py`` and the reader that drives it in
``yt/channel_links.py``.

Due are the channels of the inventory with no reading, seeds before the
rest and by id among each. A channel is read once: reading it again on
a schedule is a decision of its own. What a reading's links name is read
as the description signal reads a link in a channel's description —
against every channel of the Telegram inventory, with no status filter.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db.models import (
    Channel,
    ChannelStatus,
    YtChannel,
    YtRawChannel,
    YtRawChannelLink,
)

__all__ = [
    "TelegramInventory",
    "due_channels",
    "load_reading",
    "store_links",
    "store_refusal",
    "stored_descriptions",
    "telegram_inventory",
]


@dataclass(frozen=True, slots=True)
class TelegramInventory:
    """What a link to Telegram is resolved against: each username of the
    inventory lowercased, and the ids of all its channels."""

    usernames: Mapping[str, int]
    ids: frozenset[int]


async def due_channels(
    session: AsyncSession, *, limit: int
) -> tuple[int, Sequence[str]]:
    """How many channels are due, and the first ``limit`` of their ids:
    those of the inventory with no reading, seeds before the rest and by
    id among each."""
    due = (
        select(YtChannel.channel_id, YtChannel.status)
        .outerjoin(
            YtRawChannelLink,
            YtRawChannelLink.channel_id == YtChannel.channel_id,
        )
        .where(YtRawChannelLink.channel_id.is_(None))
    )
    total = (
        await session.scalar(select(func.count()).select_from(due.subquery()))
        or 0
    )
    rows = (
        await session.execute(
            due.order_by(
                case(
                    (YtChannel.status == ChannelStatus.SEED, 0), else_=1
                ).asc(),
                YtChannel.channel_id.asc(),
            ).limit(max(limit, 0))
        )
    ).all()
    return total, [row.channel_id for row in rows]


async def store_links(
    session: AsyncSession,
    *,
    channel_id: str,
    links: Sequence[Mapping[str, str]],
    bytes: int,
    at: datetime,
) -> None:
    """Write a channel's reading: the links its page listed, each with its
    title and its address, in the page's order — an empty list where it
    listed none — and what the page cost."""
    row = await _row(session, channel_id)
    row.links = [dict(link) for link in links]
    row.refused = None
    row.bytes = bytes
    row.fetched_at = at


async def store_refusal(
    session: AsyncSession,
    *,
    channel_id: str,
    reason: str,
    bytes: int,
    at: datetime,
) -> None:
    """Write a channel's reading where YouTube would not serve its page:
    its reason in place of links. The channel is not due again."""
    row = await _row(session, channel_id)
    row.links = None
    row.refused = reason
    row.bytes = bytes
    row.fetched_at = at


async def _row(session: AsyncSession, channel_id: str) -> YtRawChannelLink:
    """The channel's row, made where there is none."""
    row = await session.get(YtRawChannelLink, channel_id)
    if row is None:
        row = YtRawChannelLink(channel_id=channel_id)
        session.add(row)
    return row


async def load_reading(
    session: AsyncSession, *, channel_id: str
) -> YtRawChannelLink | None:
    """A channel's reading, or ``None`` where none is stored."""
    return await session.get(YtRawChannelLink, channel_id)


async def stored_descriptions(
    session: AsyncSession, *, channel_ids: Sequence[str]
) -> dict[str, str]:
    """The stored description of each of the channels, where one is stored,
    read from its payload as the description signal reads it."""
    snippet = YtRawChannel.payload["snippet"]
    rows = (
        await session.execute(
            select(
                YtRawChannel.channel_id,
                snippet["description"].astext,
            ).where(YtRawChannel.channel_id.in_(channel_ids))
        )
    ).all()
    return {
        channel_id: description
        for channel_id, description in rows
        if description
    }


async def telegram_inventory(session: AsyncSession) -> TelegramInventory:
    """The Telegram inventory as a link is resolved against it, as the
    description signal resolves one: every channel, whatever its status,
    its username lowercased."""
    rows = (
        await session.execute(select(Channel.tg_id, Channel.username))
    ).all()
    return TelegramInventory(
        usernames={
            username.lower(): tg_id for tg_id, username in rows if username
        },
        ids=frozenset(tg_id for tg_id, _ in rows),
    )
