"""Subscriber-only ``🤖 MCP`` menu, setup instructions, and token rotation.

All handlers are restricted to private chats with an active, non-expired row
in ``bot_subscribers`` (started or unstarted). Strangers, revoked users, and
expired users receive nothing and cannot issue or rotate tokens.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
)

from itgraph.bot.copy import (
    BTN_MCP,
    BTN_MCP_ISSUE,
    BTN_MCP_ROTATE,
    BTN_NO,
    BTN_YES,
    MCP_ALREADY_EXISTS,
    MCP_ROTATE_CANCELLED,
    MCP_ROTATE_CONFIRM,
    mcp_menu_text,
    mcp_token_issued_text,
)
from itgraph.config import settings
from itgraph.db.bot_subscriptions import is_active_subscriber, subscriber_key
from itgraph.db.mcp import (
    active_token_status,
    issue_or_rotate_token,
    today_usage,
)
from itgraph.db.session import Database

__all__ = [
    "MCP_ISSUE_DATA",
    "MCP_ROTATE_DATA",
    "MCP_ROTATE_NO_DATA",
    "MCP_ROTATE_YES_DATA",
    "build_mcp_router",
]

MCP_ISSUE_DATA = "mcp:issue"
MCP_ROTATE_DATA = "mcp:rotate"
MCP_ROTATE_YES_DATA = "mcp:rotate:yes"
MCP_ROTATE_NO_DATA = "mcp:rotate:no"

_MSK = ZoneInfo("Europe/Moscow")
_MONTHS = (
    "",
    "янв",
    "фев",
    "мар",
    "апр",
    "мая",
    "июн",
    "июл",
    "авг",
    "сен",
    "окт",
    "ноя",
    "дек",
)


def _fmt_msk(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    local = moment.astimezone(_MSK)
    return f"{local.day} {_MONTHS[local.month]}, {local.hour:02d}:{local.minute:02d}"


def _menu_markup(*, has_token: bool) -> InlineKeyboardMarkup:
    button = (
        InlineKeyboardButton(
            text=BTN_MCP_ROTATE, callback_data=MCP_ROTATE_DATA
        )
        if has_token
        else InlineKeyboardButton(
            text=BTN_MCP_ISSUE, callback_data=MCP_ISSUE_DATA
        )
    )
    return InlineKeyboardMarkup(inline_keyboard=[[button]])


def _confirm_rotate_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=BTN_YES, callback_data=MCP_ROTATE_YES_DATA
                ),
                InlineKeyboardButton(
                    text=BTN_NO, callback_data=MCP_ROTATE_NO_DATA
                ),
            ]
        ]
    )


def build_mcp_router(
    database: Database,
    *,
    clear_search: Callable[[int], None] | None = None,
    clear_admin: Callable[[], None] | None = None,
    admin_id: int | None = None,
    now: Callable[[], datetime] | None = None,
    endpoint_url: str | None = None,
) -> Router:
    """Router for active subscribers managing their personal MCP token."""
    router = Router(name="mcp")
    router.message.filter(F.chat.type == "private")
    router.callback_query.filter(F.message.chat.type == "private")
    clock = now or (lambda: datetime.now(UTC))

    def _endpoint() -> str:
        return (
            settings.mcp_public_url if endpoint_url is None else endpoint_url
        )

    async def _send_menu(message: Message, chat_id: int) -> None:
        moment = clock()
        sub = subscriber_key(chat_id)
        async with database.session() as session:
            status = await active_token_status(session, subscriber=sub)
            usage = await today_usage(session, subscriber=sub, now=moment)
        await message.answer(
            mcp_menu_text(
                endpoint_url=_endpoint(),
                created_label=(
                    _fmt_msk(status.created_at) if status is not None else None
                ),
                last_used_label=(
                    _fmt_msk(status.last_used_at)
                    if status is not None
                    else None
                ),
                meaning_used=usage.vector_calls,
                meaning_limit=settings.mcp_daily_vector_limit,
                transcript_used=usage.transcript_calls,
                transcript_limit=settings.mcp_daily_transcript_limit,
                read_used=usage.read_calls,
                read_limit=settings.mcp_daily_read_limit,
            ),
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
            reply_markup=_menu_markup(has_token=(status is not None)),
        )

    @router.message(F.text == BTN_MCP)
    async def mcp_button(message: Message) -> None:
        chat_id = message.chat.id
        moment = clock()
        async with database.session() as session:
            if not await is_active_subscriber(session, chat_id, now=moment):
                return
        if clear_search is not None:
            clear_search(chat_id)
        if clear_admin is not None and chat_id == admin_id:
            clear_admin()
        await _send_menu(message, chat_id)

    @router.callback_query(F.data == MCP_ISSUE_DATA)
    async def issue_token(query: CallbackQuery) -> None:
        message = query.message
        if not isinstance(message, Message):
            await query.answer()
            return
        chat_id = message.chat.id
        moment = clock()
        async with database.session() as session:
            if not await is_active_subscriber(session, chat_id, now=moment):
                await query.answer()
                return
            sub = subscriber_key(chat_id)
            existing = await active_token_status(session, subscriber=sub)
            if existing is not None:
                await query.answer()
                await message.answer(
                    MCP_ALREADY_EXISTS,
                    parse_mode="HTML",
                    reply_markup=_menu_markup(has_token=True),
                )
                return
            issued = await issue_or_rotate_token(
                session, subscriber=sub, at=moment
            )
        await query.answer()
        await message.answer(
            mcp_token_issued_text(
                raw_token=issued.raw_token,
                endpoint_url=_endpoint(),
                rotated=False,
            ),
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
            reply_markup=_menu_markup(has_token=True),
        )

    @router.callback_query(F.data == MCP_ROTATE_DATA)
    async def ask_rotate(query: CallbackQuery) -> None:
        message = query.message
        if not isinstance(message, Message):
            await query.answer()
            return
        chat_id = message.chat.id
        async with database.session() as session:
            if not await is_active_subscriber(session, chat_id, now=clock()):
                await query.answer()
                return
        await query.answer()
        await message.answer(
            MCP_ROTATE_CONFIRM,
            parse_mode="HTML",
            reply_markup=_confirm_rotate_markup(),
        )

    @router.callback_query(F.data == MCP_ROTATE_YES_DATA)
    async def confirm_rotate(query: CallbackQuery) -> None:
        message = query.message
        if not isinstance(message, Message):
            await query.answer()
            return
        chat_id = message.chat.id
        moment = clock()
        async with database.session() as session:
            if not await is_active_subscriber(session, chat_id, now=moment):
                await query.answer()
                return
            issued = await issue_or_rotate_token(
                session, subscriber=subscriber_key(chat_id), at=moment
            )
        await query.answer()
        await message.answer(
            mcp_token_issued_text(
                raw_token=issued.raw_token,
                endpoint_url=_endpoint(),
                rotated=True,
            ),
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
            reply_markup=_menu_markup(has_token=True),
        )

    @router.callback_query(F.data == MCP_ROTATE_NO_DATA)
    async def cancel_rotate(query: CallbackQuery) -> None:
        message = query.message
        if not isinstance(message, Message):
            await query.answer()
            return
        chat_id = message.chat.id
        async with database.session() as session:
            if not await is_active_subscriber(session, chat_id, now=clock()):
                await query.answer()
                return
        await query.answer()
        await message.answer(MCP_ROTATE_CANCELLED)

    return router
