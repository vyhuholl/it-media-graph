"""The revisions behind the top-comments button, on a database the
migrations built.

The bot shows the top comments of an alerted post or video on a press of
the button it puts under the alert's message, and records on the alert
which message carried it and when the button was put. What is under test
here is what the revisions grant for that: the bot reads the comments of
either platform and writes nothing in them, and on either queue writes
the two columns of its own — on YouTube's, where its ``UPDATE`` is a
list, and no other.

A database of its own, for the reasons `test_alert_roles` gives. Ids are
small and patterned: no real channel, post, comment or video has them.
"""

import asyncio
from collections.abc import Callable, Iterator

import pytest
from conftest import alembic, run_as, scalar_at
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError

BOT = "itgraph_bot"
READER = "itgraph_reader"
# The head before the bot's two columns, and the head before the mark was
# renamed: one step down is the rename undone, the other takes both.
BEFORE = "e7595adaef5a"
RENAMED_FROM = "b73148982163"

# What the bot would write in the comments if it could, table by table: a
# row, a value, a removal.
WRITES = {
    "tg_comment_threads": (
        "INSERT INTO tg_comment_threads DEFAULT VALUES",
        "UPDATE tg_comment_threads SET newest_comments = 2",
        "DELETE FROM tg_comment_threads",
    ),
    "tg_raw_comments": (
        "INSERT INTO tg_raw_comments DEFAULT VALUES",
        "UPDATE tg_raw_comments SET payload = '{}'",
        "DELETE FROM tg_raw_comments",
    ),
    "yt_comment_reads": (
        "INSERT INTO yt_comment_reads DEFAULT VALUES",
        "UPDATE yt_comment_reads SET first_stored = 2",
        "DELETE FROM yt_comment_reads",
    ),
    "yt_raw_comment_threads": (
        "INSERT INTO yt_raw_comment_threads DEFAULT VALUES",
        "UPDATE yt_raw_comment_threads SET payload = '{}'",
        "DELETE FROM yt_raw_comment_threads",
    ),
}

SEED = """
INSERT INTO tg_channels (tg_id, username, discovered_via)
VALUES (3001, 'fake_buttons', 'forward');
INSERT INTO tg_raw_messages (channel_id, msg_id, payload)
VALUES (3001, 700, '{"_": "Message", "id": 700}');
INSERT INTO tg_comment_threads
    (channel_id, msg_id, published_at, newest_comments, first_read_at, first_stored)
VALUES (3001, 700, '2026-11-20 12:00+00', 1, '2026-11-22 12:05+00', 1);
INSERT INTO tg_raw_comments (channel_id, msg_id, comment_id, read_at, payload)
VALUES (3001, 700, 7001, '2026-11-22 12:05+00',
        '{"_": "Message", "id": 7001, "message": "a fake comment"}');
INSERT INTO tg_alerts (kind, channel_id, msg_id, band, value)
VALUES ('views_spike', 3001, 700, 1, 4.2);
INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via)
VALUES ('UCfakeButtons00000000000', 'seed', 'personal', 'en', 'manual');
INSERT INTO yt_raw_videos
    (video_id, payload, fetched_at, discovered_at, discovered_via)
VALUES ('fakevideo70',
        '{"snippet": {"channelId": "UCfakeButtons00000000000",
                      "publishedAt": "2026-11-20T12:00:00Z"}}',
        '2026-11-20 12:00+00', '2026-11-20 12:00+00', 'count');
INSERT INTO yt_raw_video_stats (video_id, observed_at, views)
VALUES ('fakevideo70', '2026-11-20 12:00+00', 100);
INSERT INTO yt_alerts (kind, video_id, scored_at, band, value)
VALUES ('views_spike', 'fakevideo70', '2026-11-20 12:00+00', 1, 4.2);
INSERT INTO yt_comment_reads (video_id, first_read_at, first_stored, first_total)
VALUES ('fakevideo70', '2026-11-27 12:00+00', 1, 1);
INSERT INTO yt_raw_comment_threads (video_id, thread_id, position, read_at, payload)
VALUES ('fakevideo70', 'fakecomment7001', 0, '2026-11-27 12:00+00',
        '{"id": "fakecomment7001"}');
"""


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    yield migrated_database("buttons", SEED)


def test_the_bot_reads_the_comments(migrated: URL) -> None:
    for table in WRITES:
        # Every column of the rows the seed sowed: the other half of
        # "the bot cannot write a comment".
        asyncio.run(run_as(migrated, f"SELECT * FROM {table}", role=BOT))


@pytest.mark.parametrize(
    "statement",
    [write for writes in WRITES.values() for write in writes],
)
def test_the_bot_cannot_write_a_comment(migrated: URL, statement: str) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run_as(migrated, statement, role=BOT))


@pytest.mark.parametrize(
    "statement",
    (
        "UPDATE tg_alerts SET message_id = 7001, comments_button_at = now()",
        "UPDATE yt_alerts SET message_id = 7002, comments_button_at = now()",
    ),
)
def test_the_bot_records_the_message_and_the_moment(
    migrated: URL, statement: str
) -> None:
    asyncio.run(run_as(migrated, statement, role=BOT))


# Columns the list has never named: what an alert is about and what
# raised it. (`held_at`, `delivered_at`, `delivery`, `route`, `attempts`
# and `last_error` were the bot's before this revision.)
@pytest.mark.parametrize(
    "statement",
    (
        "UPDATE yt_alerts SET value = 9.9",
        "UPDATE yt_alerts SET band = 2",
        "UPDATE yt_alerts SET video_id = 'fakevideo71'",
        "DELETE FROM yt_alerts",
    ),
)
def test_the_bot_writes_no_other_column_of_a_youtube_alert(
    migrated: URL, statement: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run_as(migrated, statement, role=BOT))


@pytest.mark.parametrize("table", ("tg_alerts", "yt_alerts"))
def test_the_reader_selects_the_new_columns(migrated: URL, table: str) -> None:
    asyncio.run(
        run_as(
            migrated,
            f"SELECT message_id, comments_button_at FROM {table}",
            role=READER,
        )
    )


def columns_named(migrated: URL, *names: str) -> object:
    quoted = ", ".join(f"'{name}'" for name in names)
    return asyncio.run(
        scalar_at(
            migrated,
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name IN ('tg_alerts', 'yt_alerts') "
            f"AND column_name IN ({quoted})",
        )
    )


def test_the_revisions_go_down_and_up_again(migrated: URL) -> None:
    asyncio.run(
        run_as(
            migrated,
            "UPDATE tg_alerts SET message_id = 7001 WHERE msg_id = 700",
        )
    )

    # One step down is the rename undone. The column answers to its old
    # name there — and so does the bot's column-listed grant on
    # ``yt_alerts``, which Postgres carries along with a rename.
    renamed_back = alembic(migrated, "downgrade", RENAMED_FROM)
    assert renamed_back.returncode == 0, (
        renamed_back.stdout + renamed_back.stderr
    )
    assert columns_named(migrated, "comments_button_at") == 0
    asyncio.run(
        run_as(
            migrated, "UPDATE yt_alerts SET comments_sent_at = now()", role=BOT
        )
    )

    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    assert columns_named(migrated, "message_id", "comments_sent_at") == 0
    assert not asyncio.run(
        scalar_at(
            migrated,
            f"SELECT has_table_privilege('{BOT}', 'tg_raw_comments', 'SELECT')",
        )
    )

    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    # The grant came back with the column's new name.
    asyncio.run(
        run_as(
            migrated,
            "UPDATE yt_alerts SET comments_button_at = now()",
            role=BOT,
        )
    )
