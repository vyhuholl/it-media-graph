"""The aiogram binding: the one place that touches the Bot API.

Kept small on purpose. Everything worth testing — what a message says,
when it is held, how the queue is claimed, what `/status` reports — lives
in modules that do not import aiogram, so the untested surface here is a
token, the configured chats and a few callbacks.

Three guarantees are enforced at this boundary rather than deeper,
because this is where an outsider can first be seen:

* **Only configured places.** Alerts go to the destinations the settings
  name — topics of the one chat — and to no other.
* **Nobody else is answered.** A message from a chat that is not
  configured is dropped before a handler runs. The bot's username is
  discoverable, so strangers will find it, and the inventory is the
  operator's own subscriptions.
* **A chat the bot cannot reach stops it at start,** not at the first
  alert, hours or days later.

A press on a rising offer's card is taken in the one chat alone — both
platforms' buttons live there, and a card's `rv:` or `yv:` data answers
only its own handler — and what a press records names nobody: the
handlers read the button's data and the message, never who pressed.

So is a press on a possible family's cards (`bot/family.py`): a pair's
card — `tf:` on Telegram, `yf:` on YouTube — records «Да» or «Нет» on the
pair's row, and where «Да» lands on a pair with a candidate, sends that
channel's card at once under the pair's, whatever the hour; the
candidate's card — `tr:` and `yr:` — records its review on the same row.
Each prefix answers only its own handler. A
press on an alert's top-comments button (`tg:` or `yt:`) is taken the same
way, and sends the top comments of its post or video as a reply to the
message it is on; it writes nothing, and the button stays.
"""

import logging
from collections.abc import Sequence
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot, Dispatcher, F
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    ReplyParameters,
)
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.bot import family
from itgraph.bot.app import Edit, Sender, send_family_review
from itgraph.bot.destinations import Destination, Platform
from itgraph.bot.queues import Queue, TelegramQueue, YoutubeQueue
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
from itgraph.db import tg_affiliation_offers as tg_families
from itgraph.db import yt_affiliation_offers as yt_families
from itgraph.db.models import (
    AffiliationDecision,
    ChannelStatus,
    YtAlertRoute,
    YtChannelKind,
    YtLang,
)
from itgraph.db.session import Database
from itgraph.db.tg_offers import offer_state, record_decision
from itgraph.db.yt_offers import (
    offer_state as yt_offer_state,
)
from itgraph.db.yt_offers import (
    record_decision as yt_record_decision,
)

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
# What a possible family's cards send: a pair's on Telegram and on
# YouTube, and a candidate's on either; `bot/family.py` reads the rest.
TG_FAMILY_BUTTON = r"^tf:"
YT_FAMILY_BUTTON = r"^yf:"
TG_FAMILY_REVIEW_BUTTON = r"^tr:"
YT_FAMILY_REVIEW_BUTTON = r"^yr:"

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
        message = await self._bot.send_message(
            destination.chat_id,
            text,
            message_thread_id=destination.topic_id,
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(
                is_disabled=not preview, url=preview_url
            ),
            reply_markup=markup(keyboard) if keyboard is not None else None,
            # A candidate's card goes under its pair's: the reply keeps
            # the topic the pair's card is in.
            reply_parameters=(
                ReplyParameters(message_id=reply_to)
                if reply_to is not None
                else None
            ),
        )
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


def build_dispatcher(
    database: Database, destinations: Sequence[Destination]
) -> Dispatcher:
    """The handlers, filtered to the configured chats before any runs."""
    dispatcher = Dispatcher()
    telegram = next(
        (d for d in destinations if d.platform is Platform.TELEGRAM), None
    )
    youtube: dict[YtAlertRoute, Destination] = {
        d.route: d
        for d in destinations
        if d.platform is Platform.YOUTUBE and d.route is not None
    }

    # Applied as a filter rather than checked inside each handler: a
    # handler added later inherits it instead of having to remember. Any
    # topic of a configured chat counts, General included.
    dispatcher.message.filter(F.chat.id.in_({d.chat_id for d in destinations}))
    dispatcher.callback_query.filter(
        F.message.chat.id.in_({d.chat_id for d in destinations})
    )

    @dispatcher.message(Command("status"))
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

    @dispatcher.callback_query(F.data.regexp(REVIEW_BUTTON))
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

    @dispatcher.callback_query(F.data.regexp(YT_REVIEW_BUTTON))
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

    @dispatcher.callback_query(F.data.regexp(TG_FAMILY_BUTTON))
    async def tg_family(query: CallbackQuery) -> None:
        """A press on a Telegram pair's card."""
        await _decide_pair(query, database, destinations, youtube=False)

    @dispatcher.callback_query(F.data.regexp(YT_FAMILY_BUTTON))
    async def yt_family(query: CallbackQuery) -> None:
        """A press on a YouTube pair's card."""
        await _decide_pair(query, database, destinations, youtube=True)

    @dispatcher.callback_query(F.data.regexp(TG_FAMILY_REVIEW_BUTTON))
    async def tg_family_review(query: CallbackQuery) -> None:
        """A press on a Telegram candidate's card."""
        await _review_family(query, database, youtube=False)

    @dispatcher.callback_query(F.data.regexp(YT_FAMILY_REVIEW_BUTTON))
    async def yt_family_review(query: CallbackQuery) -> None:
        """A press on a YouTube candidate's card."""
        await _review_family(query, database, youtube=True)

    @dispatcher.callback_query(F.data.regexp(TOP_COMMENTS_BUTTON))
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
    youtube: bool,
) -> None:
    """A press on a possible family's card, on either platform.

    «Да» or «Нет» records the pair's decision once — on a card the bot
    sent that has none and was not withdrawn — and the card then says it
    and loses its buttons. Where «Да» landed on a pair with a candidate,
    that channel's card is sent at once under the pair's, whatever the
    hour, as a reply into the same topic. A press on a decided card
    answers «уже размечено»; on a withdrawn one, that the pair's decision
    was withdrawn; on a card this database does not know, that there is
    no such offer. Who pressed is never read.
    """
    press = family.parse_pair(query.data, youtube=youtube)
    message = query.message
    bot = query.bot
    if press is None or bot is None or not isinstance(message, Message):
        await query.answer()
        return

    async with database.session() as session:
        state = await _pair_state(session, press.offer_id, youtube=youtube)
        recorded = (
            state is not None
            and state.sent
            and not state.withdrawn
            and state.decision is None
            and await _record_pair(
                session, press.offer_id, press.decision, youtube=youtube
            )
        )
        started = (
            recorded
            and press.decision is AffiliationDecision.CONFIRMED
            and await _start_review(session, press.offer_id, youtube=youtube)
        )
        if not recorded:
            state = await _pair_state(session, press.offer_id, youtube=youtube)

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
            # The topic the pair's card is in is among the destinations;
            # the others have nothing due for this offer and send none.
            platform = Platform.YOUTUBE if youtube else Platform.TELEGRAM
            sender = BotSender(bot)
            for destination in destinations:
                if (
                    destination.platform is platform
                    and destination.chat_id == message.chat.id
                ):
                    await send_family_review(
                        database, destination, sender, press.offer_id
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
    session: AsyncSession, offer_id: int, *, youtube: bool
) -> tg_families.OfferState | yt_families.OfferState | None:
    """Where a pressed pair's offer stands, on its platform."""
    if youtube:
        return await yt_families.offer_state(session, offer_id)
    return await tg_families.offer_state(session, offer_id)


async def _record_pair(
    session: AsyncSession,
    offer_id: int,
    decision: AffiliationDecision,
    *,
    youtube: bool,
) -> bool:
    if youtube:
        return await yt_families.record_decision(
            session, offer_id, decision=decision
        )
    return await tg_families.record_decision(
        session, offer_id, decision=decision
    )


def _candidate[Id: (int, str)](
    *sides: tuple[Id, ChannelStatus],
) -> Id | None:
    """The channel of a pair that is still a candidate, where there is
    one. A pair is shown with a seed on a side, so there is at most
    one."""
    for channel_id, status in sides:
        if status is ChannelStatus.CANDIDATE:
            return channel_id
    return None


async def _start_review(
    session: AsyncSession, offer_id: int, *, youtube: bool
) -> bool:
    """Say which channel of a confirmed pair is to be reviewed; whether
    there was one to review."""
    if youtube:
        yt_card = await yt_families.card(session, offer_id)
        if yt_card is None:
            return False
        yt_channel_id = _candidate(
            (yt_card.channel_a, yt_card.a.status),
            (yt_card.channel_b, yt_card.b.status),
        )
        return yt_channel_id is not None and await yt_families.start_review(
            session, offer_id, channel_id=yt_channel_id
        )
    tg_card = await tg_families.card(session, offer_id)
    if tg_card is None:
        return False
    tg_channel_id = _candidate(
        (tg_card.channel_a, tg_card.a.status),
        (tg_card.channel_b, tg_card.b.status),
    )
    return tg_channel_id is not None and await tg_families.start_review(
        session, offer_id, channel_id=tg_channel_id
    )


async def _review_family(
    query: CallbackQuery, database: Database, *, youtube: bool
) -> None:
    """A press on a candidate's card, on either platform: as on a rising
    offer's.

    Seed and reject show their second step and back the first, writing
    nothing — on YouTube a kind press opens the languages where the
    channel's payload names neither `en` nor `ru`, as on a rising card. A
    deciding press records the review once on the pair's row, and the
    card then says it and loses its buttons. A press on a decided card
    answers «уже размечено»; on a withdrawn one, that the pair's decision
    was withdrawn; on a card this database does not know, that there is
    no such offer. Who pressed is never read.
    """
    tg_press = family.parse_tg_review(query.data) if not youtube else None
    yt_press = family.parse_yt_review(query.data) if youtube else None
    offer_id = (
        yt_press.offer_id
        if yt_press is not None
        else tg_press.offer_id
        if tg_press
        else None
    )
    message = query.message
    bot = query.bot
    if offer_id is None or bot is None or not isinstance(message, Message):
        await query.answer()
        return

    tg_decision: Decision | None = None
    yt_decision: YtDecision | None = None
    recorded = False
    async with database.session() as session:
        if youtube:
            yt_state = await yt_families.offer_state(session, offer_id)
            if (
                yt_state is not None
                and yt_state.review_sent
                and not yt_state.withdrawn
                and yt_state.review_decision is None
            ):
                assert yt_press is not None
                yt_decision = yt_press.decision(yt_state.known_language)
                if yt_decision is not None:
                    recorded = await yt_families.record_review(
                        session,
                        offer_id,
                        status=yt_decision.status,
                        kind=yt_decision.kind,
                        language=yt_decision.language,
                        reason=yt_decision.reason,
                    )
            if not recorded:
                yt_state = await yt_families.offer_state(session, offer_id)
        else:
            tg_state = await tg_families.offer_state(session, offer_id)
            if (
                tg_state is not None
                and tg_state.review_sent
                and not tg_state.withdrawn
                and tg_state.review_decision is None
            ):
                assert tg_press is not None
                tg_decision = tg_press.decision
                if tg_decision is not None:
                    recorded = await tg_families.record_review(
                        session,
                        offer_id,
                        status=tg_decision.status,
                        kind=tg_decision.kind,
                        reason=tg_decision.reason,
                    )
            if not recorded:
                tg_state = await tg_families.offer_state(session, offer_id)

    state: tg_families.OfferState | yt_families.OfferState | None
    if youtube:
        state = yt_state
    else:
        state = tg_state
    if state is None or not state.review_sent:
        await query.answer(UNKNOWN)
        return
    if state.withdrawn:
        await query.answer(WITHDRAWN)
        return
    if recorded:
        await query.answer()
        line = (
            yt_decision_line(yt_decision)
            if youtube and yt_decision is not None
            else decision_line(tg_decision)
            if tg_decision is not None
            else ""
        )
        await _show_decision(bot, message, line)
        return
    if state.review_decision is not None:
        await query.answer(DECIDED)
        if youtube and isinstance(state, yt_families.OfferState):
            await _show_decision(
                bot,
                message,
                yt_decision_line(
                    YtDecision(
                        state.review_decision,
                        kind=state.review_kind,
                        language=state.review_language,
                        reason=state.review_reason,
                    )
                ),
            )
        elif isinstance(state, tg_families.OfferState):
            await _show_decision(
                bot,
                message,
                decision_line(
                    Decision(
                        state.review_decision,
                        kind=state.review_kind,
                        reason=state.review_reason,
                    )
                ),
            )
        return
    await query.answer()
    if youtube:
        assert yt_press is not None
        assert isinstance(state, yt_families.OfferState)
        step = family.under(
            _yt_step(yt_press, state.known_language), youtube=True
        )
    else:
        assert tg_press is not None
        step = family.under(_step(tg_press))
    with suppress(TelegramBadRequest):
        await bot.edit_message_reply_markup(
            chat_id=message.chat.id,
            message_id=message.message_id,
            reply_markup=markup(step),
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
