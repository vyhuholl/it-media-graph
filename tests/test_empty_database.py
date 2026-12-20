"""What the suite does to a ``*_test`` database before a test: nothing of the
last one stays, and a table the last one never wrote to is left as it is.
"""

import asyncio

from conftest import empty, run_as, scalar_at
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    create_async_engine,
)

LEFT = """
INSERT INTO bot_subscribers (subscriber, started_at)
SELECT 'fake-subscriber-' || g, now() FROM generate_series(1, 3) g;
INSERT INTO tg_weekly_lists (week_start, computed_at, threshold, size, comments_min,
                             posts_scored, channels_above)
VALUES ('2026-01-05', now(), 1, 1, 0, 0, 0);
DELETE FROM tg_weekly_lists
"""
ROWS = "SELECT count(*) FROM bot_subscribers"
NEXT_ID_MOVED = (
    "SELECT last_value IS NOT NULL FROM pg_sequences"
    " WHERE sequencename = 'tg_weekly_lists_id_seq'"
)
# Truncating a table gives it a new file; a table left alone keeps its own.
FILE = "SELECT relfilenode FROM pg_class WHERE relname = '{}'"


def read(url: URL, query: str) -> object:
    return asyncio.run(scalar_at(url, query))


def test_the_clean_takes_what_a_test_left_and_where_it_left_a_sequence(
    database_url: str,
) -> None:
    url = make_url(database_url)
    asyncio.run(run_as(url, LEFT))
    untouched = read(url, FILE.format("affiliation_runs"))
    assert read(url, ROWS) == 3
    # The table is empty again, and its next id is not where it started.
    assert read(url, NEXT_ID_MOVED) is True

    asyncio.run(empty(url))

    assert read(url, ROWS) == 0
    assert read(url, NEXT_ID_MOVED) is False
    assert read(url, FILE.format("affiliation_runs")) == untouched


def test_a_table_no_test_wrote_to_is_left_as_it_is(database_url: str) -> None:
    """With nothing to take, the clean truncates nothing: the cost of it, once
    the schema had eighty tables, was truncating every one for each test."""
    url = make_url(database_url)
    tables = ("bot_subscribers", "tg_weekly_lists", "affiliation_runs")
    files = {table: read(url, FILE.format(table)) for table in tables}

    asyncio.run(empty(url))

    assert {table: read(url, FILE.format(table)) for table in tables} == files


async def left_open(engine: AsyncEngine) -> AsyncConnection:
    """What a test leaves: a connection in a transaction it never ended."""
    conn = await engine.connect()
    await conn.execute(
        text(
            "INSERT INTO bot_subscribers (subscriber, started_at)"
            " VALUES ('fake-subscriber-open', now())"
        )
    )
    return conn


# Held for as long as the process lives, as a connection a test left behind
# is: collected, it would close by itself and prove nothing.
LEFT_OPEN: list[tuple[AsyncEngine, AsyncConnection]] = []


def test_the_clean_ends_a_connection_a_test_left_open(
    database_url: str,
) -> None:
    """Such a connection holds its locks. The clean ends it rather than sitting
    on the lock until the suite gives up, and what it never committed is not
    there to take."""
    url = make_url(database_url)
    engine = create_async_engine(database_url)
    LEFT_OPEN.append((engine, asyncio.run(left_open(engine))))

    asyncio.run(asyncio.wait_for(empty(url), 20))

    assert read(url, ROWS) == 0
