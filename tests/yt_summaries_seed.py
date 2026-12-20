"""Synthetic videos with tracks for the summaries tests, and the rows read back.

Every value is made up and looks it: channel ids are `UC` and twenty-two
characters of `fake…`, video ids eleven of `fake…`, titles say they are
fakes, and no subtitle text is real. A video is stored as the poll loop
stores one — the payload as `videos.list` returns it under our fields —
since the due list reads a video's moments and length from it, and a
track as the subtitles pass stores one.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from yt_subtitles_seed import LINES, duration, seed_channel
from ytfakes import channel_id, video_id, video_resource

from itgraph.db.models import (
    YtChannel,
    YtDiscoveryPath,
    YtRawSubtitle,
    YtRawVideo,
    YtSubtitleKind,
    YtSubtitleLang,
    YtSummaryRead,
    YtSummaryRun,
    YtVideoSummary,
)
from itgraph.db.session import Database

NOW = datetime(2026, 12, 6, 12, 27, tzinfo=UTC)
DAY = timedelta(days=1)
HOUR = timedelta(hours=1)

# The default moment of a stored track's reading: yesterday.
READ_AT = NOW - DAY

# A later reading's moment: the track replaced, its time with it.
LATER = READ_AT + HOUR

# What the tests record a summary under: the model the tests configure.
SUMMARIZER = "fake-summarizer"

# Lines that carry no text at all: timings and nothing said.
SILENCE = [
    {"start": 0, "duration": 1500},
    {"start": 1500, "duration": 900},
]


async def seed_video(
    database: Database,
    number: int,
    *,
    age: timedelta = 10 * DAY,
    minutes: float = 10.0,
    title: str | None = None,
    description: str | None = None,
    channel: int = 1,
) -> str:
    """A stored video of the channel given — the seed channel unless told
    otherwise, and the channel itself where it is not there — published
    ``age`` before ``NOW`` and ``minutes`` long."""
    async with database.session() as session:
        known = await session.get(YtChannel, channel_id(channel))
    if known is None:
        await seed_channel(database, number=channel)
    resource: dict[str, Any] = video_resource(
        number,
        published=NOW - age,
        channel=channel,
        title=title,
        description=description,
    )
    resource["contentDetails"]["duration"] = duration(minutes)
    async with database.session() as session:
        session.add(
            YtRawVideo(
                video_id=video_id(number),
                payload=resource,
                fetched_at=NOW,
                discovered_at=NOW - age,
                discovered_via=YtDiscoveryPath.FIRST,
                due_at=None,
            )
        )
    return video_id(number)


async def store_track(
    database: Database,
    video: str,
    *,
    lang: YtSubtitleLang = YtSubtitleLang.EN,
    kind: YtSubtitleKind = YtSubtitleKind.ASR,
    lines: list[dict[str, Any]] | None = None,
    at: datetime = READ_AT,
) -> datetime:
    """A track stored for the video as the subtitles pass stores one,
    English and generated unless told otherwise. Returns the reading's
    time, which names the track."""
    async with database.session() as session:
        session.add(
            YtRawSubtitle(
                video_id=video,
                lang=lang,
                language=lang.value,
                kind=kind,
                lines=LINES if lines is None else lines,
                fetched_at=at,
            )
        )
    return at


async def seed(
    database: Database,
    number: int,
    *,
    lang: YtSubtitleLang = YtSubtitleLang.EN,
    lines: list[dict[str, Any]] | None = None,
    at: datetime = READ_AT,
    **video: Any,
) -> str:
    """A stored video with a track: the lowest number the shortest when
    numbers are given in a row, so that a test's order is its own."""
    video_id_ = await seed_video(database, number, **video)
    await store_track(database, video_id_, lang=lang, lines=lines, at=at)
    return video_id_


async def reread(
    database: Database,
    video: str,
    *,
    at: datetime,
    lang: YtSubtitleLang = YtSubtitleLang.EN,
    kind: YtSubtitleKind | None = None,
    lines: list[dict[str, Any]] | None = None,
) -> None:
    """A later reading that replaced the video's track with a better one,
    as the subtitles pass stores it: its lines and its time together."""
    async with database.session() as session:
        stored = await session.get(YtRawSubtitle, (video, lang))
        assert stored is not None
        stored.fetched_at = at
        if kind is not None:
            stored.kind = kind
        if lines is not None:
            stored.lines = lines


async def remove_track(
    database: Database, video: str, lang: YtSubtitleLang = YtSubtitleLang.EN
) -> None:
    """The track gone on its own, as when YouTube stops returning it."""
    async with database.session() as session:
        await session.execute(
            delete(YtRawSubtitle).where(
                YtRawSubtitle.video_id == video, YtRawSubtitle.lang == lang
            )
        )


async def written(
    database: Database,
    video: str,
    *,
    lang: YtSubtitleLang = YtSubtitleLang.EN,
    read_at: datetime = READ_AT,
    summarizer: str = SUMMARIZER,
    text: str = "An invented summary.",
    in_russian: str | None = None,
    at: datetime = NOW,
) -> None:
    """A summary stored for the video as the pass stores one, without the
    pass: made from the track of ``lang`` read at ``read_at``, with the
    same in Russian beside it where ``in_russian`` is given."""
    async with database.session() as session:
        session.add(
            YtVideoSummary(
                video_id=video,
                lang=lang,
                track_read_at=read_at,
                summarizer_key=summarizer,
                text=text,
                text_ru=in_russian,
                input_tokens=400,
                output_tokens=60,
                summarized_at=at,
            )
        )


async def summary(database: Database, video: str) -> YtVideoSummary | None:
    async with database.session() as session:
        return await session.get(YtVideoSummary, video)


async def record(database: Database, video: str) -> YtSummaryRead | None:
    """The video's record of attempts, where it has one."""
    async with database.session() as session:
        return await session.get(YtSummaryRead, video)


async def runs(database: Database) -> list[YtSummaryRun]:
    async with database.session() as session:
        return list(
            (
                await session.scalars(
                    select(YtSummaryRun).order_by(YtSummaryRun.started_at)
                )
            ).all()
        )


async def ask_for(
    session: AsyncSession,
    videos: list[str],
    *,
    at: datetime = NOW,
    lang: YtSubtitleLang = YtSubtitleLang.EN,
) -> None:
    """Videos the provider was asked for at ``at``, whatever came of it:
    a record with the moment and nothing else."""
    session.add_all(
        YtSummaryRead(
            video_id=video,
            lang=lang,
            track_read_at=READ_AT,
            summarizer_key=SUMMARIZER,
            last_attempt_at=at,
        )
        for video in videos
    )
