"""Synthetic videos for the subtitles tests, and the rows read back.

Every value is made up and looks it: channel ids are `UC` and
twenty-two characters of `fake…`, video ids eleven of `fake…`, titles say
they are fakes, and no subtitle text is real. A video is stored as the
poll loop stores one — the payload as `videos.list` returns it under our
fields — since the due list reads a video's moments and length from it.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from ytfakes import channel_id, video_id, video_resource

from itgraph.db.models import (
    ChannelStatus,
    YtChannel,
    YtChannelKind,
    YtDiscoveryPath,
    YtDiscoverySource,
    YtLang,
    YtRawSubtitle,
    YtRawVideo,
    YtSubtitleRead,
    YtSubtitleRun,
)
from itgraph.db.session import Database

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)

# Small and patterned: channel 1, videos 1 to 20.
CHANNEL = 1

# Written for the tests.
LINES = [
    {"start": 0, "duration": 1500, "text": "An invented line."},
    {"start": 1500, "duration": 900, "text": "Another, to have two."},
]


def duration(minutes: float) -> str:
    """A length in minutes as YouTube writes one."""
    total = round(minutes * 60)
    hours, rest = divmod(total, 3600)
    mins, secs = divmod(rest, 60)
    return f"PT{hours}H{mins}M{secs}S"


async def seed_channel(
    database: Database, status: ChannelStatus = ChannelStatus.SEED
) -> str:
    async with database.session() as session:
        session.add(
            YtChannel(
                channel_id=channel_id(CHANNEL),
                status=status,
                kind=YtChannelKind.PERSONAL
                if status is ChannelStatus.SEED
                else None,
                lang=YtLang.EN,
                discovered_via=YtDiscoverySource.MANUAL,
            )
        )
    return channel_id(CHANNEL)


async def seed_video(
    database: Database,
    number: int,
    *,
    published: datetime,
    minutes: float = 12.5,
    broadcast: dict[str, str] | None = None,
) -> str:
    """A stored video of the seed channel, published at ``published``.

    ``broadcast`` is what its payload's ``liveStreamingDetails`` would
    hold, for a video that has, had or will have one.
    """
    resource: dict[str, Any] = video_resource(number, published=published)
    resource["contentDetails"]["duration"] = duration(minutes)
    if broadcast is not None:
        resource["liveStreamingDetails"] = broadcast
    async with database.session() as session:
        session.add(
            YtRawVideo(
                video_id=video_id(number),
                payload=resource,
                fetched_at=NOW,
                discovered_at=published,
                discovered_via=YtDiscoveryPath.FIRST,
                due_at=None,
            )
        )
    return video_id(number)


async def reading(database: Database, video: str) -> YtSubtitleRead | None:
    async with database.session() as session:
        return await _reading(session, video)


async def _reading(session: AsyncSession, video: str) -> YtSubtitleRead | None:
    return await session.get(YtSubtitleRead, video)


async def track(database: Database, video: str) -> YtRawSubtitle | None:
    async with database.session() as session:
        return await session.get(YtRawSubtitle, video)


async def runs(database: Database) -> list[YtSubtitleRun]:
    async with database.session() as session:
        return list(
            (
                await session.scalars(
                    select(YtSubtitleRun).order_by(YtSubtitleRun.started_at)
                )
            ).all()
        )
