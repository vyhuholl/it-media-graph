"""The comments step of the refresh, and what the videos' reads recorded.

Due-ness on real rows; the step against the fake API — its ceiling, the
video that went, the comments that are off, the video YouTube withholds,
and the record's counts. The request's own shape is `test_yt_comments.py`'s.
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
    YtPassOutcome,
    YtQuotaDay,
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
from itgraph.db.yt_quota import PoolSpentError, QuotaExhaustedError, pool_cap
from itgraph.db.yt_videos import YtVideoLookupError
from itgraph.yt import client as yt_client
from itgraph.yt.client import youtube
from itgraph.yt.comments import fetch_video_comments
from itgraph.yt.refresh import (
    REFUSED_BEFORE_A_READ,
    RefreshSummary,
    refresh_channels,
    run_refresh,
)
from itgraph.yt_quota import quota_day

NOW = datetime(2026, 10, 26, 12, 0, tzinfo=UTC)
PUBLISHED = NOW - timedelta(days=8)
OWNER = "UCfake" + "0" * 18


@pytest.fixture(autouse=True)
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    use_key(monkeypatch)


def days_ago(days: int) -> datetime:
    """A publication time against the real clock: a recorded run dates
    itself, so its ages fall due by the clock and not by ``NOW``."""
    return datetime.now(UTC) - timedelta(days=days)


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


async def urgent_row(database: Database, video: str) -> tuple[Any, ...]:
    """A video's urgent reading and whether each scheduled stage is set."""
    async with database.session() as session:
        row = await session.execute(
            text(
                "SELECT urgent_stored, urgent_total, first_read_at IS NOT NULL, "
                "second_read_at IS NOT NULL FROM yt_comment_reads "
                "WHERE video_id = :video"
            ),
            {"video": video},
        )
        return tuple(row.one())


async def test_an_urgent_read_before_the_first_age_spends_no_age(
    database: Database,
) -> None:
    """Both scheduled readings still run: the urgent one is kept apart."""
    published = NOW - timedelta(hours=10)
    video = await seed_video(database, published=published)
    async with database.session() as session:
        await record_video_read(
            session,
            video_id=video,
            published_at=published,
            read_at=NOW,
            stored=2,
            total=5,
            urgent=True,
        )
        await session.commit()

    assert await urgent_row(database, video) == (2, 5, False, False)
    async with database.session() as session:
        due = await due_videos(session, now=NOW + timedelta(days=7), limit=10)
    assert [item.video_id for item in due] == [video]


async def test_an_urgent_read_past_the_first_age_fills_it(
    database: Database,
) -> None:
    """A 10-day-old video read urgently is not read again at 7 days."""
    published = NOW - timedelta(days=10)
    video = await seed_video(database, published=published)
    async with database.session() as session:
        await record_video_read(
            session,
            video_id=video,
            published_at=published,
            read_at=NOW,
            stored=2,
            total=5,
            urgent=True,
        )
        await session.commit()

    assert await urgent_row(database, video) == (2, 5, True, False)
    async with database.session() as session:
        due = await due_videos(session, now=NOW, limit=10)
    assert due == []


async def test_an_urgent_read_past_the_second_age_fills_both(
    database: Database,
) -> None:
    published = NOW - timedelta(days=40)
    video = await seed_video(database, published=published)
    async with database.session() as session:
        await record_video_read(
            session,
            video_id=video,
            published_at=published,
            read_at=NOW,
            stored=2,
            total=5,
            urgent=True,
        )
        await session.commit()

    assert await urgent_row(database, video) == (2, 5, True, True)


async def test_an_urgent_read_past_the_second_age_fills_a_missing_second(
    database: Database,
) -> None:
    """The first reading was taken at 7 days; the urgent one at 40 fills
    the second alone, leaving the first as it was."""
    published = NOW - timedelta(days=40)
    video = await seed_video(database, published=published)
    first_read = NOW - timedelta(days=30)
    async with database.session() as session:
        session.add(
            YtCommentRead(
                video_id=video,
                first_read_at=first_read,
                first_stored=1,
                first_total=1,
            )
        )
        await session.flush()
        await record_video_read(
            session,
            video_id=video,
            published_at=published,
            read_at=NOW,
            stored=2,
            total=5,
            urgent=True,
        )
        await session.commit()

    assert await urgent_row(database, video) == (2, 5, True, True)
    async with database.session() as session:
        kept = await session.get(YtCommentRead, video)
        assert kept is not None
        assert kept.first_read_at == first_read
        assert kept.second_read_at == NOW


# --- the step ------------------------------------------------------------


async def run_step(database: Database, fake: FakeYouTube) -> RefreshSummary:
    async with youtube(
        database, YtCommand.REFRESH, transport=fake.transport(), sleep=no_sleep
    ) as connected:
        return await refresh_channels(connected, database, now=NOW)


async def run_recorded(
    database: Database, fake: FakeYouTube
) -> RefreshSummary:
    """The refresh as the timer runs it, so that its run is recorded at
    its end — with the fake put behind the same call the timer makes."""
    real_youtube = yt_client.youtube

    def faked(database: Database, command: YtCommand) -> Any:
        return real_youtube(
            database, command, transport=fake.transport(), sleep=no_sleep
        )

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(yt_client, "youtube", faked)
        return await run_refresh(database)


async def last_run(database: Database) -> tuple[Any, ...]:
    """The newest run's record: how it ended, and what its comments step
    found due, read and refused."""
    async with database.session() as session:
        record = await session.execute(
            text(
                "SELECT outcome, comments_due, comments_read, comments_refused "
                "FROM yt_refresh_runs ORDER BY started_at DESC LIMIT 1"
            )
        )
        return tuple(record.one())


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


async def test_a_comment_holding_a_nul_character_is_stored_without_it(
    database: Database,
) -> None:
    # As a night's refresh met one on 2026-12-08 — the text here is invented.
    # PostgreSQL cannot hold the character: the statement that carried the
    # thread failed as a whole, and the run ended on it.
    video = await seed_video(database, published=days_ago(9))
    fake = FakeYouTube(
        comment_threads={
            video: {
                "items": [
                    {
                        "id": "fakethread0001",
                        "snippet": {
                            "topLevelComment": {
                                "snippet": {
                                    "textDisplay": "fake\u0000comment"
                                },
                            },
                        },
                    }
                ],
                "pageInfo": {"totalResults": 1},
            }
        }
    )
    await run_recorded(database, fake)

    assert await last_run(database) == ("complete", 1, 1, 0)
    async with database.session() as session:
        kept = (
            await session.execute(
                select(YtRawCommentThread.payload).where(
                    YtRawCommentThread.video_id == video
                )
            )
        ).scalar_one()
    text = kept["snippet"]["topLevelComment"]["snippet"]["textDisplay"]
    assert text == "fakecomment"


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


async def test_a_video_youtube_withholds_is_an_empty_reading(
    database: Database,
) -> None:
    withheld = await seed_video(database, 1, published=days_ago(9))
    after = await seed_video(database, 2, published=days_ago(10))
    fake = FakeYouTube(
        withheld={withheld},
        comment_threads={
            after: {
                "items": [{"id": "fakethread0001", "snippet": {}}],
                "pageInfo": {"totalResults": 1},
            }
        },
    )
    summary = await run_recorded(database, fake)

    # Its age is spent on nothing, and the step went on to the next video.
    assert await rows(database) == [
        (withheld, 0, 0, True),
        (after, 1, 1, True),
    ]
    assert await thread_ids(database) == ["fakethread0001"]
    assert summary.line().endswith("; comments due 2, read 1, refused 1")
    assert await last_run(database) == ("complete", 2, 1, 1)


async def seed_a_run_of_videos(database: Database) -> None:
    """Two more videos than refusals fail a run: enough for the guard to
    trip with videos still unasked behind it. Newest first, video 1."""
    for number in range(1, REFUSED_BEFORE_A_READ + 3):
        await seed_video(database, number, published=days_ago(8 + number))


async def test_nothing_but_refusals_fails_the_run(database: Database) -> None:
    """Every ask refused and nothing read: a request wrong for every
    video, which spends no more ages than finding that out costs."""
    await seed_a_run_of_videos(database)
    fake = FakeYouTube(
        withheld={
            video_id(number) for number in range(1, REFUSED_BEFORE_A_READ + 1)
        }
    )
    summary = await run_recorded(database, fake)

    assert summary.outcome is YtPassOutcome.FAILED
    assert await last_run(database) == (
        "failed",
        REFUSED_BEFORE_A_READ + 2,
        0,
        REFUSED_BEFORE_A_READ,
    )
    # The refusal that stopped the run spent no age, and the videos
    # behind it were never asked: all three are still due.
    async with database.session() as session:
        due = await due_videos(session, now=datetime.now(UTC), limit=10)
    assert [item.video_id for item in due] == [
        video_id(REFUSED_BEFORE_A_READ),
        video_id(REFUSED_BEFORE_A_READ + 1),
        video_id(REFUSED_BEFORE_A_READ + 2),
    ]


async def test_refusals_after_a_read_do_not_fail_the_run(
    database: Database,
) -> None:
    await seed_a_run_of_videos(database)
    # The newest video is read; every one behind it is withheld.
    fake = FakeYouTube(
        withheld={
            video_id(number) for number in range(2, REFUSED_BEFORE_A_READ + 3)
        },
        comment_threads={
            video_id(1): {
                "items": [{"id": "fakethread0001", "snippet": {}}],
                "pageInfo": {"totalResults": 1},
            }
        },
    )
    summary = await run_recorded(database, fake)

    assert summary.stopped is None
    assert await last_run(database) == (
        "complete",
        REFUSED_BEFORE_A_READ + 2,
        1,
        REFUSED_BEFORE_A_READ + 1,
    )


async def test_the_record_counts_the_comments(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ages against the real clock: run_refresh dates the run itself.
    await seed_video(database, 1, published=days_ago(8))
    await seed_video(database, 2, published=days_ago(9))
    await seed_video(database, 3, published=days_ago(10))
    monkeypatch.setattr(settings, "youtube_comments_daily_units", 2)
    fake = FakeYouTube()
    await run_recorded(database, fake)

    assert await last_run(database) == ("complete", 3, 2, 0)


# --- one video by fetch ---------------------------------------------------


def faked_client(monkeypatch: pytest.MonkeyPatch, fake: FakeYouTube) -> None:
    """Put the fake behind the call `fetch_video_comments` makes."""
    real_youtube = yt_client.youtube

    def faked(database: Database, command: YtCommand) -> Any:
        return real_youtube(
            database, command, transport=fake.transport(), sleep=no_sleep
        )

    monkeypatch.setattr(yt_client, "youtube", faked)


def a_body(threads: int, *, total: int) -> dict[str, Any]:
    return {
        "items": [
            {"id": f"fakethread{number:04d}", "snippet": {}}
            for number in range(1, threads + 1)
        ],
        "pageInfo": {"totalResults": total},
    }


async def urgent_reading(database: Database, video: str) -> tuple[Any, ...]:
    async with database.session() as session:
        row = await session.execute(
            text(
                "SELECT urgent_stored, urgent_total, first_read_at IS NOT NULL, "
                "second_read_at IS NOT NULL FROM yt_comment_reads "
                "WHERE video_id = :video"
            ),
            {"video": video},
        )
        return tuple(row.one())


async def test_fetch_reads_one_video_and_keeps_an_urgent_reading(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = await seed_video(
        database, published=NOW - timedelta(hours=6), comments=3
    )
    fake = FakeYouTube(comment_threads={video: a_body(2, total=7)})
    faked_client(monkeypatch, fake)

    summary = await fetch_video_comments(database, video, clock=lambda: NOW)

    assert summary.line() == f"{video}: stored 2 of 7 thread(s)"
    assert await thread_ids(database) == [
        "fakethread0001",
        "fakethread0002",
    ]
    # Read before the 7-day age: both scheduled readings still run.
    assert await urgent_reading(database, video) == (2, 7, False, False)
    async with database.session() as session:
        booked = list(
            await session.execute(
                select(YtRequest.pool, YtRequest.command, YtRequest.method)
            )
        )
    assert booked == [
        (YtQuotaPool.GENERAL, YtCommand.COMMENTS, "commentThreads.list")
    ]


async def test_fetch_of_a_video_not_stored_is_refused_before_a_request(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeYouTube()
    faked_client(monkeypatch, fake)

    with pytest.raises(YtVideoLookupError):
        await fetch_video_comments(database, video_id(9), clock=lambda: NOW)

    assert fake.requests == []


async def test_fetch_removes_a_video_youtube_no_longer_returns(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = await seed_video(database)
    fake = FakeYouTube()
    fake.queued = [httpx.Response(404, json=error_body(404, "videoNotFound"))]
    faked_client(monkeypatch, fake)

    summary = await fetch_video_comments(database, video, clock=lambda: NOW)

    assert summary.removed
    async with database.session() as session:
        assert await session.get(YtRawVideo, video) is None


async def test_fetch_records_withheld_comments_as_an_empty_urgent_reading(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = await seed_video(database, published=NOW - timedelta(hours=6))
    fake = FakeYouTube()
    fake.queued = [
        httpx.Response(403, json=error_body(403, "commentsDisabled"))
    ]
    faked_client(monkeypatch, fake)

    summary = await fetch_video_comments(database, video, clock=lambda: NOW)

    assert summary.withheld == "commentsDisabled"
    assert summary.stored == 0
    assert await urgent_reading(database, video) == (0, 0, False, False)


async def test_fetch_ignores_the_comments_daily_ceiling(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The scheduled step's ceiling is not the fetch's: the pool's cap is."""
    monkeypatch.setattr(settings, "youtube_comments_daily_units", 0)
    video = await seed_video(database, published=NOW - timedelta(hours=6))
    fake = FakeYouTube(comment_threads={video: a_body(1, total=1)})
    faked_client(monkeypatch, fake)

    summary = await fetch_video_comments(database, video, clock=lambda: NOW)

    assert summary.stored == 1


async def test_fetch_stops_when_the_general_pool_is_spent(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = await seed_video(database)
    fake = FakeYouTube(comment_threads={video: a_body(1, total=1)})
    faked_client(monkeypatch, fake)
    now = datetime.now(UTC)
    async with database.session() as session:
        session.add(
            YtQuotaDay(
                day=quota_day(now),
                pool=YtQuotaPool.GENERAL,
                spent=pool_cap(YtQuotaPool.GENERAL),
            )
        )

    with pytest.raises(PoolSpentError):
        await fetch_video_comments(database, video, clock=lambda: now)

    assert fake.requests == []


async def test_fetch_stops_on_a_day_youtube_declared_over(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = await seed_video(database)
    fake = FakeYouTube()
    fake.queued = [httpx.Response(403, json=error_body(403, "quotaExceeded"))]
    faked_client(monkeypatch, fake)

    with pytest.raises(QuotaExhaustedError):
        await fetch_video_comments(database, video, clock=lambda: NOW)

    async with database.session() as session:
        assert await session.get(YtCommentRead, video) is None
