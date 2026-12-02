"""The subtitles' revision, on a database the migrations built.

A database of its own, for the reasons `test_alert_roles` gives: what is
under test is what the revision grants, and the suite's shared schema
comes from `create_all`, which grants nothing. The exporter reads of a
run its moments and its outcome; of what a run or a reading counts, and
of a track itself, it reads nothing.
"""

import asyncio
from collections.abc import Iterator

import pytest
from conftest import MAINTENANCE_DATABASE, alembic
from conftest import test_database_url as the_test_database_url
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

METRICS = "itgraph_metrics"
BEFORE = "f78b2edb8e4f"

# An invented video and three invented runs: one that completed, one that
# failed, and one halted on a bot check that nobody has resumed — the newest
# to have ended, as the series find it.
SEED = """
INSERT INTO yt_raw_videos
    (video_id, payload, fetched_at, discovered_at, discovered_via, due_at)
VALUES ('fakevideo00',
        '{"id": "fakevideo00",
          "snippet": {"channelId": "fakechannel0000",
                      "publishedAt": "2026-11-01T00:00:00Z"},
          "contentDetails": {"duration": "PT10M0S"}}',
        '2026-11-20 03:00+00', '2026-11-20 03:00+00', 'first', NULL);
INSERT INTO yt_raw_subtitles
    (video_id, lang, language, kind, lines, fetched_at)
VALUES ('fakevideo00', 'en', 'en', 'asr',
        '[{"start": 0, "duration": 1500, "text": "An invented line."}]',
        '2026-11-21 03:07+00');
INSERT INTO yt_subtitle_reads
    (video_id, first_read_at, first_outcome, failures, last_attempt_at)
VALUES ('fakevideo00', '2026-11-21 03:07+00', 'found', 0,
        '2026-11-21 03:07+00');
INSERT INTO yt_subtitle_runs
    (started_at, finished_at, outcome, videos_due, videos_read, found,
     requests, bytes)
VALUES ('2026-11-21 02:07+00', '2026-11-21 02:09+00', 'complete', 3, 3, 2,
        11, 4200000),
       ('2026-11-21 03:07+00', '2026-11-21 03:08+00', 'failed', 2, 0, 0,
        1, 0),
       ('2026-11-21 04:07+00', '2026-11-21 04:12+00', 'halted', 5, 4, 4,
        16, 6100000);
"""


@pytest.fixture(scope="module")
def migrated() -> Iterator[URL]:
    base = the_test_database_url()
    assert base.database is not None
    name = base.database.removesuffix("_test") + "_subtitles_test"
    url = base.set(database=name)
    assert name.endswith("_test")
    admin_url = base.set(database=MAINTENANCE_DATABASE)

    async def recreate(create: bool) -> None:
        admin = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        try:
            async with admin.connect() as conn:
                await conn.execute(
                    text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
                )
                if create:
                    await conn.execute(text(f'CREATE DATABASE "{name}"'))
        finally:
            await admin.dispose()

    try:
        asyncio.run(recreate(create=True))
    except OSError as exc:
        pytest.skip(f"Postgres is not reachable: {exc}")
    done = alembic(url, "upgrade", "head")
    assert done.returncode == 0, done.stdout + done.stderr
    asyncio.run(run(url, SEED))
    try:
        yield url
    finally:
        asyncio.run(recreate(create=False))


async def run(url: URL, script: str, *, role: str | None = None) -> None:
    """Statements in one transaction, as ``role`` if given, rolled back
    when a role is given so a test leaves the rows as they were."""
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            transaction = await conn.begin()
            if role:
                await conn.execute(text(f"SET LOCAL ROLE {role}"))
            for statement in filter(
                None, (s.strip() for s in script.split(";"))
            ):
                await conn.execute(text(statement))
            if role:
                await transaction.rollback()
            else:
                await transaction.commit()
    finally:
        await engine.dispose()


async def scalar(url: URL, query: str) -> object:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return await conn.scalar(text(query))
    finally:
        await engine.dispose()


def test_the_exporter_reads_a_run_s_moments_and_its_outcome(
    migrated: URL,
) -> None:
    asyncio.run(
        run(
            migrated,
            "SELECT started_at, finished_at, outcome, resumed_at "
            "FROM yt_subtitle_runs ORDER BY finished_at DESC LIMIT 1",
            role=METRICS,
        )
    )


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT id FROM yt_subtitle_runs",
        "SELECT videos_due FROM yt_subtitle_runs",
        "SELECT videos_read FROM yt_subtitle_runs",
        "SELECT found FROM yt_subtitle_runs",
        "SELECT none FROM yt_subtitle_runs",
        "SELECT unreadable FROM yt_subtitle_runs",
        "SELECT requests FROM yt_subtitle_runs",
        "SELECT bytes FROM yt_subtitle_runs",
        "SELECT error FROM yt_subtitle_runs",
    ],
)
def test_the_exporter_cannot_read_what_a_run_spent(
    migrated: URL, statement: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run(migrated, statement, role=METRICS))


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT lines FROM yt_raw_subtitles",
        "SELECT lang, language, kind, fetched_at FROM yt_raw_subtitles",
        "SELECT first_outcome FROM yt_subtitle_reads",
        "SELECT failures, last_attempt_at, reason FROM yt_subtitle_reads",
    ],
)
def test_the_exporter_cannot_read_a_track_or_a_reading(
    migrated: URL, statement: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run(migrated, statement, role=METRICS))


@pytest.mark.parametrize(
    "statement",
    [
        (
            "INSERT INTO yt_subtitle_runs (started_at, finished_at, outcome) "
            "VALUES (now(), now(), 'complete')"
        ),
        "UPDATE yt_subtitle_runs SET resumed_at = now()",
        "DELETE FROM yt_subtitle_runs",
        "UPDATE yt_subtitle_reads SET failures = 0",
        "DELETE FROM yt_raw_subtitles",
    ],
)
def test_the_exporter_writes_nothing(migrated: URL, statement: str) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run(migrated, statement, role=METRICS))


def test_the_revision_goes_down_and_up_again(migrated: URL) -> None:
    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    for table in ("yt_subtitle_runs", "yt_subtitle_reads", "yt_raw_subtitles"):
        assert (
            asyncio.run(scalar(migrated, f"SELECT to_regclass('{table}')"))
            is None
        )
    # The three types go with the tables: nothing is left behind.
    assert (
        asyncio.run(
            scalar(
                migrated,
                "SELECT count(*) FROM pg_type "
                "WHERE typtype = 'e' AND typname LIKE 'yt_subtitle%'",
            )
        )
        == 0
    )

    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    asyncio.run(
        run(
            migrated,
            "SELECT finished_at, outcome FROM yt_subtitle_runs",
            role=METRICS,
        )
    )
