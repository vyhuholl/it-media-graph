"""Which channels' links are due, what a reading stored, and what it reads back.

The companion of ``db/yt_subtitles.py`` for the links a channel's page
on YouTube's site lists: a reading is a ``YtRawChannelLink``, one row a
channel. Nothing here asks YouTube — the engine lives in
``yt/subtitles.py`` and the reader that drives it in
``yt/channel_links.py``.

Due are the channels of the inventory with no reading and not shelved,
seeds before the rest and by id among each. A channel is read once:
reading it again on a schedule is a decision of its own. A channel whose
page ended three runs failed is shelved — out of the due, and counted in
every run's line until a person deletes its row. What a reading's links
name is read as the description signal reads a link in a channel's
description — against every channel of the Telegram inventory, with no
status filter.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import case, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db.models import (
    Channel,
    ChannelStatus,
    YtChannel,
    YtChannelLinkFailure,
    YtRawChannel,
    YtRawChannelLink,
)

__all__ = [
    "SHELF_ATTEMPTS",
    "Due",
    "TelegramInventory",
    "count_failure",
    "due_channels",
    "load_reading",
    "load_shelved",
    "store_links",
    "store_refusal",
    "stored_descriptions",
    "telegram_inventory",
]

# Runs ended failed on one channel's page that shelve it. One may be a
# day's transient failure; three in a row is a shape the reader cannot
# read, and what makes a person look.
SHELF_ATTEMPTS = 3


@dataclass(frozen=True, slots=True)
class TelegramInventory:
    """What a link to Telegram is resolved against: each username of the
    inventory lowercased, and the ids of all its channels."""

    usernames: Mapping[str, int]
    ids: frozenset[int]


@dataclass(frozen=True, slots=True)
class Due:
    """What a run has to read: how many channels are due, how many of the
    inventory's are shelved, and the first ``limit`` of the due, in the
    order they are read."""

    total: int
    shelved: int
    channel_ids: Sequence[str]


async def due_channels(session: AsyncSession, *, limit: int) -> Due:
    """How many channels are due and how many are shelved, and the first
    ``limit`` of the due: those of the inventory with no reading and not
    shelved, seeds before the rest and by id among each."""
    due = (
        select(YtChannel.channel_id, YtChannel.status)
        .outerjoin(
            YtRawChannelLink,
            YtRawChannelLink.channel_id == YtChannel.channel_id,
        )
        .outerjoin(
            YtChannelLinkFailure,
            YtChannelLinkFailure.channel_id == YtChannel.channel_id,
        )
        .where(
            YtRawChannelLink.channel_id.is_(None),
            or_(
                YtChannelLinkFailure.channel_id.is_(None),
                YtChannelLinkFailure.attempts < SHELF_ATTEMPTS,
            ),
        )
    )
    total = (
        await session.scalar(select(func.count()).select_from(due.subquery()))
        or 0
    )
    shelved = (
        await session.scalar(
            select(func.count())
            .select_from(YtChannelLinkFailure)
            .where(YtChannelLinkFailure.attempts >= SHELF_ATTEMPTS)
        )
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
    return Due(total, shelved, [row.channel_id for row in rows])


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


async def count_failure(
    session: AsyncSession, *, channel_id: str, error: str, at: datetime
) -> bool:
    """Count a run that ended failed on a channel's page — one attempt
    more, with the error it ended with; the row made where there is none
    — and say whether the channel is shelved by it.

    One statement, so two runs failing on one page are two attempts.
    """
    statement = (
        insert(YtChannelLinkFailure)
        .values(
            channel_id=channel_id,
            attempts=1,
            last_attempt_at=at,
            last_error=error,
        )
        .on_conflict_do_update(
            index_elements=[YtChannelLinkFailure.channel_id],
            set_={
                "attempts": YtChannelLinkFailure.attempts + 1,
                "last_attempt_at": at,
                "last_error": error,
            },
        )
        .returning(YtChannelLinkFailure.attempts)
    )
    attempts = (await session.execute(statement)).scalar_one_or_none()
    if attempts is None:
        # A run that ended failed and is not counted would end so every
        # day for good: the shelf would never be reached.
        raise RuntimeError(f"the failure on {channel_id} was not counted")
    return attempts >= SHELF_ATTEMPTS


async def load_shelved(
    session: AsyncSession, *, channel_id: str
) -> YtChannelLinkFailure | None:
    """The channel's failures where runs on its page have shelved it, and
    ``None`` where there are none or they are fewer."""
    row = await session.get(YtChannelLinkFailure, channel_id)
    if row is None or row.attempts < SHELF_ATTEMPTS:
        return None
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
