"""Which alerts are due a summary written into the message that carried
them, and the record of one: the due statement and the mark of
`db/yt_alerts.py` against real Postgres, on synthetic rows.

An alert is due when it was sent on its own with its message kept — as
the bot records it — carries no mark, and a summary of its video was
stored after it was delivered. Ids are small and patterned: no real
channel, video or summary is here.
"""

from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from test_alert_buttons_db import MESSAGE, NOW, a_video
from yt_alert_seed import fake_channel, fake_video
from yt_summaries_seed import store_track, written

from itgraph.db.models import YtAlertRoute, YtLang, YtVideoSummary
from itgraph.db.session import Database
from itgraph.db.yt_alerts import mark_summary_added, summaries_due

EN, RU = YtAlertRoute.EN, YtAlertRoute.RU
# The alert went two days before NOW; its video's summary was stored a
# day later.
DELIVERED = NOW - timedelta(days=2)
SUMMARIZED = NOW - timedelta(days=1)
SUMMARY = "An invented summary."
# The reading the seeders score an alert on.
SCORED = NOW - timedelta(hours=1)


async def an_alerted_video(
    database: Database,
    number: int = 1,
    *,
    lang: YtLang = YtLang.EN,
    route: YtAlertRoute = EN,
    summarized_at: datetime | None = SUMMARIZED,
    delivered_at: datetime | None = DELIVERED,
    stored: int | None = None,
    **delivered: Any,
) -> int:
    """A seed channel's video with an alert about it, delivered to
    ``route`` as said, and a summary of the video stored at
    ``summarized_at`` — none where that is None; ``stored`` a first
    reading of its comments that stored that many. Returns the alert's
    id."""
    alert = await a_video(
        database,
        number,
        lang=lang,
        route=route,
        stored=stored,
        delivered_at=delivered_at,
        **delivered,
    )
    if summarized_at is not None:
        await store_track(database, fake_video(number))
        await written(
            database, fake_video(number), text=SUMMARY, at=summarized_at
        )
    return alert


async def another_alert(
    database: Database,
    number: int,
    *,
    message_id: int,
    delivered_at: datetime = DELIVERED,
) -> int:
    """One more alert about the video, on another signal and sent on its
    own with its message kept, at ``delivered_at``. Returns its id."""
    async with database.session() as session:
        return int(
            await session.scalar(
                text(
                    "INSERT INTO yt_alerts (kind, video_id, scored_at, band, "
                    "value, raised_at, delivered_at, delivery, route, "
                    "message_id) VALUES ('like_spike', :video, :scored, 1, "
                    "4.2, :raised, :delivered, 'direct', 'en', :message) "
                    "RETURNING id"
                ),
                {
                    "video": fake_video(number),
                    "scored": SCORED,
                    "raised": SCORED,
                    "delivered": delivered_at,
                    "message": message_id,
                },
            )
        )


async def summarized_again(
    database: Database, number: int, *, at: datetime
) -> None:
    """The video's summary made again, as the pass stores one: the row
    written over, with a later moment."""
    async with database.session() as session:
        stored = await session.get(YtVideoSummary, fake_video(number))
        assert stored is not None
        stored.text = "A summary made again."
        stored.summarized_at = at


async def due(
    database: Database, route: YtAlertRoute = EN, *, limit: int = 10
) -> list[int]:
    """The alerts due a summary in ``route``, in the order the pass would
    take them."""
    async with database.session() as session:
        return [
            one.id for one in await summaries_due(session, route, limit=limit)
        ]


async def when_added(database: Database, alert: int) -> datetime | None:
    """The moment kept on the alert, once a summary was written in."""
    async with database.session() as session:
        return await session.scalar(
            text("SELECT summary_added_at FROM yt_alerts WHERE id = :id"),
            {"id": alert},
        )


async def test_an_alert_sent_without_a_summary_is_due_once_one_is_stored(
    database: Database,
) -> None:
    alert = await an_alerted_video(database)

    assert await due(database) == [alert]
    async with database.session() as session:
        (one,) = await summaries_due(session, EN, limit=10)
    # What its message is rendered from, and the message itself.
    assert one.id == alert
    assert one.video_id == fake_video(1)
    assert one.message_id == MESSAGE
    assert one.delivered_at == DELIVERED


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
    await an_alerted_video(database, **delivered)

    assert await due(database) == []


async def test_a_fold_is_not_due(database: Database) -> None:
    """The fold was told through its head's message and keeps none. The
    head's own video is due; the folded alert about the other video is
    not, its video summarized as it is."""
    head = await an_alerted_video(database, 1)
    fold = await an_alerted_video(
        database, 2, delivery="folded", message_id=None
    )
    async with database.session() as session:
        await session.execute(
            text("UPDATE yt_alerts SET folded_into = :head WHERE id = :fold"),
            {"head": head, "fold": fold},
        )

    assert await due(database) == [head]


async def test_an_alert_that_carried_its_summary_is_not_due(
    database: Database,
) -> None:
    """The summary was stored before the alert was delivered: it was in
    the message when the message went."""
    await an_alerted_video(
        database, summarized_at=DELIVERED - timedelta(minutes=1)
    )

    assert await due(database) == []


async def test_a_video_with_no_summary_is_not_due(database: Database) -> None:
    await an_alerted_video(database, summarized_at=None)

    assert await due(database) == []


async def test_a_marked_alert_is_not_due_again_when_the_video_is_summarized_again(
    database: Database,
) -> None:
    alert = await an_alerted_video(database)
    async with database.session() as session:
        await mark_summary_added(session, alert, at=NOW)
    await summarized_again(database, 1, at=NOW - timedelta(hours=1))

    assert await when_added(database, alert) == NOW
    assert await due(database) == []


async def test_every_alert_of_its_own_is_due(database: Database) -> None:
    views = await an_alerted_video(database)
    likes = await another_alert(database, 1, message_id=MESSAGE + 1)

    assert await due(database) == [views, likes]


async def test_each_topic_sees_its_own_route(database: Database) -> None:
    en = await an_alerted_video(database, 1)
    ru = await an_alerted_video(database, 2, lang=YtLang.RU, route=RU)

    assert await due(database, EN) == [en]
    assert await due(database, RU) == [ru]


async def test_the_oldest_delivery_is_first_and_no_more_than_asked(
    database: Database,
) -> None:
    # Each delivered before its video's summary was stored.
    newest = await an_alerted_video(
        database, 1, delivered_at=SUMMARIZED - timedelta(hours=1)
    )
    oldest = await an_alerted_video(
        database, 2, delivered_at=NOW - timedelta(days=3)
    )
    middle = await an_alerted_video(database, 3)

    assert await due(database) == [oldest, middle, newest]
    assert await due(database, limit=2) == [oldest, middle]


def test_the_ids_are_the_shape_youtubes_are() -> None:
    """The seeds name channels and videos as YouTube would."""
    assert len(fake_channel(1)) == 24
    assert len(fake_video(1)) == 11
