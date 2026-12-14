"""Which alerted posts and videos are due the top-comments button under
the message that carried their alert, and the record of one:
`db/alert_buttons.py` against real Postgres, on synthetic rows.

An alert is due when it was sent on its own with its message kept — as
the bot records it — about a post or video whose newest reading stored
something, and carries no mark. Ids are small and patterned: no real
channel, post, comment or video has them.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from test_comments_cli import comment as payload_of
from yt_alert_seed import fake_channel, fake_video, seed_alert, seed_channel

from itgraph.db.alert_buttons import (
    due_posts,
    due_videos,
    mark_post_button,
    mark_video_button,
)
from itgraph.db.models import (
    RawComment,
    YtAlertRoute,
    YtCommentRead,
    YtLang,
    YtRawCommentThread,
)
from itgraph.db.session import Database

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
CHANNEL = 3001
POST = 700
# The id of the message that carried an alert, as the bot kept it.
MESSAGE = 7001
READ = NOW - timedelta(hours=1)
# A second reading, a week on.
AGAIN = READ + timedelta(days=5)


async def a_post(
    database: Database,
    msg_id: int = POST,
    *,
    stored: int | None = 2,
    read_at: datetime = READ,
    second: tuple[datetime, int] | None = None,
) -> None:
    """A seed channel's post — the channel once — and, unless ``stored``
    is None, a first reading of its comments that stored that many;
    ``second`` a second one, as (when, how many)."""
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO tg_channels (tg_id, username, title, "
                "discovered_via, status) VALUES (:id, 'fake_buttons', "
                "'A Fake Channel', 'manual', 'seed') ON CONFLICT DO NOTHING"
            ),
            {"id": CHANNEL},
        )
        await session.execute(
            text(
                "INSERT INTO tg_raw_messages (channel_id, msg_id, payload) "
                "VALUES (:c, :m, :p)"
            ),
            {
                "c": CHANNEL,
                "m": msg_id,
                "p": f'{{"_": "Message", "id": {msg_id}, '
                f'"date": "{(NOW - timedelta(days=3)).isoformat()}", '
                f'"message": "a fake post {msg_id}"}}',
            },
        )
        if stored is not None:
            await session.execute(
                text(
                    "INSERT INTO tg_comment_threads (channel_id, msg_id, "
                    "published_at, newest_comments, first_read_at, "
                    "first_stored) VALUES (:c, :m, :p, :n, :r, :s)"
                ),
                {
                    "c": CHANNEL,
                    "m": msg_id,
                    "p": NOW - timedelta(days=3),
                    "n": 2,
                    "r": read_at,
                    "s": stored,
                },
            )
        if second is not None:
            await session.execute(
                text(
                    "UPDATE tg_comment_threads SET second_read_at = :r, "
                    "second_stored = :s WHERE msg_id = :m"
                ),
                {"r": second[0], "s": second[1], "m": msg_id},
            )


async def an_alert(
    database: Database,
    msg_id: int = POST,
    *,
    kind: str = "views_spike",
    delivery: str | None = "direct",
    message_id: int | None = MESSAGE,
    delivered_at: datetime | None = NOW - timedelta(minutes=30),
    folded_into: int | None = None,
) -> int:
    """An alert about the post, delivered as said and with its message
    kept. No ``delivery`` is one not sent at all."""
    async with database.session() as session:
        return int(
            await session.scalar(
                text(
                    "INSERT INTO tg_alerts (kind, channel_id, msg_id, band, "
                    "value, raised_at, delivered_at, delivery, message_id, "
                    "folded_into) VALUES (:kind, :c, :m, 1, 4.2, :raised, "
                    ":delivered, :delivery, :message, :folded) RETURNING id"
                ),
                {
                    "kind": kind,
                    "c": CHANNEL,
                    "m": msg_id,
                    "raised": NOW - timedelta(hours=1),
                    "delivered": delivered_at,
                    "delivery": delivery,
                    "message": message_id,
                    "folded": folded_into,
                },
            )
        )


async def a_read_post(
    database: Database,
    msg_id: int = POST,
    *,
    read_at: datetime = READ,
    comments: Sequence[tuple[int, int]] = ((701, 5), (702, 1)),
) -> None:
    """A post whose comments were first read at ``read_at``, storing one
    comment per (number, reactions): the schedule row and the comment rows
    of one and the same reading."""
    await a_post(database, msg_id, stored=len(comments), read_at=read_at)
    async with database.session() as session:
        for number, reactions in comments:
            session.add(
                RawComment(
                    channel_id=CHANNEL,
                    msg_id=msg_id,
                    comment_id=number,
                    read_at=read_at,
                    payload=payload_of(
                        number,
                        reactions=reactions,
                        date="2026-11-20T13:00:00+00:00",
                    ),
                )
            )


async def read_again(database: Database, msg_id: int = POST) -> None:
    """A second reading of the post's thread: one new comment, and the
    schedule row saying so."""
    async with database.session() as session:
        session.add(
            RawComment(
                channel_id=CHANNEL,
                msg_id=msg_id,
                comment_id=703,
                read_at=AGAIN,
                payload=payload_of(
                    703, reactions=9, date="2026-11-28T13:00:00+00:00"
                ),
            )
        )
        await session.execute(
            text(
                "UPDATE tg_comment_threads SET second_read_at = :r, "
                "second_stored = 1 WHERE msg_id = :m"
            ),
            {"r": AGAIN, "m": msg_id},
        )


async def kept(database: Database, alert_id: int) -> datetime | None:
    """When the alert's message got its top-comments button, or was given
    up."""
    async with database.session() as session:
        return await session.scalar(
            text("SELECT comments_button_at FROM tg_alerts WHERE id = :id"),
            {"id": alert_id},
        )


async def posts_due(database: Database, *, limit: int = 10) -> list[int]:
    """The alerts due the button, in the order the pass would take them."""
    async with database.session() as session:
        return [due.alert_id for due in await due_posts(session, limit=limit)]


async def a_video(
    database: Database,
    number: int,
    *,
    lang: YtLang,
    route: YtAlertRoute,
    delivery: str = "direct",
    message_id: int | None = MESSAGE,
    delivered_at: datetime | None = NOW - timedelta(minutes=30),
    stored: int | None = 2,
    second: tuple[datetime, int] | None = None,
    urgent: tuple[datetime, int] | None = None,
) -> int:
    """A seed channel's video with an alert about it, delivered to
    ``route`` as said, and a first reading of its comments unless
    ``stored`` is None. Returns the alert's id."""
    async with database.session() as session:
        channel = await seed_channel(
            session, number, lang=lang, fetched_at=NOW
        )
        alert = await seed_alert(
            session, channel_id=channel, video=number, now=NOW
        )
        await session.execute(
            text(
                "UPDATE yt_alerts SET delivered_at = :at, delivery = "
                "(:delivery)::yt_alert_delivery, route = (:route)::yt_alert_route, "
                "message_id = :message WHERE id = :id"
            ),
            {
                "at": delivered_at,
                "delivery": delivery,
                "route": route.value if route else None,
                "message": message_id,
                "id": alert,
            },
        )
        if stored is not None or urgent is not None:
            session.add(
                YtCommentRead(
                    video_id=fake_video(number),
                    first_read_at=READ if stored is not None else None,
                    first_stored=stored,
                    first_total=2 if stored is not None else None,
                    second_read_at=second[0] if second else None,
                    second_stored=second[1] if second else None,
                    second_total=2 if second else None,
                    urgent_read_at=urgent[0] if urgent else None,
                    urgent_stored=urgent[1] if urgent else None,
                    urgent_total=2 if urgent else None,
                )
            )
    return alert


async def alerted_video(
    database: Database,
    number: int,
    *,
    lang: YtLang,
    route: YtAlertRoute,
) -> int:
    """A video alerted about to its topic, its comments read: a thread or
    two stored. Returns the alert's id."""
    alert = await a_video(database, number, lang=lang, route=route)
    async with database.session() as session:
        for position, (name, likes) in enumerate((("0001", 30), ("0002", 3))):
            session.add(
                YtRawCommentThread(
                    video_id=fake_video(number),
                    thread_id=f"fakethread{name}",
                    position=position,
                    read_at=READ,
                    payload={
                        "id": f"fakethread{name}",
                        "snippet": {
                            "topLevelComment": {
                                "snippet": {
                                    "textDisplay": f"a fake comment {name}",
                                    "likeCount": likes,
                                    "by_video_owner": False,
                                }
                            },
                            "totalReplyCount": 0,
                        },
                    },
                )
            )
    return alert


async def videos_due(
    database: Database, route: YtAlertRoute, *, limit: int = 10
) -> list[int]:
    async with database.session() as session:
        return [
            due.alert_id
            for due in await due_videos(session, route=route, limit=limit)
        ]


# --- Telegram --------------------------------------------------------


async def test_an_alert_sent_on_its_own_is_due(database: Database) -> None:
    await a_post(database)
    alert = await an_alert(database)

    assert await posts_due(database) == [alert]
    async with database.session() as session:
        (due,) = await due_posts(session, limit=10)
    assert due.message_id == MESSAGE
    assert due.read_at == READ


async def test_an_alert_carried_by_a_digest_is_not_due(
    database: Database,
) -> None:
    await a_post(database)
    await an_alert(database, delivery="digest")

    assert await posts_due(database) == []


@pytest.mark.parametrize(
    "delivered",
    [
        {"delivery": None, "message_id": None},
        {"message_id": None},
    ],
    ids=["never sent", "sent before messages were kept"],
)
async def test_an_alert_without_a_message_gets_no_button(
    database: Database, delivered: dict[str, Any]
) -> None:
    await a_post(database)
    await an_alert(database, **delivered)

    assert await posts_due(database) == []


async def test_a_fold_gets_no_button(database: Database) -> None:
    """The fold was told through its head's message and keeps none. The
    head's own post is due, the folded one is not."""
    await a_post(database, POST + 1)
    head = await an_alert(database, POST + 1)
    await a_post(database)
    await an_alert(
        database,
        kind="reaction_spike",
        delivery="folded",
        message_id=None,
        folded_into=head,
    )

    assert await posts_due(database) == [head]


async def test_a_post_without_a_reading_is_not_due(database: Database) -> None:
    await a_post(database, stored=None)
    await an_alert(database)

    assert await posts_due(database) == []


async def test_a_reading_that_stored_nothing_is_not_due(
    database: Database,
) -> None:
    await a_post(database, stored=0)
    await an_alert(database)

    assert await posts_due(database) == []


async def test_a_thread_the_second_reading_found_empty_is_not_due(
    database: Database,
) -> None:
    """The button promises what a press will show, and the newest reading
    has nothing to show."""
    await a_post(database, second=(AGAIN, 0))
    await an_alert(database)

    assert await posts_due(database) == []


async def test_a_top_the_first_reading_missed_is_due_on_the_second(
    database: Database,
) -> None:
    await a_post(database, stored=0, second=(AGAIN, 3))
    alert = await an_alert(database)

    assert await posts_due(database) == [alert]
    async with database.session() as session:
        (due,) = await due_posts(session, limit=10)
    assert due.read_at == AGAIN


async def test_every_alert_of_its_own_is_due(database: Database) -> None:
    await a_post(database)
    first = await an_alert(database)
    second = await an_alert(database, kind="reaction_spike")

    assert await posts_due(database) == [first, second]


async def test_a_marked_alert_is_not_due_again_and_the_other_still_is(
    database: Database,
) -> None:
    await a_post(database)
    first = await an_alert(database)
    second = await an_alert(database, kind="reaction_spike")

    async with database.session() as session:
        await mark_post_button(session, first, at=NOW)

    assert await posts_due(database) == [second]


async def test_the_oldest_reading_is_first_and_no_more_than_asked(
    database: Database,
) -> None:
    await a_post(database, POST, read_at=READ)
    await a_post(database, POST + 1, read_at=READ - timedelta(hours=2))
    await a_post(database, POST + 2, read_at=READ - timedelta(hours=1))
    for msg_id in (POST, POST + 1, POST + 2):
        await an_alert(database, msg_id)

    assert await posts_due(database, limit=2) == [2, 3]


# --- YouTube ---------------------------------------------------------


async def test_a_video_with_a_reading_and_an_alert_is_due(
    database: Database,
) -> None:
    alert = await a_video(database, 1, lang=YtLang.EN, route=YtAlertRoute.EN)

    assert await videos_due(database, YtAlertRoute.EN) == [alert]


async def test_each_topic_sees_its_own_route(database: Database) -> None:
    en = await a_video(database, 1, lang=YtLang.EN, route=YtAlertRoute.EN)
    ru = await a_video(database, 2, lang=YtLang.RU, route=YtAlertRoute.RU)

    assert await videos_due(database, YtAlertRoute.EN) == [en]
    assert await videos_due(database, YtAlertRoute.RU) == [ru]


@pytest.mark.parametrize(
    "delivered",
    [
        {"delivery": "digest"},
        {"delivery": "excluded", "message_id": None},
        {"delivery": None, "message_id": None, "delivered_at": None},
        {"message_id": None},
    ],
    ids=["digest", "no topic takes it", "never sent", "no message kept"],
)
async def test_no_other_alert_of_a_video_is_due(
    database: Database, delivered: dict[str, Any]
) -> None:
    await a_video(
        database, 1, lang=YtLang.EN, route=YtAlertRoute.EN, **delivered
    )

    assert await videos_due(database, YtAlertRoute.EN) == []


async def test_a_marked_video_alert_is_not_due_again(
    database: Database,
) -> None:
    alert = await a_video(database, 1, lang=YtLang.EN, route=YtAlertRoute.EN)
    async with database.session() as session:
        await mark_video_button(session, alert, at=NOW)

    assert await videos_due(database, YtAlertRoute.EN) == []


async def test_only_a_reading_that_stored_something_makes_it_due(
    database: Database,
) -> None:
    """Nothing read, a first reading that stored nothing, a second that
    found the thread empty: none is due. A second reading that stored
    something after a first that stored nothing is."""
    due = YtAlertRoute.EN
    await a_video(database, 1, lang=YtLang.EN, route=due, stored=None)
    await a_video(database, 2, lang=YtLang.EN, route=due, stored=0)
    await a_video(database, 3, lang=YtLang.EN, route=due, second=(AGAIN, 0))
    later = await a_video(
        database, 4, lang=YtLang.EN, route=due, stored=0, second=(AGAIN, 3)
    )

    assert await videos_due(database, due) == [later]


async def test_an_urgent_reading_alone_makes_it_due(
    database: Database,
) -> None:
    """A young video whose only reading is the urgent one: the button
    promises what that reading stored."""
    alert = await a_video(
        database,
        1,
        lang=YtLang.EN,
        route=YtAlertRoute.EN,
        stored=None,
        urgent=(READ, 12),
    )

    assert await videos_due(database, YtAlertRoute.EN) == [alert]


async def test_a_newer_scheduled_reading_governs_over_an_urgent_one(
    database: Database,
) -> None:
    """The 7-day reading stored nothing after the urgent one stored ten:
    the newest reading is what a press would show, and it is empty."""
    await a_video(
        database,
        1,
        lang=YtLang.EN,
        route=YtAlertRoute.EN,
        stored=0,
        urgent=(READ - timedelta(hours=1), 10),
    )

    assert await videos_due(database, YtAlertRoute.EN) == []


async def test_an_urgent_reading_newer_than_an_empty_one_makes_it_due(
    database: Database,
) -> None:
    alert = await a_video(
        database,
        1,
        lang=YtLang.EN,
        route=YtAlertRoute.EN,
        stored=0,
        urgent=(READ + timedelta(hours=1), 4),
    )

    assert await videos_due(database, YtAlertRoute.EN) == [alert]


def test_the_ids_are_the_shape_youtubes_are() -> None:
    """The seeds name channels and videos as YouTube would."""
    assert len(fake_channel(1)) == 24
    assert len(fake_video(1)) == 11
