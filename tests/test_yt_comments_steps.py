"""The comments step of the refresh, and what the videos' reads recorded.

Due-ness on real rows; the step against the fake API — its ceiling, the
video that went, the comments that are off, and the record's counts.
The request's own shape is `test_yt_comments.py`'s.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from ytfakes import FakeYouTube, error_body, no_sleep, use_key, video_id

from itgraph.config import settings
from itgraph.db.models import (
    ChannelStatus,
    DiscoverySource,
    YtChannel,
    YtChannelKind,
    YtCommand,
    YtCommentRead,
    YtDiscoveryPath,
    YtLang,
    YtQuotaPool,
    YtRawChannel,
    YtRawChannelSections,
    YtRawCommentThread,
    YtRawVideo,
    YtRawVideoStat,
    YtRequest,
)
from itgraph.db.session import Database
from itgraph.db.yt_comments import (
    due_videos,
    record_video_read,
    store_threads,
)
from itgraph.yt.client import youtube
from itgraph.yt.refresh import refresh_channels, run_refresh

NOW = datetime(2026, 10, 26, 12, 0, tzinfo=UTC)
PUBLISHED = NOW - timedelta(days=8)
OWNER = "UCfake" + "0" * 18


@pytest.fixture(autouse=True)
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    use_key(monkeypatch)


def video_payload(number: int, *, published: datetime, comments: int) -> dict:
    return {
        "id": video_id(number),
        "snippet": {
            "channelId": OWNER,
            "publishedAt": published.isoformat().replace("+00:00", "Z"),
            "title": "a fake video",
        },
        "statistics": {"commentCount": str(comments)},
    }


async def seed_video(
    database: Database,
    number: int = 1,
    *,
    published: datetime = PUBLISHED,
    comments: int = 3,
) -> str:
    async with database.session() as session:
        await session.execute(
            insert(YtChannel)
            .values(
                channel_id=OWNER,
                status=ChannelStatus.SEED,
                kind=YtChannelKind.PERSONAL,
                lang=YtLang.EN,
                discovered_via=DiscoverySource.MANUAL,
            )
            .on_conflict_do_nothing(index_elements=[YtChannel.channel_id])
        )
        # A fresh channel payload and a fresh sections reading, so the
        # refresh's own passes leave the channel alone and the comments
        # step is what runs — for the channel, and for the queue of
        # answers a test lines up for it.
        await session.execute(
            insert(YtRawChannel)
            .values(channel_id=OWNER, payload={"id": OWNER}, fetched_at=NOW)
            .on_conflict_do_nothing(index_elements=[YtRawChannel.channel_id])
        )
        # Its own primary key ends in the fetch moment, so two seeds of
        # the same channel are two readings.
        await session.execute(
            insert(YtRawChannelSections).values(
                channel_id=OWNER,
                payload={"items": []},
                fetched_at=datetime.now(UTC),
            )
        )
        session.add(
            YtRawVideo(
                video_id=video_id(number),
                payload=video_payload(
                    number, published=published, comments=comments
                ),
                fetched_at=NOW,
                discovered_at=NOW,
                discovered_via=YtDiscoveryPath.FIRST,
                due_at=None,
            )
        )
        await session.commit()
    return video_id(number)


async def rows(database: Database) -> list[tuple[str, int, bool]]:
    async with database.session() as session:
        stored = await session.execute(
            text(
                "SELECT video_id, first_stored, first_total, "
                "second_read_at IS NULL FROM yt_comment_reads"
            )
        )
        return [tuple(row) for row in stored.all()]


async def thread_ids(database: Database) -> list[str]:
    async with database.session() as session:
        stored = await session.execute(
            text(
                "SELECT thread_id FROM yt_raw_comment_threads "
                "ORDER BY position"
            )
        )
        return [row[0] for row in stored.all()]


async def test_a_video_is_due_at_seven_days_and_not_before(
    database: Database,
) -> None:
    video = await seed_video(database, published=NOW - timedelta(days=6))
    async with database.session() as session:
        due = await due_videos(session, now=NOW, limit=10)
    assert due == []

    async with database.session() as session:
        due = await due_videos(session, now=NOW + timedelta(days=1), limit=10)
    assert [item.video_id for item in due] == [video]
    assert due[0].comments == 3


async def test_a_video_without_comments_is_never_due(
    database: Database,
) -> None:
    await seed_video(database, comments=0)
    async with database.session() as session:
        due = await due_videos(session, now=NOW + timedelta(days=30), limit=10)
    assert due == []


async def test_a_video_past_the_horizon_is_due_only_with_the_backfill(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed_video(database, published=NOW - timedelta(days=60))
    async with database.session() as session:
        due = await due_videos(session, now=NOW, limit=10)
    assert due == []

    # The history walk's switch keeps uploads fresh; it says nothing
    # about their comments, and must not open the backfill on its own.
    monkeypatch.setattr(settings, "youtube_backfill_enabled", True)
    async with database.session() as session:
        due = await due_videos(session, now=NOW, limit=10)
    assert due == []

    monkeypatch.setattr(settings, "comments_backfill_enabled", True)
    async with database.session() as session:
        due = await due_videos(session, now=NOW, limit=10)
    assert len(due) == 1


async def test_the_newest_reading_holds_the_count(database: Database) -> None:
    video = await seed_video(database, comments=1)
    async with database.session() as session:
        session.add(
            YtRawVideoStat(
                video_id=video, observed_at=NOW, views=1, likes=1, comments=9
            )
        )
        await session.commit()
    async with database.session() as session:
        due = await due_videos(session, now=NOW + timedelta(days=10), limit=10)
    assert due[0].comments == 9


async def test_due_videos_run_newest_first(database: Database) -> None:
    await seed_video(database, 1, published=NOW - timedelta(days=20))
    await seed_video(database, 2, published=NOW - timedelta(days=28))
    async with database.session() as session:
        due = await due_videos(session, now=NOW, limit=10)
    # Newest first: the 20-day-old video before the 28-day-old one.
    assert [item.video_id for item in due] == [video_id(1), video_id(2)]


async def test_a_read_recorded_and_stored(database: Database) -> None:
    video = await seed_video(database)
    threads = [
        {
            "id": "fakethread0001",
            "snippet": {},
        },
        {"id": "fakethread0002", "snippet": {}},
    ]
    async with database.session() as session:
        stored = await store_threads(
            session, video_id=video, threads=threads, read_at=NOW
        )
        await record_video_read(
            session,
            video_id=video,
            published_at=PUBLISHED,
            read_at=NOW,
            stored=stored,
            total=12,
        )
        await session.commit()

    assert await thread_ids(database) == ["fakethread0001", "fakethread0002"]
    # Published 8 days ago, read now: past the first age alone.
    assert await rows(database) == [(video, 2, 12, True)]


async def test_a_second_read_replaces_and_removes(
    database: Database,
) -> None:
    video = await seed_video(database)
    async with database.session() as session:
        await store_threads(
            session,
            video_id=video,
            threads=[{"id": "fakethread0001"}, {"id": "fakethread0002"}],
            read_at=NOW,
        )
        await record_video_read(
            session,
            video_id=video,
            published_at=PUBLISHED,
            read_at=NOW,
            stored=2,
            total=2,
        )
        await session.commit()

    later = NOW + timedelta(days=21)
    async with database.session() as session:
        stored = await store_threads(
            session,
            video_id=video,
            threads=[{"id": "fakethread0003"}],
            read_at=later,
        )
        await record_video_read(
            session,
            video_id=video,
            published_at=PUBLISHED,
            read_at=later,
            stored=stored,
            total=5,
        )
        await session.commit()

    assert await thread_ids(database) == ["fakethread0003"]
    async with database.session() as session:
        stored = await session.execute(
            select(YtRawCommentThread).where(
                YtRawCommentThread.thread_id == "fakethread0003"
            )
        )
        assert stored.scalar_one().read_at == later
    rows_now = await rows(database)
    # The second read is recorded: past the second age, "IS NULL" is false.
    assert rows_now[0][3] is False


async def test_a_late_read_fills_both_ages(database: Database) -> None:
    video = await seed_video(database, published=NOW - timedelta(days=40))
    async with database.session() as session:
        await record_video_read(
            session,
            video_id=video,
            published_at=NOW - timedelta(days=40),
            read_at=NOW,
            stored=1,
            total=1,
        )
        await session.commit()
    assert await rows(database) == [(video, 1, 1, False)]


# --- the step ------------------------------------------------------------


async def run_step(database: Database, fake: FakeYouTube) -> None:
    async with youtube(
        database, YtCommand.REFRESH, transport=fake.transport(), sleep=no_sleep
    ) as connected:
        await refresh_channels(connected, database, now=NOW)


async def test_the_refresh_ends_with_the_comments(database: Database) -> None:
    video = await seed_video(database)
    fake = FakeYouTube(
        comment_threads={
            video: {
                "items": [{"id": "fakethread0001", "snippet": {}}],
                "pageInfo": {"totalResults": 7},
            }
        }
    )
    await run_step(database, fake)

    assert await thread_ids(database) == ["fakethread0001"]
    # Past the first age, not past the second: one stage filled.
    assert await rows(database) == [(video, 1, 7, True)]
    async with database.session() as session:
        booked = list(
            await session.execute(
                select(YtRequest.pool, YtRequest.command, YtRequest.method)
            )
        )
    assert booked == [
        (YtQuotaPool.GENERAL, YtCommand.REFRESH, "commentThreads.list")
    ]


async def test_the_ceiling_stops_the_step_and_leaves_the_rest(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "youtube_comments_daily_units", 1)
    await seed_video(database, 1, published=NOW - timedelta(days=9))
    await seed_video(database, 2, published=NOW - timedelta(days=10))
    fake = FakeYouTube(
        comment_threads={
            video_id(1): {
                "items": [{"id": "fakethread0001", "snippet": {}}],
                "pageInfo": {"totalResults": 1},
            }
        }
    )
    await run_step(database, fake)

    assert await thread_ids(database) == ["fakethread0001"]
    async with database.session() as session:
        read_rows = await session.execute(select(YtCommentRead.video_id))
        assert [row[0] for row in read_rows.all()] == [video_id(1)]
    # The rest of the day's due waits for tomorrow, still due.
    async with database.session() as session:
        due = await due_videos(session, now=NOW + timedelta(days=1), limit=10)
    assert [item.video_id for item in due] == [video_id(2)]


async def test_a_video_gone_is_removed_by_the_comments_step(
    database: Database,
) -> None:
    await seed_video(database)
    fake = FakeYouTube()
    fake.queued = [httpx.Response(404, json=error_body(404, "videoNotFound"))]
    await run_step(database, fake)

    async with database.session() as session:
        left = await session.execute(select(YtRawVideo.video_id))
        assert left.all() == []


async def test_comments_off_are_an_empty_reading(database: Database) -> None:
    video = await seed_video(database)
    fake = FakeYouTube()
    fake.queued = [
        httpx.Response(403, json=error_body(403, "commentsDisabled"))
    ]
    await run_step(database, fake)

    # Past the first age, not past the second: one stage filled.
    assert await rows(database) == [(video, 0, 0, True)]
    assert await thread_ids(database) == []


async def test_the_record_counts_the_comments(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    from itgraph.yt import client as yt_client

    def faked(database: Database, command: YtCommand) -> Any:
        return real_youtube(
            database, command, transport=fake.transport(), sleep=no_sleep
        )

    # Ages against the real clock: run_refresh dates the run itself.
    await seed_video(
        database, 1, published=datetime.now(UTC) - timedelta(days=8)
    )
    await seed_video(
        database, 2, published=datetime.now(UTC) - timedelta(days=9)
    )
    await seed_video(
        database, 3, published=datetime.now(UTC) - timedelta(days=10)
    )
    monkeypatch.setattr(settings, "youtube_comments_daily_units", 2)
    real_youtube = yt_client.youtube
    fake = FakeYouTube()
    monkeypatch.setattr(yt_client, "youtube", faked)
    await run_refresh(database)

    async with database.session() as session:
        record = await session.execute(
            text(
                "SELECT comments_due, comments_read FROM yt_refresh_runs "
                "ORDER BY started_at DESC LIMIT 1"
            )
        )
        assert tuple(record.one()) == (3, 2)
