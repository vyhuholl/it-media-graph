"""The names that the links YouTube channels wrote park.

The second source of the queue of pending usernames, beside a post's
mention (``db/tg_edges.py``): a YouTube channel of the inventory linking
to a Telegram channel the inventory does not hold, among the links its
page lists or in its stored description. The name waits in
``tg_pending_mentions`` as a mentioned one does, and who linked it is in
``tg_pending_link_sources`` — what puts it ahead of the mentioned,
wherever a name is taken from the queue.

Nothing here asks Telegram anything: the names are read from what is
stored, and parked for the resolution pass and for the poll loop's turn.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db.models import (
    ChannelStatus,
    PendingLinkSource,
    PendingMention,
    YtChannel,
    YtRawChannel,
    YtRawChannelLink,
)
from itgraph.db.tg_edges import has_link_source, names_no_channel
from itgraph.derive.tg_references import TELEGRAM_LINK_PREFILTER

__all__ = [
    "LINKING_STATUSES",
    "LinkSource",
    "YouTubeLinks",
    "add_pending_links",
    "is_linked",
    "linked_name_to_resolve",
    "links_youtube_channels_wrote",
]

# The YouTube channels whose links park a name. In scope only: a candidate
# is a row in a hand-reviewed inventory, and a channel out of scope should
# add nothing to what is reviewed.
LINKING_STATUSES = (ChannelStatus.CANDIDATE, ChannelStatus.SEED)


@dataclass(frozen=True, slots=True)
class LinkSource:
    """A YouTube channel whose link parked one pending username."""

    yt_channel_id: str
    username: str


@dataclass(frozen=True, slots=True)
class YouTubeLinks:
    """What one YouTube channel wrote that may link to Telegram: the
    addresses its stored reading lists, and the text of its stored
    description — either empty where the channel has none."""

    yt_channel_id: str
    addresses: Sequence[str]
    description: str


async def links_youtube_channels_wrote(
    session: AsyncSession,
) -> list[YouTubeLinks]:
    """What the YouTube channels in scope wrote, of those with a reading
    that lists a link or a stored description carrying a link to
    Telegram.

    The description is filtered in SQL, as the videos signal filters its
    videos: a few per cent carry one, and only those cross. The addresses
    are not: a reading lists a handful, and which of them leads to
    Telegram is for the reader of links to say.
    """
    links = YtRawChannelLink.links
    description = YtRawChannel.payload["snippet"]["description"].astext
    rows = await session.execute(
        select(
            YtChannel.channel_id,
            links,
            func.coalesce(description, ""),
        )
        .outerjoin(
            YtRawChannelLink,
            YtRawChannelLink.channel_id == YtChannel.channel_id,
        )
        .outerjoin(
            YtRawChannel, YtRawChannel.channel_id == YtChannel.channel_id
        )
        .where(
            YtChannel.status.in_(LINKING_STATUSES),
            or_(
                func.jsonb_array_length(links) > 0,
                description.op("~*")(TELEGRAM_LINK_PREFILTER),
            ),
        )
        .order_by(YtChannel.channel_id)
    )
    return [
        YouTubeLinks(
            yt_channel_id=channel_id,
            addresses=[
                link["address"]
                for link in listed or ()
                if isinstance(link, dict)
                and isinstance(link.get("address"), str)
            ],
            description=about or "",
        )
        for channel_id, listed, about in rows
    ]


async def add_pending_links(
    session: AsyncSession, links: Iterable[LinkSource]
) -> int:
    """Park the usernames that YouTube channels' links name, and who
    linked them.

    As ``add_pending_mentions`` parks a mentioned one: the pending row
    ``ON CONFLICT DO NOTHING``, so it keeps its first-seen time and its
    attempts, and a source pair is inserted once.

    Returns how many usernames were newly pending.

    The pending rows go in first, because the sources have a foreign key
    onto them, and both are in the caller's one transaction.
    """
    pairs = sorted({(link.username, link.yt_channel_id) for link in links})
    if not pairs:
        return 0

    names = sorted({username for username, _ in pairs})
    statement = (
        insert(PendingMention)
        .values([{"username": name} for name in names])
        .on_conflict_do_nothing(index_elements=[PendingMention.username])
        .returning(PendingMention.username)
    )
    inserted = len((await session.execute(statement)).all())

    await session.execute(
        insert(PendingLinkSource)
        .values(
            [
                {"username": username, "yt_channel_id": channel_id}
                for username, channel_id in pairs
            ]
        )
        .on_conflict_do_nothing(
            index_elements=[
                PendingLinkSource.username,
                PendingLinkSource.yt_channel_id,
            ]
        )
    )
    return inserted


async def linked_name_to_resolve(session: AsyncSession) -> str | None:
    """The linked name the poll loop's turn takes: a pending username that
    a YouTube channel's link parked, that was never tried and that names
    no channel the inventory holds — the earliest parked first. ``None``
    where there is none."""
    username: str | None = await session.scalar(
        select(PendingMention.username)
        .where(
            has_link_source(),
            PendingMention.attempts == 0,
            names_no_channel(),
        )
        .order_by(PendingMention.first_seen_at, PendingMention.username)
        .limit(1)
    )
    return username


async def is_linked(session: AsyncSession, username: str) -> bool:
    """Whether a YouTube channel's link parked a pending username: the
    record a resolution creates says so by its discovery source."""
    linked = await session.scalar(
        select(PendingLinkSource.username)
        .where(PendingLinkSource.username == username)
        .limit(1)
    )
    return linked is not None
