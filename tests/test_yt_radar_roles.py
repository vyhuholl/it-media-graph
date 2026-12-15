"""The radar's grants, on a database the migrations built.

The bot writes the delivery of a radar alert and a subscriber's start and
stop, and nothing else of the radar; the exporter reads the four columns
its series are worked out from. What is under test is what the revision
grants for that, read under each role.

A database of its own, for the reasons `test_alert_roles` gives. Ids are
small and patterned: no real channel, video or chat has them.
"""

import asyncio
from collections.abc import Callable, Iterator

import pytest
from conftest import as_role, run_as
from sqlalchemy import select
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db.models import YtRadarDelivery

BOT = "itgraph_bot"
METRICS = "itgraph_metrics"
VIDEO = "fakevideo72"
# A subscriber key as the bot's hash makes one: hex, and nobody's id.
KEY = "fakehash00000001"

SEED = f"""
INSERT INTO yt_raw_videos
    (video_id, payload, fetched_at, discovered_at, discovered_via)
VALUES ('{VIDEO}', '{{}}', '2026-01-01 00:00+00', '2026-01-01 00:00+00', 'count');
INSERT INTO yt_raw_video_stats (video_id, observed_at, views)
VALUES ('{VIDEO}', '2026-01-01 00:00+00', 1);
INSERT INTO yt_alerts (kind, video_id, scored_at, band, value)
VALUES ('views_spike', '{VIDEO}', '2026-01-01 00:00+00', 1, 1);
INSERT INTO yt_radar_candidates (video_id, alert_id)
SELECT '{VIDEO}', id FROM yt_alerts WHERE video_id = '{VIDEO}';
INSERT INTO yt_radar_deliveries (video_id, subscriber, passed_at)
VALUES ('{VIDEO}', '{KEY}', '2026-01-01 01:00+00');
INSERT INTO bot_subscribers (subscriber, started_at)
VALUES ('{KEY}', '2026-01-01 00:30+00');
"""


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    yield migrated_database("yt_radar_roles", SEED)


def test_the_bot_starts_and_stops_a_subscriber(migrated: URL) -> None:
    asyncio.run(
        run_as(
            migrated,
            "INSERT INTO bot_subscribers (subscriber, started_at) "
            "VALUES ('fakehash00000002', now()) "
            "ON CONFLICT (subscriber) DO UPDATE "
            "SET started_at = excluded.started_at, stopped_at = NULL",
            role=BOT,
        )
    )
    asyncio.run(
        run_as(
            migrated,
            f"UPDATE bot_subscribers SET stopped_at = now() "
            f"WHERE subscriber = '{KEY}'",
            role=BOT,
        )
    )


def test_the_bot_counts_a_failed_attempt(migrated: URL) -> None:
    asyncio.run(
        run_as(
            migrated,
            "UPDATE yt_radar_deliveries "
            "SET attempts = attempts + 1, last_error = 'invented' "
            f"WHERE video_id = '{VIDEO}'",
            role=BOT,
        )
    )


@pytest.mark.parametrize("outcome", ["direct", "closed"])
def test_the_bot_marks_a_copy(migrated: URL, outcome: str) -> None:
    asyncio.run(
        run_as(
            migrated,
            "UPDATE yt_radar_deliveries "
            "SET delivered_at = now(), outcome = "
            f"'{outcome}', message_id = 4242, comments_button_at = now() "
            f"WHERE video_id = '{VIDEO}'",
            role=BOT,
        )
    )


INSERT_COPY = (
    "INSERT INTO yt_radar_deliveries (video_id, subscriber, passed_at) "
    f"VALUES ('{VIDEO}', 'fakehash00000003', now())"
)
REWRITE_VERDICT = (
    f"UPDATE yt_radar_candidates SET verdict = 'covered' "
    f"WHERE video_id = '{VIDEO}'"
)
TOUCH_INVENTORY = (
    f"UPDATE yt_raw_videos SET payload = '{{}}' WHERE video_id = '{VIDEO}'"
)


@pytest.mark.parametrize(
    ("script", "match"),
    [
        (INSERT_COPY, "permission denied"),
        (REWRITE_VERDICT, "permission denied"),
        (
            f"DELETE FROM yt_radar_deliveries WHERE video_id = '{VIDEO}'",
            "permission denied",
        ),
        (TOUCH_INVENTORY, "permission denied"),
    ],
)
def test_the_bot_cannot_write_beyond_its_state(
    migrated: URL, script: str, match: str
) -> None:
    with pytest.raises(DBAPIError, match=match):
        asyncio.run(run_as(migrated, script, role=BOT))


def test_the_exporter_reads_the_series_columns(migrated: URL) -> None:
    async def read(session: AsyncSession) -> list[tuple[object, ...]]:
        rows = await session.execute(
            select(
                YtRadarDelivery.passed_at,
                YtRadarDelivery.attempts,
                YtRadarDelivery.delivered_at,
                YtRadarDelivery.outcome,
            ).limit(1)
        )
        return [tuple(row) for row in rows]

    assert len(asyncio.run(as_role(migrated, METRICS, read))) == 1


@pytest.mark.parametrize(
    "script",
    [
        "SELECT last_error FROM yt_radar_deliveries",
        "SELECT similarity FROM yt_radar_candidates",
        "SELECT subscriber FROM bot_subscribers",
    ],
)
def test_the_exporter_reads_no_other_column(
    migrated: URL, script: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run_as(migrated, script, role=METRICS))
