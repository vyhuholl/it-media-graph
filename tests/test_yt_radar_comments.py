"""`yt radar-comments`: the comments of a passed video, read once.

The YouTube client is faked (`FakeYouTube`); the database is the throwaway
one. What is under test is which videos are asked for, and that the reading
is booked as an urgent one.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from ytfakes import FakeYouTube, no_sleep, use_key, video_id

from itgraph.db.models import YtCommand
from itgraph.db.session import Database
from itgraph.db.yt_quota import QuotaExhaustedError, record_exhaustion
from itgraph.yt import client as yt_client
from itgraph.yt.radar import run_radar_comments

NOW = datetime.now(UTC)
OWNER = "UCfake" + "0" * 18


@pytest.fixture(autouse=True)
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    use_key(monkeypatch)


def faked_client(monkeypatch: pytest.MonkeyPatch, fake: FakeYouTube) -> None:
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


async def seed(
    database: Database,
    number: int = 1,
    *,
    verdict: str | None = "passed",
    read: bool = False,
) -> str:
    video = video_id(number)
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO yt_raw_videos (video_id, payload, fetched_at, "
                "discovered_at, discovered_via) VALUES (:video, "
                "CAST(:payload AS jsonb), :now, :now, 'count')"
            ),
            {
                "video": video,
                "payload": (
                    '{"snippet": {"channelId": "'
                    + OWNER
                    + '", "publishedAt": "'
                    + (NOW - timedelta(days=1)).isoformat()
                    + '", "title": "a fake video"}, "statistics": '
                    '{"commentCount": "3"}}'
                ),
                "now": NOW,
            },
        )
        await session.execute(
            text(
                "INSERT INTO yt_raw_video_stats (video_id, observed_at, views) "
                "VALUES (:video, :now, 1)"
            ),
            {"video": video, "now": NOW},
        )
        alert = await session.scalar(
            text(
                "INSERT INTO yt_alerts (kind, video_id, scored_at, band, value) "
                "VALUES ('views_spike', :video, :now, 1, 1) RETURNING id"
            ),
            {"video": video, "now": NOW},
        )
        await session.execute(
            text(
                "INSERT INTO yt_radar_candidates (video_id, alert_id, "
                "checked_at, verdict) VALUES (:video, :alert, :now, "
                "CAST(:verdict AS yt_radar_verdict))"
            ),
            {"video": video, "alert": alert, "now": NOW, "verdict": verdict},
        )
        if read:
            await session.execute(
                text(
                    "INSERT INTO yt_comment_reads (video_id, urgent_read_at, "
                    "urgent_stored, urgent_total) VALUES (:video, :now, 1, 3)"
                ),
                {"video": video, "now": NOW},
            )
    return video


async def stored_readings(database: Database) -> int:
    async with database.session() as session:
        return (
            await session.scalar(text("SELECT count(*) FROM yt_comment_reads"))
        ) or 0


async def test_a_passed_video_never_read_is_read_once(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = await seed(database)
    fake = FakeYouTube(comment_threads={video: a_body(2, total=7)})
    faked_client(monkeypatch, fake)

    summary = await run_radar_comments(database)

    assert summary.read == 1
    assert [call["videoId"] for call in fake.calls("commentThreads")] == [
        video
    ]
    async with database.session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT urgent_stored, urgent_total FROM yt_comment_reads"
                )
            )
        ).one()
        booked = (
            await session.execute(
                text(
                    "SELECT command::text FROM yt_requests "
                    "WHERE command = 'comments'"
                )
            )
        ).all()
    assert tuple(row) == (2, 7)
    assert booked


async def test_a_covered_video_is_not_asked_for(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(database, verdict="covered")
    fake = FakeYouTube()
    faked_client(monkeypatch, fake)

    assert (await run_radar_comments(database)).read == 0
    assert fake.calls("commentThreads") == []


async def test_a_video_read_before_it_passed_is_not_asked_for(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(database, read=True)
    fake = FakeYouTube()
    faked_client(monkeypatch, fake)

    assert (await run_radar_comments(database)).read == 0
    assert fake.calls("commentThreads") == []


async def test_a_day_youtube_declared_over_leaves_it_to_later(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = await seed(database)
    fake = FakeYouTube(comment_threads={video: a_body(1, total=1)})
    faked_client(monkeypatch, fake)
    await record_exhaustion(database, command=YtCommand.COMMENTS)

    with pytest.raises(QuotaExhaustedError):
        await run_radar_comments(database)

    assert fake.calls("commentThreads") == []
    assert await stored_readings(database) == 0

    # The next quota day, or the same one once YouTube answers again.
    async with database.session() as session:
        await session.execute(text("DELETE FROM yt_quota_exhausted"))
    assert (await run_radar_comments(database)).read == 1
    assert await stored_readings(database) == 1
