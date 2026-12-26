"""The series: what each says, on rows and on none, and how it is served."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db.mcp import McpBucket
from itgraph.db.models import (
    Alert,
    AlertKind,
    BackfillState,
    BackfillStatus,
    BaselineRun,
    Channel,
    ChannelStatus,
    CollectionCommand,
    DiscoverySource,
    FailureKind,
    FloodEvent,
    PollState,
    RawMessage,
    RejectReason,
    WeeklyList,
    YtAlert,
    YtAlertKind,
    YtAlertRoute,
    YtBaselineRun,
    YtChannel,
    YtCommand,
    YtDiscoveryPath,
    YtDiscoverySource,
    YtLookupRun,
    YtPassOutcome,
    YtQuotaBucket,
    YtQuotaDay,
    YtQuotaExhausted,
    YtQuotaPool,
    YtRadarCandidate,
    YtRadarDelivery,
    YtRadarDeliveryOutcome,
    YtRawChannel,
    YtRawVideo,
    YtRawVideoStat,
    YtRefreshRun,
    YtSubtitleRun,
    YtSubtitleRunOutcome,
    YtSummaryRun,
    YtSummaryRunOutcome,
    YtWatchPass,
    YtWeeklyList,
)
from itgraph.db.session import Database
from itgraph.metrics.series import Family, read_families, render
from itgraph.metrics.serve import CONTENT_TYPE, serve
from itgraph.yt_quota import quota_day

FAKE_CHANNEL = "UCfake" + "0" * 18

# Noon in Moscow: outside the quiet hours.
NOW = datetime(2026, 11, 6, 9, 0, tzinfo=UTC)
# Three in the morning in Moscow: inside them.
QUIET = datetime(2026, 11, 6, 3, 0, tzinfo=ZoneInfo("Europe/Moscow"))

EXPECTED = {
    "itgraph_telegram_last_poll_timestamp_seconds",
    "itgraph_telegram_oldest_overdue_seconds",
    "itgraph_telegram_failing_channels",
    "itgraph_telegram_quiet_hours",
    "itgraph_telegram_last_flood_timestamp_seconds",
    "itgraph_telegram_seeds_awaiting_history",
    "itgraph_telegram_oldest_awaiting_history_seconds",
    "itgraph_telegram_resolutions_24h",
    "itgraph_youtube_quota_spent_units",
    "itgraph_youtube_quota_cap_units",
    "itgraph_youtube_quota_exhausted",
    "itgraph_youtube_watch_passes",
    "itgraph_youtube_watch_deferred_passes",
    "itgraph_youtube_last_complete_pass_timestamp_seconds",
    "itgraph_youtube_last_complete_refresh_timestamp_seconds",
    "itgraph_youtube_oldest_payload_age_seconds",
    "itgraph_youtube_rising_lookups_timestamp_seconds",
    "itgraph_youtube_subtitles_last_run_timestamp_seconds",
    "itgraph_youtube_subtitles_halted",
    "itgraph_youtube_summaries_last_run_timestamp_seconds",
    "itgraph_youtube_summaries_halted",
    "itgraph_alerts_oldest_undelivered_seconds",
    "itgraph_alerts_failing",
    "itgraph_radar_alerts_oldest_undelivered_seconds",
    "itgraph_radar_alerts_failing",
    "itgraph_baselines_completed_timestamp_seconds",
    "itgraph_baselines_channels",
    "itgraph_youtube_weekly_list_computed_timestamp_seconds",
    "itgraph_youtube_weekly_list_delivered_timestamp_seconds",
    "itgraph_telegram_weekly_list_computed_timestamp_seconds",
    "itgraph_telegram_weekly_list_delivered_timestamp_seconds",
    "itgraph_telegram_rising_offers_computed_timestamp_seconds",
    "itgraph_telegram_rising_offers_oldest_undelivered_seconds",
    "itgraph_telegram_rising_decisions_oldest_unapplied_seconds",
    "itgraph_youtube_rising_offers_computed_timestamp_seconds",
    "itgraph_youtube_rising_offers_oldest_undelivered_seconds",
    "itgraph_youtube_rising_decisions_oldest_unapplied_seconds",
    "itgraph_mcp_active_tokens",
    "itgraph_mcp_calls_today",
    "itgraph_mcp_quota_refusals_today",
    "itgraph_mcp_busy_refusals_today",
    "itgraph_mcp_last_call_timestamp_seconds",
}


async def families(database: Database, *, now: datetime = NOW) -> list[Family]:
    async with database.session() as session:
        return await read_families(session, now=now)


def value(read: Sequence[Family], name: str, **labels: str) -> float | None:
    for family in read:
        if family.name == name:
            for sample_labels, sample in family.samples:
                if dict(sample_labels) == labels:
                    return sample
    return None


def channel(
    tg_id: int, *, status: ChannelStatus = ChannelStatus.SEED
) -> Channel:
    return Channel(
        tg_id=tg_id,
        username=f"fake_channel_{tg_id}",
        status=status,
        discovered_via=DiscoverySource.MANUAL,
    )


async def seed_telegram(session: AsyncSession) -> None:
    session.add_all([channel(1), channel(2)])
    await session.flush()
    session.add_all(
        [
            PollState(
                channel_id=1,
                due_at=NOW - timedelta(minutes=7),
                last_polled_at=NOW - timedelta(hours=2),
                consecutive_failures=0,
            ),
            PollState(
                channel_id=2,
                due_at=NOW + timedelta(minutes=30),
                last_polled_at=NOW - timedelta(hours=3),
                consecutive_failures=2,
            ),
            FloodEvent(
                occurred_at=NOW - timedelta(minutes=40),
                method="GetHistoryRequest",
                seconds=31,
                command=CollectionCommand.WATCH,
            ),
        ]
    )


async def seed_youtube(session: AsyncSession) -> None:
    session.add(
        YtChannel(
            channel_id=FAKE_CHANNEL,
            status=ChannelStatus.CANDIDATE,
            discovered_via=YtDiscoverySource.MANUAL,
        )
    )
    await session.flush()
    session.add_all(
        [
            YtRawChannel(
                channel_id=FAKE_CHANNEL,
                payload={"title": "a fake channel's title"},
                fetched_at=NOW - timedelta(days=4),
            ),
            YtRawVideo(
                video_id="fakevideo01",
                payload={"snippet": {"channelId": FAKE_CHANNEL}},
                fetched_at=NOW - timedelta(days=9),
                discovered_at=NOW - timedelta(days=9),
                discovered_via=YtDiscoveryPath.COUNT,
            ),
        ]
    )
    await session.flush()
    session.add_all(
        [
            YtRawVideoStat(
                video_id="fakevideo01",
                observed_at=NOW - timedelta(days=2),
                views=1234567,
            ),
            YtQuotaDay(day=quota_day(NOW), pool=YtQuotaPool.WATCH, spent=2190),
            YtQuotaDay(
                day=quota_day(NOW) - timedelta(days=1),
                pool=YtQuotaPool.GENERAL,
                spent=77,
            ),
            YtQuotaExhausted(
                day=quota_day(NOW),
                bucket=YtQuotaBucket.SEARCH,
                command=YtCommand.WATCH,
            ),
            # This quota day — an hour old at NOW, so all of these are
            # inside it: one that stopped on a spent pool, and three that
            # ran ahead of pace and put work off.
            YtWatchPass(
                started_at=NOW - timedelta(minutes=16),
                finished_at=NOW - timedelta(minutes=15),
                outcome=YtPassOutcome.COMPLETE,
            ),
            YtWatchPass(
                started_at=NOW - timedelta(minutes=2),
                finished_at=NOW - timedelta(minutes=1),
                outcome=YtPassOutcome.FAILED,
            ),
            YtWatchPass(
                started_at=NOW - timedelta(minutes=35),
                finished_at=NOW - timedelta(minutes=34),
                outcome=YtPassOutcome.POOL_SPENT,
            ),
            YtWatchPass(
                started_at=NOW - timedelta(minutes=55),
                finished_at=NOW - timedelta(minutes=54),
                outcome=YtPassOutcome.COMPLETE,
                deferred_checks=3,
            ),
            YtWatchPass(
                started_at=NOW - timedelta(minutes=45),
                finished_at=NOW - timedelta(minutes=44),
                outcome=YtPassOutcome.COMPLETE,
                deferred_readings=2,
            ),
            YtWatchPass(
                started_at=NOW - timedelta(minutes=50),
                finished_at=NOW - timedelta(minutes=49),
                outcome=YtPassOutcome.COMPLETE,
                deferred_checks=1,
                deferred_readings=1,
            ),
            # The quota day before: the same, and none of it this day's.
            YtWatchPass(
                started_at=NOW - timedelta(hours=26, minutes=10),
                finished_at=NOW - timedelta(hours=26, minutes=9),
                outcome=YtPassOutcome.POOL_SPENT,
            ),
            YtWatchPass(
                started_at=NOW - timedelta(hours=26),
                finished_at=NOW - timedelta(hours=26) + timedelta(minutes=1),
                outcome=YtPassOutcome.COMPLETE,
                deferred_checks=5,
            ),
            YtWatchPass(
                started_at=NOW - timedelta(hours=27),
                finished_at=NOW - timedelta(hours=27) + timedelta(minutes=1),
                outcome=YtPassOutcome.COMPLETE,
                deferred_readings=4,
            ),
        ]
    )


async def seed_alerts(session: AsyncSession) -> None:
    session.add(channel(3))
    await session.flush()
    session.add(RawMessage(channel_id=3, msg_id=10, payload={"id": 10}))
    await session.flush()
    session.add_all(
        [
            Alert(
                kind=AlertKind.VIEWS_SPIKE,
                channel_id=3,
                msg_id=10,
                band=1,
                value=4.2,
                raised_at=NOW - timedelta(hours=5),
            ),
            Alert(
                kind=AlertKind.FORWARD_SPIKE,
                channel_id=3,
                msg_id=10,
                band=1,
                value=4.2,
                raised_at=NOW - timedelta(hours=1),
                attempts=3,
            ),
            Alert(
                kind=AlertKind.REACTION_SPIKE,
                channel_id=3,
                msg_id=10,
                band=1,
                value=4.2,
                raised_at=NOW - timedelta(days=20),
                delivered_at=NOW - timedelta(days=20),
            ),
        ]
    )


async def test_every_series_is_declared_on_an_empty_database(
    database: Database,
) -> None:
    read = await families(database)

    assert {family.name for family in read} == EXPECTED
    assert value(read, "itgraph_telegram_last_poll_timestamp_seconds") == 0
    assert value(read, "itgraph_telegram_oldest_overdue_seconds") == 0
    assert value(read, "itgraph_telegram_failing_channels") == 0
    assert value(read, "itgraph_telegram_last_flood_timestamp_seconds") == 0
    assert value(read, "itgraph_telegram_seeds_awaiting_history") == 0
    assert value(read, "itgraph_telegram_oldest_awaiting_history_seconds") == 0
    for command in ("resolve", "add", "watch"):
        assert (
            value(read, "itgraph_telegram_resolutions_24h", command=command)
            == 0
        )
    for name in (
        "itgraph_telegram_rising_offers_computed_timestamp_seconds",
        "itgraph_telegram_rising_offers_oldest_undelivered_seconds",
        "itgraph_telegram_rising_decisions_oldest_unapplied_seconds",
        "itgraph_youtube_rising_offers_computed_timestamp_seconds",
        "itgraph_youtube_rising_offers_oldest_undelivered_seconds",
        "itgraph_youtube_rising_decisions_oldest_unapplied_seconds",
    ):
        assert value(read, name) == 0, name
    for platform in ("telegram", "youtube"):
        assert (
            value(
                read,
                "itgraph_alerts_oldest_undelivered_seconds",
                platform=platform,
            )
            == 0
        )
        assert value(read, "itgraph_alerts_failing", platform=platform) == 0
    assert (
        value(read, "itgraph_youtube_last_complete_pass_timestamp_seconds")
        == 0
    )


async def test_a_collector_that_stopped_is_measured(
    database: Database,
) -> None:
    async with database.session() as session:
        await seed_telegram(session)

    read = await families(database)

    assert (
        value(read, "itgraph_telegram_last_poll_timestamp_seconds")
        == (NOW - timedelta(hours=2)).timestamp()
    )
    assert value(read, "itgraph_telegram_oldest_overdue_seconds") == 420
    assert value(read, "itgraph_telegram_failing_channels") == 1
    assert (
        value(read, "itgraph_telegram_last_flood_timestamp_seconds")
        == (NOW - timedelta(minutes=40)).timestamp()
    )


async def test_quiet_hours_are_said(database: Database) -> None:
    assert value(await families(database), "itgraph_telegram_quiet_hours") == 0
    assert (
        value(
            await families(database, now=QUIET), "itgraph_telegram_quiet_hours"
        )
        == 1
    )


async def test_the_quota_day_alone_is_read(database: Database) -> None:
    async with database.session() as session:
        await seed_youtube(session)

    read = await families(database)

    spent = "itgraph_youtube_quota_spent_units"
    assert value(read, spent, pool="watch") == 2190
    # Yesterday's 77 does not count.
    assert value(read, spent, pool="general") == 0
    assert value(read, spent, pool="search") == 0
    assert value(read, "itgraph_youtube_quota_cap_units", pool="watch") == 4000
    assert value(read, "itgraph_youtube_quota_exhausted", bucket="search") == 1
    assert value(read, "itgraph_youtube_quota_exhausted", bucket="main") == 0


async def test_the_quota_days_passes_by_outcome(database: Database) -> None:
    async with database.session() as session:
        await seed_youtube(session)

    read = await families(database)

    passes = "itgraph_youtube_watch_passes"
    assert value(read, passes, outcome="complete") == 4
    assert value(read, passes, outcome="pool_spent") == 1
    assert value(read, passes, outcome="failed") == 1
    assert value(read, passes, outcome="exhausted") == 0


async def test_the_passes_that_put_work_off(database: Database) -> None:
    async with database.session() as session:
        await seed_youtube(session)

    read = await families(database)

    # Yesterday's two do not count.
    assert value(read, "itgraph_youtube_watch_deferred_passes") == 3


async def test_only_a_complete_pass_counts(database: Database) -> None:
    async with database.session() as session:
        await seed_youtube(session)

    read = await families(database)

    assert (
        value(read, "itgraph_youtube_last_complete_pass_timestamp_seconds")
        == (NOW - timedelta(minutes=15)).timestamp()
    )


async def test_a_refresh_that_stopped_for_quota_is_not_complete(
    database: Database,
) -> None:
    """Yesterday's complete run is the newest complete one; today's
    stopped for quota."""
    yesterday = NOW - timedelta(days=1)
    async with database.session() as session:
        session.add_all(
            [
                YtRefreshRun(
                    started_at=yesterday,
                    finished_at=yesterday + timedelta(minutes=9),
                    outcome=YtPassOutcome.COMPLETE,
                    late_due=400,
                    late_read=400,
                ),
                YtRefreshRun(
                    started_at=NOW - timedelta(hours=1),
                    finished_at=NOW - timedelta(minutes=50),
                    outcome=YtPassOutcome.EXHAUSTED,
                    late_due=400,
                    late_read=100,
                    error="quotaExceeded",
                ),
            ]
        )

    read = await families(database)

    assert (
        value(read, "itgraph_youtube_last_complete_refresh_timestamp_seconds")
        == (yesterday + timedelta(minutes=9)).timestamp()
    )


async def test_no_refresh_yet_reads_as_zero(database: Database) -> None:
    read = await families(database)

    assert (
        value(read, "itgraph_youtube_last_complete_refresh_timestamp_seconds")
        == 0
    )


async def test_the_lookups_of_the_day(database: Database) -> None:
    """The lookup pass ended at six: the moment the shared monitoring
    alerts on."""
    five = NOW.replace(hour=5, minute=0, second=0, microsecond=0)
    six = NOW.replace(hour=6, minute=0, second=0, microsecond=0)
    async with database.session() as session:
        session.add(
            YtLookupRun(
                started_at=five,
                finished_at=six,
                outcome=YtPassOutcome.COMPLETE,
            )
        )

    read = await families(database)

    assert (
        value(read, "itgraph_youtube_rising_lookups_timestamp_seconds")
        == six.timestamp()
    )


async def test_no_lookups_read_as_zero(database: Database) -> None:
    read = await families(database)

    assert value(read, "itgraph_youtube_rising_lookups_timestamp_seconds") == 0


async def test_the_oldest_channel_payload_s_age(database: Database) -> None:
    """Channels only: an old video, lookup or search run is old by design."""
    name = "itgraph_youtube_oldest_payload_age_seconds"
    assert value(await families(database), name, kind="channel") is None

    async with database.session() as session:
        await seed_youtube(session)

    read = await families(database)
    assert (
        value(read, name, kind="channel") == timedelta(days=4).total_seconds()
    )
    assert value(read, name, kind="video") is None
    assert value(read, name, kind="reading") is None


async def test_alerts(database: Database) -> None:
    async with database.session() as session:
        await seed_alerts(session)

    read = await families(database)

    oldest = "itgraph_alerts_oldest_undelivered_seconds"
    assert value(read, oldest, platform="telegram") == 18000
    assert value(read, "itgraph_alerts_failing", platform="telegram") == 1
    assert value(read, oldest, platform="youtube") == 0


async def test_youtube_alerts_per_platform(database: Database) -> None:
    """A held YouTube alert is waiting; an excluded one is not."""
    from yt_alert_seed import seed_alert, seed_channel

    from itgraph.db.models import YtAlert, YtAlertDelivery, YtLang

    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        held = await seed_alert(
            session,
            channel_id=channel,
            video=1,
            now=NOW,
            raised_at=NOW - timedelta(hours=2),
        )
        excluded = await seed_alert(
            session,
            channel_id=channel,
            video=2,
            now=NOW,
            raised_at=NOW - timedelta(hours=9),
        )
        await session.execute(
            YtAlert.__table__.update()
            .where(YtAlert.id == held)
            .values(held_at=NOW, attempts=3)
        )
        await session.execute(
            YtAlert.__table__.update()
            .where(YtAlert.id == excluded)
            .values(delivered_at=NOW, delivery=YtAlertDelivery.EXCLUDED)
        )

    read = await families(database)

    oldest = "itgraph_alerts_oldest_undelivered_seconds"
    assert value(read, oldest, platform="youtube") == 7200
    assert value(read, "itgraph_alerts_failing", platform="youtube") == 1
    assert value(read, oldest, platform="telegram") == 0


async def test_radar_alerts(database: Database) -> None:
    """A passed copy waits, one past the attempts fails, a closed one is neither."""
    from itgraph.config import settings

    async with database.session() as session:
        session.add(
            YtRawVideo(
                video_id="fakevid0101",
                payload={},
                fetched_at=NOW,
                discovered_at=NOW,
                discovered_via=YtDiscoveryPath.FIRST,
                due_at=None,
            )
        )
        await session.flush()
        session.add(
            YtRawVideoStat(video_id="fakevid0101", observed_at=NOW, views=1)
        )
        await session.flush()
        alert = YtAlert(
            kind=YtAlertKind.VIEWS_SPIKE,
            video_id="fakevid0101",
            scored_at=NOW,
            band=1,
            value=1,
            raised_at=NOW,
        )
        session.add(alert)
        await session.flush()
        session.add(
            YtRadarCandidate(video_id="fakevid0101", alert_id=alert.id)
        )
        await session.flush()
        session.add_all(
            [
                YtRadarDelivery(
                    video_id="fakevid0101",
                    subscriber="fakehash00000001",
                    passed_at=NOW - timedelta(hours=1),
                ),
                YtRadarDelivery(
                    video_id="fakevid0101",
                    subscriber="fakehash00000002",
                    passed_at=NOW - timedelta(hours=1),
                    attempts=settings.alert_failure_report_after,
                ),
                YtRadarDelivery(
                    video_id="fakevid0101",
                    subscriber="fakehash00000003",
                    passed_at=NOW - timedelta(hours=1),
                    delivered_at=NOW,
                    outcome=YtRadarDeliveryOutcome.CLOSED,
                ),
            ]
        )

    read = await families(database)

    assert (
        value(read, "itgraph_radar_alerts_oldest_undelivered_seconds") == 3600
    )
    assert value(read, "itgraph_radar_alerts_failing") == 1


async def test_a_scrape_changes_nothing(database: Database) -> None:
    async with database.session() as session:
        await seed_telegram(session)
        await seed_youtube(session)
        await seed_alerts(session)

    async def snapshot() -> tuple[Any, ...]:
        async with database.session() as session:
            return (
                await session.scalar(
                    text(
                        "SELECT sum(n_tup_upd + n_tup_del + n_tup_ins) "
                        "FROM pg_stat_xact_user_tables"
                    )
                ),
                (await session.execute(select(PollState.due_at))).all(),
                (await session.execute(select(Alert.attempts))).all(),
            )

    before = await snapshot()
    await families(database)
    assert await snapshot() == before


async def test_no_series_reads_the_big_tables_and_no_label_comes_from_data(
    database: Database,
) -> None:
    async with database.session() as session:
        await seed_telegram(session)
        await seed_youtube(session)
        await seed_alerts(session)

    statements: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        statements.append(statement)

    sync_engine = database.engine.sync_engine
    event.listen(sync_engine, "before_cursor_execute", record)
    try:
        read = await families(database)
    finally:
        event.remove(sync_engine, "before_cursor_execute", record)

    assert statements
    for statement in statements:
        assert "raw_messages" not in statement
        assert "message_metrics" not in statement
        assert "payload" not in statement

    allowed = (
        {"watch", "general", "search", "main", "resolve", "add"}
        | {
            "channel",
            "video",
            "reading",
            "lookup",
            "featured",
            "telegram",
            "youtube",
            "in_scope",
            "with_baseline",
        }
        | {route.value for route in YtAlertRoute}
        | {outcome.value for outcome in YtSubtitleRunOutcome}
        | {outcome.value for outcome in YtSummaryRunOutcome}
        | {outcome.value for outcome in YtPassOutcome}
        | {bucket.value for bucket in McpBucket}
    )
    body = render(read)
    for family in read:
        for labels, _ in family.samples:
            assert set(labels.values()) <= allowed
    assert "fake" not in body
    assert "1234567" not in body


def test_the_text_format() -> None:
    body = render(
        [
            Family("itgraph_a", "A thing.", [({}, 1.5)]),
            Family("itgraph_b", "B thing.", [({"pool": "watch"}, 2.0)]),
            Family("itgraph_c", "C thing.", []),
        ]
    )

    assert body == (
        "# HELP itgraph_a A thing.\n"
        "# TYPE itgraph_a gauge\n"
        "itgraph_a 1.5\n"
        "# HELP itgraph_b B thing.\n"
        "# TYPE itgraph_b gauge\n"
        'itgraph_b{pool="watch"} 2.0\n'
        "# HELP itgraph_c C thing.\n"
        "# TYPE itgraph_c gauge\n"
    )


@asynccontextmanager
async def listening(database: Database) -> AsyncIterator[int]:
    stop = asyncio.Event()
    bound: asyncio.Future[int] = asyncio.get_running_loop().create_future()
    task = asyncio.create_task(
        serve(database, stop=stop, host="127.0.0.1", port=0, bound=bound)
    )
    try:
        yield await bound
    finally:
        stop.set()
        await task


async def ask(port: int, request: bytes) -> tuple[str, str, str]:
    """The status line, the headers and the body of one response."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(request)
    await writer.drain()
    raw = (await reader.read()).decode()
    writer.close()
    head, _, body = raw.partition("\r\n\r\n")
    status, _, headers = head.partition("\r\n")
    return status, headers, body


def get(path: str, method: str = "GET") -> bytes:
    return f"{method} {path} HTTP/1.1\r\nHost: x\r\n\r\n".encode()


async def test_a_scrape_is_served(database: Database) -> None:
    async with listening(database) as port:
        status, headers, body = await ask(port, get("/metrics"))

    assert status == "HTTP/1.1 200 OK"
    assert f"Content-Type: {CONTENT_TYPE}" in headers
    for name in EXPECTED:
        assert f"# TYPE {name} gauge" in body


@pytest.mark.parametrize(
    ("request_bytes", "expected"),
    [
        (get("/"), "404"),
        (get("/metrics/"), "404"),
        (get("/metrics", "POST"), "405"),
        (get("/metrics", "HEAD"), "405"),
        (b"nonsense\r\n\r\n", "400"),
    ],
)
async def test_anything_else_makes_no_query(
    database: Database, request_bytes: bytes, expected: str
) -> None:
    statements: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        statements.append(statement)

    sync_engine = database.engine.sync_engine
    event.listen(sync_engine, "before_cursor_execute", record)
    try:
        async with listening(database) as port:
            status, _, _ = await ask(port, request_bytes)
    finally:
        event.remove(sync_engine, "before_cursor_execute", record)

    assert status.split()[1] == expected
    assert statements == []


async def test_a_database_that_refuses_is_a_503_and_the_process_lives() -> (
    None
):
    # Port 1 refuses at once, and no password is ever offered to anything.
    unreachable = Database(
        "postgresql+asyncpg://nobody:test-password@127.0.0.1:1/nothing_test"
    )
    try:
        async with listening(unreachable) as port:
            first, _, _ = await ask(port, get("/metrics"))
            second, _, _ = await ask(port, get("/metrics"))
    finally:
        await unreachable.dispose()

    assert first.split()[1] == "503"
    assert second.split()[1] == "503"


# --- baseline runs ---------------------------------------------------


def _yt_run(
    *, completed_at: datetime | None, in_scope: int, scored: int
) -> YtBaselineRun:
    return YtBaselineRun(
        completed_at=completed_at,
        window_days=28,
        mature_days=29,
        mature_max_days=120,
        min_channel_videos=10,
        recent_videos=20,
        recent_min_videos=10,
        recent_max_days=180,
        min_band_samples=20,
        min_band_spread_posts=100,
        channels_in_scope=in_scope,
        channels_with_baseline=scored,
        channels_on_fallback=0,
    )


async def test_baselines_that_stopped_being_refreshed(
    database: Database,
) -> None:

    stale = NOW - timedelta(days=3)
    fresh_run = NOW - timedelta(hours=4)
    async with database.session() as session:
        session.add(_yt_run(completed_at=stale, in_scope=669, scored=410))
        session.add(
            BaselineRun(
                completed_at=fresh_run,
                mature_days=28,
                min_channel_posts=20,
                min_band_samples=20,
                channels_in_scope=550,
                channels_with_baseline=470,
            )
        )

    read = await families(database)

    name = "itgraph_baselines_completed_timestamp_seconds"
    assert value(read, name, platform="youtube") == stale.timestamp()
    assert value(read, name, platform="telegram") == fresh_run.timestamp()
    channels = "itgraph_baselines_channels"
    assert value(read, channels, platform="youtube", state="in_scope") == 669
    assert (
        value(read, channels, platform="youtube", state="with_baseline") == 410
    )


async def test_a_run_in_progress_is_not_the_newest(database: Database) -> None:
    done = NOW - timedelta(hours=20)
    async with database.session() as session:
        session.add(_yt_run(completed_at=done, in_scope=669, scored=400))
        session.add(_yt_run(completed_at=None, in_scope=700, scored=0))

    read = await families(database)

    assert (
        value(
            read,
            "itgraph_baselines_completed_timestamp_seconds",
            platform="youtube",
        )
        == done.timestamp()
    )
    assert (
        value(
            read,
            "itgraph_baselines_channels",
            platform="youtube",
            state="in_scope",
        )
        == 669
    )


async def test_no_baseline_run_reads_as_zero(database: Database) -> None:
    read = await families(database)

    for platform in ("telegram", "youtube"):
        assert (
            value(
                read,
                "itgraph_baselines_completed_timestamp_seconds",
                platform=platform,
            )
            == 0
        )


def _weekly_list(
    week: date,
    route: YtAlertRoute,
    *,
    computed: datetime,
    delivered: datetime | None,
) -> YtWeeklyList:
    return YtWeeklyList(
        week_start=week,
        route=route,
        computed_at=computed,
        threshold=2.0,
        size=10,
        comments_min=10,
        videos_scored=0,
        channels_above=0,
        delivered_at=delivered,
    )


async def test_a_list_computed_and_not_sent(database: Database) -> None:
    last_week = NOW - timedelta(days=7)
    async with database.session() as session:
        session.add(
            _weekly_list(
                date(2026, 10, 26),
                YtAlertRoute.RU,
                computed=last_week,
                delivered=last_week + timedelta(minutes=1),
            )
        )
        session.add(
            _weekly_list(
                date(2026, 11, 2),
                YtAlertRoute.RU,
                computed=NOW,
                delivered=None,
            )
        )

    read = await families(database)

    computed = "itgraph_youtube_weekly_list_computed_timestamp_seconds"
    delivered = "itgraph_youtube_weekly_list_delivered_timestamp_seconds"
    assert value(read, computed, route="ru") == NOW.timestamp()
    assert (
        value(read, delivered, route="ru")
        == (last_week + timedelta(minutes=1)).timestamp()
    )
    assert value(read, computed, route="en") == 0
    assert value(read, delivered, route="en") == 0


async def test_no_list_reads_as_zero(database: Database) -> None:
    read = await families(database)

    for name in (
        "itgraph_youtube_weekly_list_computed_timestamp_seconds",
        "itgraph_youtube_weekly_list_delivered_timestamp_seconds",
    ):
        for route in ("en", "ru"):
            assert value(read, name, route=route) == 0


def _telegram_list(
    week: date, *, computed: datetime, delivered: datetime | None
) -> WeeklyList:
    return WeeklyList(
        week_start=week,
        computed_at=computed,
        threshold=3.7,
        size=10,
        comments_min=10,
        posts_scored=0,
        channels_above=0,
        delivered_at=delivered,
    )


async def test_telegram_s_list_computed_and_not_sent(
    database: Database,
) -> None:
    last_week = NOW - timedelta(days=7)
    async with database.session() as session:
        session.add(
            _telegram_list(
                date(2026, 10, 26),
                computed=last_week,
                delivered=last_week + timedelta(minutes=1),
            )
        )
        session.add(
            _telegram_list(date(2026, 11, 2), computed=NOW, delivered=None)
        )

    read = await families(database)

    assert (
        value(read, "itgraph_telegram_weekly_list_computed_timestamp_seconds")
        == NOW.timestamp()
    )
    assert (
        value(read, "itgraph_telegram_weekly_list_delivered_timestamp_seconds")
        == (last_week + timedelta(minutes=1)).timestamp()
    )


async def test_no_telegram_list_reads_as_zero(database: Database) -> None:
    read = await families(database)

    for name in (
        "itgraph_telegram_weekly_list_computed_timestamp_seconds",
        "itgraph_telegram_weekly_list_delivered_timestamp_seconds",
    ):
        assert value(read, name) == 0


# --- seeds awaiting their walk -----------------------------------------


def marked(
    tg_id: int,
    hours_ago: float,
    *,
    status: ChannelStatus = ChannelStatus.SEED,
    is_chat: bool = False,
) -> Channel:
    seed = channel(tg_id, status=status)
    seed.is_chat = is_chat
    seed.reviewed_at = NOW - timedelta(hours=hours_ago)
    if status is ChannelStatus.REJECTED:
        seed.reject_reason = RejectReason.NOT_IT
    return seed


async def test_seeds_awaiting_their_walk(database: Database) -> None:
    async with database.session() as session:
        session.add_all([marked(1, 3), marked(2, 1), marked(3, 5)])
        await session.flush()
        session.add(
            BackfillState(
                channel_id=3,
                status=BackfillStatus.COMPLETE,
                cutoff_at=NOW - timedelta(days=400),
            )
        )

    read = await families(database)

    assert value(read, "itgraph_telegram_seeds_awaiting_history") == 2
    assert (
        value(read, "itgraph_telegram_oldest_awaiting_history_seconds")
        == 3 * 3600
    )


async def test_what_is_out_of_scope_does_not_wait(database: Database) -> None:
    async with database.session() as session:
        session.add_all(
            [
                marked(1, 3, status=ChannelStatus.REJECTED),
                marked(2, 3, is_chat=True),
                marked(3, 3),
            ]
        )
        await session.flush()
        session.add(
            BackfillState(
                channel_id=3,
                status=BackfillStatus.FAILED,
                failure_kind=FailureKind.PERMANENT,
            )
        )

    read = await families(database)

    assert value(read, "itgraph_telegram_seeds_awaiting_history") == 0
    assert value(read, "itgraph_telegram_oldest_awaiting_history_seconds") == 0


async def test_resolutions_by_command(database: Database) -> None:
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO tg_resolutions "
                "(requested_at, command, kind, outcome) VALUES "
                "(:hour, 'resolve', 'username', 'channel'), "
                "(:hour, 'resolve', 'username', 'not_channel'), "
                "(:hour, 'resolve', 'id', 'failed'), "
                "(:hour, 'watch', 'username', 'channel'), "
                "(:hour, 'watch', 'id', 'channel'), "
                "(:older, 'add', 'username', 'channel')"
            ),
            {
                "hour": NOW - timedelta(hours=1),
                "older": NOW - timedelta(hours=36),
            },
        )
        await session.commit()

    read = await families(database)

    name = "itgraph_telegram_resolutions_24h"
    assert value(read, name, command="resolve") == 3
    assert value(read, name, command="watch") == 2
    assert value(read, name, command="add") == 0


async def test_the_rising_selection_and_its_decisions(
    database: Database,
) -> None:
    today = NOW.replace(hour=8)  # 11:00 in Moscow
    yesterday = today - timedelta(days=1)
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO tg_channels (tg_id, username, discovered_via) "
                "VALUES (2000000001, 'fake_one', 'forward'), "
                "(2000000002, 'fake_two', 'forward')"
            )
        )
        await session.execute(
            text(
                "INSERT INTO tg_rising_offer_days (day, computed_at, size) "
                "VALUES (:yesterday_day, :yesterday, 5), "
                "(:today_day, :today, 5)"
            ),
            {
                "yesterday_day": yesterday.date(),
                "yesterday": yesterday,
                "today_day": today.date(),
                "today": today,
            },
        )
        await session.execute(
            text(
                "INSERT INTO tg_rising_offers (day, channel_id, rank, "
                "families, families_before, offered_at, delivered_at, "
                "decision, decided_at) VALUES "
                "(:day, 2000000001, 1, 2, 0, :offered, NULL, NULL, NULL), "
                "(:day, 2000000002, 2, 2, 0, :offered, :offered, 'maybe', "
                ":decided)"
            ),
            {
                "day": yesterday.date(),
                "offered": yesterday,
                "decided": NOW - timedelta(hours=1),
            },
        )
        await session.commit()

    read = await families(database)

    assert (
        value(
            read, "itgraph_telegram_rising_offers_computed_timestamp_seconds"
        )
        == today.timestamp()
    )
    assert (
        value(
            read, "itgraph_telegram_rising_offers_oldest_undelivered_seconds"
        )
        == (NOW - yesterday).total_seconds()
    )
    assert (
        value(
            read, "itgraph_telegram_rising_decisions_oldest_unapplied_seconds"
        )
        == 3600
    )


async def test_youtube_s_rising_selection_and_its_decisions(
    database: Database,
) -> None:
    """YouTube's three: the newest day computed, the oldest offer
    waiting to be sent, the oldest decision waiting to be applied —
    from the moments alone, as the exporter's role reads them."""
    today = NOW.replace(hour=8)  # 11:00 in Moscow
    yesterday = today - timedelta(days=1)
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO yt_channels (channel_id, discovered_via) VALUES "
                "('UCfakeRisingMetric000001', 'telegram'), "
                "('UCfakeRisingMetric000002', 'telegram')"
            )
        )
        await session.execute(
            text(
                "INSERT INTO yt_rising_offer_days "
                "(day, computed_at, size_links) VALUES "
                "(:yesterday_day, :yesterday, 3), (:today_day, :today, 3)"
            ),
            {
                "yesterday_day": yesterday.date(),
                "yesterday": yesterday,
                "today_day": today.date(),
                "today": today,
            },
        )
        await session.execute(
            text(
                "INSERT INTO yt_rising_offers (day, channel_id, "
                "discovered_via, topic, offered_at, delivered_at, "
                "decision, decided_at) VALUES "
                "(:day, 'UCfakeRisingMetric000001', 'telegram', 'en', "
                ":offered, NULL, NULL, NULL), "
                "(:day, 'UCfakeRisingMetric000002', 'telegram', 'en', "
                ":offered, :offered, 'maybe', :decided)"
            ),
            {
                "day": yesterday.date(),
                "offered": yesterday,
                "decided": NOW - timedelta(hours=1),
            },
        )
        await session.commit()

    read = await families(database)

    assert (
        value(read, "itgraph_youtube_rising_offers_computed_timestamp_seconds")
        == today.timestamp()
    )
    assert (
        value(read, "itgraph_youtube_rising_offers_oldest_undelivered_seconds")
        == (NOW - yesterday).total_seconds()
    )
    assert (
        value(
            read,
            "itgraph_youtube_rising_decisions_oldest_unapplied_seconds",
        )
        == 3600
    )


# --- the subtitles pass ------------------------------------------------------


def _run(
    outcome: YtSubtitleRunOutcome, ended: datetime, **columns: Any
) -> YtSubtitleRun:
    return YtSubtitleRun(
        started_at=ended - timedelta(minutes=5),
        finished_at=ended,
        outcome=outcome,
        **columns,
    )


async def test_subtitles_runs_by_outcome(database: Database) -> None:
    """The newest of each outcome, and 0 for an outcome no run had."""
    morning = NOW - timedelta(hours=5)
    noon = NOW - timedelta(hours=2)
    async with database.session() as session:
        session.add(_run(YtSubtitleRunOutcome.COMPLETE, morning))
        session.add(
            _run(YtSubtitleRunOutcome.COMPLETE, noon - timedelta(hours=1))
        )
        session.add(_run(YtSubtitleRunOutcome.FAILED, noon))

    read = await families(database)
    name = "itgraph_youtube_subtitles_last_run_timestamp_seconds"

    assert (
        value(read, name, outcome="complete")
        == (noon - timedelta(hours=1)).timestamp()
    )
    assert value(read, name, outcome="failed") == noon.timestamp()
    assert value(read, name, outcome="halted") == 0
    assert value(read, "itgraph_youtube_subtitles_halted") == 0


async def test_subtitles_halted_until_resumed(database: Database) -> None:
    name = "itgraph_youtube_subtitles_last_run_timestamp_seconds"
    an_hour_ago = NOW - timedelta(hours=1)

    async with database.session() as session:
        session.add(_run(YtSubtitleRunOutcome.HALTED, an_hour_ago))
    read = await families(database)
    assert value(read, name, outcome="halted") == an_hour_ago.timestamp()
    assert value(read, "itgraph_youtube_subtitles_halted") == 1

    # Resumed, and nothing run since: the halt is over.
    async with database.session() as session:
        run = (await session.scalars(select(YtSubtitleRun))).one()
        run.resumed_at = NOW
    read = await families(database)
    assert value(read, "itgraph_youtube_subtitles_halted") == 0


async def test_a_complete_run_after_a_halt_ends_the_halt_series(
    database: Database,
) -> None:
    async with database.session() as session:
        session.add(
            _run(
                YtSubtitleRunOutcome.HALTED,
                NOW - timedelta(hours=2),
                resumed_at=NOW - timedelta(hours=1),
            )
        )
        session.add(_run(YtSubtitleRunOutcome.COMPLETE, NOW))

    read = await families(database)

    assert value(read, "itgraph_youtube_subtitles_halted") == 0


async def test_no_subtitles_run_reads_as_zero(database: Database) -> None:
    read = await families(database)
    name = "itgraph_youtube_subtitles_last_run_timestamp_seconds"

    assert sorted(
        (family.name, labels["outcome"], sample)
        for family in read
        if family.name == name
        for labels, sample in family.samples
    ) == [(name, outcome.value, 0) for outcome in sorted(YtSubtitleRunOutcome)]
    assert value(read, "itgraph_youtube_subtitles_halted") == 0


# --- the summaries pass ------------------------------------------------------


def _summary_run(
    outcome: YtSummaryRunOutcome, ended: datetime, **columns: Any
) -> YtSummaryRun:
    return YtSummaryRun(
        started_at=ended - timedelta(minutes=5),
        finished_at=ended,
        outcome=outcome,
        **columns,
    )


async def test_summaries_runs_by_outcome(database: Database) -> None:
    """The newest of each outcome, and 0 for an outcome no run had."""
    morning = NOW - timedelta(hours=5)
    noon = NOW - timedelta(hours=2)
    async with database.session() as session:
        session.add(_summary_run(YtSummaryRunOutcome.COMPLETE, morning))
        session.add(_summary_run(YtSummaryRunOutcome.RATE_LIMITED, noon))

    read = await families(database)
    name = "itgraph_youtube_summaries_last_run_timestamp_seconds"

    assert value(read, name, outcome="complete") == morning.timestamp()
    assert value(read, name, outcome="rate_limited") == noon.timestamp()
    assert value(read, name, outcome="halted") == 0
    assert value(read, name, outcome="failed") == 0
    # A pass waiting on the provider's cap is not one that stopped.
    assert value(read, "itgraph_youtube_summaries_halted") == 0


async def test_summaries_halted_until_resumed(database: Database) -> None:
    name = "itgraph_youtube_summaries_last_run_timestamp_seconds"
    an_hour_ago = NOW - timedelta(hours=1)

    async with database.session() as session:
        session.add(_summary_run(YtSummaryRunOutcome.HALTED, an_hour_ago))
    read = await families(database)
    assert value(read, name, outcome="halted") == an_hour_ago.timestamp()
    assert value(read, "itgraph_youtube_summaries_halted") == 1

    # Resumed, and nothing run since: the halt is over.
    async with database.session() as session:
        run = (await session.scalars(select(YtSummaryRun))).one()
        run.resumed_at = NOW
    read = await families(database)
    assert value(read, "itgraph_youtube_summaries_halted") == 0


async def test_no_summaries_run_reads_as_zero(database: Database) -> None:
    read = await families(database)
    name = "itgraph_youtube_summaries_last_run_timestamp_seconds"

    assert sorted(
        (family.name, labels["outcome"], sample)
        for family in read
        if family.name == name
        for labels, sample in family.samples
    ) == [(name, outcome.value, 0) for outcome in sorted(YtSummaryRunOutcome)]
    assert value(read, "itgraph_youtube_summaries_halted") == 0
