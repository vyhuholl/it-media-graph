"""The aiogram binding: the one place that touches the Bot API.

Kept small on purpose. Everything worth testing — what a message says,
when it is held, how the queue is claimed, what `/status` reports — lives
in modules that do not import aiogram, so the untested surface here is a
token, the configured chats and a few callbacks.

Three guarantees are enforced at this boundary rather than deeper,
because this is where an outsider can first be seen:

* **Only configured places for alerts and operator actions.** Alerts go
  to the destinations the settings name — topics of the one chat — and
  to no other. Operator commands, review/family callbacks, and
  early-access approvals live on the ``configured`` router, filtered to
  the alert chat and listed subscribers before any handler runs.
* **Strangers get onboarding and search alone.** A second router,
  ``public``, is filtered to private chats (groups — the alert chat
  included — never enter it) and answers only ``/start``, ``🔍 Поиск``,
  ``↩️ Отмена``, ``ℹ️ О боте``, search queries and their filter/page
  callbacks, ``🙋 Хочу подписку`` and, for an active subscriber alone, the
  hot-topics toggle. Unknown slash commands fall
  through unanswered, and a stranger's press on any operator, review,
  radar, or access-approval button never leaves ``configured``.
* **A chat the bot cannot reach stops it at start,** not at the first
  alert, hours or days later.

A press on a rising offer's card is taken in the one chat alone — both
platforms' buttons live there, and a card's `rv:` or `yv:` data answers
only its own handler — and what a press records names nobody: the
handlers read the button's data and the message, never who pressed.

So is a press on a possible family's cards (`bot/family.py`): a pair's
card — `tf:` on Telegram, `yf:` on YouTube, `cf:` on a pair across the
platforms — records «Да» or «Нет» on the pair's row, and where «Да» lands
on a pair with a candidate, sends that channel's card at once under the
pair's, whatever the hour; the candidate's card — `tr:` and `yr:`, and
`ct:` or `cy:` for a candidate of either platform on a pair across the
platforms — records its review on the same row. Each prefix answers only
its own handler. A
press on an alert's top-comments button (`tg:` or `yt:`) is taken the same
way, and sends the top comments of its post or video as a reply to the
message it is on; it writes nothing, and the button stays.
"""

import logging
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import numpy as np
from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    ReplyParameters,
    TelegramObject,
)
from numpy.typing import NDArray
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.bot import family
from itgraph.bot.admin import AdminState, build_admin_router
from itgraph.bot.app import (
    Blocked,
    BotStats,
    Edit,
    Sender,
    TooFast,
    send_family_review,
)
from itgraph.bot.applications import OPEN_ACCESS_BUTTON, Applications
from itgraph.bot.copy import (
    ACCESS_ALREADY_ACTIVE,
    ACCESS_BLOCKED,
    ACCESS_GRANTED_QUIET_HOURS,
    ACCESS_OPENED,
    SEARCH_BUSY,
    SEARCH_ERROR,
    SIMILAR_EMPTY,
)
from itgraph.bot.destinations import (
    Destination,
    Platform,
    subscriber_destination,
)
from itgraph.bot.mcp import build_mcp_router
from itgraph.bot.public import build_public_router, subscriber_keyboard
from itgraph.bot.queues import Queue, TelegramQueue, YoutubeQueue
from itgraph.bot.search_render import render_similar_page
from itgraph.bot.searching import Busy
from itgraph.bot.status import telegram_status, youtube_status
from itgraph.bot.tg_review import (
    Decision,
    Keyboard,
    Press,
    PressKind,
    decision_line,
    first_step,
    kinds,
    parse,
    reasons,
)
from itgraph.bot.top_comments import parse as parse_button
from itgraph.bot.yt_review import (
    Decision as YtDecision,
)
from itgraph.bot.yt_review import (
    Press as YtPress,
)
from itgraph.bot.yt_review import (
    PressKind as YtPressKind,
)
from itgraph.bot.yt_review import (
    decision_line as yt_decision_line,
)
from itgraph.bot.yt_review import (
    first_step as yt_first_step,
)
from itgraph.bot.yt_review import (
    kinds as yt_kinds,
)
from itgraph.bot.yt_review import (
    languages as yt_languages,
)
from itgraph.bot.yt_review import (
    parse as yt_parse,
)
from itgraph.bot.yt_review import (
    reasons as yt_reasons,
)
from itgraph.config import settings
from itgraph.db import affiliation_offers as cross_families
from itgraph.db import tg_affiliation_offers as tg_families
from itgraph.db import yt_affiliation_offers as yt_families
from itgraph.db.bot_subscriptions import (
    ensure_unlimited_subscription,
    is_active_subscriber,
    upsert_known_chat,
)
from itgraph.db.models import (
    AffiliationDecision,
    ChannelKind,
    ChannelStatus,
    RejectReason,
    YtAlertRoute,
    YtChannelKind,
    YtLang,
    YtRejectReason,
)
from itgraph.db.session import Database
from itgraph.db.tg_offers import offer_state, record_decision
from itgraph.db.yt_offers import (
    offer_state as yt_offer_state,
)
from itgraph.db.yt_offers import (
    record_decision as yt_record_decision,
)
from itgraph.db.yt_radar import video_vectors
from itgraph.embed.model import MODEL_KEY
from itgraph.embed.radar import blend, decode
from itgraph.embed.rank import Lists, Period
from itgraph.embed.search import Lang
from itgraph.yt.radar import SUMMARY_WEIGHT

__all__ = [
    "BotSender",
    "ChatUnreachableError",
    "build_bot",
    "build_dispatcher",
    "check_chats",
]

logger = logging.getLogger(__name__)

# What a rising offer's buttons send; `bot/tg_review.py` and
# `bot/yt_review.py` read the rest.
REVIEW_BUTTON = r"^rv:"
YT_REVIEW_BUTTON = r"^yv:"
# What an alert's top-comments button sends, on either platform;
# `bot/top_comments.py` reads the rest.
TOP_COMMENTS_BUTTON = r"^(tg|yt):\d+$"
# What a possible family's cards send: a pair's on Telegram, on YouTube
# and across the platforms, and a candidate's on either — of either
# platform, for a pair across the platforms; `bot/family.py` reads the
# rest.
TG_FAMILY_BUTTON = r"^tf:"
YT_FAMILY_BUTTON = r"^yf:"
TG_FAMILY_REVIEW_BUTTON = r"^tr:"
YT_FAMILY_REVIEW_BUTTON = r"^yr:"
CROSS_FAMILY_BUTTON = r"^cf:"
CROSS_FAMILY_REVIEW_BUTTON = r"^c[ty]:"
# What a radar alert's `🔎 Похожее` button sends.
SIMILAR_BUTTON = r"^sm:.+$"


class SearchRunner(Protocol):
    """What the dispatcher needs from `bot.searching.Searcher`."""

    async def search(
        self, query: str, *, top: int = 20, now: datetime | None = None
    ) -> Lists: ...

    async def similar(
        self,
        vector: NDArray[np.float32],
        *,
        without: str,
        top: int = 5,
        now: datetime | None = None,
    ) -> Lists: ...


# What a press is answered with when it decides nothing.
DECIDED = "уже размечено"
UNKNOWN = "нет такого предложения"
# ...and a press on a family card whose pair's decision was withdrawn
# with a family command: the card stays in the chat, and answers so.
WITHDRAWN = "решение отозвано"
# ...and with what a press on an alert's top-comments button is answered
# when it sends no message.
NO_COMMENTS = "комментариев нет"
UNREACHABLE = "сообщение недоступно"
NOT_SENT = "не получилось отправить"

# What Telegram says of an edit that changed nothing, and of a message it
# no longer holds or will not edit. The Bot API answers a refusal with
# words and nothing else.
NOT_MODIFIED = "message is not modified"
GONE = ("message to edit not found", "message can't be edited")


def outcome_of(refusal: TelegramBadRequest) -> Edit:
    """What Telegram said of an edit it refused.

    Its words, and nothing else, are all it gives. A refusal it does not
    name here is raised: a failure the pass does not know is tried again
    rather than given up in silence.
    """
    if NOT_MODIFIED in refusal.message:
        return Edit.ALREADY
    if any(word in refusal.message for word in GONE):
        return Edit.GONE
    raise refusal


def build_bot(token: str) -> Bot:
    """The Bot API client, at the configured address or Telegram's own."""
    url = settings.telegram_bot_api_url
    if url is None:
        return Bot(token=token)
    server = TelegramAPIServer.from_base(str(url).rstrip("/"))
    return Bot(token=token, session=AiohttpSession(api=server))


class BotSender(Sender):
    """Sends through the Bot API, to the destination it is handed."""

    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def send(
        self,
        text: str,
        *,
        destination: Destination,
        preview: bool = True,
        preview_url: str | None = None,
        keyboard: Keyboard | None = None,
        reply_to: int | None = None,
    ) -> int:
        # No buttons go out with an alert: the feedback ones were asked of
        # every alert from the first one, pressed once in three months,
        # and removed; its top-comments button is put under the message
        # afterwards, by `edit_keyboard`. A rising offer's card carries the
        # buttons that review it. The preview through
        # `link_preview_options`, which replaced `disable_web_page_preview`
        # in Bot API 7.0.
        try:
            message = await self._bot.send_message(
                destination.chat_id,
                text,
                message_thread_id=destination.topic_id,
                parse_mode="HTML",
                link_preview_options=LinkPreviewOptions(
                    is_disabled=not preview, url=preview_url
                ),
                reply_markup=markup(keyboard)
                if keyboard is not None
                else None,
                # A candidate's card goes under its pair's: the reply keeps
                # the topic the pair's card is in.
                reply_parameters=(
                    ReplyParameters(message_id=reply_to)
                    if reply_to is not None
                    else None
                ),
            )
        except TelegramForbiddenError as exc:
            # The chat's owner blocked the bot, or the chat is gone: the
            # one refusal that stops a subscription rather than retrying.
            raise Blocked(str(exc)) from exc
        except TelegramRetryAfter as exc:
            raise TooFast(exc.retry_after, str(exc)) from exc
        return message.message_id

    async def edit_keyboard(
        self, destination: Destination, message_id: int, keyboard: Keyboard
    ) -> Edit:
        # An alert's top-comments button goes under its message days after
        # the message was sent: the Bot API sets no limit on editing the
        # keyboard of a message the bot sent. Of its refusals, the words
        # are all it gives, so they are read in `outcome_of` — once, in the
        # one module that knows aiogram.
        try:
            await self._bot.edit_message_reply_markup(
                chat_id=destination.chat_id,
                message_id=message_id,
                reply_markup=markup(keyboard),
            )
        except TelegramRetryAfter as exc:
            raise TooFast(exc.retry_after, str(exc)) from exc
        except TelegramBadRequest as exc:
            return outcome_of(exc)
        return Edit.PUT

    async def edit_text(
        self, destination: Destination, message_id: int, text: str
    ) -> Edit:
        # A summary of the video is written into an alert's message days
        # after the message was sent — the Bot API sets no limit on editing
        # the text of a message the bot sent either. The edit asks for the
        # text alone: a keyboard named here would replace the one under the
        # message, the top-comments button included, and a preview option
        # would ask for a new preview or for none. So neither is named, and
        # the Bot carries no defaults that would send one for it.
        try:
            await self._bot.edit_message_text(
                text,
                chat_id=destination.chat_id,
                message_id=message_id,
                parse_mode="HTML",
            )
        except TelegramRetryAfter as exc:
            raise TooFast(exc.retry_after, str(exc)) from exc
        except TelegramBadRequest as exc:
            return outcome_of(exc)
        return Edit.PUT

    async def close_card(
        self, destination: Destination, message_id: int, text: str
    ) -> Edit:
        # A family card that lost its question, drawn again with the line
        # that says so, and no buttons: one edit. As `edit_text`, it asks
        # for neither a keyboard named to replace one nor a preview option.
        try:
            await self._bot.edit_message_text(
                text,
                chat_id=destination.chat_id,
                message_id=message_id,
                parse_mode="HTML",
                reply_markup=None,
            )
        except TelegramRetryAfter as exc:
            raise TooFast(exc.retry_after, str(exc)) from exc
        except TelegramBadRequest as exc:
            return outcome_of(exc)
        return Edit.PUT


def markup(keyboard: Keyboard) -> InlineKeyboardMarkup:
    """A keyboard of `bot/tg_review.py`, as Telegram takes it."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=label, callback_data=data)
                for label, data in row
            ]
            for row in keyboard
        ]
    )


class ChatUnreachableError(RuntimeError):
    """The alert chat, which the bot cannot deliver to; named by its setting."""

    def __init__(self, why: str) -> None:
        super().__init__(f"ALERT_CHAT_ID: {why}")


async def check_chats(bot: Bot, destinations: Sequence[Destination]) -> None:
    """Ask Telegram about the alert chat before delivering anything.

    A chat the bot is not in, or one named with topics that is not a
    forum, would otherwise surface at the first alert, which may be days
    away. Refused by the setting's name, which is what an operator
    changes. Whether a topic exists the Bot API cannot say without
    sending to it.
    """
    # Every destination is a topic of the one chat.
    chat_id = destinations[0].chat_id
    wants_topics = any(d.topic_id is not None for d in destinations)
    try:
        chat = await bot.get_chat(chat_id)
    except TelegramAPIError as exc:
        raise ChatUnreachableError(
            f"Telegram does not give the bot this chat ({exc})"
        ) from exc
    if wants_topics and not chat.is_forum:
        raise ChatUnreachableError(
            "topics are configured, and the chat is not a forum"
        )


class _KnownChatMiddleware(BaseMiddleware):
    """Record ``(chat_id, lowercased username, seen_at)`` on private updates.

    Reads no message text and never fails an update if recording raises.
    """

    def __init__(
        self, database: Database, *, clock: Callable[[], datetime]
    ) -> None:
        self._database = database
        self._clock = clock

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Any],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        chat_id: int | None = None
        username: str | None = None
        if (
            isinstance(event, Message)
            and event.chat.type == "private"
            and event.from_user is not None
            and not event.from_user.is_bot
        ):
            chat_id = event.chat.id
            username = event.from_user.username
        elif (
            isinstance(event, CallbackQuery)
            and isinstance(event.message, Message)
            and event.message.chat.type == "private"
            and event.from_user is not None
            and not event.from_user.is_bot
        ):
            chat_id = event.from_user.id
            username = event.from_user.username
        if chat_id is not None:
            try:
                async with self._database.session() as session:
                    await upsert_known_chat(
                        session,
                        chat_id=chat_id,
                        username=username,
                        at=self._clock(),
                    )
            except Exception:
                logger.warning(
                    "could not record known chat %d",
                    chat_id,
                    exc_info=True,
                )
        return await handler(event, data)


def build_dispatcher(
    database: Database,
    destinations: Sequence[Destination],
    *,
    searcher: SearchRunner | None = None,
    applications: Applications | None = None,
    stats: BotStats | None = None,
    admin_id: int | None = None,
    now: Callable[[], datetime] | None = None,
) -> Dispatcher:
    """Routers in order: ``admin_ops``, ``admin``, ``subscriber``, ``public``."""
    dispatcher = Dispatcher()
    clock = now or (lambda: datetime.now(UTC))
    effective_admin = (
        admin_id if admin_id is not None else settings.bot_admin_id
    )
    telegram = next(
        (d for d in destinations if d.platform is Platform.TELEGRAM), None
    )
    youtube: dict[YtAlertRoute, Destination] = {
        d.route: d
        for d in destinations
        if d.platform is Platform.YOUTUBE and d.route is not None
    }

    alert_chats = {d.chat_id for d in destinations}
    operator_chats = (
        alert_chats | {effective_admin}
        if effective_admin is not None
        else alert_chats
    )

    known_mw = _KnownChatMiddleware(database, clock=clock)
    dispatcher.message.outer_middleware(known_mw)
    dispatcher.callback_query.outer_middleware(known_mw)

    def _is_admin_operator_msg(message: Message) -> bool:
        return (
            effective_admin is not None
            and message.from_user is not None
            and message.from_user.id == effective_admin
            and message.chat.id in operator_chats
        )

    def _is_admin_operator_cb(query: CallbackQuery) -> bool:
        return (
            effective_admin is not None
            and query.from_user is not None
            and query.from_user.id == effective_admin
            and isinstance(query.message, Message)
            and query.message.chat.id in operator_chats
        )

    admin_ops = Router(name="admin_ops")
    admin_ops.message.filter(_is_admin_operator_msg)
    admin_ops.callback_query.filter(_is_admin_operator_cb)

    @admin_ops.message(Command("status"))
    async def status(message: Message) -> None:
        """What the alerting of both platforms is doing, in one answer.

        The one chat no longer implies a platform, so the answer covers
        both — Telegram's state, then YouTube's — whatever topic it was
        asked in, which is also the common question in a one-chat world.
        Routing by the topic asked in was rejected: it makes General
        special and buries the cross-platform answer.

        ``Command`` rather than an exact text match, and the difference
        only shows up in a group. Telegram requires a command there to
        name the bot — ``/status@name`` — and an equality test against
        ``"/status"`` rejects exactly the form a group has to send.

        The other half of working in a group is a BotFather setting
        rather than code: with privacy mode on — the default — a bot is
        only handed commands addressed to it, which is precisely the
        ``/status@name`` form this accepts.

        Answered with ``Message.answer``, which keeps the topic the
        command came from.
        """
        now = datetime.now(UTC)
        parts: list[str] = []
        async with database.session() as session:
            if telegram is not None:
                parts.append(
                    await telegram_status(
                        session, now=now, destination=telegram
                    )
                )
            if youtube:
                parts.append(
                    await youtube_status(
                        session, now=now, destinations=youtube
                    )
                )
        await message.answer("\n\n".join(parts))

    @admin_ops.callback_query(F.data.regexp(REVIEW_BUTTON))
    async def review(query: CallbackQuery) -> None:
        """A press on a Telegram rising offer's card.

        Seed and reject show their second step and back the first, writing
        nothing; a deciding press records the decision once, and the card
        then says it and loses its buttons. Who pressed is never read.
        """
        message = query.message
        press = parse(query.data)
        bot = query.bot
        if press is None or bot is None or not isinstance(message, Message):
            await query.answer()
            return

        decision = press.decision
        async with database.session() as session:
            state = await offer_state(session, press.offer_id)
            recorded = (
                state is not None
                and state.sent
                and state.decision is None
                and decision is not None
                and await record_decision(
                    session,
                    press.offer_id,
                    status=decision.status,
                    kind=decision.kind,
                    reason=decision.reason,
                )
            )
            if decision is not None and not recorded:
                state = await offer_state(session, press.offer_id)

        if state is None or not state.sent:
            await query.answer(UNKNOWN)
            return
        if recorded and decision is not None:
            await query.answer()
            await _show_decision(bot, message, decision_line(decision))
            return
        if state.decision is not None:
            await query.answer(DECIDED)
            await _show_decision(
                bot,
                message,
                decision_line(
                    Decision(
                        state.decision, kind=state.kind, reason=state.reason
                    )
                ),
            )
            return
        await query.answer()
        with suppress(TelegramBadRequest):
            await bot.edit_message_reply_markup(
                chat_id=message.chat.id,
                message_id=message.message_id,
                reply_markup=markup(_step(press)),
            )

    @admin_ops.callback_query(F.data.regexp(YT_REVIEW_BUTTON))
    async def yt_review(query: CallbackQuery) -> None:
        """A press on a YouTube rising offer's card.

        Seed opens the kinds and — only while the offer's language is
        unknown or neither of the two a topic takes — the languages,
        which carry the chosen kind; a payload's `defaultLanguage` of
        `en` or `ru` fills the language silently. Reject opens the
        reasons; maybe is one press. A deciding press records the
        decision once, and the card then says it and loses its buttons.
        Who pressed is never read.
        """
        message = query.message
        press = yt_parse(query.data)
        bot = query.bot
        if press is None or bot is None or not isinstance(message, Message):
            await query.answer()
            return

        decision: YtDecision | None = None
        async with database.session() as session:
            state = await yt_offer_state(session, press.offer_id)
            recorded = False
            if state is not None and state.sent and state.decision is None:
                decision = press.decision(state.known_language)
                if decision is not None:
                    recorded = await yt_record_decision(
                        session,
                        press.offer_id,
                        status=decision.status,
                        kind=decision.kind,
                        language=decision.language,
                        reason=decision.reason,
                    )
            if decision is not None and not recorded:
                state = await yt_offer_state(session, press.offer_id)

        if state is None or not state.sent:
            await query.answer(UNKNOWN)
            return
        if recorded and decision is not None:
            await query.answer()
            await _show_decision(bot, message, yt_decision_line(decision))
            return
        if state.decision is not None:
            await query.answer(DECIDED)
            await _show_decision(
                bot,
                message,
                yt_decision_line(
                    YtDecision(
                        state.decision,
                        kind=state.kind,
                        language=state.language,
                        reason=state.reason,
                    )
                ),
            )
            return
        await query.answer()
        with suppress(TelegramBadRequest):
            await bot.edit_message_reply_markup(
                chat_id=message.chat.id,
                message_id=message.message_id,
                reply_markup=markup(_yt_step(press, state.known_language)),
            )

    @admin_ops.callback_query(F.data.regexp(TG_FAMILY_BUTTON))
    async def tg_family(query: CallbackQuery) -> None:
        """A press on a Telegram pair's card."""
        await _decide_pair(
            query, database, destinations, offers=family.Offers.TELEGRAM
        )

    @admin_ops.callback_query(F.data.regexp(YT_FAMILY_BUTTON))
    async def yt_family(query: CallbackQuery) -> None:
        """A press on a YouTube pair's card."""
        await _decide_pair(
            query, database, destinations, offers=family.Offers.YOUTUBE
        )

    @admin_ops.callback_query(F.data.regexp(CROSS_FAMILY_BUTTON))
    async def cross_family(query: CallbackQuery) -> None:
        """A press on the card of a pair across the platforms."""
        await _decide_pair(
            query, database, destinations, offers=family.Offers.CROSS
        )

    @admin_ops.callback_query(F.data.regexp(TG_FAMILY_REVIEW_BUTTON))
    async def tg_family_review(query: CallbackQuery) -> None:
        """A press on a Telegram candidate's card."""
        await _review_family(
            query, database, offers=family.Offers.TELEGRAM, youtube=False
        )

    @admin_ops.callback_query(F.data.regexp(YT_FAMILY_REVIEW_BUTTON))
    async def yt_family_review(query: CallbackQuery) -> None:
        """A press on a YouTube candidate's card."""
        await _review_family(
            query, database, offers=family.Offers.YOUTUBE, youtube=True
        )

    @admin_ops.callback_query(F.data.regexp(CROSS_FAMILY_REVIEW_BUTTON))
    async def cross_family_review(query: CallbackQuery) -> None:
        """A press on a candidate's card under a pair across the platforms:
        of whichever platform's channel the card is for, as its prefix
        says."""
        await _review_family(
            query,
            database,
            offers=family.Offers.CROSS,
            youtube=(query.data or "").startswith(family.CROSS_YT_REVIEW),
        )

    async def _is_alert_or_active_sub(query: CallbackQuery) -> bool:
        message = query.message
        if message is None:
            return False
        if message.chat.id in alert_chats:
            return True
        if message.chat.type != "private":
            return False
        async with database.session() as session:
            return await is_active_subscriber(
                session, message.chat.id, now=clock()
            )

    subscriber = Router(name="subscriber")
    subscriber.callback_query.filter(_is_alert_or_active_sub)

    @subscriber.callback_query(F.data.regexp(TOP_COMMENTS_BUTTON))
    async def top_comments(query: CallbackQuery) -> None:
        """A press on an alert's top-comments button.

        Sends the top comments of the alert's post or video as they are
        now — as a reply to the message the button is on, into its topic,
        whatever the hour, a press being the operator's own act. Writes
        nothing and edits nothing: the button stays for another press, and
        a later one shows a later reading. Who pressed is never read.

        The callback is answered in every case, as Telegram asks: with
        nothing where the message went, and with a short notice where
        nothing could be shown, the message could not be sent, or the
        message the button is on is no longer accessible.
        """
        press = parse_button(query.data)
        bot = query.bot
        message = query.message
        if press is None or bot is None:
            await query.answer()
            return
        if not isinstance(message, Message):
            # Deleted while the press was in the air: there is no topic
            # and no message to answer.
            await query.answer(UNREACHABLE)
            return
        queue: Queue[Any, Any] = (
            TelegramQueue()
            if press.platform is Platform.TELEGRAM
            else YoutubeQueue()
        )
        try:
            text = await queue.top_comments(database, press.alert_id)
        except Exception:
            # Everything, as for a send: the press is answered, and the
            # bot goes on.
            logger.warning(
                "could not read the top comments of %s alert %d for a press",
                queue.platform.value,
                press.alert_id,
                exc_info=True,
            )
            text = None
        if text is None:
            await query.answer(NO_COMMENTS)
            return
        try:
            await message.reply(
                text,
                parse_mode="HTML",
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        except Exception:
            # Said, and not retried: the operator presses again.
            logger.warning(
                "could not send the top comments of %s alert %d to a press",
                queue.platform.value,
                press.alert_id,
                exc_info=True,
            )
            await query.answer(NOT_SENT)
            return
        await query.answer()

    @admin_ops.callback_query(F.data.regexp(OPEN_ACCESS_BUTTON))
    async def open_access(query: CallbackQuery) -> None:
        """Admin presses ``✅ Выдать доступ`` under an application."""
        message = query.message
        bot = query.bot
        if bot is None or not isinstance(message, Message):
            await query.answer()
            return
        applicant_id = int((query.data or "").removeprefix("ea:"))
        moment = clock()
        async with database.session() as session:
            _view, created = await ensure_unlimited_subscription(
                session, chat_id=applicant_id, at=moment
            )
        with suppress(TelegramBadRequest):
            await bot.edit_message_reply_markup(
                chat_id=message.chat.id,
                message_id=message.message_id,
                reply_markup=None,
            )
        if not created:
            await query.answer(ACCESS_ALREADY_ACTIVE, show_alert=True)
            return
        if subscriber_destination(
            settings, key="access", chat_id=applicant_id
        ).is_quiet(moment):
            await query.answer(ACCESS_GRANTED_QUIET_HOURS, show_alert=True)
            return
        try:
            await bot.send_message(applicant_id, ACCESS_OPENED)
        except TelegramForbiddenError:
            await query.answer(ACCESS_BLOCKED, show_alert=True)
            return
        await query.answer()

    @subscriber.callback_query(F.data.regexp(SIMILAR_BUTTON))
    async def similar(query: CallbackQuery) -> None:
        """A subscriber presses ``🔎 Похожее`` under a radar alert."""
        message = query.message
        if not isinstance(message, Message):
            await query.answer(UNREACHABLE)
            return
        video_id = (query.data or "").removeprefix("sm:")
        if searcher is None:
            if stats is not None:
                stats.failed_searches += 1
            await message.reply(SEARCH_ERROR, parse_mode="HTML")
            await query.answer()
            return
        async with database.session() as session:
            found = (
                await video_vectors(
                    session, video_ids=[video_id], model_key=MODEL_KEY
                )
            ).get(video_id)
        if found is None or (found.title is None and found.summary is None):
            await message.reply(SIMILAR_EMPTY)
            await query.answer()
            return
        if found.summary is not None and found.title is not None:
            vector = blend(
                decode(found.summary), decode(found.title), SUMMARY_WEIGHT
            )
        elif found.title is not None:
            vector = decode(found.title)
        else:
            assert found.summary is not None
            vector = decode(found.summary)
        moment = clock()
        try:
            lists = await searcher.similar(
                vector, without=video_id, top=5, now=moment
            )
        except Busy:
            await message.reply(SEARCH_BUSY, parse_mode="HTML")
            await query.answer()
            return
        except Exception as exc:
            if stats is not None:
                stats.failed_searches += 1
            logger.warning(
                "similar search failed for video %s: %s",
                video_id,
                type(exc).__name__,
                exc_info=True,
            )
            await message.reply(SEARCH_ERROR, parse_mode="HTML")
            await query.answer()
            return
        if stats is not None:
            stats.similar += 1
        hits = lists.merged(Period.ALL, Lang.ALL)[:5]
        await message.reply(
            render_similar_page(hits, now=moment),
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        await query.answer()

    search_mode: set[int] = set()
    admin_state = AdminState()
    dispatcher.include_router(admin_ops)
    dispatcher.include_router(
        build_admin_router(
            database,
            admin_id=effective_admin,
            state=admin_state,
            default_reply_markup=lambda cid, subscriber=None: (
                subscriber_keyboard(
                    cid, admin_id=effective_admin, subscriber=subscriber
                )
            ),
            clear_search=search_mode.discard,
            now=clock,
        )
    )
    dispatcher.include_router(subscriber)
    dispatcher.include_router(
        build_mcp_router(
            database,
            clear_search=search_mode.discard,
            clear_admin=admin_state.clear,
            admin_id=effective_admin,
            now=clock,
        )
    )
    dispatcher.include_router(
        build_public_router(
            database,
            searcher=searcher,
            applications=applications,
            stats=stats,
            admin_id=effective_admin,
            search_mode=search_mode,
            clear_admin=admin_state.clear,
            now=clock,
        )
    )
    return dispatcher


def _step(press: Press) -> Keyboard:
    """The buttons a press that decides nothing shows."""
    if press.kind is PressKind.SEED:
        return kinds(press.offer_id)
    if press.kind is PressKind.REJECT:
        return reasons(press.offer_id)
    return first_step(press.offer_id)


def _yt_step(press: YtPress, known_language: YtLang | None) -> Keyboard:
    """The buttons a YouTube press that decides nothing shows."""
    if press.kind is YtPressKind.SEED:
        return yt_kinds(press.offer_id)
    if press.kind is YtPressKind.REJECT:
        return yt_reasons(press.offer_id)
    # The offer's language is unknown or other than the two a topic
    # takes: ask it, carrying the kind just chosen.
    if (
        press.kind is YtPressKind.KIND
        and known_language is None
        and isinstance(press.value, YtChannelKind)
    ):
        return yt_languages(press.offer_id, press.value)
    return yt_first_step(press.offer_id)


async def _decide_pair(
    query: CallbackQuery,
    database: Database,
    destinations: Sequence[Destination],
    *,
    offers: family.Offers,
) -> None:
    """A press on a possible family's card, on the offers named: a
    platform's pairs', or the pairs across the platforms'.

    «Да» or «Нет» records the pair's decision once — on a card the bot
    sent that has none and was not withdrawn — and the card then says it
    and loses its buttons. Where «Да» landed on a pair with a candidate,
    that channel's card is sent at once under the pair's, whatever the
    hour, as a reply into the same topic. A press on a decided card
    answers «уже размечено»; on a withdrawn one, that the pair's decision
    was withdrawn; on a card this database does not know, that there is
    no such offer. Who pressed is never read.
    """
    press = family.parse_pair(query.data, offers=offers)
    message = query.message
    bot = query.bot
    if press is None or bot is None or not isinstance(message, Message):
        await query.answer()
        return

    async with database.session() as session:
        state = await _pair_state(session, press.offer_id, offers)
        recorded = (
            state is not None
            and state.sent
            and not state.withdrawn
            and state.decision is None
            and await _record_pair(
                session, press.offer_id, press.decision, offers=offers
            )
        )
        started = (
            recorded
            and press.decision is AffiliationDecision.CONFIRMED
            and await _start_review(session, press.offer_id, offers=offers)
        )
        if not recorded:
            state = await _pair_state(session, press.offer_id, offers)

    if state is None or not state.sent:
        await query.answer(UNKNOWN)
        return
    if state.withdrawn:
        await query.answer(WITHDRAWN)
        return
    if recorded:
        await query.answer()
        await _show_decision(
            bot, message, family.pair_decision_line(press.decision)
        )
        if started:
            # Reply under the pair's card in whichever chat holds it: the
            # admin DM for new cards, or the alert group for legacy ones.
            reply_dest = Destination(
                key="family_reply",
                platform=(
                    Platform.YOUTUBE
                    if offers is family.Offers.YOUTUBE
                    else Platform.TELEGRAM
                ),
                chat_id=message.chat.id,
                topic_id=message.message_thread_id,
                daily_cap=0,
                quiet_from=0,
                quiet_to=0,
                digest_hour=0,
                zone=settings.watch_timezone,
            )
            await send_family_review(
                database,
                reply_dest,
                BotSender(bot),
                press.offer_id,
                offers=offers,
            )
        return
    if state.decision is not None:
        await query.answer(DECIDED)
        await _show_decision(
            bot, message, family.pair_decision_line(state.decision)
        )
        return
    await query.answer()


async def _pair_state(
    session: AsyncSession, offer_id: int, offers: family.Offers
) -> (
    tg_families.OfferState
    | yt_families.OfferState
    | cross_families.OfferState
    | None
):
    """Where a pressed pair's offer stands, on the offers a press is on."""
    match offers:
        case family.Offers.CROSS:
            return await cross_families.offer_state(session, offer_id)
        case family.Offers.YOUTUBE:
            return await yt_families.offer_state(session, offer_id)
        case _:
            return await tg_families.offer_state(session, offer_id)


async def _record_pair(
    session: AsyncSession,
    offer_id: int,
    decision: AffiliationDecision,
    *,
    offers: family.Offers,
) -> bool:
    match offers:
        case family.Offers.CROSS:
            return await cross_families.record_decision(
                session, offer_id, decision=decision
            )
        case family.Offers.YOUTUBE:
            return await yt_families.record_decision(
                session, offer_id, decision=decision
            )
        case _:
            return await tg_families.record_decision(
                session, offer_id, decision=decision
            )


def _candidate[Id: (int, str)](
    *sides: tuple[Id, ChannelStatus | None],
) -> Id | None:
    """The channel of a pair that is still a candidate, where there is
    one. A pair is shown with a seed on a side, so there is at most
    one. A channel the inventory does not hold has no status, and is
    reviewed as a candidate is: its record is what the review lands on
    once the pair's confirmation made it."""
    for channel_id, status in sides:
        if status is None or status is ChannelStatus.CANDIDATE:
            return channel_id
    return None


async def _start_review(
    session: AsyncSession, offer_id: int, *, offers: family.Offers
) -> bool:
    """Say which channel of a confirmed pair is to be reviewed; whether
    there was one to review."""
    match offers:
        case family.Offers.CROSS:
            card = await cross_families.card(session, offer_id)
            if card is None:
                return False
            # A shown pair holds at most one channel that is not a seed.
            if card.telegram.status is ChannelStatus.CANDIDATE:
                return await cross_families.start_review(
                    session,
                    offer_id,
                    platform="tg",
                    channel_id=card.tg_channel_id,
                )
            reviewed = _candidate((card.yt_channel_id, card.youtube.status))
            return reviewed is not None and await cross_families.start_review(
                session, offer_id, platform="yt", channel_id=reviewed
            )
        case family.Offers.YOUTUBE:
            yt_card = await yt_families.card(session, offer_id)
            if yt_card is None:
                return False
            yt_channel_id = _candidate(
                (yt_card.channel_a, yt_card.a.status),
                (yt_card.channel_b, yt_card.b.status),
            )
            return (
                yt_channel_id is not None
                and await yt_families.start_review(
                    session, offer_id, channel_id=yt_channel_id
                )
            )
        case _:
            tg_card = await tg_families.card(session, offer_id)
            if tg_card is None:
                return False
            tg_channel_id = _candidate(
                (tg_card.channel_a, tg_card.a.status),
                (tg_card.channel_b, tg_card.b.status),
            )
            return (
                tg_channel_id is not None
                and await tg_families.start_review(
                    session, offer_id, channel_id=tg_channel_id
                )
            )


@dataclass(frozen=True, slots=True)
class _Review:
    """A candidate's review as the press handler reads it, from whichever
    offers it is on: its card's delivery, its decision and its choices — a
    Telegram review's kind and reason, a YouTube review's kind, language
    and reason — and the reviewed YouTube channel's payload language."""

    sent: bool
    withdrawn: bool
    decision: ChannelStatus | None = None
    kind: ChannelKind | None = None
    reason: RejectReason | None = None
    yt_kind: YtChannelKind | None = None
    language: YtLang | None = None
    yt_reason: YtRejectReason | None = None
    known_language: YtLang | None = None


async def _review_state(
    session: AsyncSession, offer_id: int, offers: family.Offers
) -> _Review | None:
    """Where a pressed candidate's review stands, on the offers a press is
    on; ``None`` for an id this database lacks."""
    match offers:
        case family.Offers.CROSS:
            cross = await cross_families.offer_state(session, offer_id)
            if cross is None:
                return None
            return _Review(
                cross.review_sent,
                cross.withdrawn,
                cross.review_decision,
                kind=cross.review_kind,
                reason=cross.review_reason,
                yt_kind=cross.review_yt_kind,
                language=cross.review_language,
                yt_reason=cross.review_yt_reason,
                known_language=cross.known_language,
            )
        case family.Offers.YOUTUBE:
            youtube = await yt_families.offer_state(session, offer_id)
            if youtube is None:
                return None
            return _Review(
                youtube.review_sent,
                youtube.withdrawn,
                youtube.review_decision,
                yt_kind=youtube.review_kind,
                language=youtube.review_language,
                yt_reason=youtube.review_reason,
                known_language=youtube.known_language,
            )
        case _:
            telegram = await tg_families.offer_state(session, offer_id)
            if telegram is None:
                return None
            return _Review(
                telegram.review_sent,
                telegram.withdrawn,
                telegram.review_decision,
                kind=telegram.review_kind,
                reason=telegram.review_reason,
            )


def _review_press(
    data: str | None, offers: family.Offers, *, youtube: bool
) -> Press | YtPress | None:
    """A candidate's button data as the rising review's press, on the
    offers a press is on and for a channel of the platform named;
    ``None`` for anything else."""
    match (offers, youtube):
        case (family.Offers.CROSS, True):
            return family.parse_cross_yt_review(data)
        case (family.Offers.CROSS, False):
            return family.parse_cross_tg_review(data)
        case (_, True):
            return family.parse_yt_review(data)
        case _:
            return family.parse_tg_review(data)


def _decided(
    press: Press | YtPress, state: _Review, *, youtube: bool
) -> Decision | YtDecision | None:
    """What a deciding press decides, as the platform's `mark` command
    would record it; ``None`` for a press that decides nothing."""
    if youtube:
        assert isinstance(press, YtPress)
        return press.decision(state.known_language)
    assert isinstance(press, Press)
    return press.decision


async def _record_review(
    session: AsyncSession,
    offer_id: int,
    offers: family.Offers,
    decision: Decision | YtDecision,
    *,
    youtube: bool,
) -> bool:
    """Record a deciding press on the candidate's card, on the pair's row
    in the offers a press is on; whether it did."""
    if youtube:
        assert isinstance(decision, YtDecision)
        if offers is family.Offers.CROSS:
            return await cross_families.record_youtube_review(
                session,
                offer_id,
                status=decision.status,
                kind=decision.kind,
                language=decision.language,
                reason=decision.reason,
            )
        return await yt_families.record_review(
            session,
            offer_id,
            status=decision.status,
            kind=decision.kind,
            language=decision.language,
            reason=decision.reason,
        )
    assert isinstance(decision, Decision)
    if offers is family.Offers.CROSS:
        return await cross_families.record_telegram_review(
            session,
            offer_id,
            status=decision.status,
            kind=decision.kind,
            reason=decision.reason,
        )
    return await tg_families.record_review(
        session,
        offer_id,
        status=decision.status,
        kind=decision.kind,
        reason=decision.reason,
    )


def _review_line(decision: Decision | YtDecision) -> str:
    """The line a candidate's card gains once its review is decided."""
    if isinstance(decision, YtDecision):
        return yt_decision_line(decision)
    return decision_line(decision)


async def _review_family(
    query: CallbackQuery,
    database: Database,
    *,
    offers: family.Offers,
    youtube: bool,
) -> None:
    """A press on a candidate's card: as on a rising offer's.

    The card is on the offers named — a platform's pairs', or the pairs
    across the platforms — and for a channel of the platform ``youtube``
    names: of either, under a pair across the platforms.

    Seed and reject show their second step and back the first, writing
    nothing — for a YouTube channel a kind press opens the languages where
    the channel's payload names neither `en` nor `ru`, as on a rising card.
    A deciding press records the review once on the pair's row, and the
    card then says it and loses its buttons. A press on a decided card
    answers «уже размечено»; on a withdrawn one, that the pair's decision
    was withdrawn; on a card this database does not know, that there is
    no such offer. Who pressed is never read.
    """
    press = _review_press(query.data, offers, youtube=youtube)
    offer_id = press.offer_id if press is not None else None
    message = query.message
    bot = query.bot
    if offer_id is None or bot is None or not isinstance(message, Message):
        await query.answer()
        return

    recorded = False
    decision: Decision | YtDecision | None = None
    async with database.session() as session:
        state = await _review_state(session, offer_id, offers)
        if (
            state is not None
            and state.sent
            and not state.withdrawn
            and state.decision is None
        ):
            assert press is not None
            decision = _decided(press, state, youtube=youtube)
            if decision is not None:
                recorded = await _record_review(
                    session, offer_id, offers, decision, youtube=youtube
                )
        if not recorded:
            state = await _review_state(session, offer_id, offers)

    if state is None or not state.sent:
        await query.answer(UNKNOWN)
        return
    if state.withdrawn:
        await query.answer(WITHDRAWN)
        return
    if recorded:
        await query.answer()
        assert decision is not None
        await _show_decision(bot, message, _review_line(decision))
        return
    if state.decision is not None:
        await query.answer(DECIDED)
        line = (
            yt_decision_line(
                YtDecision(
                    state.decision,
                    kind=state.yt_kind,
                    language=state.language,
                    reason=state.yt_reason,
                )
            )
            if youtube
            else decision_line(
                Decision(state.decision, kind=state.kind, reason=state.reason)
            )
        )
        await _show_decision(bot, message, line)
        return
    await query.answer()
    assert press is not None
    if youtube:
        assert isinstance(press, YtPress)
        step = _yt_step(press, state.known_language)
    else:
        assert isinstance(press, Press)
        step = _step(press)
    with suppress(TelegramBadRequest):
        await bot.edit_message_reply_markup(
            chat_id=message.chat.id,
            message_id=message.message_id,
            reply_markup=markup(family.under(step, offers, youtube=youtube)),
        )


async def _show_decision(bot: Bot, message: Message, line: str) -> None:
    """The card with its decision said, and no buttons left.

    Its text as Telegram holds it, so the card is not read again; a card
    that already says it — the other of two presses — only loses its
    buttons.
    """
    text = message.html_text
    with suppress(TelegramBadRequest):
        if text.endswith(line):
            await bot.edit_message_reply_markup(
                chat_id=message.chat.id,
                message_id=message.message_id,
                reply_markup=None,
            )
            return
        await bot.edit_message_text(
            text=f"{text}\n\n{line}",
            chat_id=message.chat.id,
            message_id=message.message_id,
            parse_mode="HTML",
            link_preview_options=message.link_preview_options,
            reply_markup=None,
        )
