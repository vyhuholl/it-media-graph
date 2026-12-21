"""The aiogram binding.

Deliberately the thinnest module in the change, so this file is short.
What it does cover is what only this layer decides: which chats are
answered at all, which spellings of a command count, which topic a reply
lands in, and which chats the bot refuses to start with.

The command-spelling case is here because getting it wrong fails in the
worst available direction — correctly in a private chat, silently in a
group, so the bug ships and surfaces the day the alerts are shared.
"""

import logging
from collections.abc import AsyncGenerator, Awaitable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.session.base import BaseSession
from aiogram.client.telegram import PRODUCTION
from aiogram.dispatcher.event.bases import UNHANDLED
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import GetChat, TelegramMethod
from aiogram.types import (
    CallbackQuery,
    Chat,
    ChatFullInfo,
    InaccessibleMessage,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MaybeInaccessibleMessage,
    Message,
    MessageEntity,
    Update,
    User,
)
from pydantic import HttpUrl
from sqlalchemy import text
from test_alert_buttons_db import (
    READ,
    a_post,
    a_read_post,
    alerted_video,
    an_alert,
    kept,
    read_again,
)

from itgraph.bot import handlers
from itgraph.bot.app import Edit
from itgraph.bot.destinations import Destination, Platform
from itgraph.bot.handlers import (
    BotSender,
    ChatUnreachableError,
    build_bot,
    build_dispatcher,
    check_chats,
)
from itgraph.db.models import YtAlertRoute, YtLang
from itgraph.db.session import Database

# One alert chat: every destination is a topic of it.
CHAT = 4242
STRANGER = 9999
TOPIC_EN = 11
TOPIC_RU = 12
BOT_NAME = "itgraph_alerts_bot"


TOKEN = "42:test-bot-token"


def destination(
    key: str,
    platform: Platform,
    chat_id: int,
    topic_id: int | None = None,
    route: YtAlertRoute | None = None,
) -> Destination:
    return Destination(
        key=key,
        platform=platform,
        chat_id=chat_id,
        topic_id=topic_id,
        daily_cap=20,
        quiet_from=0,
        quiet_to=0,
        digest_hour=9,
        zone="Europe/Moscow",
        route=route,
    )


TELEGRAM = destination("telegram", Platform.TELEGRAM, CHAT)
YOUTUBE_EN = destination(
    "youtube_en", Platform.YOUTUBE, CHAT, TOPIC_EN, YtAlertRoute.EN
)
YOUTUBE_RU = destination(
    "youtube_ru", Platform.YOUTUBE, CHAT, TOPIC_RU, YtAlertRoute.RU
)
ALL = [TELEGRAM, YOUTUBE_EN, YOUTUBE_RU]


def test_the_bot_api_is_telegrams_own_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(handlers.settings, "telegram_bot_api_url", None)

    assert build_bot(TOKEN).session.api == PRODUCTION


def test_a_given_address_reaches_the_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        handlers.settings,
        "telegram_bot_api_url",
        HttpUrl("http://stub.invalid:8081/"),
    )

    api = build_bot(TOKEN).session.api

    assert api.base == "http://stub.invalid:8081/bot{token}/{method}"


ADMIN = 700099


def command_from(
    chat_id: int,
    *,
    text: str,
    kind: str = "private",
    topic: int | None = None,
    user_id: int | None = None,
) -> Update:
    """A command from some chat, as aiogram would deliver it."""
    sender_id = (
        user_id
        if user_id is not None
        else (ADMIN if kind != "private" else chat_id)
    )
    return Update(
        update_id=1,
        message=Message(
            message_id=1,
            date=datetime(2026, 8, 4, 12, 0, tzinfo=UTC),
            chat=Chat(id=chat_id, type=kind, is_forum=topic is not None),
            from_user=User(id=sender_id, is_bot=False, first_name="someone"),
            text=text,
            message_thread_id=topic,
            is_topic_message=topic is not None or None,
            entities=[
                MessageEntity(
                    type="bot_command", offset=0, length=len(text.split()[0])
                )
            ],
        ),
    )


def press_from(
    chat_id: int,
    *,
    data: str,
    user_id: int | None = None,
    chat_type: str = "supergroup",
) -> Update:
    """A press on a button under one of the bot's messages."""
    sender_id = user_id if user_id is not None else ADMIN
    return Update(
        update_id=2,
        callback_query=CallbackQuery(
            id="1",
            from_user=User(id=sender_id, is_bot=False, first_name="someone"),
            chat_instance="1",
            data=data,
            message=Message(
                message_id=33,
                date=datetime(2026, 8, 4, 12, 0, tzinfo=UTC),
                chat=Chat(id=chat_id, type=chat_type),
                text="an offer's card",
            ),
        ),
    )


class OfflineSession(BaseSession):
    """Records what the bot asked of the Bot API instead of asking it.

    No network in tests is a project rule, and here it also buys the
    stronger assertion: the handler is proved to have produced a reply,
    not merely to have been selected by a filter. ``chats`` is what
    `getChat` answers, by id; any other id is refused as Telegram refuses
    a chat the bot is not in.
    """

    def __init__(self, chats: dict[int, bool] | None = None) -> None:
        super().__init__()
        self.calls: list[TelegramMethod[Any]] = []
        self.chats = chats or {}

    @property
    def sent(self) -> list[str]:
        return [
            getattr(method, "text", "")
            for method in self.calls
            if type(method).__name__ == "SendMessage"
        ]

    async def close(self) -> None:
        return None

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,
    ) -> Any:
        self.calls.append(method)
        if isinstance(method, GetChat):
            chat_id = int(method.chat_id)
            if chat_id not in self.chats:
                raise TelegramBadRequest(method, "Bad Request: chat not found")
            return ChatFullInfo(
                id=chat_id,
                type="supergroup",
                is_forum=self.chats[chat_id],
                accent_color_id=0,
                max_reaction_count=11,
                accepted_gift_types={
                    "unlimited_gifts": False,
                    "limited_gifts": False,
                    "unique_gifts": False,
                    "premium_subscription": False,
                    "gifts_from_channels": False,
                },
            )
        if type(method).__name__ in {
            "AnswerCallbackQuery",
            "EditMessageReplyMarkup",
        }:
            return True
        return Message(
            message_id=2,
            date=datetime(2026, 8, 4, 12, 0, tzinfo=UTC),
            chat=Chat(id=CHAT, type="private"),
        )

    async def stream_content(
        self,
        url: str,
        headers: dict[str, Any] | None = None,
        timeout: int = 30,
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ) -> AsyncGenerator[bytes]:
        yield b""  # pragma: no cover - never streamed here


def bot_on(session: OfflineSession) -> Bot:
    """The bot on a session of the caller's, knowing its own name.

    ``Command`` validates a `/status@name` mention against the bot's
    username, which it would otherwise fetch over the network. Seeding
    the cache keeps this offline while still exercising the mention path
    — which is the point, because that is the form a group sends.
    """
    bot = Bot(token="1:test-bot-token-not-a-real-one", session=session)
    bot._me = User(id=1, is_bot=True, first_name="itgraph", username=BOT_NAME)
    return bot


def offline_bot(chats: dict[int, bool] | None = None) -> Bot:
    """A bot that neither reaches the network nor asks who it is."""
    return bot_on(OfflineSession(chats))


async def feed(
    database_url: str,
    update: Update,
    *,
    bot: Bot | None = None,
    destinations: list[Destination] | None = None,
    admin_id: int = ADMIN,
) -> tuple[object, OfflineSession]:
    """Drive one update through a real dispatcher — of the configured
    destinations, on a bot of the caller's where one is given. Returns the
    outcome and what the bot asked of the Bot API."""
    database = Database(database_url)
    try:
        dispatcher = build_dispatcher(
            database, destinations or ALL, admin_id=admin_id
        )
        bot = bot if bot is not None else offline_bot()
        session: OfflineSession = bot.session  # type: ignore[assignment]
        try:
            outcome = await dispatcher.feed_update(bot, update)
        finally:
            await bot.session.close()
        return outcome, session
    finally:
        await database.dispose()


async def status(
    database_url: str,
    chat_id: int = CHAT,
    *,
    text: str = "/status",
    kind: str = "private",
    topic: int | None = None,
    user_id: int | None = None,
) -> tuple[object, list[str]]:
    sender_id = (
        user_id
        if user_id is not None
        else (ADMIN if chat_id == CHAT else chat_id)
    )
    outcome, session = await feed(
        database_url,
        command_from(
            chat_id, text=text, kind=kind, topic=topic, user_id=sender_id
        ),
    )
    return outcome, session.sent


async def test_a_stranger_is_not_answered(database_url: str) -> None:
    """The guarantee that cannot be checked anywhere else.

    Driven through the dispatcher rather than asserted structurally,
    because what matters is the outcome: an outsider asking `/status`
    learns nothing about the inventory.
    """
    outcome, replies = await status(database_url, STRANGER)

    # `UNHANDLED` is aiogram's way of saying no handler matched.
    assert outcome is UNHANDLED
    assert replies == []


async def test_status_answers_in_a_private_chat(database_url: str) -> None:
    _, replies = await status(database_url)

    assert len(replies) == 1
    assert "оповещений всего" in replies[0]


@pytest.mark.parametrize(
    "text", [f"/status@{BOT_NAME}", "/status"], ids=["mentioned", "plain"]
)
async def test_status_answers_in_a_group_however_it_is_addressed(
    database_url: str, text: str
) -> None:
    """The bug this replaced: an exact match on `"/status"`.

    Telegram requires a command in a group to name the bot, and with
    privacy mode on — the default — that is the only form the bot is
    handed at all. An equality test therefore worked in a private chat
    and rejected precisely what a group sends, which is the way round
    that ships.
    """
    _, replies = await status(database_url, text=text, kind="supergroup")

    assert len(replies) == 1


async def test_a_command_for_another_bot_is_not_answered(
    database_url: str,
) -> None:
    """Two bots in one group must not both reply."""
    outcome, replies = await status(
        database_url, text="/status@some_other_bot", kind="supergroup"
    )

    assert outcome is UNHANDLED
    assert replies == []


# --- the chat's topics ---


async def test_the_youtube_chat_is_told_about_youtube(
    database_url: str,
) -> None:
    _, replies = await status(
        database_url, CHAT, kind="supergroup", topic=TOPIC_RU
    )

    (reply,) = replies
    assert "оповещений YouTube всего: 0" in reply
    assert "RU: не доставлено 0" in reply
    # One chat carries both platforms; the Telegram section is included.
    assert "каналов в очереди опроса" in reply


async def test_the_answer_lands_in_the_topic_it_was_asked_in(
    database_url: str,
) -> None:
    _, session = await feed(
        database_url,
        command_from(CHAT, text="/status", kind="supergroup", topic=TOPIC_RU),
    )

    (sent,) = [m for m in session.calls if type(m).__name__ == "SendMessage"]
    assert getattr(sent, "message_thread_id", None) == TOPIC_RU


async def test_general_is_answered_too(database_url: str) -> None:
    """Any topic of a configured chat, and General has no topic id."""
    outcome, replies = await status(database_url, CHAT, kind="supergroup")

    assert outcome is not UNHANDLED
    assert len(replies) == 1


# --- strangers --------------------------------------------------------


async def test_a_press_from_a_stranger_is_ignored(database_url: str) -> None:
    outcome, session = await feed(
        database_url, press_from(STRANGER, data="rv:12:seed", user_id=STRANGER)
    )

    assert outcome is UNHANDLED
    assert session.calls == []


async def test_alerts_are_sent_without_buttons_to_their_topic() -> None:
    """The scenario "New alerts carry no buttons" (alert-delivery): an
    alert goes out as an alert, its top-comments button is put under it
    afterwards, by an edit."""
    bot = offline_bot()
    session: OfflineSession = bot.session  # type: ignore[assignment]

    await BotSender(bot).send("an alert", destination=YOUTUBE_EN)

    (sent,) = session.calls
    assert getattr(sent, "chat_id", None) == CHAT
    assert getattr(sent, "message_thread_id", None) == TOPIC_EN
    assert getattr(sent, "reply_markup", None) is None
    # An alert answers nothing.
    assert getattr(sent, "reply_parameters", None) is None
    # An alert keeps its link's preview: YouTube's own card.
    options = getattr(sent, "link_preview_options", None)
    assert getattr(options, "is_disabled", None) is False


async def test_a_list_is_sent_without_a_link_preview() -> None:
    bot = offline_bot()
    session: OfflineSession = bot.session  # type: ignore[assignment]

    await BotSender(bot).send("a list", destination=YOUTUBE_EN, preview=False)

    (sent,) = session.calls
    assert getattr(sent, "message_thread_id", None) == TOPIC_EN
    options = getattr(sent, "link_preview_options", None)
    assert getattr(options, "is_disabled", None) is True


# --- the chats at start ---------------------------------------------


async def test_a_reachable_forum_passes() -> None:
    bot = offline_bot({CHAT: True})

    await check_chats(bot, ALL)


async def test_a_chat_with_topics_that_is_no_forum_is_refused() -> None:
    bot = offline_bot({CHAT: False})

    with pytest.raises(ChatUnreachableError) as refused:
        await check_chats(bot, ALL)

    assert str(refused.value).startswith("ALERT_CHAT_ID: ")


async def test_a_chat_the_bot_is_not_in_is_refused() -> None:
    bot = offline_bot()

    with pytest.raises(ChatUnreachableError) as refused:
        await check_chats(bot, ALL)

    assert str(refused.value).startswith("ALERT_CHAT_ID: ")


# --- what /status can tell apart ------------------------------------


async def raise_one(database_url: str, *, ago: timedelta) -> None:
    """One alert nothing has tried to send, raised some time ago."""
    from sqlalchemy import text

    database = Database(database_url)
    try:
        async with database.session() as session:
            await session.execute(
                text(
                    "INSERT INTO tg_channels (tg_id, username, title, "
                    "discovered_via, status) VALUES "
                    "(1, 'example', 'Example', 'manual', 'seed') "
                    "ON CONFLICT DO NOTHING"
                )
            )
            await session.execute(
                text(
                    "INSERT INTO tg_raw_messages (channel_id, msg_id, payload) "
                    'VALUES (1, 1, \'{"_": "Message"}\'::jsonb) '
                    "ON CONFLICT DO NOTHING"
                )
            )
            await session.execute(
                text(
                    "INSERT INTO tg_alerts (kind, channel_id, msg_id, band, "
                    "value, raised_at) VALUES "
                    "('repost_cascade', 1, 1, 2, 2, :at)"
                ),
                {"at": datetime.now(UTC) - ago},
            )
    finally:
        await database.dispose()


def quiet(hour_from: int, hour_to: int) -> list[Destination]:
    from dataclasses import replace

    return [replace(d, quiet_from=hour_from, quiet_to=hour_to) for d in ALL]


async def status_under(
    database_url: str, destinations: list[Destination]
) -> list[str]:
    database = Database(database_url)
    try:
        dispatcher = build_dispatcher(database, destinations, admin_id=ADMIN)
        bot = offline_bot()
        session: OfflineSession = bot.session  # type: ignore[assignment]
        await dispatcher.feed_update(
            bot, command_from(CHAT, text="/status", user_id=ADMIN)
        )
        return session.sent
    finally:
        await database.dispose()


async def test_status_says_nothing_has_tried_to_send(
    database_url: str,
) -> None:
    """The state that cost an evening: alerts waiting, attempts zero.

    Undelivered-and-failing and undelivered-and-untouched mean opposite
    things — a send that keeps failing against a delivery loop that is
    not running — and only the second is invisible in every other
    signal. The service is `active`, this command answers, and the queue
    does not move.
    """
    await raise_one(database_url, ago=timedelta(hours=7))

    replies = await status_under(database_url, quiet(0, 0))

    assert "попыток не было у 1" in replies[0]
    assert "доставка не работает" in replies[0]


async def test_status_does_not_cry_broken_during_quiet_hours(
    database_url: str,
) -> None:
    """Held is not stuck, and the difference has to be stated.

    Quiet hours leave alerts with no attempts by design. Reporting that
    as a fault would teach the operator to ignore the one line that
    means something.
    """
    # A window of 23 hours from the hour it is now, so the test does not
    # depend on when it runs: 0-23 left 23:00-23:59 outside, and failed then.
    hour = datetime.now(ZoneInfo("Europe/Moscow")).hour
    await raise_one(database_url, ago=timedelta(hours=7))

    replies = await status_under(database_url, quiet(hour, (hour + 23) % 24))

    assert "тихие часы" in replies[0]
    assert "доставка не работает" not in replies[0]


async def test_held_alerts_do_not_read_as_broken(database_url: str) -> None:
    """Held for the digest is waiting by design, and is said to be."""
    from sqlalchemy import text

    await raise_one(database_url, ago=timedelta(hours=7))
    database = Database(database_url)
    try:
        async with database.session() as session:
            await session.execute(text("UPDATE tg_alerts SET held_at = now()"))
    finally:
        await database.dispose()

    replies = await status_under(database_url, quiet(0, 0))

    assert "до дайджеста: 1" in replies[0]
    assert "доставка не работает" not in replies[0]


async def test_status_is_quiet_when_there_is_nothing_waiting(
    database_url: str,
) -> None:
    """A healthy bot says its counts and nothing alarming."""
    replies = await status_under(database_url, quiet(0, 0))

    assert "⚠️" not in replies[0]
    assert "ждут отправки" not in replies[0]


async def test_status_counts_what_was_folded(database_url: str) -> None:
    """ "Raised" overstates the messages there were unless folds are named,
    and a fold waiting for its head is not one more thing undelivered."""
    from sqlalchemy import text

    database = Database(database_url)
    try:
        async with database.session() as session:
            await session.execute(
                text(
                    "INSERT INTO tg_channels (tg_id, username, title, "
                    "discovered_via, status) VALUES "
                    "(1, 'example', 'Example', 'manual', 'seed')"
                )
            )
            await session.execute(
                text(
                    "INSERT INTO tg_raw_messages (channel_id, msg_id, payload) "
                    'VALUES (1, 1, \'{"_": "Message"}\'::jsonb), '
                    '(1, 2, \'{"_": "Message"}\'::jsonb)'
                )
            )
            head = await session.scalar(
                text(
                    "INSERT INTO tg_alerts (kind, channel_id, msg_id, band, "
                    "value) VALUES ('views_spike', 1, 1, 1, 6) RETURNING id"
                )
            )
            await session.execute(
                text(
                    "INSERT INTO tg_alerts (kind, channel_id, msg_id, band, "
                    "value, folded_into) "
                    "VALUES ('views_spike', 1, 2, 1, 5, :h)"
                ),
                {"h": head},
            )
    finally:
        await database.dispose()

    replies = await status_under(database_url, quiet(0, 0))

    assert "свёрнуто в серии: 1" in replies[0]
    assert "не доставлено: 1" in replies[0]


# --- a press on a rising offer's card ---------------------------------

RISING = 2000000001
CARD = (
    '📈 Растёт: <a href="https://t.me/fake_rising">@fake_rising</a>\n'
    "<b>Fake Rising</b>"
)
PRESSER = User(
    id=ADMIN, is_bot=False, first_name="Fakename", username="fake_presser"
)


async def an_offer(database_url: str, *, delivered: bool = True) -> int:
    """A channel offered today, its card sent unless said otherwise."""
    database = Database(database_url)
    try:
        async with database.session() as session:
            await session.execute(
                text(
                    "INSERT INTO tg_channels (tg_id, username, discovered_via) "
                    "VALUES (:id, 'fake_rising', 'forward')"
                ),
                {"id": RISING},
            )
            await session.execute(
                text(
                    "INSERT INTO tg_rising_offer_days (day, computed_at, size) "
                    "VALUES ('2026-11-18', now(), 5)"
                )
            )
            offer_id = await session.scalar(
                text(
                    "INSERT INTO tg_rising_offers (day, channel_id, rank, "
                    "families, families_before, offered_at, delivered_at) "
                    "VALUES ('2026-11-18', :id, 1, 2, 0, now(), "
                    "CASE WHEN :sent THEN now() END) RETURNING id"
                ),
                {"id": RISING, "sent": delivered},
            )
        assert isinstance(offer_id, int)
        return offer_id
    finally:
        await database.dispose()


async def decision_of(database_url: str) -> tuple[Any, ...]:
    database = Database(database_url)
    try:
        async with database.session() as session:
            row = (
                await session.execute(
                    text(
                        "SELECT decision::text, kind::text, "
                        "reject_reason::text, decided_at IS NOT NULL "
                        "FROM tg_rising_offers"
                    )
                )
            ).one()
        return tuple(row)
    finally:
        await database.dispose()


def card_press(chat_id: int, data: str) -> Update:
    """A press on a card, by someone with a name and a username."""
    return Update(
        update_id=3,
        callback_query=CallbackQuery(
            id="2",
            from_user=PRESSER,
            chat_instance="2",
            data=data,
            message=Message(
                message_id=44,
                date=datetime(2026, 11, 18, 8, 0, tzinfo=UTC),
                chat=Chat(id=chat_id, type="supergroup"),
                text="📈 Растёт: @fake_rising\nFake Rising",
                entities=[
                    MessageEntity(
                        type="text_link",
                        offset=11,
                        length=12,
                        url="https://t.me/fake_rising",
                    ),
                    MessageEntity(type="bold", offset=24, length=11),
                ],
            ),
        ),
    )


def calls(session: OfflineSession, name: str) -> list[Any]:
    return [m for m in session.calls if type(m).__name__ == name]


def answered(session: OfflineSession) -> list[str | None]:
    return [
        getattr(m, "text", None) for m in calls(session, "AnswerCallbackQuery")
    ]


def labels(markup: Any) -> list[str]:
    return [button.text for row in markup.inline_keyboard for button in row]


async def press(database_url: str, data: str) -> OfflineSession:
    _, session = await feed(database_url, card_press(CHAT, data))
    return session


async def test_seed_asks_for_a_kind_and_records_nothing(
    database_url: str,
) -> None:
    offer = await an_offer(database_url)

    session = await press(database_url, f"rv:{offer}:seed")

    (edit,) = calls(session, "EditMessageReplyMarkup")
    assert labels(edit.reply_markup)[:2] == ["👤 Личный", "📰 Агрегатор"]
    assert labels(edit.reply_markup)[-1] == "↩️ Назад"
    assert await decision_of(database_url) == (None, None, None, False)


async def test_back_shows_the_three_again(database_url: str) -> None:
    offer = await an_offer(database_url)

    session = await press(database_url, f"rv:{offer}:back")

    (edit,) = calls(session, "EditMessageReplyMarkup")
    assert labels(edit.reply_markup) == [
        "🌱 В сиды",
        "🤔 Может быть",
        "🚫 Отклонить",
    ]
    assert await decision_of(database_url) == (None, None, None, False)


async def test_a_seed_of_a_kind_is_decided_and_said(database_url: str) -> None:
    offer = await an_offer(database_url)

    session = await press(database_url, f"rv:{offer}:kind:media")

    assert await decision_of(database_url) == ("seed", "media", None, True)
    (edit,) = calls(session, "EditMessageText")
    assert edit.text.endswith("\n\n✅ В сиды · медиа")
    assert edit.text.startswith(CARD)
    assert edit.reply_markup is None


async def test_reject_asks_for_a_reason_then_decides(
    database_url: str,
) -> None:
    offer = await an_offer(database_url)

    asked = await press(database_url, f"rv:{offer}:reject")
    (edit,) = calls(asked, "EditMessageReplyMarkup")
    assert "🪙 Крипта" in labels(edit.reply_markup)

    decided = await press(database_url, f"rv:{offer}:reason:crypto")
    assert await decision_of(database_url) == (
        "rejected",
        None,
        "crypto",
        True,
    )
    (said,) = calls(decided, "EditMessageText")
    assert said.text.endswith("🚫 Отклонён · крипта")


async def test_maybe_is_one_press(database_url: str) -> None:
    offer = await an_offer(database_url)

    session = await press(database_url, f"rv:{offer}:maybe")

    assert await decision_of(database_url) == ("maybe", None, None, True)
    (said,) = calls(session, "EditMessageText")
    assert said.text.endswith("🤔 Может быть")


async def test_of_two_presses_one_decision_is_recorded(
    database_url: str,
) -> None:
    offer = await an_offer(database_url)
    await press(database_url, f"rv:{offer}:kind:media")

    late = await press(database_url, f"rv:{offer}:reason:crypto")

    assert await decision_of(database_url) == ("seed", "media", None, True)
    assert answered(late) == ["уже размечено"]
    (said,) = calls(late, "EditMessageText")
    assert said.text.endswith("✅ В сиды · медиа")


async def test_a_step_on_a_decided_card_is_told_so(database_url: str) -> None:
    offer = await an_offer(database_url)
    await press(database_url, f"rv:{offer}:maybe")

    late = await press(database_url, f"rv:{offer}:seed")

    assert answered(late) == ["уже размечено"]
    assert calls(late, "EditMessageReplyMarkup") == []


@pytest.mark.parametrize("delivered", [True, False], ids=["unknown", "unsent"])
async def test_an_offer_the_bot_did_not_send_decides_nothing(
    database_url: str, delivered: bool
) -> None:
    offer = await an_offer(database_url, delivered=delivered)
    target = offer + 1 if delivered else offer

    session = await press(database_url, f"rv:{target}:maybe")

    assert answered(session) == ["нет такого предложения"]
    assert await decision_of(database_url) == (None, None, None, False)
    assert calls(session, "EditMessageText") == []


async def test_nobody_who_pressed_is_recorded(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    offer = await an_offer(database_url)

    with caplog.at_level(logging.DEBUG):
        await press(database_url, f"rv:{offer}:kind:media")

    database = Database(database_url)
    try:
        async with database.session() as session:
            row = await session.scalar(
                text("SELECT o::text FROM tg_rising_offers o")
            )
    finally:
        await database.dispose()
    assert isinstance(row, str)
    for trace in (str(PRESSER.id), "Fakename", "fake_presser"):
        assert trace not in row
        assert trace not in caplog.text


# --- an edit that puts a keyboard under a message ----------------------

KEYBOARD = ((("👄 Топ комментариев", "yt:5"),),)


class Refusing(OfflineSession):
    """The offline session, refusing what it is told to, as Telegram
    would: an edit, with the description given, or a send."""

    def __init__(self, *, edit: str | None = None, send: bool = False) -> None:
        super().__init__()
        self.edit = edit
        self.send = send

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,
    ) -> Any:
        kind = type(method).__name__
        if (
            kind in {"EditMessageReplyMarkup", "EditMessageText"}
            and self.edit is not None
        ):
            self.calls.append(method)
            raise TelegramBadRequest(method, f"Bad Request: {self.edit}")
        if kind == "SendMessage" and self.send:
            self.calls.append(method)
            raise TelegramNetworkError(method, "telegram is unreachable")
        return await super().make_request(bot, method, timeout)


async def test_an_edit_puts_a_keyboard_under_a_message() -> None:
    bot = offline_bot()
    session: OfflineSession = bot.session  # type: ignore[assignment]

    outcome = await BotSender(bot).edit_keyboard(YOUTUBE_EN, 5, KEYBOARD)

    assert outcome is Edit.PUT
    (edit,) = session.calls
    assert edit.chat_id == CHAT
    assert edit.message_id == 5
    assert labels(edit.reply_markup) == ["👄 Топ комментариев"]
    assert edit.reply_markup.inline_keyboard[0][0].callback_data == "yt:5"


# What a summary written into an alert's message reads as, to the line
# before its link.
TEXT = (
    "📝 <i>An invented summary.</i>\n\n"
    "https://www.youtube.com/watch?v=fakeVid0001"
)


def carried(bot: Bot, method: TelegramMethod[Any]) -> set[str]:
    """The fields a request would carry to Telegram for ``method``: those
    the session does not leave out as it builds a form. A field left to
    its default becomes what the Bot's defaults hold — nothing, for a Bot
    that carries none."""
    session = AiohttpSession()
    files: dict[str, Any] = {}
    return {
        key
        for key, value in method.model_dump(warnings=False).items()
        if session.prepare_value(value, bot=bot, files=files)
    }


async def test_an_edit_rewrites_the_text_of_a_message() -> None:
    bot = offline_bot()
    session: OfflineSession = bot.session  # type: ignore[assignment]

    outcome = await BotSender(bot).edit_text(YOUTUBE_EN, 5, TEXT)

    assert outcome is Edit.PUT
    (edit,) = session.calls
    assert edit.chat_id == CHAT
    assert edit.message_id == 5
    assert edit.text == TEXT
    # The text alone, and nothing a Bot's defaults would add: no keyboard,
    # which would replace the one under the message, and no preview
    # option, which would ask for a new preview or for none.
    assert carried(bot, edit) == {
        "chat_id",
        "message_id",
        "text",
        "parse_mode",
    }


def an_edit(sender: BotSender, of: str) -> Awaitable[Edit]:
    """One of the two edits of a sent alert's message: its keyboard, or
    its text."""
    if of == "keyboard":
        return sender.edit_keyboard(YOUTUBE_EN, 5, KEYBOARD)
    return sender.edit_text(YOUTUBE_EN, 5, TEXT)


@pytest.mark.parametrize("of", ["keyboard", "text"])
@pytest.mark.parametrize(
    ("description", "outcome"),
    [
        ("message is not modified", Edit.ALREADY),
        ("message to edit not found", Edit.GONE),
        ("message can't be edited", Edit.GONE),
    ],
)
async def test_what_telegram_says_of_a_refused_edit(
    of: str, description: str, outcome: Edit
) -> None:
    """A message already as asked — a keyboard the one asked for, a text
    the one there; or gone, the chat no longer holding it or not letting
    it be edited. Both edits read the same words."""
    bot = bot_on(Refusing(edit=description))

    assert await an_edit(BotSender(bot), of) is outcome


@pytest.mark.parametrize("of", ["keyboard", "text"])
async def test_another_refusal_of_an_edit_is_raised(of: str) -> None:
    """The pass reads a failure it does not know as a failure, and tries
    again: better a warning a minute than an edit given up in silence."""
    bot = bot_on(Refusing(edit="BUTTON_DATA_INVALID"))

    with pytest.raises(TelegramBadRequest):
        await an_edit(BotSender(bot), of)


# --- a press on an alert's top-comments button -------------------------

# The id of the message that carried the alert, as the seed keeps it, and
# the topic of the forum chat it stands in.
ALERT_MESSAGE = 7001
ALERT_TOPIC = 21

NO_COMMENTS = "комментариев нет"
UNREACHABLE = "сообщение недоступно"
NOT_SENT = "не получилось отправить"


def button_press(
    chat_id: int,
    data: str,
    *,
    message_id: int = ALERT_MESSAGE,
    topic: int = ALERT_TOPIC,
    inaccessible: bool = False,
) -> Update:
    """A press on the top-comments button under an alert's message, by
    someone with a name and a username. ``inaccessible`` is a message
    deleted while the press was in the air."""
    under: MaybeInaccessibleMessage = InaccessibleMessage(
        message_id=message_id,
        date=0,
        chat=Chat(id=chat_id, type="supergroup"),
    )
    if not inaccessible:
        under = Message(
            message_id=message_id,
            date=datetime(2026, 12, 7, 12, 0, tzinfo=UTC),
            chat=Chat(id=chat_id, type="supergroup", is_forum=True),
            message_thread_id=topic,
            is_topic_message=True,
            text="a fake alert",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="👄 Топ комментариев", callback_data=data
                        )
                    ]
                ]
            ),
        )
    return Update(
        update_id=4,
        callback_query=CallbackQuery(
            id="3",
            from_user=PRESSER,
            chat_instance="3",
            data=data,
            message=under,
        ),
    )


async def an_alerted_post(database_url: str) -> int:
    """A post an alert was sent about on its own, its thread read.
    Returns the alert's id."""
    database = Database(database_url)
    try:
        await a_read_post(database)
        return await an_alert(database)
    finally:
        await database.dispose()


async def kept_at(database_url: str, alert_id: int) -> datetime | None:
    """When the alert's message got its button, or was given up."""
    database = Database(database_url)
    try:
        return await kept(database, alert_id)
    finally:
        await database.dispose()


async def press_button(
    database_url: str,
    data: str,
    *,
    chat_id: int = CHAT,
    destinations: list[Destination] | None = None,
    bot: Bot | None = None,
    inaccessible: bool = False,
) -> OfflineSession:
    _, session = await feed(
        database_url,
        button_press(chat_id, data, inaccessible=inaccessible),
        bot=bot,
        destinations=destinations,
    )
    return session


async def test_a_press_sends_the_top_comments_as_a_reply(
    database_url: str,
) -> None:
    """One message with the top of the thread — a reply to the button's
    message, in its topic, with no preview. Nothing is written, and
    nothing on the message is changed."""
    alert = await an_alerted_post(database_url)

    session = await press_button(database_url, f"tg:{alert}")

    (sent,) = calls(session, "SendMessage")
    assert sent.chat_id == CHAT
    assert sent.message_thread_id == ALERT_TOPIC
    assert sent.reply_parameters.message_id == ALERT_MESSAGE
    assert sent.link_preview_options.is_disabled is True
    assert sent.text.startswith(
        "👄 <b>Топ комментариев</b> к посту A Fake Channel\n"
        "https://t.me/fake_buttons/700\n"
    )
    assert "5👍 <i>a fake comment 701</i>" in sent.text
    assert "1👍 <i>a fake comment 702</i>" in sent.text
    assert answered(session) == [None]
    assert calls(session, "EditMessageReplyMarkup") == []
    assert await kept_at(database_url, alert) is None


async def test_the_button_stays_for_another_press(database_url: str) -> None:
    alert = await an_alerted_post(database_url)

    first = await press_button(database_url, f"tg:{alert}")
    again = await press_button(database_url, f"tg:{alert}")

    for session in (first, again):
        assert answered(session) == [None]
        assert calls(session, "EditMessageReplyMarkup") == []
    (resent,) = calls(again, "SendMessage")
    assert resent.text == calls(first, "SendMessage")[0].text
    assert resent.reply_parameters.message_id == ALERT_MESSAGE


async def test_after_the_second_reading_a_press_shows_the_newer_top(
    database_url: str,
) -> None:
    alert = await an_alerted_post(database_url)
    first = await press_button(database_url, f"tg:{alert}")
    database = Database(database_url)
    try:
        await read_again(database)
    finally:
        await database.dispose()

    again = await press_button(database_url, f"tg:{alert}")

    (before,) = calls(first, "SendMessage")
    (after,) = calls(again, "SendMessage")
    assert "a fake comment 701" in before.text
    assert "a fake comment 703" not in before.text
    assert "a fake comment 703" in after.text
    assert "a fake comment 701" not in after.text


async def test_a_press_inside_quiet_hours(database_url: str) -> None:
    """Whatever the destination's hour: a press is the operator's own
    act, and nothing of it waits for the morning."""
    alert = await an_alerted_post(database_url)
    hour = datetime.now(ZoneInfo("Europe/Moscow")).hour
    destinations = quiet(hour, (hour + 1) % 24)
    assert destinations[0].is_quiet(datetime.now(UTC))

    session = await press_button(
        database_url, f"tg:{alert}", destinations=destinations
    )

    assert len(calls(session, "SendMessage")) == 1


async def test_a_strangers_press_on_the_button_is_ignored(
    database_url: str,
) -> None:
    """The guarantee that cannot be checked anywhere else, for this
    button too: dropped before a handler runs, so nothing is read."""
    alert = await an_alerted_post(database_url)

    session = await press_button(database_url, f"tg:{alert}", chat_id=STRANGER)

    assert session.calls == []


async def test_a_data_that_is_no_alerts_is_not_answered(
    database_url: str,
) -> None:
    outcome, session = await feed(database_url, button_press(CHAT, "tg:7:x"))

    assert outcome is UNHANDLED
    assert session.calls == []


async def test_a_press_on_an_emptied_thread_is_a_notice(
    database_url: str,
) -> None:
    """The scenario "A thread emptied" (alert-comment-followups): the
    second reading found nothing, and the button promises what a press
    will show."""
    alert = await an_alerted_post(database_url)
    database = Database(database_url)
    try:
        async with database.session() as session:
            await session.execute(
                text(
                    "UPDATE tg_comment_threads SET second_read_at = :r, "
                    "second_stored = 0"
                ),
                {"r": READ + timedelta(days=5)},
            )
    finally:
        await database.dispose()

    session = await press_button(database_url, f"tg:{alert}")

    assert answered(session) == [NO_COMMENTS]
    assert calls(session, "SendMessage") == []


async def test_a_press_on_an_alert_that_is_gone_is_a_notice(
    database_url: str,
) -> None:
    """A video YouTube no longer returns takes its alerts with it."""
    alert = await an_alerted_post(database_url)

    session = await press_button(database_url, f"tg:{alert + 1000}")

    assert answered(session) == [NO_COMMENTS]
    assert calls(session, "SendMessage") == []


async def test_a_press_on_a_message_the_bot_cannot_reach_is_a_notice(
    database_url: str,
) -> None:
    """Deleted while the press was in the air: no topic and no message to
    answer."""
    alert = await an_alerted_post(database_url)

    session = await press_button(
        database_url, f"tg:{alert}", inaccessible=True
    )

    assert answered(session) == [UNREACHABLE]
    assert calls(session, "SendMessage") == []


async def test_a_press_whose_message_cannot_be_sent_is_a_notice(
    database_url: str,
) -> None:
    """Said, and not retried: the operator presses again."""
    alert = await an_alerted_post(database_url)

    session = await press_button(
        database_url, f"tg:{alert}", bot=bot_on(Refusing(send=True))
    )

    assert answered(session) == [NOT_SENT]
    assert len(calls(session, "SendMessage")) == 1


async def test_a_press_on_a_videos_button_shows_its_threads(
    database_url: str,
) -> None:
    database = Database(database_url)
    try:
        alert = await alerted_video(
            database, 1, lang=YtLang.EN, route=YtAlertRoute.EN
        )
    finally:
        await database.dispose()

    session = await press_button(database_url, f"yt:{alert}")

    (sent,) = calls(session, "SendMessage")
    assert sent.text.startswith("👄 <b>Топ комментариев</b> к видео ")
    assert "30👍 <i>a fake comment 0001</i>" in sent.text
    assert "3👍 <i>a fake comment 0002</i>" in sent.text
    assert answered(session) == [None]


async def test_a_press_with_the_cap_reached_sends_and_holds_nothing(
    database_url: str,
) -> None:
    """The scenario "The cap is reached" (alert-comment-followups): the
    cap is an alert's. A press spends none of it, and no alert is held
    because of it."""
    alert = await an_alerted_post(database_url)
    database = Database(database_url)
    try:
        await a_post(database, 701, stored=None)
        waiting = await an_alert(
            database, 701, delivery=None, message_id=None, delivered_at=None
        )
    finally:
        await database.dispose()
    spent = [replace(d, daily_cap=0) for d in ALL]

    session = await press_button(
        database_url, f"tg:{alert}", destinations=spent
    )

    assert len(calls(session, "SendMessage")) == 1
    database = Database(database_url)
    try:
        async with database.session() as open:
            row = (
                await open.execute(
                    text(
                        "SELECT delivered_at IS NULL AND held_at IS NULL "
                        "FROM tg_alerts WHERE id = :id"
                    ),
                    {"id": waiting},
                )
            ).one()
    finally:
        await database.dispose()
    assert tuple(row) == (True,)


async def test_retry_after_becomes_toofast() -> None:
    from aiogram.exceptions import TelegramRetryAfter

    from itgraph.bot.app import TooFast

    class RetrySession(OfflineSession):
        async def make_request(
            self,
            bot: Bot,
            method: TelegramMethod[Any],
            timeout: int | None = None,
        ) -> Any:
            raise TelegramRetryAfter(
                method, "Too Many Requests", retry_after=7
            )

    bot = bot_on(RetrySession())
    try:
        with pytest.raises(TooFast) as exc:
            await BotSender(bot).send("hello", destination=TELEGRAM)
        assert exc.value.retry_after == 7.0
    finally:
        await bot.session.close()


async def test_open_access_button_listed_unlisted_quiet_blocked_and_stranger(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aiogram.exceptions import TelegramForbiddenError

    from itgraph.bot.copy import (
        ACCESS_ALREADY_ACTIVE,
        ACCESS_BLOCKED,
        ACCESS_GRANTED_QUIET_HOURS,
        ACCESS_OPENED,
    )
    from itgraph.config import settings
    from itgraph.db.bot_subscriptions import is_active_subscriber

    applicant = 8880001
    day = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)  # 15:00 MSK
    night = datetime(2026, 12, 21, 1, 0, tzinfo=UTC)  # 04:00 MSK
    monkeypatch.setattr(settings, "youtube_radar_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "youtube_radar_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "youtube_radar_timezone", "Europe/Moscow")

    database = Database(database_url)
    try:
        dp = build_dispatcher(database, ALL, admin_id=ADMIN, now=lambda: day)
        s = OfflineSession()
        b = bot_on(s)
        try:
            # Non-admin press is UNHANDLED.
            outcome = await dp.feed_update(
                b,
                press_from(STRANGER, data=f"ea:{applicant}", user_id=STRANGER),
            )
            assert outcome is UNHANDLED
            assert calls(s, "SendMessage") == []

            # Admin press in daytime activates subscription, sends DM, strips button.
            await dp.feed_update(b, press_from(ADMIN, data=f"ea:{applicant}"))
            sent = calls(s, "SendMessage")
            assert len(sent) == 1
            assert sent[0].chat_id == applicant
            assert sent[0].text == ACCESS_OPENED
            edits = calls(s, "EditMessageReplyMarkup")
            assert len(edits) == 1
            assert edits[0].reply_markup is None
            assert answered(s) == [None]
            async with database.session() as db_sess:
                assert await is_active_subscriber(db_sess, applicant, now=day)

            # Repeat press reports already active.
            before_ans = len(s.calls)
            await dp.feed_update(b, press_from(ADMIN, data=f"ea:{applicant}"))
            assert [
                getattr(c, "text", None)
                for c in s.calls[before_ans:]
                if type(c).__name__ == "AnswerCallbackQuery"
            ] == [ACCESS_ALREADY_ACTIVE]
        finally:
            await b.session.close()

        # Quiet hours: activates subscription without sending welcome DM.
        night_applicant = applicant + 1
        dp_night = build_dispatcher(
            database, ALL, admin_id=ADMIN, now=lambda: night
        )
        s_night = OfflineSession()
        b_night = bot_on(s_night)
        try:
            await dp_night.feed_update(
                b_night, press_from(ADMIN, data=f"ea:{night_applicant}")
            )
            assert answered(s_night) == [ACCESS_GRANTED_QUIET_HOURS]
            assert calls(s_night, "SendMessage") == []
            async with database.session() as db_sess:
                assert await is_active_subscriber(
                    db_sess, night_applicant, now=night
                )
        finally:
            await b_night.session.close()

        # Telegram refuses (blocked): activates subscription and reports block.
        blocked_applicant = applicant + 2

        class BlockSendSession(OfflineSession):
            async def make_request(
                self,
                bot: Bot,
                method: TelegramMethod[Any],
                timeout: int | None = None,
            ) -> Any:
                if type(method).__name__ == "SendMessage":
                    raise TelegramForbiddenError(
                        method, "Forbidden: bot was blocked"
                    )
                return await super().make_request(bot, method, timeout=timeout)

        s_block = BlockSendSession()
        b_block = bot_on(s_block)
        try:
            await dp.feed_update(
                b_block, press_from(ADMIN, data=f"ea:{blocked_applicant}")
            )
            assert answered(s_block) == [ACCESS_BLOCKED]
            async with database.session() as db_sess:
                assert await is_active_subscriber(
                    db_sess, blocked_applicant, now=day
                )
        finally:
            await b_block.session.close()
    finally:
        await database.dispose()
