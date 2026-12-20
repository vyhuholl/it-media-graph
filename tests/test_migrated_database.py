"""What a database `migrated_database` builds is: migrated, and the test's
own when a test asks for one.

Every module's database is a copy of one this process ran the revisions on.
"""

import asyncio
from collections.abc import Callable

from conftest import run_as, scalar_at
from sqlalchemy.engine import URL

# The roles the revisions grant a connection to the database on: the bot's,
# the exporter's and the reader's.
GRANTED_CONNECT = ("itgraph_bot", "itgraph_metrics", "itgraph_reader")
NAMED_IN = (
    "SELECT coalesce(string_agg(r.rolname, ',' ORDER BY r.rolname), '')"
    " FROM pg_database d, aclexplode(d.datacl) a"
    " JOIN pg_roles r ON r.oid = a.grantee"
    " WHERE d.datname = current_database()"
)
ROWS = "SELECT count(*) FROM bot_subscribers"


def test_a_copy_carries_what_is_granted_on_the_database_itself(
    migrated_database: Callable[..., URL],
) -> None:
    """A copy is made of a database's files, and what is granted on the
    database itself is not among them: it is the cluster's one row for the
    database, and a copy left without it would hand every role module a
    database missing the grants the revisions made on it."""
    url = migrated_database("copy")

    named = asyncio.run(scalar_at(url, NAMED_IN))

    assert isinstance(named, str)
    assert set(GRANTED_CONNECT) <= set(named.split(","))


def test_a_database_of_a_test_s_own_is_of_no_other(
    migrated_database: Callable[..., URL],
) -> None:
    shared = migrated_database("own")
    asyncio.run(
        run_as(
            shared,
            "INSERT INTO bot_subscribers (subscriber, started_at)"
            " VALUES ('fake-subscriber-own', now())",
        )
    )

    one = migrated_database("own", own=True)
    another = migrated_database("own", own=True)

    assert one.database != shared.database and another.database != one.database
    assert asyncio.run(scalar_at(one, ROWS)) == 0
    assert asyncio.run(scalar_at(another, ROWS)) == 0
    assert asyncio.run(scalar_at(shared, ROWS)) == 1
