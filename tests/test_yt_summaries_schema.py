"""What the summaries tables' schema itself guarantees.

The foreign keys are the retention rule: a video that goes takes its
summary and its record of attempts with it, and a track removed on its
own takes the summary made from it — which leaves the video due again
from its other track. Neither may name what is not there, which pins the
write order: payload first, track second, summary third. One summary and
one record to a video, so a summary is replaced and never accumulates.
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
    YtSummaryRead,
    YtVideoSummary,
)
from itgraph.db.session import Database

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)

# Ids no real video has: small, and patterned.
VIDEO_NUMBER = 1

# Written for the test: no real subtitle's text.
LINES = [
    {"start": 0, "duration": 1500, "text": "An invented line."},
    {"start": 1500, "duration": 900, "text": "Another, to have two."},
]

SUMMARIZER = "fake-summarizer"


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


def _summary(
    video: str, lang: YtSubtitleLang = YtSubtitleLang.EN
) -> YtVideoSummary:
    return YtVideoSummary(
        video_id=video,
        lang=lang,
        track_read_at=NOW,
        summarizer_key=SUMMARIZER,
        text="An invented summary.",
        input_tokens=400,
        output_tokens=60,
        summarized_at=NOW,
    )


def _read(
    video: str, lang: YtSubtitleLang = YtSubtitleLang.EN
) -> YtSummaryRead:
    return YtSummaryRead(
        video_id=video,
        lang=lang,
        track_read_at=NOW,
        summarizer_key=SUMMARIZER,
    )


async def _video_summarized_from_both(
    database: Database, number: int = VIDEO_NUMBER
) -> YtRawVideo:
    """A video with both its tracks, a summary of the English one and a
    record of the attempts."""
    video = _video(number)
    async with database.session() as session:
        session.add(video)
        await session.flush()
        for lang in YtSubtitleLang:
            session.add(_track(video.video_id, lang))
        session.add(_summary(video.video_id))
        session.add(_read(video.video_id))
    return video


async def test_a_video_that_goes_takes_its_summary_and_its_record(
    database: Database,
) -> None:
    video = await _video_summarized_from_both(database)
    assert await _count(database, YtVideoSummary) == 1
    assert await _count(database, YtSummaryRead) == 1

    async with database.session() as session:
        await session.execute(
            delete(YtRawVideo).where(YtRawVideo.video_id == video.video_id)
        )

    assert await _count(database, YtVideoSummary) == 0
    assert await _count(database, YtSummaryRead) == 0


async def test_a_track_that_goes_takes_the_summary_made_from_it(
    database: Database,
) -> None:
    video = await _video_summarized_from_both(database)

    async with database.session() as session:
        await session.execute(
            delete(YtRawSubtitle).where(
                YtRawSubtitle.video_id == video.video_id,
                YtRawSubtitle.lang == YtSubtitleLang.EN,
            )
        )

    # The Russian track stays, the summary made from the English one goes
    # with it, and the video's record stays: it is the video's.
    assert await _count(database, YtRawSubtitle) == 1
    assert await _count(database, YtVideoSummary) == 0
    assert await _count(database, YtSummaryRead) == 1


async def test_a_summary_without_its_track_is_refused(
    database: Database,
) -> None:
    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(
                _summary(
                    video_resource(VIDEO_NUMBER, published=NOW)["id"],
                    YtSubtitleLang.RU,
                )
            )


async def test_a_summary_of_a_track_the_video_does_not_have_is_refused(
    database: Database,
) -> None:
    """The video is there, with its Russian track alone."""
    video = await _video_summarized_from_both(database, number=2)
    async with database.session() as session:
        await session.execute(
            delete(YtRawSubtitle).where(
                YtRawSubtitle.video_id == video.video_id,
                YtRawSubtitle.lang == YtSubtitleLang.EN,
            )
        )

    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(_summary(video.video_id, YtSubtitleLang.EN))


async def test_a_record_without_its_video_is_refused(
    database: Database,
) -> None:
    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(
                _read(
                    video_resource(VIDEO_NUMBER, published=NOW)["id"],
                    YtSubtitleLang.EN,
                )
            )


async def test_one_summary_and_one_record_a_video(
    database: Database,
) -> None:
    video = await _video_summarized_from_both(database)

    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(_summary(video.video_id, YtSubtitleLang.EN))

    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(_read(video.video_id, YtSubtitleLang.EN))
