"""The bot's HTTP listener: its health check, and Telegram's way in.

Asked over a socket, because what is asserted is what a client is
answered — the cluster's probes, and Telegram with the token or without
it. The Bot API is an offline session (`test_bot_handlers`): what the
handlers asked of it is the proof that one ran, and of which.

The handler and the listener of `itgraph bot` as one process are
`test_tg_cli.py`'s.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import pytest
from aiogram import Bot, Dispatcher, F
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.methods import TelegramMethod
from aiogram.types import Message, Update
from aiohttp import ClientSession
from test_bot_handlers import (
    ADMIN,
    ALL,
    CHAT,
    STRANGER,
    TOKEN,
    OfflineSession,
    bot_on,
    command_from,
)

from itgraph.bot.handlers import build_dispatcher
from itgraph.bot.webhook import serve_bot
from itgraph.db.session import Database

# Spelled out, as every fake secret in the suite is.
SECRET = "test-webhook-secret-for-the-suite"
HEADER = "X-Telegram-Bot-Api-Secret-Token"
# A database that refuses connections.
DEAD = "postgresql+asyncpg://nobody:test-password@127.0.0.1:1/nothing_test"


class Shut(OfflineSession):
    """An offline session that, once closed, refuses as a closed one does.

    `OfflineSession.close` does nothing, so it cannot tell a session
    closed under a handler in flight from one left open. This can.
    """

    closed = False

    async def close(self) -> None:
        self.closed = True

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,
    ) -> Any:
        if self.closed:
            raise RuntimeError("Session is closed")
        return await super().make_request(bot, method, timeout)


async def ask(
    port: int,
    method: str,
    path: str,
    *,
    body: bytes = b"",
    headers: Sequence[tuple[str, bytes]] = (),
) -> tuple[int, str]:
    """One request, and the status and body of its answer.

    Raw rather than through a client: a token goes on the wire as
    whatever bytes a caller cares to send, which no client would pass.
    """
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    head = [
        f"{method} {path} HTTP/1.1",
        "Host: bot.invalid",
        "Connection: close",
        f"Content-Length: {len(body)}",
    ]
    if body:
        head.append("Content-Type: application/json")
    wire = "\r\n".join(head).encode() + b"\r\n"
    wire += b"".join(
        name.encode("ascii") + b": " + value + b"\r\n"
        for name, value in headers
    )
    writer.write(wire + b"\r\n" + body)
    raw = await asyncio.wait_for(reader.read(), 10)
    writer.close()
    sent, _, answered = raw.partition(b"\r\n\r\n")
    return int(sent.split(b" ", 2)[1]), answered.decode()


def body_of(update: Update) -> bytes:
    """An update as Telegram posts it."""
    return json.dumps(update.model_dump(mode="json")).encode()


@dataclass
class Served:
    """The listener of one test: where it listens, and how it is stopped."""

    port: int
    dispatcher: Dispatcher
    session: OfflineSession
    stop: asyncio.Event
    task: asyncio.Task[None]

    async def post(
        self, update: Update, token: bytes | None = SECRET.encode()
    ) -> tuple[int, str]:
        """Post ``update`` to the webhook, naming the secret unless
        another ``token`` is given — and naming nothing where it is
        `None`."""
        headers = [(HEADER, token)] if token is not None else []
        return await ask(
            self.port,
            "POST",
            "/webhook",
            body=body_of(update),
            headers=headers,
        )


@asynccontextmanager
async def listening(
    database_url: str,
    bot: Bot,
    *,
    secret: str | None = SECRET,
    port: int = 0,
) -> AsyncIterator[Served]:
    """The listener on a port of the test's own, with the handlers of the
    configured chats, until the block ends — stopped as the bot stops
    it, and waited for."""
    database = Database(database_url)
    bound: asyncio.Future[int] = asyncio.get_running_loop().create_future()
    stop = asyncio.Event()
    dispatcher = build_dispatcher(database, ALL, admin_id=ADMIN)
    session: OfflineSession = bot.session  # type: ignore[assignment]
    task = asyncio.create_task(
        serve_bot(
            dispatcher,
            bot,
            secret=secret,
            stop=stop,
            host="127.0.0.1",
            port=port,
            bound=bound,
        )
    )
    try:
        # The port, or what stopped the listener before it took one.
        await asyncio.wait({bound, task}, return_when=asyncio.FIRST_COMPLETED)
        if not bound.done():
            task.result()
        yield Served(bound.result(), dispatcher, session, stop, task)
    finally:
        stop.set()
        try:
            await asyncio.wait_for(task, 10)
        finally:
            await database.dispose()


@pytest.fixture
async def served(database_url: str) -> AsyncIterator[Served]:
    """The listener in webhook mode, on the test's database."""
    async with listening(database_url, bot_on(OfflineSession())) as up:
        yield up


@pytest.fixture(params=[None, SECRET], ids=["polling", "webhook"])
async def offline(request: pytest.FixtureRequest) -> AsyncIterator[Served]:
    """The listener in either mode, on a database nothing can reach:
    what asks for one fails."""
    async with listening(
        DEAD, bot_on(OfflineSession()), secret=request.param
    ) as up:
        yield up


async def test_the_health_check_answers_whatever_the_database_does(
    offline: Served,
) -> None:
    """In either mode. A restart of the database is not made a restart of
    the bot."""
    assert await ask(offline.port, "GET", "/healthz") == (200, "ok\n")


async def test_no_metrics_are_served(offline: Served) -> None:
    """The series have a port and a process of their own."""
    assert await ask(offline.port, "GET", "/metrics") == (
        404,
        "404: Not Found",
    )


async def test_the_probes_requests_are_not_logged(
    offline: Served, caplog: pytest.LogCaptureFixture
) -> None:
    """They come every few seconds, and would be most of what the bot
    logs."""
    caplog.set_level(logging.INFO)

    await ask(offline.port, "GET", "/healthz")

    assert "/healthz" not in caplog.text


async def test_without_a_secret_there_is_no_webhook(database_url: str) -> None:
    """The bot polls, and nothing posted to it is an update — the secret
    itself included."""
    async with listening(
        database_url, bot_on(OfflineSession()), secret=None
    ) as up:
        status, _ = await up.post(command_from(CHAT, text="/status"))

        assert status == 404
        assert up.session.calls == []


@pytest.mark.parametrize(
    "token",
    [
        (None),
        (b"another-test-webhook-secret"),
        # Outside ASCII, as a client anywhere may send: the stock
        # comparison of aiogram raises on these, which is a 500.
        ("не-тот-токен".encode()),
        (b"tok\xffen"),
    ],
    ids=["absent", "another", "non-ascii", "not-utf-8"],
)
async def test_a_request_without_the_secret_is_refused_before_any_handler_runs(
    database_url: str, token: bytes | None
) -> None:
    """The one thing that keeps a forged update out: the token, compared
    without regard to how it is spelled."""
    async with listening(database_url, bot_on(OfflineSession())) as up:
        status, _ = await up.post(command_from(CHAT, text="/status"), token)

        assert status == 401
        assert up.session.calls == []


@pytest.mark.parametrize(
    ("chat", "answered"),
    [(CHAT, True), (STRANGER, False)],
    ids=["chat", "stranger"],
)
async def test_a_request_with_the_secret_reaches_the_configured_chats_alone(
    database_url: str, chat: int, answered: bool
) -> None:
    """By the handlers polling feeds, filters included: the token says
    who sent the update, and never which chat it is from."""
    async with listening(database_url, bot_on(OfflineSession())) as up:
        status, _ = await up.post(
            command_from(chat, text="/status", user_id=ADMIN)
        )

        assert status == 200
        up.stop.set()
        await up.task

    assert bool(up.session.sent) is answered


async def test_stopping_waits_for_an_update_still_being_handled(
    database_url: str,
) -> None:
    """Telegram is answered before the handler has run, so the handler
    outlives its request — and the session with it."""
    entered, release = asyncio.Event(), asyncio.Event()
    session = Shut()

    async with listening(database_url, bot_on(session)) as up:

        @up.dispatcher.message(F.text == "hold")
        async def hold(message: Message) -> None:
            entered.set()
            await release.wait()
            await message.answer("answered as the bot stopped")

        status, _ = await up.post(command_from(CHAT, text="hold"))
        assert status == 200
        await asyncio.wait_for(entered.wait(), 10)

        up.stop.set()
        # The handler is still to answer.
        await asyncio.sleep(0.05)
        assert not up.task.done()
        assert not session.closed

        release.set()
        await asyncio.wait_for(up.task, 10)

    assert session.sent == ["answered as the bot stopped"]
    assert session.closed


async def test_closing_the_session_again_after_stopping_closes_nothing(
    database_url: str,
) -> None:
    """`itgraph bot` closes the session in its own `finally`, after the
    listener's shutdown has."""
    session = AiohttpSession()
    client = ClientSession()
    # As it is once a request has been made — made by no request here.
    session._session = client

    async with listening(database_url, Bot(token=TOKEN, session=session)):
        assert not client.closed

    assert client.closed
    await session.close()


async def test_a_port_that_is_taken_fails_the_listener(
    database_url: str,
) -> None:
    """It raises, which stops the bot, rather than serving nothing."""
    async with listening(database_url, bot_on(OfflineSession())) as first:
        with pytest.raises(OSError, match="in use"):
            async with listening(
                database_url, bot_on(OfflineSession()), port=first.port
            ):  # pragma: no cover - never listens
                pass


async def test_the_listener_says_how_it_takes_updates_and_never_the_secret(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)

    async with listening(database_url, bot_on(OfflineSession())) as up:
        assert f"serving the bot on port {up.port} (webhook)" in caplog.text
    async with listening(
        database_url, bot_on(OfflineSession()), secret=None
    ) as up:
        assert f"serving the bot on port {up.port} (polling)" in caplog.text

    assert SECRET not in caplog.text
