"""The rule's number and orders, and the command that prints them.

The scenarios of "The Top Is Worked Out And Never Stored" and "How The
Top Is Ordered", over pure functions; the command against the throwaway
database, with a seeded post and video. Sync tests on purpose, as
`test_embed_cli.py`'s are.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from typer.testing import CliRunner

from itgraph.cli import app
from itgraph.db import session as db_session
from itgraph.db.models import (
    Channel,
    ChannelStatus,
    DiscoverySource,
    RawComment,
    RawMessage,
    YtChannel,
    YtChannelKind,
    YtCommentRead,
    YtDiscoveryPath,
    YtLang,
    YtRawCommentThread,
    YtRawVideo,
)
from itgraph.db.session import Database
from itgraph.derive.comments import telegram_order, top_count, youtube_order

runner = CliRunner()
NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
CHANNEL_ID = 3
POST = 10
OWNER = "UCfake" + "0" * 18
VIDEO = "fakeVid0001"


def comment(number: int, *, reactions: int, date: str) -> dict[str, Any]:
    """A stored comment payload, as the rule's order reads one."""
    payload: dict[str, Any] = {
        "_": "Message",
        "id": number,
        "date": date,
        "message": f"a fake comment {number}",
        "reactions": None,
    }
    if reactions:
        payload["reactions"] = {
            "_": "MessageReactions",
            "results": [
                {
                    "_": "ReactionCount",
                    "reaction": {"_": "ReactionEmoji", "emoticon": "x"},
                    "count": reactions,
                    "chosen_order": None,
                }
            ],
            "min": None,
            "can_see_list": None,
            "reactions_as_tags": None,
            "recent_reactions": [],
            "top_reactors": [],
        }
    return payload


def test_a_short_thread_is_its_own_top() -> None:
    assert top_count(0) == 0
    assert top_count(4) == 10


def test_a_middle_sized_thread_takes_a_share() -> None:
    assert top_count(60) == 15


def test_a_long_thread_is_capped() -> None:
    assert top_count(800) == 50


def test_the_telegram_order_and_its_tie_breaks() -> None:
    payloads = {
        700: comment(700, reactions=2, date="2026-11-05T09:05:00+00:00"),
        701: comment(701, reactions=5, date="2026-11-05T09:06:00+00:00"),
        702: comment(702, reactions=2, date="2026-11-05T09:04:00+00:00"),
    }
    assert telegram_order(payloads) == [701, 702, 700]


def test_a_thread_without_reactions_yields_its_earliest() -> None:
    payloads = {
        number: comment(
            number, reactions=0, date=f"2026-11-05T09:{number:02d}:00+00:00"
        )
        for number in range(30, 20, -1)
    }
    assert telegram_order(payloads)[:3] == [21, 22, 23]


def test_the_youtube_order_is_the_stored_positions() -> None:
    threads = [{"id": "t03"}, {"id": "t01"}, {"id": "t02"}]
    assert youtube_order(threads) == ["t03", "t01", "t02"]


# --- the command --------------------------------------------------------


def use_test_database(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    original = db_session.Database
    monkeypatch.setattr(db_session, "Database", lambda *args: original(url))


def seed(url: str) -> None:
    """The post and its reading, the video and its reading, one database."""

    async def run() -> None:
        database = Database(url)
        try:
            await _seed(database)
        finally:
            await database.dispose()

    asyncio.run(run())


async def _seed(database: Database) -> None:
    async with database.session() as session:
        session.add(
            Channel(
                tg_id=CHANNEL_ID,
                username="fake_channel_3",
                title="A Fake Channel",
                status=ChannelStatus.SEED,
                discovered_via=DiscoverySource.MANUAL,
            )
        )
        await session.flush()
        session.add(
            RawMessage(
                channel_id=CHANNEL_ID,
                msg_id=POST,
                payload={
                    "_": "Message",
                    "id": POST,
                    "date": (NOW - timedelta(days=2)).isoformat(),
                    "message": "a fake post",
                },
            )
        )
        await session.flush()
        session.add(
            RawComment(
                channel_id=CHANNEL_ID,
                msg_id=POST,
                comment_id=701,
                read_at=NOW,
                payload=comment(
                    701, reactions=5, date="2026-11-05T09:06:00+00:00"
                ),
            )
        )
        session.add(
            RawComment(
                channel_id=CHANNEL_ID,
                msg_id=POST,
                comment_id=702,
                read_at=NOW,
                payload=comment(
                    702, reactions=2, date="2026-11-05T09:04:00+00:00"
                ),
            )
        )
        session.add(
            RawComment(
                channel_id=CHANNEL_ID,
                msg_id=POST,
                comment_id=703,
                read_at=NOW - timedelta(days=5),
                payload=comment(
                    703, reactions=9, date="2026-11-01T09:00:00+00:00"
                ),
            )
        )
        await session.execute(
            text(
                "INSERT INTO tg_comment_threads (channel_id, msg_id, "
                "published_at, newest_comments, first_read_at, first_stored) "
                "VALUES (:c, :m, :p, 2, :r, 2)"
            ),
            {
                "c": CHANNEL_ID,
                "m": POST,
                "p": NOW - timedelta(days=2),
                "r": NOW,
            },
        )
        session.add(
            YtChannel(
                channel_id=OWNER,
                status=ChannelStatus.SEED,
                kind=YtChannelKind.PERSONAL,
                lang=YtLang.EN,
                discovered_via=DiscoverySource.MANUAL,
            )
        )
        await session.flush()
        session.add(
            YtRawVideo(
                video_id=VIDEO,
                payload={
                    "id": VIDEO,
                    "snippet": {
                        "channelId": OWNER,
                        "publishedAt": "2026-11-05T09:00:00Z",
                        "title": "a fake video",
                    },
                },
                fetched_at=NOW,
                discovered_at=NOW,
                discovered_via=YtDiscoveryPath.FIRST,
                due_at=None,
            )
        )
        await session.flush()
        session.add(
            YtRawCommentThread(
                video_id=VIDEO,
                thread_id="fakethread0001",
                position=0,
                read_at=NOW,
                payload={
                    "id": "fakethread0001",
                    "snippet": {
                        "topLevelComment": {
                            "snippet": {
                                "textDisplay": "the top comment",
                                "likeCount": 720,
                                "publishedAt": "2026-11-05T09:00:00Z",
                                "by_video_owner": False,
                            }
                        },
                        "totalReplyCount": 1,
                    },
                    "replies": {
                        "comments": [
                            {
                                "snippet": {
                                    "textDisplay": "the author's own",
                                    "likeCount": 44,
                                    "publishedAt": "2026-11-05T09:07:00Z",
                                    "by_video_owner": True,
                                }
                            }
                        ]
                    },
                },
            )
        )
        session.add(
            YtCommentRead(
                video_id=VIDEO,
                first_read_at=NOW,
                first_stored=1,
                first_total=12,
            )
        )


def test_a_post_by_link_prints_its_top(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(database_url)
    use_test_database(monkeypatch, database_url)

    result = runner.invoke(
        app, ["comments", f"https://t.me/fake_channel_3/{POST}"]
    )

    assert result.exit_code == 0
    out = result.output
    assert "A Fake Channel" in out
    assert "2 comment(s)" in out
    # The newest reading only: the older reading's 9-reaction comment is
    # not in it, and the order is reactions, then the older.
    assert out.index("701") < out.index("702")
    assert "a fake comment 701" in out
    assert "703" not in out


def test_a_video_by_id_prints_threads_and_marks_the_author(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(database_url)
    use_test_database(monkeypatch, database_url)

    result = runner.invoke(app, ["comments", VIDEO])

    assert result.exit_code == 0
    out = result.output
    assert "12 thread(s)" in out
    assert "the top comment" in out
    assert out.index("the top comment") < out.index("the author's own")
    assert "[the video's channel]" in out


def test_nothing_read_says_so(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_test_database(monkeypatch, database_url)

    async def run() -> None:
        database = Database(database_url)
        try:
            async with database.session() as session:
                session.add(
                    Channel(
                        tg_id=CHANNEL_ID,
                        username="fake_channel_3",
                        status=ChannelStatus.SEED,
                        discovered_via=DiscoverySource.MANUAL,
                    )
                )
                await session.flush()
                session.add(
                    RawMessage(
                        channel_id=CHANNEL_ID,
                        msg_id=POST,
                        payload={"id": POST},
                    )
                )
        finally:
            await database.dispose()

    asyncio.run(run())
    result = runner.invoke(app, ["comments", f"t.me/fake_channel_3/{POST}"])

    assert result.exit_code == 0
    assert "nothing read yet" in result.output


def test_a_limit_prints_that_many(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(database_url)
    use_test_database(monkeypatch, database_url)

    result = runner.invoke(
        app,
        ["comments", f"https://t.me/fake_channel_3/{POST}", "--limit", "1"],
    )

    assert result.exit_code == 0
    out = result.output
    assert "a fake comment 701" in out
    assert "a fake comment 702" not in out


def test_a_bad_reference_is_refused() -> None:
    result = runner.invoke(app, ["comments", "not a link"])

    assert result.exit_code != 0
