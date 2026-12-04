"""What the subtitles tables' schema itself guarantees.

The foreign keys are the retention rule: a video that goes takes its
tracks and its readings with it, and no track and no reading may name a
video that is not there — which pins the write order: payload first,
subtitles second. One row of readings to a video, so a second reading
replaces the first's record and never accumulates beside it. One track
of a language to a video, so the English track and the Russian one are
two rows, and a third of either is refused.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from ytfakes import video_resource

from itgraph.db.models import (
    YtDiscoveryPath,
    YtRawSubtitle,
    YtRawVideo,
    YtSubtitleKind,
    YtSubtitleLang,
    YtSubtitleRead,
    YtSubtitleReading,
)
from itgraph.db.session import Database

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)

# Ids no real video has: small, and patterned.
VIDEO_NUMBER = 1

# Written for the test: no real subtitle's text.
LINES = [
    {"start": 0, "duration": 1500, "text": "An invented line."},
    {"start": 1500, "duration": 900, "text": "Another, to have two."},
]


async def _count(database: Database, model: type) -> int:
    async with database.session() as session:
        return (
            await session.execute(select(func.count()).select_from(model))
        ).scalar_one()


def _video(number: int) -> YtRawVideo:
    return YtRawVideo(
        video_id=video_resource(number, published=NOW)["id"],
        payload=video_resource(number, published=NOW),
        fetched_at=NOW,
        discovered_at=NOW,
        discovered_via=YtDiscoveryPath.FIRST,
        due_at=None,
    )


def _track(video: str, lang: YtSubtitleLang) -> YtRawSubtitle:
    return YtRawSubtitle(
        video_id=video,
        lang=lang,
        language=lang.value,
        kind=YtSubtitleKind.ASR,
        lines=LINES,
        fetched_at=NOW,
    )


async def _video_with_subtitles(database: Database) -> YtRawVideo:
    video = _video(VIDEO_NUMBER)
    async with database.session() as session:
        session.add(video)
        await session.flush()
        for lang in YtSubtitleLang:
            session.add(_track(video.video_id, lang))
        session.add(
            YtSubtitleRead(
                video_id=video.video_id,
                first_read_at=NOW,
                first_outcome=YtSubtitleReading.FOUND,
            )
        )
    return video


async def test_a_video_that_goes_takes_its_tracks_and_its_readings(
    database: Database,
) -> None:
    video = await _video_with_subtitles(database)
    assert await _count(database, YtRawSubtitle) == 2
    assert await _count(database, YtSubtitleRead) == 1

    async with database.session() as session:
        await session.execute(
            delete(YtRawVideo).where(YtRawVideo.video_id == video.video_id)
        )

    assert await _count(database, YtRawSubtitle) == 0
    assert await _count(database, YtSubtitleRead) == 0


async def test_a_track_without_its_video_is_refused(
    database: Database,
) -> None:
    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(
                _track(
                    video_resource(VIDEO_NUMBER, published=NOW)["id"],
                    YtSubtitleLang.EN,
                )
            )


async def test_a_second_track_of_a_language_is_refused(
    database: Database,
) -> None:
    video = await _video_with_subtitles(database)

    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(_track(video.video_id, YtSubtitleLang.RU))


async def test_a_reading_without_its_video_is_refused(
    database: Database,
) -> None:
    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(
                YtSubtitleRead(
                    video_id=video_resource(VIDEO_NUMBER, published=NOW)["id"],
                    failures=0,
                )
            )


async def test_one_row_of_readings_per_video(database: Database) -> None:
    video = await _video_with_subtitles(database)

    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(
                YtSubtitleRead(
                    video_id=video.video_id,
                    first_read_at=NOW,
                    first_outcome=YtSubtitleReading.NONE,
                )
            )
