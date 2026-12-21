"""Early-access application queue and rate-limited sender worker.

Applications go to the Telegram topic of the private alert group on a
queue of their own, at most one every five seconds (twelve a minute,
leaving room in Telegram's twenty-a-minute group budget for alerts). A
``TooFast`` refusal waits as long as Telegram asked and retries the same
application up to three times in total, then drops it with a warning
naming only its keyed account hash.

The user's confirmation and the one-time ``access_requested_at`` marker
are written only after the operator's topic received the message: a
restart empties the queue, so nobody is told their request arrived when
it did not. Nothing of the applicant's chat id, name, or ``@username``
is written to any table — they ride in the message and the
``✉️ Доступ открыт`` button alone.
"""

import asyncio
import html
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardMarkup

from itgraph.bot.app import BotStats, Sender, TooFast
from itgraph.bot.copy import APPLICATION_SENT, BTN_GRANT_ACCESS
from itgraph.bot.destinations import Destination, Platform
from itgraph.bot.tg_review import Keyboard
from itgraph.db.bot_trials import mark_requested, was_requested
from itgraph.db.session import Database

__all__ = [
    "APPLICATION_QUEUE_SIZE",
    "MAX_ATTEMPTS",
    "OPEN_ACCESS_BUTTON",
    "SEND_INTERVAL_SECONDS",
    "Application",
    "Applications",
    "format_application_text",
    "open_access_keyboard",
]

logger = logging.getLogger(__name__)

APPLICATION_QUEUE_SIZE = 100
SEND_INTERVAL_SECONDS = 5.0
MAX_ATTEMPTS = 3
OPEN_ACCESS_BUTTON = r"^ea:-?\d+$"


@dataclass(frozen=True, slots=True)
class Application:
    """One queued early-access request."""

    chat_id: int
    account: str
    full_name: str
    username: str | None
    source_message_id: int | None = None
    source_reply_markup: InlineKeyboardMarkup | None = None
    bot: Bot | None = None


def format_application_text(
    chat_id: int, full_name: str, username: str | None
) -> str:
    """HTML text sent to the operator's Telegram topic for an application."""
    safe_name = html.escape(full_name.strip() or "Пользователь", quote=True)
    mention = f'<a href="tg://user?id={chat_id}">{safe_name}</a>'
    if username:
        safe_username = html.escape(username.lstrip("@"), quote=True)
        return f"Заявка на ранний доступ: {mention} · @{safe_username} · ID {chat_id}"
    return (
        f"Заявка на ранний доступ: {mention} · (без @username) · ID {chat_id}"
    )


def open_access_keyboard(chat_id: int) -> Keyboard:
    """Inline keyboard under an application: ``✅ Выдать доступ``."""
    return (((BTN_GRANT_ACCESS, f"ea:{chat_id}"),),)


def _private_destination(chat_id: int) -> Destination:
    return Destination(
        key="applicant",
        platform=Platform.TELEGRAM,
        chat_id=chat_id,
        topic_id=None,
        daily_cap=0,
        quiet_from=0,
        quiet_to=0,
        digest_hour=0,
        zone="Europe/Moscow",
    )


class Applications:
    """Bounded FIFO queue and single worker delivering applications."""

    def __init__(
        self,
        database: Database,
        sender: Sender,
        destination: Destination,
        *,
        stats: BotStats | None = None,
        max_size: int = APPLICATION_QUEUE_SIZE,
        interval_seconds: float = SEND_INTERVAL_SECONDS,
        max_attempts: int = MAX_ATTEMPTS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._database = database
        self._sender = sender
        self._destination = destination
        self._stats = stats
        self._interval = interval_seconds
        self._max_attempts = max_attempts
        self._sleep = sleep
        self._clock = clock
        self._now = now or (lambda: datetime.now(UTC))
        self._queue: asyncio.Queue[Application] = asyncio.Queue(
            maxsize=max_size
        )
        self._last_sent_at: float | None = None

    def enqueue(self, application: Application) -> bool:
        """Queue ``application`` without waiting; ``False`` if full."""
        try:
            self._queue.put_nowait(application)
        except asyncio.QueueFull:
            return False
        return True

    def qsize(self) -> int:
        return self._queue.qsize()

    async def process_one(self, application: Application) -> bool:
        """Send one application, respecting rate pacing and duplicate check.

        Returns ``True`` when the application was delivered to the operator
        topic, ``False`` when it was already sent or dropped after retries.
        """
        async with self._database.session() as session:
            if await was_requested(session, application.account):
                return False

        if self._last_sent_at is not None:
            wait = self._interval - (self._clock() - self._last_sent_at)
            if wait > 0:
                await self._sleep(wait)

        text = format_application_text(
            application.chat_id, application.full_name, application.username
        )
        keyboard = open_access_keyboard(application.chat_id)
        delivered = False
        for attempt in range(1, self._max_attempts + 1):
            try:
                await self._sender.send(
                    text,
                    destination=self._destination,
                    preview=False,
                    keyboard=keyboard,
                )
            except TooFast as exc:
                if attempt >= self._max_attempts:
                    self._drop(application, exc)
                    return False
                await self._sleep(exc.retry_after)
            except Exception as exc:
                logger.warning(
                    "early-access application send failed for %s (attempt %d/%d)",
                    application.account,
                    attempt,
                    self._max_attempts,
                    exc_info=True,
                )
                if attempt >= self._max_attempts:
                    self._drop(application, exc)
                    return False
                await self._sleep(self._interval)
            else:
                delivered = True
                break

        if not delivered:
            return False

        self._last_sent_at = self._clock()
        async with self._database.session() as session:
            marked = await mark_requested(
                session, application.account, at=self._now()
            )
        if self._stats is not None:
            self._stats.applications += 1
        if marked:
            await self._remove_button(application)
            await self._confirm(application)
        return marked

    def _drop(self, application: Application, exc: BaseException) -> None:
        if self._stats is not None:
            self._stats.applications_dropped += 1
        logger.warning(
            "dropped early-access application for %s after %d attempts: %s",
            application.account,
            self._max_attempts,
            type(exc).__name__,
        )

    async def _remove_button(self, application: Application) -> None:
        if application.bot is None or application.source_message_id is None:
            return
        with suppress(TelegramBadRequest, TelegramForbiddenError):
            await application.bot.edit_message_reply_markup(
                chat_id=application.chat_id,
                message_id=application.source_message_id,
                reply_markup=application.source_reply_markup,
            )

    async def _confirm(self, application: Application) -> None:
        try:
            await self._sender.send(
                APPLICATION_SENT,
                destination=_private_destination(application.chat_id),
                preview=False,
            )
        except Exception as exc:
            logger.warning(
                "could not confirm early-access application for %s: %s",
                application.account,
                type(exc).__name__,
                exc_info=True,
            )

    async def run(self, *, stop: asyncio.Event) -> None:
        """Drain queued applications until ``stop`` is set."""
        while not stop.is_set():
            getter: asyncio.Task[Application] = asyncio.create_task(
                self._queue.get()
            )
            stopper: asyncio.Task[Any] = asyncio.create_task(stop.wait())
            try:
                done, pending = await asyncio.wait(
                    (getter, stopper), return_when=asyncio.FIRST_COMPLETED
                )
                for task in pending:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
                if stopper in done and getter not in done:
                    return
                application = getter.result()
            except asyncio.CancelledError:
                getter.cancel()
                stopper.cancel()
                with suppress(asyncio.CancelledError):
                    await getter
                    await stopper
                raise
            await self.process_one(application)
