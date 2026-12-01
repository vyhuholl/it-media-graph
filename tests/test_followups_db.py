"""Which alerted posts and videos are due an answer with their top
comments, and the record of one: `db/followups.py` against real Postgres,
on synthetic rows.

A post or video is due when its first comments reading stored something,
an alert about it was delivered with its message kept — as the bot
records it — and none of its alerts has been answered. Ids are small and
patterned: no real channel, post, comment or video has them.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from yt_alert_seed import fake_channel, fake_video, seed_alert, seed_channel

from itgraph.db.followups import (
    due_posts,
    due_videos,
    mark_post_answered,
    mark_video_answered,
)
from itgraph.db.models import YtAlertRoute, YtCommentRead, YtLang
from itgraph.db.session import Database

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
CHANNEL = 3001
POST = 700
# The id of the message that carried an alert, as the bot kept it.
MESSAGE = 7001
READ = NOW - timedelta(hours=1)


async def a_post(
    database: Database,
    msg_id: int = POST,
    *,
    stored: int | None = 2,
    read_at: datetime = READ,
) -> None:
    """A seed channel's post — the channel once — and, unless ``stored``
    is None, a first reading of its comments that stored that many."""
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO tg_channels (tg_id, username, title, "
                "discovered_via, status) VALUES (:id, 'fake_followups', "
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


async def posts_due(database: Database, *, limit: int = 10) -> list[int]:
    """The alerts to be answered, in the order the pass would take them."""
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
    stored: int | None = 2,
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
                "at": NOW - timedelta(minutes=30),
                "delivery": delivery,
                "route": route.value if route else None,
                "message": message_id,
                "id": alert,
            },
        )
        if stored is not None:
            session.add(
                YtCommentRead(
                    video_id=fake_video(number),
                    first_read_at=READ,
                    first_stored=stored,
                    first_total=2,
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


async def test_a_post_with_a_reading_and_an_alert_of_its_own_is_due(
    database: Database,
) -> None:
    await a_post(database)
    alert = await an_alert(database)

    assert await posts_due(database) == [alert]
    async with database.session() as session:
        (due,) = await due_posts(session, limit=10)
    assert due.message_id == MESSAGE
    assert due.read_at == READ


async def test_a_post_whose_alert_came_in_a_digest_is_due(
    database: Database,
) -> None:
    await a_post(database)
    alert = await an_alert(database, delivery="digest")

    assert await posts_due(database) == [alert]


@pytest.mark.parametrize(
    "delivered",
    [
        {"delivery": None, "message_id": None},
        {"message_id": None},
    ],
    ids=["never sent", "sent before messages were kept"],
)
async def test_an_alert_without_a_message_is_not_answered(
    database: Database, delivered: dict[str, Any]
) -> None:
    await a_post(database)
    await an_alert(database, **delivered)

    assert await posts_due(database) == []


async def test_a_fold_is_not_answered(database: Database) -> None:
    """The head was the message; the fold was told through it and keeps
    none. The head's own post is answered, the folded post is not."""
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


async def test_of_two_alerts_of_its_own_the_later_is_answered(
    database: Database,
) -> None:
    await a_post(database)
    await an_alert(database)
    later = await an_alert(database, kind="reaction_spike")

    assert await posts_due(database) == [later]


async def test_an_alert_of_its_own_is_answered_before_a_digests(
    database: Database,
) -> None:
    await a_post(database)
    own = await an_alert(database)
    await an_alert(database, kind="reaction_spike", delivery="digest")

    assert await posts_due(database) == [own]


async def test_nothing_of_a_post_is_due_once_any_of_its_alerts_is_answered(
    database: Database,
) -> None:
    await a_post(database)
    first = await an_alert(database)
    await an_alert(database, kind="reaction_spike")

    async with database.session() as session:
        await mark_post_answered(session, first, at=NOW)

    assert await posts_due(database) == []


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


async def test_an_excluded_alert_is_not_answered(database: Database) -> None:
    await a_video(
        database,
        1,
        lang=YtLang.EN,
        route=YtAlertRoute.EN,
        delivery="excluded",
        message_id=None,
    )

    assert await videos_due(database, YtAlertRoute.EN) == []


async def test_a_video_is_answered_once(database: Database) -> None:
    alert = await a_video(database, 1, lang=YtLang.EN, route=YtAlertRoute.EN)
    async with database.session() as session:
        await mark_video_answered(session, alert, at=NOW)

    assert await videos_due(database, YtAlertRoute.EN) == []


async def test_a_video_whose_reading_stored_nothing_is_not_due(
    database: Database,
) -> None:
    await a_video(database, 1, lang=YtLang.EN, route=YtAlertRoute.EN, stored=0)

    assert await videos_due(database, YtAlertRoute.EN) == []


def test_the_ids_are_the_shape_youtubes_are() -> None:
    """The seeds name channels and videos as YouTube would."""
    assert len(fake_channel(1)) == 24
    assert len(fake_video(1)) == 11
