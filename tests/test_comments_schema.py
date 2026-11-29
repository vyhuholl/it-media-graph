"""What the comment tables' schema itself guarantees.

The foreign keys are the retention rule: a raw row that goes takes its
comments with it — a post its schedule row and its comments, a channel
its refusal, a video its threads and its readings — and no comment may
name a raw row that does not exist, which pins the write order: payload
first, comment second.

The keys are each platform's way of keeping things. Telegram's ends in
the read's moment, so a thread read twice keeps both readings; YouTube's
ends in the thread, so a later read replaces and never accumulates.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from ytfakes import video_resource

from itgraph.db.models import (
    Channel,
    ChannelStatus,
    CommentThread,
    DiscoverySource,
    RawComment,
    RawMessage,
    UnreadableChat,
    YtCommentRead,
    YtDiscoveryPath,
    YtPassOutcome,
    YtRawCommentThread,
    YtRawVideo,
    YtRefreshRun,
)
from itgraph.db.session import Database

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(days=5)
PUBLISHED = NOW - timedelta(hours=3)

# Ids no real channel, post or thread has: small, and patterned.
CHANNEL = 3
POST = 10
COMMENT = 700
VIDEO_NUMBER = 1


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


def _thread(stored: int = 2) -> CommentThread:
    return CommentThread(
        channel_id=CHANNEL,
        msg_id=POST,
        published_at=PUBLISHED,
        newest_comments=stored,
        first_read_at=NOW,
        first_stored=stored,
    )


def _comment(read_at: datetime, comment_id: int = COMMENT) -> RawComment:
    return RawComment(
        channel_id=CHANNEL,
        msg_id=POST,
        comment_id=comment_id,
        read_at=read_at,
        payload={
            "_": "Message",
            "id": comment_id,
            "message": "a fake comment",
        },
    )


async def _post_with_comments(database: Database) -> None:
    # A flush between the post and what derives from it: nothing sorts
    # the inserts of unrelated tables by their foreign key, so the write
    # order is the caller's, here as in the loop.
    async with database.session() as session:
        session.add(
            Channel(
                tg_id=CHANNEL,
                username="fake_channel_3",
                status=ChannelStatus.SEED,
                discovered_via=DiscoverySource.MANUAL,
            )
        )
        await session.flush()
        session.add(
            RawMessage(channel_id=CHANNEL, msg_id=POST, payload={"id": POST})
        )
        await session.flush()
        session.add(_thread())
        session.add(_comment(NOW))
        session.add(
            UnreadableChat(
                channel_id=CHANNEL, refused_at=NOW, reason="FakeRefused"
            )
        )


async def _video_with_threads(database: Database) -> YtRawVideo:
    video = _video(VIDEO_NUMBER)
    async with database.session() as session:
        session.add(video)
        await session.flush()
        session.add(
            YtRawCommentThread(
                video_id=video.video_id,
                thread_id="fakethread01",
                position=0,
                read_at=NOW,
                payload={"id": "fakethread01"},
            )
        )
        session.add(
            YtCommentRead(
                video_id=video.video_id,
                first_read_at=NOW,
                first_stored=1,
                first_total=1,
            )
        )
    return video


async def test_a_post_that_goes_takes_its_thread_and_its_comments(
    database: Database,
) -> None:
    await _post_with_comments(database)

    async with database.session() as session:
        await session.execute(delete(RawMessage))

    assert await _count(database, CommentThread) == 0
    assert await _count(database, RawComment) == 0
    # The channel is still there, and so is its refusal.
    assert await _count(database, UnreadableChat) == 1


async def test_a_comment_without_its_post_is_refused(
    database: Database,
) -> None:
    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(_comment(NOW))


async def test_a_thread_row_without_its_post_is_refused(
    database: Database,
) -> None:
    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(_thread())


async def test_a_thread_read_twice_keeps_both_readings(
    database: Database,
) -> None:
    await _post_with_comments(database)

    async with database.session() as session:
        session.add(_comment(LATER))

    assert await _count(database, RawComment) == 2


async def test_the_same_comment_at_the_same_moment_is_one_row(
    database: Database,
) -> None:
    await _post_with_comments(database)

    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(_comment(NOW))


async def test_a_channel_that_goes_takes_its_refusal(
    database: Database,
) -> None:
    await _post_with_comments(database)

    async with database.session() as session:
        await session.execute(delete(Channel).where(Channel.tg_id == CHANNEL))

    assert await _count(database, UnreadableChat) == 0


async def test_a_video_that_goes_takes_its_threads_and_its_reads(
    database: Database,
) -> None:
    video = await _video_with_threads(database)

    async with database.session() as session:
        await session.execute(
            delete(YtRawVideo).where(YtRawVideo.video_id == video.video_id)
        )

    assert await _count(database, YtRawCommentThread) == 0
    assert await _count(database, YtCommentRead) == 0


async def test_a_thread_without_its_video_is_refused(
    database: Database,
) -> None:
    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(
                YtRawCommentThread(
                    video_id=video_resource(VIDEO_NUMBER, published=NOW)["id"],
                    thread_id="fakethread01",
                    position=0,
                    read_at=NOW,
                    payload={"id": "fakethread01"},
                )
            )


async def test_one_row_per_thread_however_often_it_is_read(
    database: Database,
) -> None:
    video = await _video_with_threads(database)

    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(
                YtRawCommentThread(
                    video_id=video.video_id,
                    thread_id="fakethread01",
                    position=0,
                    read_at=LATER,
                    payload={"id": "fakethread01"},
                )
            )


async def test_one_row_of_readings_per_video(database: Database) -> None:
    video = await _video_with_threads(database)

    with pytest.raises(IntegrityError):
        async with database.session() as session:
            session.add(YtCommentRead(video_id=video.video_id))


async def test_a_refresh_run_counts_no_comments_until_it_reads(
    database: Database,
) -> None:
    async with database.session() as session:
        session.add(
            YtRefreshRun(
                started_at=NOW,
                finished_at=LATER,
                outcome=YtPassOutcome.COMPLETE,
            )
        )
    async with database.session() as session:
        run = (
            await session.execute(
                select(YtRefreshRun).where(YtRefreshRun.started_at == NOW)
            )
        ).scalar_one()
    assert run.comments_due == 0
    assert run.comments_read == 0
