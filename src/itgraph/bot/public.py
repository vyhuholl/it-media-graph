"""The public router: private chats' onboarding, search, about, the
hot-topics toggle, and early-access requests.

Filtered to ``F.chat.type == "private"`` so groups — the alert chat
included — never enter any handler here. Unknown slash commands fall
through unanswered. Search mode and ranked result records live in memory
alone, scoped to the dispatcher instance so rebuilding it simulates a
restart cleanly.
"""

import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from typing import Protocol

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    LinkPreviewOptions,
    Message,
    ReplyKeyboardMarkup,
)

from itgraph.bot.app import BotStats
from itgraph.bot.applications import Application, Applications
from itgraph.bot.copy import (
    APPLICATION_ALREADY_SENT,
    APPLICATIONS_FULL,
    BTN_ABOUT,
    BTN_ADMIN,
    BTN_CANCEL,
    BTN_MCP,
    BTN_PRIVACY,
    BTN_REQUEST_ACCESS,
    BTN_SEARCH,
    BTN_TERMS,
    BTN_TOPICS_OFF,
    BTN_TOPICS_ON,
    PLAIN_TEXT_OUTSIDE_MODE,
    PRIVACY_URL,
    RESULTS_STALE,
    SEARCH_BUSY,
    SEARCH_CANCELLED,
    SEARCH_ERROR,
    SEARCH_PLACEHOLDER,
    SEARCHING,
    START_SUBSCRIBER,
    START_SUBSCRIBER_TOPICS_OFF,
    STATUS_LISTED_UNSTARTED,
    STATUS_SUBSCRIBER,
    STATUS_SUBSCRIBER_TOPICS_OFF,
    TERMS_URL,
    TOPICS_TURNED_OFF,
    TOPICS_TURNED_ON,
    about_text,
    query_too_short,
    quota_exhausted,
    search_prompt,
    start_non_subscriber,
    status_non_subscriber,
)
from itgraph.bot.search import (
    DEFAULT_REPLY_BUTTONS,
    REQUEST_ACCESS_DATA,
    SEARCH_REPLY_BUTTONS,
    RecordStore,
    SearchFilter,
    SearchRecord,
    apply_action,
    filter_rows,
    is_topic,
    page_slice,
    parse_action,
    pick_hits,
)
from itgraph.bot.search_render import render_search_page
from itgraph.bot.searching import Busy
from itgraph.bot.tg_review import Keyboard
from itgraph.config import settings
from itgraph.db.bot_subscriptions import SubscriberView, get_subscriber
from itgraph.db.bot_trials import (
    remaining,
    spend,
    trial_key,
    was_requested,
)
from itgraph.db.session import Database
from itgraph.db.yt_radar import (
    start_subscriber,
    turn_hot_topics_off,
    turn_hot_topics_on,
)
from itgraph.embed.rank import Lists

__all__ = [
    "SearchRunner",
    "build_public_router",
    "reply_default",
    "subscriber_keyboard",
]

logger = logging.getLogger(__name__)

_NOT_MODIFIED = "message is not modified"


class _Unread:
    """A subscription row the caller has not read for the keyboard."""


_UNREAD = _Unread()


class SearchRunner(Protocol):
    """What the public handlers need from `bot.searching.Searcher`."""

    async def search(
        self, query: str, *, top: int = 20, now: datetime | None = None
    ) -> Lists: ...


def _inline_markup(keyboard: Keyboard) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=label, callback_data=data)
                for label, data in row
            ]
            for row in keyboard
        ]
    )


def reply_default(
    chat_id: int,
    *,
    admin_id: int | None,
    is_subscriber: bool = False,
    topics_off: bool = False,
) -> ReplyKeyboardMarkup:
    """A private chat's default reply keyboard.

    An active subscriber gets search and MCP, then the hot-topics toggle
    naming their state beside About; everyone else gets search and About.
    The admin's row comes last.
    """
    rows: list[tuple[str, ...]] = (
        [
            (BTN_SEARCH, BTN_MCP),
            (BTN_TOPICS_OFF if topics_off else BTN_TOPICS_ON, BTN_ABOUT),
        ]
        if is_subscriber
        else [DEFAULT_REPLY_BUTTONS[0]]
    )
    if admin_id is not None and chat_id == admin_id:
        rows.append((BTN_ADMIN,))
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=label) for label in row] for row in rows
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def subscriber_keyboard(
    chat_id: int, *, admin_id: int | None, subscriber: SubscriberView | None
) -> ReplyKeyboardMarkup:
    """The default keyboard for a chat whose active subscription is
    ``subscriber``, or ``None`` for a chat without one."""
    return reply_default(
        chat_id,
        admin_id=admin_id,
        is_subscriber=subscriber is not None,
        topics_off=subscriber is not None
        and subscriber.hot_topics_off_at is not None,
    )


def _reply_search() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=label) for label in row]
            for row in SEARCH_REPLY_BUTTONS
        ],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder=SEARCH_PLACEHOLDER,
    )


def _about_markup(*, is_subscriber: bool) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text=BTN_TERMS, url=TERMS_URL),
            InlineKeyboardButton(text=BTN_PRIVACY, url=PRIVACY_URL),
        ]
    ]
    if not is_subscriber:
        rows.append(
            [
                InlineKeyboardButton(
                    text=BTN_REQUEST_ACCESS,
                    callback_data=REQUEST_ACCESS_DATA,
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _quota_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_REQUEST_ACCESS,
                    callback_data=REQUEST_ACCESS_DATA,
                )
            ]
        ]
    )


def _without_button(
    current: InlineKeyboardMarkup | None, callback_data: str
) -> InlineKeyboardMarkup | None:
    if current is None:
        return None
    rows = [
        [btn for btn in row if btn.callback_data != callback_data]
        for row in current.inline_keyboard
    ]
    kept = [row for row in rows if row]
    return InlineKeyboardMarkup(inline_keyboard=kept) if kept else None


def _message_gone(exc: TelegramBadRequest) -> bool:
    text = exc.message.lower()
    return (
        "message to edit not found" in text
        or "message can't be edited" in text
    )


async def _edit_or_send(
    bot: Bot,
    message: Message,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> int:
    """Edit ``message`` in place; if it was deleted meanwhile, send anew."""
    preview = LinkPreviewOptions(is_disabled=True)
    try:
        await bot.edit_message_text(
            text,
            chat_id=message.chat.id,
            message_id=message.message_id,
            parse_mode="HTML",
            link_preview_options=preview,
            reply_markup=reply_markup,
        )
        return message.message_id
    except TelegramBadRequest as exc:
        if _NOT_MODIFIED in exc.message.lower():
            return message.message_id
        if not _message_gone(exc):
            raise
    resent = await bot.send_message(
        message.chat.id,
        text,
        parse_mode="HTML",
        link_preview_options=preview,
        reply_markup=reply_markup,
    )
    return resent.message_id


def build_public_router(
    database: Database,
    *,
    searcher: SearchRunner | None = None,
    applications: Applications | None = None,
    stats: BotStats | None = None,
    admin_id: int | None = None,
    search_mode: set[int] | None = None,
    clear_admin: Callable[[], None] | None = None,
    now: Callable[[], datetime] | None = None,
) -> Router:
    """Router answering private chats for onboarding, search, and early access."""
    router = Router(name="public")
    router.message.filter(F.chat.type == "private")
    router.callback_query.filter(F.message.chat.type == "private")

    clock = now or (lambda: datetime.now(UTC))
    active_search: set[int] = search_mode if search_mode is not None else set()
    records = RecordStore(clock=clock)

    async def _subscriber(chat_id: int) -> SubscriberView | None:
        """The chat's active subscription, or ``None`` without one."""
        async with database.session() as session:
            row = await get_subscriber(session, chat_id)
        return row if row is not None and row.is_active(clock()) else None

    async def _default_kb(
        chat_id: int, *, subscriber: SubscriberView | None | _Unread = _UNREAD
    ) -> ReplyKeyboardMarkup:
        if isinstance(subscriber, _Unread):
            subscriber = await _subscriber(chat_id)
        return subscriber_keyboard(
            chat_id, admin_id=admin_id, subscriber=subscriber
        )

    async def enter_search(message: Message, chat_id: int) -> None:
        if clear_admin is not None and chat_id == admin_id:
            clear_admin()
        limit = settings.bot_search_trial_queries
        if await _subscriber(chat_id) is not None:
            active_search.add(chat_id)
            await message.answer(
                search_prompt(None, limit),
                parse_mode="HTML",
                reply_markup=_reply_search(),
            )
            return
        account = trial_key(chat_id)
        async with database.session() as session:
            left = await remaining(session, account, limit=limit)
        if left <= 0:
            active_search.discard(chat_id)
            await message.answer(
                quota_exhausted(limit),
                parse_mode="HTML",
                reply_markup=_quota_markup(),
            )
            return
        active_search.add(chat_id)
        await message.answer(
            search_prompt(left, limit),
            parse_mode="HTML",
            reply_markup=_reply_search(),
        )

    @router.message(Command("start"))
    async def start(message: Message) -> None:
        chat_id = message.chat.id
        active_search.discard(chat_id)
        if clear_admin is not None and chat_id == admin_id:
            clear_admin()
        subscriber = await _subscriber(chat_id)
        if subscriber is None:
            await message.answer(
                start_non_subscriber(settings.bot_search_trial_queries),
                parse_mode="HTML",
                reply_markup=await _default_kb(chat_id, subscriber=None),
            )
            return
        async with database.session() as session:
            await start_subscriber(
                session, subscriber=subscriber.subscriber, at=clock()
            )
        # Starting writes `started_at` and `stopped_at` alone, so the row
        # read above still says whether the topics are off.
        topics_off = subscriber.hot_topics_off_at is not None
        await message.answer(
            START_SUBSCRIBER_TOPICS_OFF if topics_off else START_SUBSCRIBER,
            parse_mode="HTML",
            reply_markup=reply_default(
                chat_id,
                admin_id=admin_id,
                is_subscriber=True,
                topics_off=topics_off,
            ),
        )

    @router.message(F.text == BTN_SEARCH)
    async def search_button(message: Message) -> None:
        await enter_search(message, message.chat.id)

    @router.message(F.text == BTN_CANCEL)
    async def cancel_search(message: Message) -> None:
        active_search.discard(message.chat.id)
        await message.answer(
            SEARCH_CANCELLED,
            reply_markup=await _default_kb(message.chat.id),
        )

    @router.message(F.text == BTN_ABOUT)
    async def about(message: Message) -> None:
        chat_id = message.chat.id
        limit = settings.bot_search_trial_queries
        subscriber = await _subscriber(chat_id)
        if subscriber is not None:
            # The topics a subscriber turned off stay off after `/start` too,
            # so their state is read before the one `/start` changes.
            if subscriber.hot_topics_off_at is not None:
                status_line = STATUS_SUBSCRIBER_TOPICS_OFF
            elif (
                subscriber.started_at is None
                or subscriber.stopped_at is not None
            ):
                status_line = STATUS_LISTED_UNSTARTED
            else:
                status_line = STATUS_SUBSCRIBER
            await message.answer(
                about_text(status_line=status_line, is_subscriber=True),
                parse_mode="HTML",
                link_preview_options=LinkPreviewOptions(is_disabled=True),
                reply_markup=_about_markup(is_subscriber=True),
            )
            return
        account = trial_key(chat_id)
        async with database.session() as session:
            left = await remaining(session, account, limit=limit)
        await message.answer(
            about_text(
                status_line=status_non_subscriber(left, limit),
                is_subscriber=False,
            ),
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
            reply_markup=_about_markup(is_subscriber=False),
        )

    async def toggle_topics(message: Message, *, off: bool) -> None:
        """Answer a press of the hot-topics toggle, which is ``off`` when the
        press turns the topics off.

        Registered before ``plain_text``, like the other labels, so a press
        is never taken for a search query. Without an active subscription —
        a stranger, or a subscriber since revoked or expired whose client
        still shows the keyboard they were given — nothing is written, and
        the answer replaces that keyboard.
        """
        chat_id = message.chat.id
        active_search.discard(chat_id)
        if clear_admin is not None and chat_id == admin_id:
            clear_admin()
        subscriber = await _subscriber(chat_id)
        if subscriber is None:
            await message.answer(
                PLAIN_TEXT_OUTSIDE_MODE,
                parse_mode="HTML",
                reply_markup=await _default_kb(chat_id, subscriber=None),
            )
            return
        turn = turn_hot_topics_off if off else turn_hot_topics_on
        async with database.session() as session:
            await turn(session, subscriber=subscriber.subscriber, at=clock())
        await message.answer(
            TOPICS_TURNED_OFF if off else TOPICS_TURNED_ON,
            parse_mode="HTML",
            reply_markup=reply_default(
                chat_id, admin_id=admin_id, is_subscriber=True, topics_off=off
            ),
        )

    @router.message(F.text == BTN_TOPICS_ON)
    async def topics_on_button(message: Message) -> None:
        await toggle_topics(message, off=True)

    @router.message(F.text == BTN_TOPICS_OFF)
    async def topics_off_button(message: Message) -> None:
        await toggle_topics(message, off=False)

    @router.message(F.text & ~F.text.startswith("/"))
    async def plain_text(message: Message) -> None:
        chat_id = message.chat.id
        if chat_id not in active_search:
            await message.answer(PLAIN_TEXT_OUTSIDE_MODE, parse_mode="HTML")
            return
        query_text = (message.text or "").strip()
        subscriber = await _subscriber(chat_id)
        listed = subscriber is not None
        if not is_topic(query_text):
            await message.answer(
                query_too_short(is_subscriber=listed),
                parse_mode="HTML",
            )
            return
        active_search.discard(chat_id)
        limit = settings.bot_search_trial_queries
        account = None if listed else trial_key(chat_id)
        if account is not None:
            async with database.session() as session:
                left_before = await remaining(session, account, limit=limit)
            if left_before <= 0:
                await message.answer(
                    quota_exhausted(limit),
                    parse_mode="HTML",
                    reply_markup=_quota_markup(),
                )
                return

        if searcher is None:
            if stats is not None:
                stats.failed_searches += 1
            await message.answer(
                SEARCH_ERROR,
                parse_mode="HTML",
                reply_markup=await _default_kb(chat_id, subscriber=subscriber),
            )
            return

        placeholder = await message.answer(
            SEARCHING,
            reply_markup=await _default_kb(chat_id, subscriber=subscriber),
        )
        bot = message.bot
        searched_at = clock()
        try:
            lists = await searcher.search(query_text, now=searched_at)
        except Busy:
            if bot is not None:
                await _edit_or_send(bot, placeholder, SEARCH_BUSY)
            return
        except Exception as exc:
            if stats is not None:
                stats.failed_searches += 1
            logger.warning(
                "bot search failed for %s: %s",
                account or "listed",
                type(exc).__name__,
                exc_info=True,
            )
            if bot is not None:
                await _edit_or_send(bot, placeholder, SEARCH_ERROR)
            return

        if stats is not None:
            stats.searched += 1

        selected = SearchFilter()
        default_hits = pick_hits(lists, selected)
        left_after: int | None = None
        if account is not None:
            async with database.session() as session:
                if default_hits:
                    new_used = await spend(
                        session, account, limit=limit, at=searched_at
                    )
                    if new_used is None:
                        if bot is not None:
                            await _edit_or_send(
                                bot,
                                placeholder,
                                quota_exhausted(limit),
                                reply_markup=_quota_markup(),
                            )
                        return
                    if stats is not None:
                        stats.spent += 1
                    left_after = max(limit - new_used, 0)
                else:
                    left_after = await remaining(session, account, limit=limit)

        items, page, total_pages = page_slice(default_hits, 1)
        rendered = render_search_page(
            query_text,
            items,
            now=searched_at,
            remaining=left_after,
            limit=limit,
        )
        kb = _inline_markup(
            filter_rows(
                selected,
                total_pages=total_pages,
                page=page,
                show_request_access=(left_after == 0),
            )
        )
        if bot is not None:
            target_id = await _edit_or_send(
                bot, placeholder, rendered, reply_markup=kb
            )
        else:
            target_id = placeholder.message_id
        records.put(
            chat_id,
            target_id,
            SearchRecord(
                query=query_text,
                searched_at=searched_at,
                lists=lists,
                selected=selected,
            ),
        )

    @router.callback_query(F.data.startswith("q:"))
    async def search_callback(query: CallbackQuery) -> None:
        action = parse_action(query.data or "")
        message = query.message
        bot = query.bot
        if action is None or not isinstance(message, Message):
            await query.answer()
            return
        if action.kind == "noop":
            await query.answer()
            return
        chat_id = message.chat.id
        if action.kind == "new":
            await query.answer()
            await enter_search(message, chat_id)
            return

        record = records.get(chat_id, message.message_id)
        if record is None:
            await query.answer()
            await message.answer(
                RESULTS_STALE,
                parse_mode="HTML",
                reply_markup=await _default_kb(chat_id),
            )
            return

        selected = apply_action(record.selected, action)
        hits = pick_hits(record.lists, selected)
        items, page, total_pages = page_slice(hits, selected.page)
        selected = replace(selected, page=page)
        records.put(
            chat_id,
            message.message_id,
            replace(record, selected=selected),
        )

        limit = settings.bot_search_trial_queries
        left: int | None = None
        if await _subscriber(chat_id) is None:
            async with database.session() as session:
                left = await remaining(
                    session, trial_key(chat_id), limit=limit
                )

        rendered = render_search_page(
            record.query,
            items,
            now=record.searched_at,
            remaining=left,
            limit=limit,
        )
        kb = _inline_markup(
            filter_rows(
                selected,
                total_pages=total_pages,
                page=page,
                show_request_access=(left == 0),
            )
        )
        await query.answer()
        if bot is not None:
            with suppress(TelegramBadRequest):
                await bot.edit_message_text(
                    rendered,
                    chat_id=chat_id,
                    message_id=message.message_id,
                    parse_mode="HTML",
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                    reply_markup=kb,
                )

    @router.callback_query(F.data == REQUEST_ACCESS_DATA)
    async def request_access(query: CallbackQuery) -> None:
        message = query.message
        if not isinstance(message, Message):
            await query.answer()
            return
        chat_id = message.chat.id
        account = trial_key(chat_id)
        async with database.session() as session:
            already = await was_requested(session, account)
        if already:
            await query.answer()
            await message.answer(APPLICATION_ALREADY_SENT)
            return
        if applications is None:
            await query.answer()
            await message.answer(APPLICATIONS_FULL, parse_mode="HTML")
            return
        from_user = query.from_user
        full_name = (
            (from_user.full_name if from_user is not None else "")
            or (from_user.first_name if from_user is not None else "")
            or "Пользователь"
        )
        username = from_user.username if from_user is not None else None
        queued = applications.enqueue(
            Application(
                chat_id=chat_id,
                account=account,
                full_name=full_name,
                username=username,
                source_message_id=message.message_id,
                source_reply_markup=_without_button(
                    message.reply_markup, REQUEST_ACCESS_DATA
                ),
                bot=query.bot,
            )
        )
        if not queued:
            await query.answer()
            await message.answer(APPLICATIONS_FULL, parse_mode="HTML")
            return
        await query.answer()

    return router
