"""Bot ``🤖 MCP`` reply keyboard, menu, one-time token display, and rotation."""

from datetime import UTC, datetime, timedelta
from typing import Any

from aiogram import Dispatcher
from aiogram.types import Update

from itgraph.bot.copy import (
    BTN_ABOUT,
    BTN_ADMIN,
    BTN_MCP,
    BTN_MCP_ISSUE,
    BTN_MCP_ROTATE,
    BTN_SEARCH,
    BTN_TOPICS_OFF,
    BTN_TOPICS_ON,
)
from itgraph.bot.mcp import (
    MCP_ISSUE_DATA,
    MCP_ROTATE_DATA,
    MCP_ROTATE_NO_DATA,
    MCP_ROTATE_YES_DATA,
    build_mcp_router,
)
from itgraph.bot.public import reply_default
from itgraph.db.bot_subscriptions import subscriber_key
from itgraph.db.mcp import resolve_token
from itgraph.db.models import BotSubscriber
from itgraph.db.session import Database

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
SUB_CHAT = 920001
STRANGER_CHAT = 920002
EXPIRED_CHAT = 920003


class _CaptureBot:
    """Minimal Bot double capturing ``answer`` payloads."""

    id = 999001

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def __call__(self, method: Any, **_: Any) -> Any:
        self.sent.append(
            {
                "method": type(method).__name__,
                "text": getattr(method, "text", None),
                "reply_markup": getattr(method, "reply_markup", None),
            }
        )
        return True


def _msg_update(chat_id: int, text: str, update_id: int) -> Update:
    return Update.model_validate(
        {
            "update_id": update_id,
            "message": {
                "message_id": update_id,
                "date": int(NOW.timestamp()),
                "chat": {"id": chat_id, "type": "private"},
                "from": {"id": chat_id, "is_bot": False, "first_name": "Test"},
                "text": text,
            },
        }
    )


def _cb_update(chat_id: int, data: str, update_id: int) -> Update:
    return Update.model_validate(
        {
            "update_id": update_id,
            "callback_query": {
                "id": f"cb-{update_id}",
                "from": {"id": chat_id, "is_bot": False, "first_name": "Test"},
                "chat_instance": "test-instance",
                "data": data,
                "message": {
                    "message_id": update_id,
                    "date": int(NOW.timestamp()),
                    "chat": {"id": chat_id, "type": "private"},
                    "text": "menu",
                },
            },
        }
    )


def _button_labels(markup: Any) -> list[str]:
    if markup is None:
        return []
    return [btn.text for row in markup.inline_keyboard for btn in row]


def _rows(markup: Any) -> list[list[str]]:
    return [[btn.text for btn in row] for row in markup.keyboard]


def test_reply_default_shows_mcp_and_the_toggle_for_active_subscribers() -> (
    None
):
    search_row = [BTN_SEARCH, BTN_MCP]
    assert _rows(
        reply_default(SUB_CHAT, admin_id=None, is_subscriber=True)
    ) == [
        search_row,
        [BTN_TOPICS_ON, BTN_ABOUT],
    ]
    # The toggle names the state the subscriber is in, and the admin's row
    # comes last.
    admin_sub_kb = reply_default(
        SUB_CHAT, admin_id=SUB_CHAT, is_subscriber=True, topics_off=True
    )
    assert _rows(admin_sub_kb) == [
        search_row,
        [BTN_TOPICS_OFF, BTN_ABOUT],
        [BTN_ADMIN],
    ]

    stranger_kb = reply_default(
        STRANGER_CHAT, admin_id=None, is_subscriber=False
    )
    assert _rows(stranger_kb) == [[BTN_SEARCH, BTN_ABOUT]]


async def test_mcp_menu_issue_hide_rotate_and_stranger_rejection(
    database: Database,
) -> None:
    async with database.session() as session:
        session.add_all(
            [
                BotSubscriber(
                    subscriber=subscriber_key(SUB_CHAT),
                    chat_id=SUB_CHAT,
                    added_at=NOW,
                ),
                BotSubscriber(
                    subscriber=subscriber_key(EXPIRED_CHAT),
                    chat_id=EXPIRED_CHAT,
                    added_at=NOW,
                    expires_at=NOW - timedelta(minutes=1),
                ),
            ]
        )

    dp = Dispatcher()
    dp.include_router(
        build_mcp_router(
            database,
            now=lambda: NOW,
            endpoint_url="https://mcp.example.test/itgraph-mcp/mcp",
        )
    )
    bot = _CaptureBot()

    # Stranger and expired subscriber get nothing.
    for chat in (STRANGER_CHAT, EXPIRED_CHAT):
        await dp.feed_update(bot, _msg_update(chat, BTN_MCP, 1))  # type: ignore[arg-type]
        await dp.feed_update(bot, _cb_update(chat, MCP_ISSUE_DATA, 2))  # type: ignore[arg-type]
        await dp.feed_update(bot, _cb_update(chat, MCP_ROTATE_YES_DATA, 3))  # type: ignore[arg-type]
    sent_messages = [m for m in bot.sent if m["method"] == "SendMessage"]
    assert sent_messages == []

    # Active unstarted subscriber opens menu (no token yet).
    await dp.feed_update(bot, _msg_update(SUB_CHAT, BTN_MCP, 10))  # type: ignore[arg-type]
    menu = [m for m in bot.sent if m["method"] == "SendMessage"][-1]
    assert (
        "<b>🤖 ITGraph MCP — поиск по базе каналов в твоём ИИ-агенте</b>"
        in menu["text"]
    )
    assert "ещё не выдан" in menu["text"]
    assert "Сегодня (по Москве)" not in menu["text"]
    assert (
        "<pre>https://mcp.example.test/itgraph-mcp/mcp</pre>" in menu["text"]
    )
    assert (
        "с заголовком <code>Authorization: Bearer &lt;ТВОЙ_ТОКЕН&gt;</code>"
        in menu["text"]
    )
    assert (
        "<pre>Используя ITGraph MCP, собери подборку публикаций по "
        "мультиагентным системам" in menu["text"]
    )
    assert (
        "<pre>Расскажи всё, что знаешь из ITGraph MCP о канале "
        "@tg_1red2black" in menu["text"]
    )
    assert "<pre>Найди в базе ITGraph MCP каналы про Golang" in menu["text"]
    assert "• <code>" not in menu["text"]
    assert "Cursor" not in menu["text"]
    assert "Kilo Code" not in menu["text"]
    assert _button_labels(menu["reply_markup"]) == [BTN_MCP_ISSUE]

    # Issue first token (shown once with universal connection instruction).
    await dp.feed_update(bot, _cb_update(SUB_CHAT, MCP_ISSUE_DATA, 11))  # type: ignore[arg-type]
    issued_msg = [m for m in bot.sent if m["method"] == "SendMessage"][-1]
    assert "itg_" in issued_msg["text"]
    assert (
        "<pre>https://mcp.example.test/itgraph-mcp/mcp</pre>"
        in issued_msg["text"]
    )
    assert (
        "с заголовком <code>Authorization: Bearer "
        "&lt;ITGRAPH_MCP_TOKEN&gt;</code>" in issued_msg["text"]
    )
    assert "Kilo Code" not in issued_msg["text"]
    assert "второй раз" in issued_msg["text"]
    first_token = issued_msg["text"].split("<code>")[1].split("</code>")[0]
    assert first_token.startswith("itg_")

    # Re-opening menu does NOT show the raw token again.
    await dp.feed_update(bot, _msg_update(SUB_CHAT, BTN_MCP, 12))  # type: ignore[arg-type]
    reopened = [m for m in bot.sent if m["method"] == "SendMessage"][-1]
    assert first_token not in reopened["text"]
    assert "&lt;ТВОЙ_ТОКЕН&gt;" in reopened["text"]
    assert _button_labels(reopened["reply_markup"]) == [BTN_MCP_ROTATE]

    # Cancel rotate keeps first token valid.
    await dp.feed_update(bot, _cb_update(SUB_CHAT, MCP_ROTATE_DATA, 13))  # type: ignore[arg-type]
    await dp.feed_update(bot, _cb_update(SUB_CHAT, MCP_ROTATE_NO_DATA, 14))  # type: ignore[arg-type]
    async with database.session() as session:
        resolved = await resolve_token(session, raw_token=first_token, now=NOW)
        assert resolved is not None and resolved.active

    # Confirm rotate revokes first token immediately and issues second.
    await dp.feed_update(bot, _cb_update(SUB_CHAT, MCP_ROTATE_YES_DATA, 15))  # type: ignore[arg-type]
    rotated_msg = [m for m in bot.sent if m["method"] == "SendMessage"][-1]
    second_token = rotated_msg["text"].split("<code>")[1].split("</code>")[0]
    assert second_token.startswith("itg_")
    assert second_token != first_token
    async with database.session() as session:
        assert (
            await resolve_token(session, raw_token=first_token, now=NOW)
            is None
        )
        new_res = await resolve_token(session, raw_token=second_token, now=NOW)
        assert new_res is not None and new_res.active
