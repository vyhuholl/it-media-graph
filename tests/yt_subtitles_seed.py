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
    YtSubtitleKind,
    YtSubtitleLang,
    YtSubtitleRead,
    YtSubtitleRun,
)
from itgraph.db.session import Database
from itgraph.db.yt_subtitles import DueVideo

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
    database: Database,
    status: ChannelStatus = ChannelStatus.SEED,
    *,
    number: int = CHANNEL,
    lang: YtLang = YtLang.EN,
) -> str:
    """A channel of the number given, a seed unless told otherwise,
    speaking the language given: the reviewer's judgement, as the table
    keeps it."""
    async with database.session() as session:
        session.add(
            YtChannel(
                channel_id=channel_id(number),
                status=status,
                kind=YtChannelKind.PERSONAL
                if status is ChannelStatus.SEED
                else None,
                lang=lang,
                discovered_via=YtDiscoverySource.MANUAL,
            )
        )
    return channel_id(number)


def due_video(
    video: str,
    reference: datetime,
    *,
    stage: int = 1,
    language: YtLang = YtLang.EN,
) -> DueVideo:
    """A video as the due list hands it to the pass: of the seed channel,
    which speaks English unless told otherwise."""
    return DueVideo(
        video_id=video,
        reference=reference,
        stage=stage,
        channel_id=channel_id(CHANNEL),
        channel_language=language,
    )


async def seed_video(
    database: Database,
    number: int,
    *,
    published: datetime,
    minutes: float = 12.5,
    broadcast: dict[str, str] | None = None,
    channel: int = CHANNEL,
) -> str:
    """A stored video of the channel given — the seed channel unless told
    otherwise — published at ``published``.

    ``broadcast`` is what its payload's `liveStreamingDetails` would
    hold, for a video that has, had or will have one.
    """
    resource: dict[str, Any] = video_resource(
        number, published=published, channel=channel
    )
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


async def track(
    database: Database,
    video: str,
    lang: YtSubtitleLang = YtSubtitleLang.EN,
) -> YtRawSubtitle | None:
    """The video's stored track of the language given, English unless told."""
    async with database.session() as session:
        return await session.get(YtRawSubtitle, (video, lang))


async def stored_track(
    database: Database,
    video: str,
    lang: YtSubtitleLang = YtSubtitleLang.EN,
    *,
    kind: YtSubtitleKind = YtSubtitleKind.ASR,
    at: datetime = NOW,
) -> None:
    """A track stored for the video as the pass stores one — English and
    generated unless told otherwise — and no reading: what a video looks
    like once its track is in and before its reading is recorded."""
    async with database.session() as session:
        session.add(
            YtRawSubtitle(
                video_id=video,
                lang=lang,
                language=lang.value,
                kind=kind,
                lines=LINES,
                fetched_at=at,
            )
        )


async def runs(database: Database) -> list[YtSubtitleRun]:
    async with database.session() as session:
        return list(
            (
                await session.scalars(
                    select(YtSubtitleRun).order_by(YtSubtitleRun.started_at)
                )
            ).all()
        )
