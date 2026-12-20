"""The revision that queues videos for enrichment out of turn, on a database the migrations built.

A database of its own, brought to the revision before it and sown with a
video and its readings: the upgrade adds the queue and the urgent
columns beside the readings, with nothing in them; a queued video goes
with its row and its row with it; and the reader and the bot read what
was added under the grants they already held, since the revision writes
none. Down, the queue and the columns go, and a journal row under the
new command is put under the refresh's name: a release from before the
revision cannot read it.

The tests run in whatever order a worker gets them in, so each finds the
database as the module sowed it: the revision is brought by a fixture
the tests of what it adds share, and a test that takes the video away
puts it back.
"""

import asyncio
from collections.abc import Callable, Iterator

import pytest
from conftest import alembic, run_as, scalar_at
from sqlalchemy.engine import URL

BEFORE = "9879fa29de8a"
REVISION = "1d12cbc01f18"
BOT = "itgraph_bot"
READER = "itgraph_reader"

# Ids no real channel or video has: small, and patterned.
VIDEO = "fakevid0001"

# A stored video with a reading of its subtitles and one of its comments,
# as the passes wrote them before the revision.
SEED = f"""
INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
VALUES ('{VIDEO}',
        '{{"snippet": {{"channelId": "UCfakequeue0000000000001",
                      "publishedAt": "2026-11-20T12:00:00Z"}}}}',
        '2026-11-20 12:00+00', '2026-11-20 12:00+00', 'count');
INSERT INTO yt_subtitle_reads (video_id, first_read_at, first_outcome)
VALUES ('{VIDEO}', '2026-11-22 12:00+00', 'found');
INSERT INTO yt_comment_reads (video_id, first_read_at, first_stored, first_total)
VALUES ('{VIDEO}', '2026-11-27 12:00+00', 1, 1);
"""

QUEUE = f"INSERT INTO yt_urgent_videos (video_id) VALUES ('{VIDEO}')"
UNQUEUE = f"DELETE FROM yt_urgent_videos WHERE video_id = '{VIDEO}'"
TAKEN = f"DELETE FROM yt_raw_videos WHERE video_id = '{VIDEO}'"


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    # The revision before the one under test, so that this one is what the
    # upgrade runs.
    yield migrated_database("urgent_videos", SEED, to=BEFORE)


@pytest.fixture(scope="module")
def upgraded(migrated: URL) -> URL:
    """At the revision under test, for the tests that read what it adds:
    the one that runs the upgrade may be on another worker."""
    up = alembic(migrated, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr
    return migrated


def queued(migrated: URL) -> object:
    return asyncio.run(
        scalar_at(
            migrated,
            f"SELECT count(*) FROM yt_urgent_videos WHERE video_id = '{VIDEO}'",
        )
    )


def test_the_upgrade_adds_the_queue_empty_and_the_columns_null(
    migrated: URL,
) -> None:
    up = alembic(migrated, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr

    assert (
        asyncio.run(
            scalar_at(migrated, "SELECT count(*) FROM yt_urgent_videos")
        )
        == 0
    )
    # Nothing is backfilled: a row keeps its readings, and no urgent one.
    assert asyncio.run(
        scalar_at(
            migrated,
            "SELECT bool_and(urgent_read_at IS NULL AND urgent_outcome IS NULL)"
            " FROM yt_subtitle_reads",
        )
    )
    assert asyncio.run(
        scalar_at(
            migrated,
            "SELECT bool_and(urgent_read_at IS NULL AND urgent_stored IS NULL"
            " AND urgent_total IS NULL) FROM yt_comment_reads",
        )
    )
    # The command the fetch books under, and the moment the queue defaults to.
    assert asyncio.run(
        scalar_at(
            migrated,
            "SELECT 'comments' IN (SELECT unnest(enum_range(NULL::yt_command)))",
        )
    )


def test_a_video_takes_its_queue_row_and_the_row_goes_with_it(
    upgraded: URL,
) -> None:
    asyncio.run(run_as(upgraded, QUEUE))
    assert queued(upgraded) == 1

    try:
        asyncio.run(run_as(upgraded, TAKEN))
        assert queued(upgraded) == 0
        assert (
            asyncio.run(
                scalar_at(
                    upgraded,
                    f"SELECT count(*) FROM yt_subtitle_reads WHERE video_id = '{VIDEO}'",
                )
            )
            == 0
        )
    finally:
        # Sown again for the tests that come after, with its readings.
        asyncio.run(run_as(upgraded, SEED))


def test_the_reader_and_the_bot_read_what_was_added_under_the_grants_they_held(
    upgraded: URL,
) -> None:
    asyncio.run(run_as(upgraded, QUEUE))
    try:
        # The reader, by the owner's default privileges: the revision grants nothing.
        asyncio.run(
            run_as(upgraded, "SELECT * FROM yt_urgent_videos", role=READER)
        )
        asyncio.run(
            run_as(
                upgraded,
                "SELECT urgent_read_at, urgent_outcome FROM yt_subtitle_reads",
                role=READER,
            )
        )
        # The bot, by its table-level ``SELECT``: a column added is the table's.
        asyncio.run(
            run_as(
                upgraded,
                "SELECT urgent_read_at, urgent_stored, urgent_total FROM yt_comment_reads",
                role=BOT,
            )
        )
    finally:
        asyncio.run(run_as(upgraded, UNQUEUE))


def test_the_revision_goes_down_and_up_again(upgraded: URL) -> None:
    # What a fetch by hand leaves in the ledger under the new command's name.
    asyncio.run(
        run_as(
            upgraded,
            "INSERT INTO yt_requests (day, pool, command, method, units)"
            " VALUES ('2026-12-14', 'general', 'comments', 'commentThreads.list', 1);"
            "INSERT INTO yt_quota_exhausted (day, bucket, observed_at, command)"
            " VALUES ('2026-12-14', 'main', '2026-12-14 12:00+00', 'comments')",
        )
    )
    asyncio.run(run_as(upgraded, QUEUE))

    down = alembic(upgraded, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    assert asyncio.run(
        scalar_at(upgraded, "SELECT to_regclass('yt_urgent_videos') IS NULL")
    )
    assert (
        asyncio.run(
            scalar_at(
                upgraded,
                "SELECT count(*) FROM information_schema.columns"
                " WHERE table_name IN ('yt_subtitle_reads', 'yt_comment_reads')"
                " AND column_name LIKE 'urgent%'",
            )
        )
        == 0
    )
    # The value stays — Postgres has no DROP VALUE — and nothing is under it.
    assert asyncio.run(
        scalar_at(
            upgraded,
            "SELECT 'comments' IN (SELECT unnest(enum_range(NULL::yt_command)))",
        )
    )
    assert (
        asyncio.run(scalar_at(upgraded, "SELECT command FROM yt_requests"))
        == "refresh"
    )
    assert (
        asyncio.run(
            scalar_at(upgraded, "SELECT command FROM yt_quota_exhausted")
        )
        == "refresh"
    )

    up = alembic(upgraded, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr
    assert (
        asyncio.run(
            scalar_at(upgraded, "SELECT version_num FROM alembic_version")
        )
        == REVISION
    )
