"""What the embedding tables' schema itself guarantees.

The foreign keys are the retention rule: a raw row that goes takes its
embedding with it, on both platforms, and no embedding may name a raw
row that does not exist — the write order is payload first, vector
second. The primary keys keep one vector per text, so a re-embed
replaces and never accumulates: there is no second row for a second
model, the row itself is rewritten under the new ``model_key``.

A video's subtitles are two tables deep: the video's row hangs from its
track, by both of the track's keys, and the chunks hang from the row. So
a video that goes takes its track, the row and the chunks; a track that
goes alone takes the row and the chunks; and a video holds one row, of
one of its two tracks.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from ytfakes import video_resource

from itgraph.db.models import (
    Channel,
    ChannelStatus,
    DiscoverySource,
    RawMessage,
    TgPostEmbedding,
    YtDiscoveryPath,
    YtRawSubtitle,
    YtRawVideo,
    YtSubtitleChunkEmbedding,
    YtSubtitleEmbedding,
    YtSubtitleKind,
    YtSubtitleLang,
    YtVideoEmbedding,
)
from itgraph.db.session import Database

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)

# Written for the test: no real subtitle's text.
LINES = [{"start": 0, "duration": 900, "text": "An invented line."}]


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


async def _seed(database: Database) -> tuple[YtRawVideo, TgPostEmbedding]:
    """A message and a video, each with their embedding in place."""
    video = _video(1)
    message_embedding = TgPostEmbedding(
        channel_id=3,
        msg_id=10,
        model_key="snowflake-arctic-embed-m-v2.0-int8",
        vec=b"\x00\x01",
    )
    video_embedding = YtVideoEmbedding(
        video_id=video.video_id,
        model_key="snowflake-arctic-embed-m-v2.0-int8",
        content_hash="abc123",
        vec=b"\x00\x01",
    )
    async with database.session() as session:
        session.add(
            Channel(
                tg_id=3,
                username="fake_channel_3",
                status=ChannelStatus.SEED,
                discovered_via=DiscoverySource.MANUAL,
            )
        )
        await session.flush()
        session.add(RawMessage(channel_id=3, msg_id=10, payload={"id": 10}))
        session.add(video)
        await session.flush()
        session.add(message_embedding)
        session.add(video_embedding)
    return video, message_embedding


async def test_a_message_that_goes_takes_its_embedding(
    database: Database,
) -> None:
    await _seed(database)

    async with database.session() as session:
        await session.execute(delete(RawMessage))

    assert await _count(database, TgPostEmbedding) == 0


async def test_an_embedding_without_its_message_is_refused(
    database: Database,
) -> None:
    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(
                TgPostEmbedding(
                    channel_id=3, msg_id=10, model_key="m", vec=b"\x00\x01"
                )
            )


async def test_a_video_that_goes_takes_its_embedding(
    database: Database,
) -> None:
    await _seed(database)

    async with database.session() as session:
        await session.execute(delete(YtRawVideo))

    assert await _count(database, YtVideoEmbedding) == 0


async def test_an_embedding_without_its_video_is_refused(
    database: Database,
) -> None:
    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(
                YtVideoEmbedding(
                    video_id="fakevideo99",
                    model_key="m",
                    content_hash="abc123",
                    vec=b"\x00\x01",
                )
            )


async def test_one_vector_per_text_even_under_another_model(
    database: Database,
) -> None:
    video, _ = await _seed(database)

    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(
                YtVideoEmbedding(
                    video_id=video.video_id,
                    model_key="another-model",
                    content_hash="abc123",
                    vec=b"\x00\x02",
                )
            )


def _track(video_id: str, lang: YtSubtitleLang) -> YtRawSubtitle:
    return YtRawSubtitle(
        video_id=video_id,
        lang=lang,
        language=lang.value,
        kind=YtSubtitleKind.ASR,
        lines=LINES,
        fetched_at=NOW,
    )


async def _seed_subtitles(
    database: Database, *langs: YtSubtitleLang, number: int = 2
) -> str:
    """A video with a track a language given, its row made from the
    first of them, and that row's one chunk."""
    video = _video(number)
    async with database.session() as session:
        session.add(video)
        await session.flush()
        for lang in langs:
            session.add(_track(video.video_id, lang))
        await session.flush()
        session.add(
            YtSubtitleEmbedding(
                video_id=video.video_id,
                lang=langs[0],
                track_read_at=NOW,
                model_key="snowflake-arctic-embed-m-v2.0-int8",
            )
        )
        await session.flush()
        session.add(
            YtSubtitleChunkEmbedding(
                video_id=video.video_id,
                chunk_no=1,
                first_line=0,
                last_line=0,
                vec=b"\x00\x01",
            )
        )
    return video.video_id


async def test_a_video_that_goes_takes_its_subtitle_embedding_and_chunks(
    database: Database,
) -> None:
    await _seed_subtitles(database, YtSubtitleLang.EN, YtSubtitleLang.RU)

    async with database.session() as session:
        await session.execute(delete(YtRawVideo))

    assert await _count(database, YtSubtitleEmbedding) == 0
    assert await _count(database, YtSubtitleChunkEmbedding) == 0


async def test_a_track_that_goes_takes_its_embedding_and_its_chunks(
    database: Database,
) -> None:
    """The row is of one track: that one going empties it, and the
    video's other track stays."""
    video_id = await _seed_subtitles(
        database, YtSubtitleLang.EN, YtSubtitleLang.RU
    )

    async with database.session() as session:
        await session.execute(
            delete(YtRawSubtitle).where(
                YtRawSubtitle.video_id == video_id,
                YtRawSubtitle.lang == YtSubtitleLang.EN,
            )
        )

    assert await _count(database, YtSubtitleEmbedding) == 0
    assert await _count(database, YtSubtitleChunkEmbedding) == 0
    assert await _count(database, YtRawSubtitle) == 1


async def test_a_subtitle_embedding_without_its_track_is_refused(
    database: Database,
) -> None:
    video = _video(3)
    async with database.session() as session:
        session.add(video)

    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(
                YtSubtitleEmbedding(
                    video_id=video.video_id,
                    lang=YtSubtitleLang.EN,
                    track_read_at=NOW,
                    model_key="snowflake-arctic-embed-m-v2.0-int8",
                )
            )


async def test_a_chunk_without_its_video_s_row_is_refused(
    database: Database,
) -> None:
    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(
                YtSubtitleChunkEmbedding(
                    video_id="fakevideo99",
                    chunk_no=1,
                    first_line=0,
                    last_line=0,
                    vec=b"\x00\x01",
                )
            )


async def test_a_video_holds_one_subtitle_row(database: Database) -> None:
    """One track a video is chunked from: a row naming the other track
    cannot be added beside the first."""
    video_id = await _seed_subtitles(
        database, YtSubtitleLang.EN, YtSubtitleLang.RU
    )

    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(
                YtSubtitleEmbedding(
                    video_id=video_id,
                    lang=YtSubtitleLang.RU,
                    track_read_at=NOW,
                    model_key="snowflake-arctic-embed-m-v2.0-int8",
                )
            )
