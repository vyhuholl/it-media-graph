"""The bot's aiogram binding for subscribers: who is admitted, and /start.

Driven through a real dispatcher with an offline bot, as `test_bot_handlers`
does, and reusing its harness: what matters is the outcome for a chat, not
that a filter was written.
"""

from aiogram.dispatcher.event.bases import UNHANDLED
from sqlalchemy import text
from test_alert_buttons_db import alerted_video
from test_bot_handlers import command_from, feed, press_from

from itgraph.config import settings
from itgraph.db.models import YtAlertRoute, YtLang
from itgraph.db.session import Database

CHAT = 4242
SUBSCRIBER = 777000111
STRANGER = 9999


async def subscribers(database_url: str) -> list[str]:
    database = Database(database_url)
    try:
        async with database.session() as session:
            rows = await session.execute(
                text("SELECT subscriber FROM bot_subscribers")
            )
            return list(rows.scalars())
    finally:
        await database.dispose()


async def test_a_listed_start_is_answered_and_recorded(
    database_url: str, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "bot_subscriber_ids", (SUBSCRIBER,))

    _, session = await feed(
        database_url, command_from(SUBSCRIBER, text="/start")
    )

    assert len(session.sent) == 1
    assert "Готово" in session.sent[0]
    assert len(await subscribers(database_url)) == 1


async def test_a_stranger_s_start_does_nothing(
    database_url: str, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "bot_subscriber_ids", (SUBSCRIBER,))

    outcome, session = await feed(
        database_url, command_from(STRANGER, text="/start")
    )

    assert outcome is UNHANDLED
    assert session.sent == []
    assert await subscribers(database_url) == []


async def test_a_stranger_s_press_does_nothing(
    database_url: str, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "bot_subscriber_ids", (SUBSCRIBER,))

    outcome, session = await feed(
        database_url, press_from(STRANGER, data="yt:1")
    )

    assert outcome is UNHANDLED
    assert session.calls == []


async def test_a_start_in_the_alert_chat_starts_nothing(
    database_url: str, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "bot_subscriber_ids", (SUBSCRIBER,))

    _, session = await feed(
        database_url,
        command_from(CHAT, text="/start", kind="supergroup"),
    )

    assert session.sent == []
    assert await subscribers(database_url) == []


async def test_a_press_in_a_listed_chat_is_answered_there(
    database_url: str, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "bot_subscriber_ids", (SUBSCRIBER,))
    alert = await alerted_video(
        Database(database_url), 1, lang=YtLang.EN, route=YtAlertRoute.EN
    )

    _, session = await feed(
        database_url, press_from(SUBSCRIBER, data=f"yt:{alert}")
    )

    sent = [
        method
        for method in session.calls
        if type(method).__name__ == "SendMessage"
    ]
    assert sent
    assert sent[0].chat_id == SUBSCRIBER
    assert "a fake comment" in sent[0].text
