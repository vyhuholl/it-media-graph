"""The rows the YouTube rising ranking reads, in one snapshot.

Reads, and writes nothing: which families referred to which channel is
joined from the stored payloads, the lookups and the featured readings
each time it is asked, and never stored — the ranking's own rule, and
Telegram's before it.

One transaction at ``REPEATABLE READ``, as the queues' loaders open
it: the inventory, the families, both platforms' evidence and the
readings are read as of one moment, so a lookup run landing between
two of the queries cannot make a name both answered and awaiting. The
loader is the one place the level is set; the streams and readers it
reads through set none of their own.

The mention side re-parses the seeds' stored descriptions, as the
mention queue does — seconds of work at a few hundred seeds, paid by
whoever asks. A featured list names no channel here: a standing
feature is not this ranking's evidence, only an appearance is, and
appearances are read from the two newest readings below.
"""

import logging
from collections.abc import Mapping
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db import tg_affiliation
from itgraph.db.affiliation import family_of_key, unified_family_keys
from itgraph.db.models import (
    ChannelStatus,
    YtChannel,
    YtRawChannelSections,
)
from itgraph.db.yt_references import video_sources
from itgraph.db.yt_sections import seeds_without_list
from itgraph.db.yt_telegram_links import known_answers, own_seed_posts
from itgraph.derive.tg_youtube import (
    Known,
    Name,
    PostLinks,
    name_links,
    name_post,
)
from itgraph.derive.yt_featured import featured_ids
from itgraph.derive.yt_rising import (
    FeaturedReadings,
    LinkReference,
    YtRisingRows,
)

__all__ = ["load_yt_rising_rows"]

logger = logging.getLogger(__name__)


async def _telegram_evidence(
    session: AsyncSession, known: Known, families: Mapping[str, str]
) -> tuple[list[LinkReference], set[Name], set[Name]]:
    """Every Telegram seed's own links that name a channel, dated by
    the post, and the names that could not be named.

    A link is the posting channel's family's, over both platforms: the
    stream labels each post with its family on Telegram alone, and the
    key the ranking counts is read here by the channel that posted.
    """
    tg_families = await tg_affiliation.family_keys(session)
    links: list[LinkReference] = []
    awaiting: set[Name] = set()
    not_found: set[Name] = set()
    async for post in own_seed_posts(session, tg_families):
        named = name_post(post, known)
        family = family_of_key(families, f"tg:{post.channel}")
        for channel in named.named:
            links.append(
                LinkReference(
                    channel=channel, family=family, at=post.posted_at
                )
            )
        awaiting.update(named.awaiting)
        not_found.update(named.not_found)
    return links, awaiting, not_found


async def _video_evidence(
    session: AsyncSession, known: Known, families: Mapping[str, str]
) -> tuple[list[LinkReference], set[Name], set[Name]]:
    """Every YouTube seed's video reference that names a channel, dated
    by the video's publication, and the names that could not be named.

    Named by the same rule the Telegram links are — a channel id is its
    own answer, a handle or a video goes through the stored payloads and
    the lookups in date — which is what the mention queue resolves them
    by, minus the featured lists: a standing feature is not this
    ranking's evidence. A reference to the seed's own channel is
    dropped, as the queue drops it.
    """
    references: list[LinkReference] = []
    awaiting: set[Name] = set()
    not_found: set[Name] = set()
    async for source in video_sources(session):
        if source.published_at is None:
            continue  # undated evidence cannot be placed in a window
        named = name_links(
            PostLinks(
                channel_ids=frozenset(source.named.channel_ids),
                handles=frozenset(source.named.handles),
                legacy_names=frozenset(source.named.legacy_names),
                video_ids=frozenset(source.named.video_ids),
            ),
            known,
        )
        family = family_of_key(families, f"yt:{source.channel_id}")
        for channel in named.named:
            if channel == source.channel_id:
                continue
            references.append(
                LinkReference(
                    channel=channel, family=family, at=source.published_at
                )
            )
        awaiting.update(named.awaiting)
        not_found.update(named.not_found)
    return references, awaiting, not_found


async def _two_newest_readings(
    session: AsyncSession, families: Mapping[str, str]
) -> list[FeaturedReadings]:
    """Every seed not gone's two newest featured readings, with the
    seed's family — the previous one of any age, so an appearance is
    read from the pair."""
    ranked = select(
        YtRawChannelSections.channel_id.label("channel_id"),
        YtRawChannelSections.payload.label("payload"),
        YtRawChannelSections.fetched_at.label("fetched_at"),
        func.row_number()
        .over(
            partition_by=YtRawChannelSections.channel_id,
            order_by=YtRawChannelSections.fetched_at.desc(),
        )
        .label("rank"),
    ).subquery()
    rows = await session.execute(
        select(ranked.c.channel_id, ranked.c.payload, ranked.c.fetched_at)
        .join(YtChannel, YtChannel.channel_id == ranked.c.channel_id)
        .where(
            YtChannel.status == ChannelStatus.SEED,
            YtChannel.gone_at.is_(None),
            ranked.c.rank <= 2,
        )
        .order_by(ranked.c.channel_id, ranked.c.fetched_at)
    )
    listed: dict[str, list[tuple[list[str], datetime]]] = {}
    for channel, payload, fetched_at in rows.tuples():
        listed.setdefault(channel, []).append(
            (featured_ids(payload), fetched_at)
        )
    return [
        FeaturedReadings(
            seed=channel,
            family=family_of_key(families, f"yt:{channel}"),
            newest_at=entries[-1][1],
            newest=tuple(entries[-1][0]),
            previous=tuple(entries[0][0]) if len(entries) > 1 else None,
        )
        for channel, entries in listed.items()
    ]


async def load_yt_rising_rows(
    session: AsyncSession, *, now: datetime | None = None
) -> YtRisingRows:
    """Everything the ranking reads, as of one snapshot.

    Must be the first thing done in the session's transaction: the
    isolation level is set on it.
    """
    await session.connection(
        execution_options={"isolation_level": "REPEATABLE READ"}
    )
    moment = now or datetime.now(UTC)

    inventory = frozenset(await session.scalars(select(YtChannel.channel_id)))
    # Every referrer's family over both platforms, keyed `tg:<id>` and
    # `yt:<id>`: a Telegram family and a YouTube one confirmed as one
    # count once, whichever of their members the evidence came from.
    families = await unified_family_keys(session)
    # The one set of answers both platforms' names resolve through: the
    # lookups are shared, so a name either source asked about costs
    # nothing to the other.
    known = await known_answers(session, moment)

    links, tg_awaiting, tg_not_found = await _telegram_evidence(
        session, known, families
    )
    references, mention_awaiting, mention_not_found = await _video_evidence(
        session, known, families
    )
    featured = await _two_newest_readings(session, families)
    out_of_date = await seeds_without_list(session, now=moment)

    logger.debug(
        "yt rising rows: %d links, %d references, %d featured seeds",
        len(links),
        len(references),
        len(featured),
    )
    return YtRisingRows(
        inventory=inventory,
        links=tuple(links),
        references=tuple(references),
        featured=tuple(featured),
        awaiting_lookup=len(tg_awaiting | mention_awaiting),
        not_found=len(tg_not_found | mention_not_found),
        lists_out_of_date=out_of_date,
    )
