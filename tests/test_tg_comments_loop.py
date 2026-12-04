"""The comments turn of the poll loop, against a real Postgres.

When a thread is read — only when no channel is due and no seed awaits
its walk — what its two requests cost, what each answer does to the
schedule, and where the backfill stops for the day. The poll side of the
schedule is `test_tg_watch.py`'s; the arithmetic is `test_tg_comments_db.py`'s.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from telethon.errors import ChannelPrivateError, MsgIdInvalidError
from tgfakes import (
    FakeChannel,
    FakeDiscussionMessage,
    FakeHistoryMessage,
    FakeTelegramClient,
)

from itgraph.config import settings
from itgraph.db.models import DiscoverySource, RawMessage
from itgraph.db.session import Database
from itgraph.db.tg_backfill import record_complete
from itgraph.db.tg_channels import DiscoveredChannel, upsert_channels
from itgraph.db.tg_comments import due_posts, note_readings, record_read
from itgraph.tg import watch as watch_module
from itgraph.tg.watch import watch

FIRST = 1000000001
CHAT = 666000000001
ROOT = 666000000010
POST = 10


@pytest.fixture(autouse=True)
def no_pacing(monkeypatch: pytest.MonkeyPatch) -> None:
    """The loop's politeness is tested in `test_tg_pacing.py`, not by waiting."""
    monkeypatch.setattr(settings, "watch_request_delay", 0.0)
    monkeypatch.setattr(settings, "watch_tick_seconds", 0.01)
    monkeypatch.setattr(settings, "watch_reconnect_delay_seconds", 0.01)
    monkeypatch.setattr(settings, "backfill_request_delay", 0.0)
    monkeypatch.setattr(settings, "backfill_channel_pause_min", 0.0)
    monkeypatch.setattr(settings, "backfill_channel_pause_max", 0.0)
    monkeypatch.setattr(settings, "watch_quiet_from_hour", 0)
    monkeypatch.setattr(settings, "watch_quiet_to_hour", 0)


async def seed(database: Database) -> None:
    """One seed, walked, so the only idle work left is the comments turn."""
    async with database.session() as session:
        await upsert_channels(
            session,
            [
                DiscoveredChannel(
                    tg_id=FIRST,
                    username=f"example_{FIRST}",
                    title=f"Example {FIRST}",
                    is_chat=False,
                )
            ],
            discovered_via=DiscoverySource.OWN_SUBSCRIPTIONS,
        )
        await session.execute(
            text("UPDATE tg_channels SET status = 'seed' WHERE tg_id = :id"),
            {"id": FIRST},
        )
        await record_complete(
            session, FIRST, datetime(2025, 7, 24, tzinfo=UTC)
        )


async def schedule_post(
    database: Database,
    *,
    msg_id: int = POST,
    published_at: datetime | None = None,
    comments: int = 4,
) -> datetime:
    """A schedule row, as the poll's upsert writes one, on its stored post."""
    published_at = published_at or datetime.now(UTC) - timedelta(days=2)
    async with database.session() as session:
        session.add(
            RawMessage(
                channel_id=FIRST,
                msg_id=msg_id,
                payload={"_": "Message", "id": msg_id},
            )
        )
        await session.flush()
        await note_readings(
            session,
            channel_id=FIRST,
            readings={msg_id: (published_at, comments)},
        )
        await session.commit()
    return published_at


def comments_client(
    *,
    discussions: dict[int, dict[int, FakeDiscussionMessage]] | None = None,
    threads: dict[int, dict[int, list[FakeHistoryMessage]]] | None = None,
    raises_for: dict[int, BaseException] | None = None,
    flood_on_request: dict[int, int] | None = None,
    cached_peers: dict[int, Any] | None = None,
) -> FakeTelegramClient:
    channel = FakeChannel(FIRST, f"example_{FIRST}")
    return FakeTelegramClient(
        entities={f"example_{FIRST}": channel},
        cached_peers=cached_peers,
        discussions=discussions,
        threads=threads,
        raises_for=raises_for,
        flood_on_request=flood_on_request,
    )


async def prime(database: Database) -> None:
    """One cycle, so the channel's next poll lies in the future.

    Nothing in the window carries comments, so the priming poll writes
    no schedule row of its own.
    """
    client = FakeTelegramClient(
        entities={f"example_{FIRST}": FakeChannel(FIRST, f"example_{FIRST}")}
    )
    await watch(client, database, max_cycles=1)


def a_thread(size: int) -> list[FakeHistoryMessage]:
    """A thread of `size` comments, newest first, as Telegram holds one."""
    return [
        FakeHistoryMessage(
            9000 - number, datetime.now(UTC) - timedelta(minutes=number)
        )
        for number in range(size)
    ]


async def stored_comments(database: Database) -> list[int]:
    async with database.session() as session:
        rows = await session.execute(
            text("SELECT comment_id FROM tg_raw_comments ORDER BY comment_id")
        )
        return [row[0] for row in rows.all()]


async def schedule_row(database: Database) -> tuple[Any, ...]:
    async with database.session() as session:
        row = await session.execute(
            text(
                "SELECT first_stored, second_stored, last_attempt_at "
                "FROM tg_comment_threads WHERE channel_id = :c AND msg_id = :m"
            ),
            {"c": FIRST, "m": POST},
        )
        return tuple(row.one())


async def test_a_thread_of_250_comments_is_three_pages_and_stored_whole(
    database: Database,
) -> None:
    await seed(database)
    await prime(database)
    await schedule_post(database)
    client = comments_client(
        discussions={FIRST: {POST: FakeDiscussionMessage(ROOT, CHAT)}},
        threads={CHAT: {ROOT: a_thread(250)}},
    )

    stats = await watch(client, database, max_cycles=1)

    assert stats.comments_reads == 1
    assert stats.comments_stored == 250
    replies = [
        request
        for request in client.requests
        if type(request).__name__ == "GetRepliesRequest"
    ]
    assert [request.offset_id for request in replies] == [0, 8901, 8801]
    assert len(await stored_comments(database)) == 250
    first_stored, second_stored, last_attempt_at = await schedule_row(database)
    assert (first_stored, second_stored) == (250, None)
    assert last_attempt_at is not None


async def test_an_empty_thread_is_a_reading_that_stored_nothing(
    database: Database,
) -> None:
    await seed(database)
    await prime(database)
    await schedule_post(database)
    client = comments_client(
        discussions={FIRST: {POST: FakeDiscussionMessage(ROOT, CHAT)}},
        threads={CHAT: {ROOT: []}},
    )

    stats = await watch(client, database, max_cycles=1)

    assert stats.comments_reads == 1
    assert stats.comments_stored == 0
    assert (await schedule_row(database))[0] == 0
    async with database.session() as session:
        due = await due_posts(session, now=datetime.now(UTC), limit=10)
    assert due == []


async def test_a_chat_that_refuses_is_recorded_and_never_asked(
    database: Database,
) -> None:
    await seed(database)
    await prime(database)
    await schedule_post(database)
    client = comments_client(
        raises_for={FIRST: ChannelPrivateError(request=None)}
    )

    stats = await watch(client, database, max_cycles=1)

    assert stats.comments_refusals == 1
    assert stats.comments_reads == 0
    async with database.session() as session:
        reasons = await session.execute(
            text(
                "SELECT reason FROM tg_unreadable_chats WHERE channel_id = :c"
            ),
            {"c": FIRST},
        )
    assert reasons.scalar_one() == "ChannelPrivateError"

    # The channel's posts are never asked for again.
    later = comments_client(
        discussions={FIRST: {POST: FakeDiscussionMessage(ROOT, CHAT)}},
        threads={CHAT: {ROOT: a_thread(4)}},
    )
    await watch(later, database, max_cycles=1)
    assert later.requests == []


async def test_a_post_gone_is_an_empty_reading_not_a_refusal(
    database: Database,
) -> None:
    await seed(database)
    await prime(database)
    await schedule_post(database)
    client = comments_client(
        raises_for={FIRST: MsgIdInvalidError(request=None)}
    )

    stats = await watch(client, database, max_cycles=1)

    assert stats.comments_reads == 1
    assert stats.comments_refusals == 0
    assert (await schedule_row(database))[0] == 0
    async with database.session() as session:
        refusals = await session.execute(
            text("SELECT count(*) FROM tg_unreadable_chats")
        )
    assert refusals.scalar_one() == 0


async def test_a_transient_failure_holds_the_post_for_an_hour(
    database: Database,
) -> None:
    await seed(database)
    await prime(database)
    await schedule_post(database)
    client = comments_client(raises_for={FIRST: ConnectionError("no route")})

    stats = await watch(client, database, max_cycles=1)

    assert stats.comments_failed == 1
    assert stats.comments_reads == 0
    async with database.session() as session:
        due = await due_posts(
            session, now=datetime.now(UTC) + timedelta(minutes=30), limit=10
        )
    assert due == []
    async with database.session() as session:
        due = await due_posts(
            session, now=datetime.now(UTC) + timedelta(hours=2), limit=10
        )
    assert [post.msg_id for post in due] == [POST]
    # The attempt is recorded, not the failure's text: the row shows the
    # hold, and nothing of what went wrong.
    assert (await schedule_row(database))[2] is not None


async def test_a_short_rate_limit_is_slept_off_and_the_thread_read(
    database: Database,
) -> None:
    await seed(database)
    await prime(database)
    await schedule_post(database)
    client = comments_client(
        discussions={FIRST: {POST: FakeDiscussionMessage(ROOT, CHAT)}},
        threads={CHAT: {ROOT: a_thread(4)}},
        flood_on_request={FIRST: 1},
    )

    stats = await watch(client, database, max_cycles=1)

    assert stats.comments_reads == 1
    assert stats.comments_stored == 4


async def test_a_long_rate_limit_holds_the_whole_schedule(
    database: Database,
) -> None:
    await seed(database)
    await prime(database)
    await schedule_post(database)
    seconds = int(settings.flood_abort_threshold) + 60
    client = comments_client(
        discussions={FIRST: {POST: FakeDiscussionMessage(ROOT, CHAT)}},
        threads={CHAT: {ROOT: a_thread(4)}},
        flood_on_request={FIRST: seconds},
    )

    # Three cycles: the halt, then two idle turns held by it.
    stats = await watch(client, database, max_cycles=3)

    assert stats.postponed == 1
    assert stats.comments_reads == 0
    assert await stored_comments(database) == []
    # Asked once — the flooded request — and held ever after within the run.
    assert len(client.requests) == 1
    async with database.session() as session:
        due_at = await session.execute(
            text("SELECT due_at FROM tg_poll_state WHERE channel_id = :c"),
            {"c": FIRST},
        )
    assert due_at.scalar_one() > datetime.now(UTC)


async def test_a_due_channel_is_polled_before_a_due_thread(
    database: Database,
) -> None:
    await seed(database)
    await schedule_post(database)
    client = comments_client(
        discussions={FIRST: {POST: FakeDiscussionMessage(ROOT, CHAT)}},
        threads={CHAT: {ROOT: a_thread(4)}},
    )

    stats = await watch(client, database, max_cycles=1)

    assert stats.polled == 1
    assert stats.comments_reads == 0


async def test_nothing_due_but_a_thread_is_read(
    database: Database,
) -> None:
    await seed(database)
    await prime(database)
    await schedule_post(database)
    client = comments_client(
        discussions={FIRST: {POST: FakeDiscussionMessage(ROOT, CHAT)}},
        threads={CHAT: {ROOT: a_thread(4)}},
    )

    stats = await watch(client, database, max_cycles=1)

    assert stats.comments_reads == 1
    # The turn is the comments turn: no history page, no resolution.
    assert client.windows == []


async def test_no_request_but_the_two_and_none_to_join(
    database: Database,
) -> None:
    await seed(database)
    await prime(database)
    await schedule_post(database)
    client = comments_client(
        discussions={FIRST: {POST: FakeDiscussionMessage(ROOT, CHAT)}},
        threads={CHAT: {ROOT: a_thread(4)}},
    )

    await watch(client, database, max_cycles=1)

    names = {type(request).__name__ for request in client.requests}
    assert names <= {"GetDiscussionMessageRequest", "GetRepliesRequest"}


async def test_a_peer_the_session_does_not_hold_leaves_the_post_due(
    database: Database,
) -> None:
    await seed(database)
    await prime(database)
    await schedule_post(database)
    client = comments_client(cached_peers={})

    stats = await watch(client, database, max_cycles=1)

    assert stats.comments_failed == 1
    async with database.session() as session:
        due = await due_posts(
            session, now=datetime.now(UTC) + timedelta(hours=2), limit=10
        )
    assert [post.msg_id for post in due] == [POST]


async def test_an_old_post_is_due_only_with_the_backfill_on(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(database)
    await prime(database)
    await schedule_post(
        database, published_at=datetime.now(UTC) - timedelta(days=60)
    )

    await watch(comments_client(), database, max_cycles=1)
    assert await stored_comments(database) == []

    monkeypatch.setattr(settings, "comments_backfill_enabled", True)
    client = comments_client(
        discussions={FIRST: {POST: FakeDiscussionMessage(ROOT, CHAT)}},
        threads={CHAT: {ROOT: a_thread(4)}},
    )
    stats = await watch(client, database, max_cycles=1)
    assert stats.comments_reads == 1


async def test_the_backfill_seeds_and_reads_the_newer_post_first(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "comments_backfill_enabled", True)
    await seed(database)
    await prime(database)
    # Two posts only the raw layer knows of, 60 and 40 days old: no poll
    # ever saw them with comments, so the backfill is what reaches them.
    async with database.session() as session:
        for msg_id, days in ((POST, 60), (20, 40)):
            session.add(
                RawMessage(
                    channel_id=FIRST,
                    msg_id=msg_id,
                    payload={
                        "_": "Message",
                        "id": msg_id,
                        "date": (
                            datetime.now(UTC) - timedelta(days=days)
                        ).isoformat(),
                        "replies": {"replies": 7},
                    },
                )
            )
        await session.commit()

    client = comments_client(
        discussions={
            FIRST: {
                POST: FakeDiscussionMessage(ROOT, CHAT),
                20: FakeDiscussionMessage(ROOT + 1, CHAT),
            }
        },
        threads={CHAT: {ROOT: a_thread(2), ROOT + 1: a_thread(2)}},
    )
    stats = await watch(client, database, max_cycles=1)

    assert stats.comments_reads == 1
    assert stats.comments_stored == 2
    async with database.session() as session:
        rows = await session.execute(
            text(
                "SELECT msg_id, first_read_at FROM tg_comment_threads "
                "WHERE first_read_at IS NOT NULL"
            )
        )
        read = [row[0] for row in rows.all()]
    assert read == [20]


async def test_the_backfill_stops_at_its_daily_requests(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "comments_backfill_enabled", True)
    monkeypatch.setattr(settings, "comments_backfill_daily_reads", 1)
    await seed(database)
    await prime(database)
    published = datetime.now(UTC) - timedelta(days=60)
    await schedule_post(database, published_at=published)
    # A reading taken today on another old post: the day's budget spent.
    async with database.session() as session:
        session.add(
            RawMessage(
                channel_id=FIRST,
                msg_id=20,
                payload={
                    "_": "Message",
                    "id": 20,
                    "date": published.isoformat(),
                    "replies": {"replies": 7},
                },
            )
        )
        await note_readings(
            session, channel_id=FIRST, readings={20: (published, 7)}
        )
        await record_read(
            session,
            channel_id=FIRST,
            msg_id=20,
            published_at=published,
            read_at=datetime.now(UTC),
            stored=7,
        )
        await session.commit()

    client = comments_client(
        discussions={FIRST: {POST: FakeDiscussionMessage(ROOT, CHAT)}},
        threads={CHAT: {ROOT: a_thread(4)}},
    )
    stats = await watch(client, database, max_cycles=1)

    assert stats.comments_reads == 0
    assert await stored_comments(database) == []


async def test_a_read_ends_its_tick(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One thread a tick: the turn's requests are gapped, and so are the turns.

    Two threads due and three cycles to spend. The tick's sleep is
    recorded against how many requests have gone before it: with the
    pause, the first sleep follows the first thread's own two requests
    and the second thread waits for it; without, both threads are read
    back to back and the first sleep follows all four.
    """
    await seed(database)
    await prime(database)
    await schedule_post(database)
    await schedule_post(database, msg_id=11)
    client = comments_client(
        discussions={
            FIRST: {
                POST: FakeDiscussionMessage(ROOT, CHAT),
                11: FakeDiscussionMessage(ROOT + 1, CHAT),
            }
        },
        threads={CHAT: {ROOT: a_thread(2), ROOT + 1: a_thread(2)}},
    )
    slept_after: list[int] = []
    real_sleep = watch_module._sleep

    async def recording_sleep(stop: Any, seconds: float) -> None:
        slept_after.append(len(client.requests))
        await real_sleep(stop, seconds)

    monkeypatch.setattr(watch_module, "_sleep", recording_sleep)

    stats = await watch(client, database, max_cycles=3)

    assert stats.comments_reads == 2
    assert slept_after and slept_after[0] == 2
