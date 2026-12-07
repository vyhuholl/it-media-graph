"""The revision behind a summary written into a sent alert, on a database
the migrations built.

The bot writes a video's summary into the message that carried an alert
about it once one is stored, and records on the alert when it did. What
is under test here is what the revision grants for that: under its role
the bot finds the alerts due a summary — which reads when each summary
was stored — writes that one column of a YouTube alert and no other
beside it, and the reader selects the column.

A database of its own, for the reasons `test_alert_roles` gives. Ids are
small and patterned: no real channel or video has them.
"""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime

import pytest
from conftest import alembic, run_as, scalar_at
from sqlalchemy import select, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from itgraph.db.models import YtAlert, YtAlertRoute
from itgraph.db.yt_alerts import mark_summary_added, summaries_due

BOT = "itgraph_bot"
READER = "itgraph_reader"
# The head before the mark: one step down takes the column.
BEFORE = "c2c9dd443363"
VIDEO = "fakevideo70"
# The moment a test writes, as the bot would record one.
AT = datetime(2026, 12, 7, 19, 0, tzinfo=UTC)

# The alert was sent on the 20th; the video's track and a summary of it
# were stored the day after, so the alert is due to have it written in.
SEED = f"""
INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via)
VALUES ('UCfakeSummary00000000000', 'seed', 'personal', 'en', 'manual');
INSERT INTO yt_raw_videos
    (video_id, payload, fetched_at, discovered_at, discovered_via)
VALUES ('{VIDEO}',
        '{{"snippet": {{"channelId": "UCfakeSummary00000000000",
                      "publishedAt": "2026-11-20T12:00:00Z"}},
          "contentDetails": {{"duration": "PT10M0S"}}}}',
        '2026-11-20 12:00+00', '2026-11-20 12:00+00', 'count');
INSERT INTO yt_raw_video_stats (video_id, observed_at, views)
VALUES ('{VIDEO}', '2026-11-20 12:00+00', 100);
INSERT INTO yt_alerts (kind, video_id, scored_at, band, value, delivered_at,
                       delivery, route, message_id)
VALUES ('views_spike', '{VIDEO}', '2026-11-20 12:00+00', 1, 4.2,
        '2026-11-20 14:00+00', 'direct', 'en', 7001);
INSERT INTO yt_raw_subtitles (video_id, lang, language, kind, lines, fetched_at)
VALUES ('{VIDEO}', 'en', 'en', 'asr',
        '[{{"start": 0, "duration": 1000, "text": "an invented line"}}]',
        '2026-11-21 12:00+00');
INSERT INTO yt_video_summaries (video_id, lang, track_read_at, summarizer_key,
                                text, input_tokens, output_tokens, summarized_at)
VALUES ('{VIDEO}', 'en', '2026-11-21 12:00+00', 'fake-summarizer',
        'An invented summary.', 1, 1, '2026-11-21 12:00+00');
"""

# Columns the list has never named: what an alert is about and how far it
# went. (`held_at`, `delivered_at`, `delivery`, `route`, `attempts` and
# `last_error` were the bot's before this revision.)
OUTSIDE = ("value", "band")


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    yield migrated_database("alert_summary_added", SEED)


async def _as_bot[T](
    url: URL, read: Callable[[AsyncSession], Awaitable[T]]
) -> T:
    """What ``read`` returns under the bot's role, by the queue's own
    statements.

    Inside a transaction that is then rolled back: a test leaves the rows
    as they were seeded.
    """
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            await connection.execute(text(f"SET LOCAL ROLE {BOT}"))
            try:
                async with AsyncSession(connection) as session:
                    return await read(session)
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def _due(session: AsyncSession) -> list[str]:
    return [
        due.video_id
        for due in await summaries_due(session, YtAlertRoute.EN, limit=10)
    ]


async def _mark(session: AsyncSession) -> datetime | None:
    alert_id = await session.scalar(
        select(YtAlert.id).where(YtAlert.video_id == VIDEO)
    )
    assert alert_id is not None
    await mark_summary_added(session, alert_id, at=AT)
    return await session.scalar(
        select(YtAlert.summary_added_at).where(YtAlert.id == alert_id)
    )


def test_the_bot_finds_the_alerts_due_a_summary(migrated: URL) -> None:
    assert asyncio.run(_as_bot(migrated, _due)) == [VIDEO]


def test_the_bot_records_when_a_summary_was_written_in(migrated: URL) -> None:
    assert asyncio.run(_as_bot(migrated, _mark)) == AT


@pytest.mark.parametrize("column", OUTSIDE)
def test_the_bot_writes_no_other_column_with_it(
    migrated: URL, column: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(
            run_as(
                migrated,
                "UPDATE yt_alerts SET summary_added_at = now(), "
                f"{column} = 9.9",
                role=BOT,
            )
        )


def test_the_reader_selects_the_column(migrated: URL) -> None:
    asyncio.run(
        run_as(migrated, "SELECT summary_added_at FROM yt_alerts", role=READER)
    )


def test_the_revision_goes_down_and_up_again(migrated: URL) -> None:
    def column_named() -> object:
        return asyncio.run(
            scalar_at(
                migrated,
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'yt_alerts' "
                "AND column_name = 'summary_added_at'",
            )
        )

    assert column_named() == 1

    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    assert column_named() == 0

    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    assert column_named() == 1
    # Both grants came back with the column: the bot finds the alert due
    # again, and can mark it.
    assert asyncio.run(_as_bot(migrated, _due)) == [VIDEO]
    assert asyncio.run(_as_bot(migrated, _mark)) == AT
