"""The bot admin panel: pure parsers/renderers and the aiogram router.

All admin surfaces are gated to ``F.from_user.id == admin_id`` and
``F.chat.type == "private"`` (with ``/status`` and review callbacks
handled in ``bot/handlers.py`` so legacy alert-group cards stay
actionable by the admin alone).

Admin copy uses formal ``вы`` (`AGENTS.md` `### Bot texts`). Inline
callbacks carry ``chat_id`` directly under ``adm:*`` (<= 64 bytes) so
buttons remain usable across restarts; only multi-step text prompts
live in ``AdminState``.
"""

import html
import logging
import re
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    LinkPreviewOptions,
    Message,
    ReplyKeyboardMarkup,
)

from itgraph.bot.copy import (
    ADMIN_MENU,
    BTN_ABOUT,
    BTN_ADD_7D,
    BTN_ADD_30D,
    BTN_ADD_SUB,
    BTN_ADMIN,
    BTN_BACK,
    BTN_CANCEL,
    BTN_DELETE,
    BTN_MANAGE_SUBS,
    BTN_NEXT,
    BTN_NO,
    BTN_PREV,
    BTN_RESET_QUERIES,
    BTN_SEARCH,
    BTN_TERM,
    BTN_UNLIMITED,
    BTN_YES,
    RESET_CANCELLED,
    RESET_MISMATCH,
    RESET_PHRASE,
    SUBSCRIBER_ADD_INVALID,
    SUBSCRIBER_ADD_PROMPT,
    SUBSCRIBER_LIST_EMPTY,
    SUBSCRIPTION_REVOKED,
    reset_confirm_prompt,
    reset_done,
    subscriber_added,
    subscriber_delete_confirm,
    subscriber_deleted,
    subscriber_duration_prompt,
    subscriber_duration_updated,
    subscriber_username_ambiguous,
    subscriber_username_not_found,
)
from itgraph.bot.search_render import _MONTHS as SHORT_MONTHS
from itgraph.bot.tg_review import Keyboard
from itgraph.config import settings
from itgraph.db.bot_subscriptions import (
    KnownChat,
    SubscriberView,
    active_subscriber_chat_ids,
    get_subscriber,
    grant_subscription,
    last_active_date,
    list_active_subscribers,
    lookup_username,
    normalize_username,
    revoke_subscription,
    set_duration,
    set_subscriber_username,
)
from itgraph.db.bot_trials import reset_non_subscriber_trials, trial_key
from itgraph.db.session import Database

__all__ = [
    "ADMIN_CALLBACK",
    "SUBS_PAGE_SIZE",
    "AddInput",
    "AdminAction",
    "AdminState",
    "admin_menu_markup",
    "build_admin_router",
    "format_date_msk",
    "format_subscriber_target",
    "format_term",
    "parse_add_input",
    "parse_admin_action",
    "radar_status_label",
    "render_subscriber_card",
    "render_subscriber_list",
]

logger = logging.getLogger(__name__)

ADMIN_CALLBACK = r"^adm:"
SUBS_PAGE_SIZE = 10
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,64}$")
_MSK = ZoneInfo("Europe/Moscow")
_NOT_MODIFIED = "message is not modified"

type AdminMode = (
    None
    | Literal["menu", "reset_confirm", "add_subscriber"]
    | tuple[Literal["duration"], int]
)


class AdminState:
    """In-memory multi-step prompt state for the single bot admin."""

    def __init__(self) -> None:
        self.mode: AdminMode = None

    def has_prompt(self) -> bool:
        return self.mode in ("reset_confirm", "add_subscriber") or isinstance(
            self.mode, tuple
        )

    def clear(self) -> None:
        self.mode = None


@dataclass(frozen=True, slots=True)
class AddInput:
    """Parsed admin input for adding a subscriber."""

    chat_id: int | None
    username: str | None
    days: int | None


def parse_add_input(raw: str) -> AddInput | None:
    """Parse ``@username [days]`` or ``<positive chat_id> [days]``."""
    parts = raw.strip().split()
    if len(parts) not in (1, 2):
        return None
    target = parts[0]
    days: int | None = None
    if len(parts) == 2:
        if not parts[1].isdigit():
            return None
        days = int(parts[1])
        if days < 1:
            return None
    if target.startswith("@"):
        name = target[1:]
        if not _USERNAME_RE.fullmatch(name):
            return None
        return AddInput(chat_id=None, username=name.lower(), days=days)
    if target.isdigit():
        chat_id = int(target)
        if chat_id <= 0:
            return None
        return AddInput(chat_id=chat_id, username=None, days=days)
    return None


@dataclass(frozen=True, slots=True)
class AdminAction:
    """Parsed ``adm:*`` callback."""

    kind: Literal["list", "add", "sub", "term", "ext", "del", "delyes", "noop"]
    chat_id: int | None = None
    page: int = 1
    days: int | None = None


def parse_admin_action(data: str | None) -> AdminAction | None:
    if not data or len(data.encode()) > 64:
        return None
    if data == "adm:noop":
        return AdminAction(kind="noop")
    if data == "adm:add":
        return AdminAction(kind="add")
    parts = data.split(":")
    if parts[0] != "adm":
        return None
    try:
        if len(parts) == 3 and parts[1] == "list":
            page = int(parts[2])
            return AdminAction(kind="list", page=page) if page >= 1 else None
        if len(parts) == 3 and parts[1] in ("sub", "term", "del", "delyes"):
            cid = int(parts[2])
            if cid <= 0:
                return None
            return AdminAction(kind=parts[1], chat_id=cid)  # type: ignore[arg-type]
        if len(parts) == 4 and parts[1] == "ext":
            cid = int(parts[2])
            if cid <= 0:
                return None
            if parts[3] == "inf":
                return AdminAction(kind="ext", chat_id=cid, days=None)
            days = int(parts[3])
            return (
                AdminAction(kind="ext", chat_id=cid, days=days)
                if days >= 1
                else None
            )
    except ValueError:
        return None
    return None


def format_date_msk(moment: datetime, *, now: datetime) -> str:
    local = moment.astimezone(_MSK)
    now_local = now.astimezone(_MSK)
    text = f"{local.day} {SHORT_MONTHS[local.month - 1]}"
    if local.year != now_local.year:
        text += f" {local.year}"
    return text


def format_term(expires_at: datetime | None, *, now: datetime) -> str:
    if expires_at is None:
        return "бессрочно"
    day = last_active_date(expires_at)
    now_day = now.astimezone(_MSK).date()
    text = f"до {day.day} {SHORT_MONTHS[day.month - 1]}"
    if day.year != now_day.year:
        text += f" {day.year}"
    return text


def format_subscriber_target(chat_id: int, username: str | None = None) -> str:
    if username:
        return f"@{username} · ID {chat_id}"
    return f"ID {chat_id}"


def radar_status_label(sub: SubscriberView) -> str:
    """What the admin reads of a subscriber's hot-topic alerts.

    A block comes first, as the stronger state; then the subscriber's own
    choice; then a start still awaited.
    """
    if sub.stopped_at is not None:
        return "бот заблокирован"
    if sub.hot_topics_off_at is not None:
        return "темы выключены"
    if sub.started_at is None:
        return "ждёт /start"
    return "радар включён"


def _escape(text: str) -> str:
    return html.escape(text, quote=False)


def _page_window(
    total: int, page: int, page_size: int
) -> tuple[int, int, int, int]:
    total_pages = (total + page_size - 1) // page_size
    clamped = min(max(page, 1), total_pages)
    start = (clamped - 1) * page_size
    return clamped, total_pages, start, start + page_size


def render_subscriber_list(
    subscribers: Sequence[SubscriberView],
    *,
    page: int,
    now: datetime,
    page_size: int = SUBS_PAGE_SIZE,
) -> tuple[str, Keyboard]:
    """Render one page of active subscribers and its inline keyboard."""
    if not subscribers:
        return SUBSCRIBER_LIST_EMPTY, (((BTN_ADD_SUB, "adm:add"),),)
    total = len(subscribers)
    clamped, total_pages, start, end = _page_window(total, page, page_size)
    chunk = subscribers[start:end]

    lines = [f"<b>Подписчики ({total})</b>"]
    rows: list[tuple[tuple[str, str], ...]] = []
    for sub in chunk:
        target = format_subscriber_target(sub.chat_id, sub.username)
        term = format_term(sub.expires_at, now=now)
        radar = radar_status_label(sub)
        lines.append(f"• <code>{_escape(target)}</code> · {radar} · {term}")
        short = f"@{sub.username}" if sub.username else str(sub.chat_id)
        rows.append(((f"👤 {short}"[:32], f"adm:sub:{sub.chat_id}"),))

    if total_pages > 1:
        prev_data = f"adm:list:{clamped - 1}" if clamped > 1 else "adm:noop"
        next_data = (
            f"adm:list:{clamped + 1}" if clamped < total_pages else "adm:noop"
        )
        rows.append(
            (
                (BTN_PREV, prev_data),
                (f"📄 {clamped}/{total_pages}", "adm:noop"),
                (BTN_NEXT, next_data),
            )
        )
    rows.append(((BTN_ADD_SUB, "adm:add"),))
    return "\n".join(lines), tuple(rows)


def render_subscriber_card(
    sub: SubscriberView, *, now: datetime
) -> tuple[str, Keyboard]:
    target = format_subscriber_target(sub.chat_id, sub.username)
    term = format_term(sub.expires_at, now=now)
    radar = radar_status_label(sub)
    text = (
        f"<b>Подписчик</b>\n<code>{_escape(target)}</code>\n{radar} · {term}"
    )
    kb: Keyboard = (
        (
            (BTN_TERM, f"adm:term:{sub.chat_id}"),
            (BTN_DELETE, f"adm:del:{sub.chat_id}"),
        ),
        ((BTN_BACK, "adm:list:1"),),
    )
    return text, kb


def _term_keyboard(chat_id: int) -> Keyboard:
    return (
        (
            (BTN_ADD_7D, f"adm:ext:{chat_id}:7"),
            (BTN_ADD_30D, f"adm:ext:{chat_id}:30"),
        ),
        ((BTN_UNLIMITED, f"adm:ext:{chat_id}:inf"),),
        ((BTN_BACK, f"adm:sub:{chat_id}"),),
    )


def _delete_keyboard(chat_id: int) -> Keyboard:
    return (
        (
            (BTN_YES, f"adm:delyes:{chat_id}"),
            (BTN_NO, f"adm:sub:{chat_id}"),
        ),
    )


def _ambiguous_lines(matches: Sequence[KnownChat], *, now: datetime) -> str:
    return "\n".join(
        f"• ID <code>{m.chat_id}</code> · {format_date_msk(m.seen_at, now=now)}"
        for m in matches
    )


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


def admin_menu_markup() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text=BTN_MANAGE_SUBS),
                KeyboardButton(text=BTN_RESET_QUERIES),
            ],
            [KeyboardButton(text=BTN_BACK)],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def _prompt_markup() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_CANCEL)],
            [KeyboardButton(text=BTN_BACK)],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


async def _edit_or_send(
    bot: Bot | None,
    message: Message,
    text: str,
    *,
    keyboard: Keyboard,
) -> None:
    markup = _inline_markup(keyboard)
    preview = LinkPreviewOptions(is_disabled=True)
    if bot is None:
        await message.answer(
            text,
            parse_mode="HTML",
            link_preview_options=preview,
            reply_markup=markup,
        )
        return
    try:
        await bot.edit_message_text(
            text,
            chat_id=message.chat.id,
            message_id=message.message_id,
            parse_mode="HTML",
            link_preview_options=preview,
            reply_markup=markup,
        )
    except TelegramBadRequest as exc:
        if _NOT_MODIFIED in exc.message.lower():
            return
        await message.answer(
            text,
            parse_mode="HTML",
            link_preview_options=preview,
            reply_markup=markup,
        )


async def _resolve_chat_username(bot: Bot, chat_id: int) -> str | None:
    try:
        chat = await bot.get_chat(chat_id)
    except TelegramAPIError as exc:
        logger.debug("could not fetch username for %d: %s", chat_id, exc)
        return None
    return normalize_username(chat.username)


async def _refresh_missing_usernames(
    database: Database,
    bot: Bot | None,
    subscribers: Sequence[SubscriberView],
    *,
    require_started: bool = True,
) -> list[SubscriberView]:
    """Backfill missing ``bot_subscribers.username`` via Bot API ``getChat``.

    Never touches ``bot_known_chats`` so ``seen_at`` stays strictly the
    time of an actual private-chat update.
    """
    result = list(subscribers)
    if bot is None:
        return result
    found: list[tuple[int, str]] = []
    for idx, sub in enumerate(result):
        if sub.username is not None:
            continue
        if require_started and sub.started_at is None:
            continue
        username = await _resolve_chat_username(bot, sub.chat_id)
        if username is not None:
            found.append((idx, username))
    if not found:
        return result
    async with database.session() as session:
        for idx, username in found:
            await set_subscriber_username(
                session, chat_id=result[idx].chat_id, username=username
            )
            result[idx] = replace(result[idx], username=username)
    return result


async def _load_subscriber_list(
    database: Database,
    bot: Bot | None,
    *,
    page: int,
    now: datetime,
) -> tuple[str, Keyboard]:
    async with database.session() as session:
        subs = await list_active_subscribers(session, now=now)
    if subs:
        _clamped, _total_pages, start, end = _page_window(
            len(subs), page, SUBS_PAGE_SIZE
        )
        refreshed = await _refresh_missing_usernames(
            database, bot, subs[start:end], require_started=True
        )
        subs = [*subs[:start], *refreshed, *subs[end:]]
    return render_subscriber_list(subs, page=page, now=now)


def build_admin_router(
    database: Database,
    *,
    admin_id: int | None,
    state: AdminState,
    default_reply_markup: Callable[..., ReplyKeyboardMarkup],
    clear_search: Callable[[int], None],
    now: Callable[[], datetime] | None = None,
) -> Router:
    """Private-chat admin UI router, gated to ``admin_id`` alone."""
    router = Router(name="admin")
    clock = now or (lambda: datetime.now(UTC))

    def _is_admin_private_msg(message: Message) -> bool:
        return (
            admin_id is not None
            and message.chat.type == "private"
            and message.from_user is not None
            and message.from_user.id == admin_id
        )

    def _is_admin_private_cb(query: CallbackQuery) -> bool:
        return (
            admin_id is not None
            and isinstance(query.message, Message)
            and query.message.chat.type == "private"
            and query.from_user is not None
            and query.from_user.id == admin_id
        )

    router.message.filter(_is_admin_private_msg)
    router.callback_query.filter(_is_admin_private_cb)

    @router.message(F.text == BTN_ADMIN)
    async def open_admin(message: Message) -> None:
        clear_search(message.chat.id)
        state.mode = "menu"
        await message.answer(
            ADMIN_MENU,
            reply_markup=admin_menu_markup(),
        )

    @router.message(F.text == BTN_BACK)
    async def exit_admin(message: Message) -> None:
        clear_search(message.chat.id)
        state.clear()
        async with database.session() as session:
            row = await get_subscriber(session, message.chat.id)
        await message.answer(
            "Ок — вернулись в основное меню.",
            reply_markup=default_reply_markup(
                message.chat.id,
                subscriber=(
                    row if row is not None and row.is_active(clock()) else None
                ),
            ),
        )

    @router.message(F.text == BTN_MANAGE_SUBS)
    async def manage_subs(message: Message) -> None:
        clear_search(message.chat.id)
        state.mode = "menu"
        moment = clock()
        text, kb = await _load_subscriber_list(
            database, message.bot, page=1, now=moment
        )
        await message.answer(
            text,
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
            reply_markup=_inline_markup(kb),
        )

    @router.message(F.text == BTN_RESET_QUERIES)
    async def reset_prompt(message: Message) -> None:
        clear_search(message.chat.id)
        state.mode = "reset_confirm"
        await message.answer(
            reset_confirm_prompt(settings.bot_search_trial_queries),
            parse_mode="HTML",
            reply_markup=_prompt_markup(),
        )

    @router.message(F.text == BTN_CANCEL, lambda _m: state.has_prompt())
    async def cancel_prompt(message: Message) -> None:
        was_reset = state.mode == "reset_confirm"
        state.mode = "menu"
        await message.answer(
            RESET_CANCELLED if was_reset else ADMIN_MENU,
            reply_markup=admin_menu_markup(),
        )

    @router.message(
        F.text
        & ~F.text.startswith("/")
        & ~F.text.in_({BTN_SEARCH, BTN_ABOUT}),
        lambda _m: state.has_prompt(),
    )
    async def handle_prompt_text(message: Message) -> None:
        raw = (message.text or "").strip()
        mode = state.mode
        moment = clock()

        if mode == "reset_confirm":
            state.mode = "menu"
            if raw != RESET_PHRASE:
                await message.answer(
                    RESET_MISMATCH,
                    parse_mode="HTML",
                    reply_markup=admin_menu_markup(),
                )
                return
            limit = settings.bot_search_trial_queries
            async with database.session() as session:
                active_ids = await active_subscriber_chat_ids(
                    session, now=moment
                )
                excluded = [trial_key(cid) for cid in active_ids]
                count = await reset_non_subscriber_trials(
                    session, exclude_accounts=excluded
                )
            await message.answer(
                reset_done(count, limit),
                parse_mode="HTML",
                reply_markup=admin_menu_markup(),
            )
            return

        if mode == "add_subscriber":
            parsed = parse_add_input(raw)
            if parsed is None:
                await message.answer(
                    SUBSCRIBER_ADD_INVALID,
                    parse_mode="HTML",
                    reply_markup=_prompt_markup(),
                )
                return
            async with database.session() as session:
                if parsed.username is not None:
                    matches = await lookup_username(session, parsed.username)
                    if not matches:
                        await message.answer(
                            subscriber_username_not_found(
                                f"@{parsed.username}"
                            ),
                            parse_mode="HTML",
                            reply_markup=_prompt_markup(),
                        )
                        return
                    if len(matches) > 1:
                        await message.answer(
                            subscriber_username_ambiguous(
                                f"@{parsed.username}",
                                _ambiguous_lines(matches, now=moment),
                            ),
                            parse_mode="HTML",
                            reply_markup=_prompt_markup(),
                        )
                        return
                    chat_id = matches[0].chat_id
                    username = matches[0].username
                else:
                    assert parsed.chat_id is not None
                    chat_id = parsed.chat_id
                    username = None
                view = await grant_subscription(
                    session,
                    chat_id=chat_id,
                    username=username,
                    days=parsed.days,
                    at=moment,
                    zone=settings.youtube_radar_timezone,
                )
            if parsed.username is None and view.username is None:
                view = (
                    await _refresh_missing_usernames(
                        database,
                        message.bot,
                        (view,),
                        require_started=False,
                    )
                )[0]
            state.mode = "menu"
            target = format_subscriber_target(view.chat_id, view.username)
            term = format_term(view.expires_at, now=moment)
            radar = radar_status_label(view)
            await message.answer(
                subscriber_added(target, term, radar),
                parse_mode="HTML",
                reply_markup=admin_menu_markup(),
            )
            return

        if isinstance(mode, tuple) and mode[0] == "duration":
            chat_id = mode[1]
            if not raw.isdigit() or int(raw) < 1:
                await message.answer(
                    SUBSCRIBER_ADD_INVALID,
                    parse_mode="HTML",
                    reply_markup=_prompt_markup(),
                )
                return
            days = int(raw)
            async with database.session() as session:
                updated = await set_duration(
                    session,
                    chat_id=chat_id,
                    days=days,
                    now=moment,
                    zone=settings.youtube_radar_timezone,
                )
            state.mode = "menu"
            if updated is None:
                await message.answer(
                    "Подписка уже не активна.",
                    reply_markup=admin_menu_markup(),
                )
                return
            target = format_subscriber_target(
                updated.chat_id, updated.username
            )
            term = format_term(updated.expires_at, now=moment)
            await message.answer(
                subscriber_duration_updated(target, term),
                parse_mode="HTML",
                reply_markup=admin_menu_markup(),
            )

    @router.callback_query(F.data.regexp(ADMIN_CALLBACK))
    async def handle_admin_callback(query: CallbackQuery) -> None:
        action = parse_admin_action(query.data)
        message = query.message
        if action is None or not isinstance(message, Message):
            await query.answer()
            return
        if action.kind == "noop":
            await query.answer()
            return
        moment = clock()
        bot = query.bot

        if action.kind == "list":
            state.mode = "menu"
            text, kb = await _load_subscriber_list(
                database, bot, page=action.page, now=moment
            )
            await query.answer()
            await _edit_or_send(bot, message, text, keyboard=kb)
            return

        if action.kind == "add":
            clear_search(message.chat.id)
            state.mode = "add_subscriber"
            await query.answer()
            await message.answer(
                SUBSCRIBER_ADD_PROMPT,
                parse_mode="HTML",
                reply_markup=_prompt_markup(),
            )
            return

        assert action.chat_id is not None
        chat_id = action.chat_id

        if action.kind == "sub":
            state.mode = "menu"
            async with database.session() as session:
                sub = await get_subscriber(session, chat_id)
            await query.answer()
            if sub is None or not sub.is_active(moment):
                text, kb = await _load_subscriber_list(
                    database, bot, page=1, now=moment
                )
                await _edit_or_send(bot, message, text, keyboard=kb)
                return
            sub = (
                await _refresh_missing_usernames(
                    database, bot, (sub,), require_started=True
                )
            )[0]
            text, kb = render_subscriber_card(sub, now=moment)
            await _edit_or_send(bot, message, text, keyboard=kb)
            return

        if action.kind == "term":
            async with database.session() as session:
                sub = await get_subscriber(session, chat_id)
            if sub is None or not sub.is_active(moment):
                await query.answer("Подписка уже не активна.", show_alert=True)
                return
            clear_search(message.chat.id)
            state.mode = ("duration", chat_id)
            target = format_subscriber_target(sub.chat_id, sub.username)
            await query.answer()
            await _edit_or_send(
                bot,
                message,
                subscriber_duration_prompt(target),
                keyboard=_term_keyboard(chat_id),
            )
            return

        if action.kind == "ext":
            async with database.session() as session:
                updated = await set_duration(
                    session,
                    chat_id=chat_id,
                    days=action.days,
                    now=moment,
                    zone=settings.youtube_radar_timezone,
                )
            state.mode = "menu"
            if updated is None:
                await query.answer("Подписка уже не активна.", show_alert=True)
                return
            target = format_subscriber_target(
                updated.chat_id, updated.username
            )
            term = format_term(updated.expires_at, now=moment)
            await query.answer()
            await _edit_or_send(
                bot,
                message,
                subscriber_duration_updated(target, term),
                keyboard=(((BTN_BACK, f"adm:sub:{chat_id}"),),),
            )
            return

        if action.kind == "del":
            async with database.session() as session:
                sub = await get_subscriber(session, chat_id)
            if sub is None or not sub.is_active(moment):
                await query.answer("Подписка уже не активна.", show_alert=True)
                return
            target = format_subscriber_target(sub.chat_id, sub.username)
            await query.answer()
            await _edit_or_send(
                bot,
                message,
                subscriber_delete_confirm(target),
                keyboard=_delete_keyboard(chat_id),
            )
            return

        if action.kind == "delyes":
            async with database.session() as session:
                result = await revoke_subscription(
                    session, chat_id=chat_id, at=moment
                )
            state.mode = "menu"
            if result is None:
                await query.answer("Подписка уже не активна.", show_alert=True)
                return
            revoked_sub, _closed = result
            target = format_subscriber_target(
                revoked_sub.chat_id, revoked_sub.username
            )
            if bot is not None:
                with suppress(TelegramAPIError):
                    await bot.send_message(
                        chat_id,
                        SUBSCRIPTION_REVOKED,
                        parse_mode="HTML",
                    )
            await query.answer()
            await _edit_or_send(
                bot,
                message,
                subscriber_deleted(target),
                keyboard=(((BTN_BACK, "adm:list:1"),),),
            )

    return router
