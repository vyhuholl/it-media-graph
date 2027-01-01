"""Tests for the bot admin panel (`bot/admin.py`), access gating,
known-chat recording, and one-tap early-access approval.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.methods import (
    EditMessageReplyMarkup,
    EditMessageText,
    GetChat,
    SendMessage,
)
from aiogram.types import (
    CallbackQuery,
    Chat,
    ChatFullInfo,
    InlineKeyboardMarkup,
    Message,
    ReplyKeyboardMarkup,
    Update,
    User,
)
from sqlalchemy import text
from test_bot_handlers import OfflineSession, bot_on

from itgraph.bot.admin import (
    SUBS_PAGE_SIZE,
    AddInput,
    AdminAction,
    format_date_msk,
    format_term,
    parse_add_input,
    parse_admin_action,
    render_subscriber_list,
)
from itgraph.bot.copy import (
    ACCESS_ALREADY_ACTIVE,
    ACCESS_BLOCKED,
    ACCESS_GRANTED_QUIET_HOURS,
    ACCESS_OPENED,
    BTN_ABOUT,
    BTN_ADD_SUB,
    BTN_ADMIN,
    BTN_BACK,
    BTN_CANCEL,
    BTN_MANAGE_SUBS,
    BTN_MCP,
    BTN_RESET_QUERIES,
    BTN_SEARCH,
    BTN_TOPICS_OFF,
    BTN_TOPICS_ON,
    RESET_MISMATCH,
    RESET_PHRASE,
    SUBSCRIBER_ADD_INVALID,
    SUBSCRIPTION_REVOKED,
)
from itgraph.bot.destinations import Destination, Platform
from itgraph.bot.handlers import build_dispatcher
from itgraph.config import settings
from itgraph.db.bot_subscriptions import (
    compute_expires_at,
    get_subscriber,
    grant_subscription,
    is_active_subscriber,
    lookup_username,
    revoke_subscription,
    subscriber_key,
    upsert_known_chat,
)
from itgraph.db.bot_trials import (
    mark_requested,
    remaining,
    spend,
    trial_key,
    was_requested,
)
from itgraph.db.models import (
    BotSubscriber,
    YtAlert,
    YtAlertKind,
    YtRadarCandidate,
    YtRadarDelivery,
    YtRadarDeliveryOutcome,
    YtRawVideo,
    YtRawVideoStat,
)
from itgraph.db.session import Database
from itgraph.db.yt_radar import start_subscriber

MSK = ZoneInfo("Europe/Moscow")
DAY = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)  # 13:00 MSK
NIGHT = datetime(2026, 12, 21, 1, 0, tzinfo=UTC)  # 04:00 MSK
ADMIN = 700001
MEMBER = 700002
STRANGER = 700003
ALERT_CHAT = -100000009
TOPIC_TG = 7901
SECRET = "FakeTestSecretKeyForAdminTests12"


def _dests() -> list[Destination]:
    return [
        Destination(
            key="telegram",
            platform=Platform.TELEGRAM,
            chat_id=ALERT_CHAT,
            topic_id=TOPIC_TG,
            daily_cap=20,
            quiet_from=2,
            quiet_to=7,
            digest_hour=9,
            zone="Europe/Moscow",
        )
    ]


def _msg_update(
    update_id: int,
    *,
    chat_id: int,
    user_id: int,
    text: str,
    chat_type: str = "private",
    username: str | None = None,
    at: datetime = DAY,
) -> Update:
    return Update(
        update_id=update_id,
        message=Message(
            message_id=update_id,
            date=at,
            chat=Chat(id=chat_id, type=chat_type),
            from_user=User(
                id=user_id,
                is_bot=False,
                first_name="Fake",
                username=username,
            ),
            text=text,
        ),
    )


def _cb_update(
    update_id: int,
    *,
    chat_id: int,
    user_id: int,
    data: str,
    chat_type: str = "private",
    username: str | None = None,
    message_id: int = 10,
    at: datetime = DAY,
) -> Update:
    return Update(
        update_id=update_id,
        callback_query=CallbackQuery(
            id=f"cb-{update_id}",
            chat_instance="1",
            from_user=User(
                id=user_id,
                is_bot=False,
                first_name="Fake",
                username=username,
            ),
            data=data,
            message=Message(
                message_id=message_id,
                date=at,
                chat=Chat(id=chat_id, type=chat_type),
                text="card",
            ),
        ),
    )


def _sent(session: OfflineSession) -> list[SendMessage]:
    return [c for c in session.calls if isinstance(c, SendMessage)]


def _reply_labels(msg: SendMessage) -> list[str]:
    markup = msg.reply_markup
    assert isinstance(markup, ReplyKeyboardMarkup)
    return [b.text for row in markup.keyboard for b in row]


def _inline_data(msg: SendMessage) -> list[str]:
    markup = msg.reply_markup
    assert isinstance(markup, InlineKeyboardMarkup)
    return [
        b.callback_data
        for row in markup.inline_keyboard
        for b in row
        if b.callback_data
    ]


# --- pure helpers -----------------------------------------------------------


def test_parse_add_input() -> None:
    assert parse_add_input("@Alice") == AddInput(None, "alice", None)
    assert parse_add_input("@Alice_1 30") == AddInput(None, "alice_1", 30)
    assert parse_add_input("700010 7") == AddInput(700010, None, 7)
    assert parse_add_input("700010") == AddInput(700010, None, None)
    for bad in ("", "-100", "0", "@a", "@alice 0", "700010 -5", "a b c"):
        assert parse_add_input(bad) is None, bad


def test_parse_admin_action() -> None:
    assert parse_admin_action("adm:add") == AdminAction(kind="add")
    assert parse_admin_action("adm:list:2") == AdminAction(kind="list", page=2)
    assert parse_admin_action("adm:sub:700010") == AdminAction(
        kind="sub", chat_id=700010
    )
    assert parse_admin_action("adm:ext:700010:30") == AdminAction(
        kind="ext", chat_id=700010, days=30
    )
    assert parse_admin_action("adm:ext:700010:inf") == AdminAction(
        kind="ext", chat_id=700010, days=None
    )
    for bad in (
        None,
        "adm:list:0",
        "adm:sub:-1",
        "adm:ext:700010:0",
        "q:s:all",
    ):
        assert parse_admin_action(bad) is None, bad


def test_render_subscriber_list_paginates_and_formats_terms() -> None:
    expires = compute_expires_at(7, now=DAY)
    assert format_term(None, now=DAY) == "бессрочно"
    assert format_term(expires, now=DAY) == "до 28 дек"
    assert format_date_msk(DAY, now=DAY) == "21 дек"

    text_empty, kb_empty = render_subscriber_list([], page=1, now=DAY)
    assert "пока нет" in text_empty
    assert kb_empty == (((BTN_ADD_SUB, "adm:add"),),)


# --- dispatcher integration -------------------------------------------------


@pytest.fixture
def admin_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import SecretStr

    monkeypatch.setattr(settings, "bot_admin_id", ADMIN)
    monkeypatch.setattr(settings, "bot_search_hash_key", SecretStr(SECRET))
    monkeypatch.setattr(settings, "bot_search_trial_queries", 10)
    monkeypatch.setattr(settings, "youtube_radar_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "youtube_radar_quiet_to_hour", 7)


class _BlockedSession(OfflineSession):
    def __init__(self) -> None:
        super().__init__()

    async def make_request(
        self, bot: object, method: object, timeout: int | None = None
    ) -> object:
        if isinstance(method, SendMessage):
            self.calls.append(method)
            raise TelegramForbiddenError(
                method=method,
                message="Forbidden: bot was blocked by the user",
            )
        return await super().make_request(bot, method, timeout)  # type: ignore[arg-type]


async def test_admin_keyboard_and_non_admin_isolation(
    database: Database, admin_env: None
) -> None:
    session = OfflineSession()
    bot = bot_on(session)
    dp = build_dispatcher(database, _dests(), admin_id=ADMIN, now=lambda: DAY)

    # Admin sees admin button; stranger does not.
    await dp.feed_update(
        bot, _msg_update(1, chat_id=ADMIN, user_id=ADMIN, text="/start")
    )
    await dp.feed_update(
        bot,
        _msg_update(
            2,
            chat_id=STRANGER,
            user_id=STRANGER,
            text="/start",
            username="StrangerUser",
        ),
    )
    msgs = _sent(session)
    assert BTN_ADMIN in _reply_labels(msgs[0])
    assert BTN_ADMIN not in _reply_labels(msgs[1])

    # Known chat recorded lowercased without message text.
    async with database.session() as db_sess:
        found = await lookup_username(db_sess, "strangeruser")
        assert len(found) == 1
        assert found[0].chat_id == STRANGER

    # Non-admin tries admin buttons and callbacks -> never enters admin menu.
    before = len(session.calls)
    await dp.feed_update(
        bot,
        _msg_update(3, chat_id=STRANGER, user_id=STRANGER, text=BTN_ADMIN),
    )
    await dp.feed_update(
        bot,
        _cb_update(4, chat_id=STRANGER, user_id=STRANGER, data="adm:list:1"),
    )
    stranger_replies = [
        c for c in session.calls[before:] if isinstance(c, SendMessage)
    ]
    assert all("Админка" not in r.text for r in stranger_replies)

    # Non-admin /status in alert group is ignored; admin /status answers.
    before = len(session.calls)
    await dp.feed_update(
        bot,
        _msg_update(
            5,
            chat_id=ALERT_CHAT,
            user_id=MEMBER,
            text="/status",
            chat_type="supergroup",
        ),
    )
    assert [
        c for c in session.calls[before:] if isinstance(c, SendMessage)
    ] == []

    await dp.feed_update(
        bot,
        _msg_update(
            6,
            chat_id=ALERT_CHAT,
            user_id=ADMIN,
            text="/status",
            chat_type="supergroup",
        ),
    )
    assert (
        len([c for c in session.calls[before:] if isinstance(c, SendMessage)])
        == 1
    )

    # Admin navigates menu and back.
    await dp.feed_update(
        bot, _msg_update(7, chat_id=ADMIN, user_id=ADMIN, text=BTN_ADMIN)
    )
    assert BTN_MANAGE_SUBS in _reply_labels(_sent(session)[-1])
    assert BTN_RESET_QUERIES in _reply_labels(_sent(session)[-1])
    await dp.feed_update(
        bot, _msg_update(8, chat_id=ADMIN, user_id=ADMIN, text=BTN_BACK)
    )
    assert BTN_ADMIN in _reply_labels(_sent(session)[-1])


async def test_add_edit_and_revoke_subscriber_flows(
    database: Database, admin_env: None
) -> None:
    async with database.session() as db_sess:
        await upsert_known_chat(
            db_sess, chat_id=700010, username="Alice", at=DAY
        )
        await upsert_known_chat(
            db_sess, chat_id=700011, username="dupuser", at=DAY
        )
        await upsert_known_chat(
            db_sess, chat_id=700012, username="dupuser", at=DAY
        )
        db_sess.add(
            YtRawVideo(
                video_id="fakeAdmV001",
                payload={},
                fetched_at=DAY,
                discovered_at=DAY,
                discovered_via="count",
            )
        )
        await db_sess.flush()
        db_sess.add(
            YtRawVideoStat(video_id="fakeAdmV001", observed_at=DAY, views=100)
        )
        await db_sess.flush()
        alert = YtAlert(
            kind=YtAlertKind.VIEWS_SPIKE,
            video_id="fakeAdmV001",
            scored_at=DAY,
            band=1,
            value=4.0,
        )
        db_sess.add(alert)
        await db_sess.flush()
        db_sess.add(
            YtRadarCandidate(video_id="fakeAdmV001", alert_id=alert.id)
        )
        await db_sess.flush()
        # 700010 already spent 4 trial queries before subscribing.
        for _ in range(4):
            await spend(db_sess, trial_key(700010, SECRET), limit=10, at=DAY)

    session = OfflineSession()
    bot = bot_on(session)
    dp = build_dispatcher(database, _dests(), admin_id=ADMIN, now=lambda: DAY)

    # Start add prompt -> unseen username -> invalid -> ambiguous -> valid.
    await dp.feed_update(
        bot, _cb_update(1, chat_id=ADMIN, user_id=ADMIN, data="adm:add")
    )
    await dp.feed_update(
        bot, _msg_update(2, chat_id=ADMIN, user_id=ADMIN, text="@ghost")
    )
    assert "ещё не писал боту" in _sent(session)[-1].text

    await dp.feed_update(
        bot,
        _msg_update(3, chat_id=ADMIN, user_id=ADMIN, text="bad input here"),
    )
    assert SUBSCRIBER_ADD_INVALID in _sent(session)[-1].text

    await dp.feed_update(
        bot, _msg_update(4, chat_id=ADMIN, user_id=ADMIN, text="@dupuser")
    )
    assert "несколько чатов" in _sent(session)[-1].text
    assert "700011" in _sent(session)[-1].text
    assert "700012" in _sent(session)[-1].text

    await dp.feed_update(
        bot, _msg_update(5, chat_id=ADMIN, user_id=ADMIN, text="@alice 7")
    )
    assert "Подписка выдана" in _sent(session)[-1].text
    assert "до 28 дек" in _sent(session)[-1].text

    # Extend by 30 days, then switch to unlimited, then set custom 5 days.
    await dp.feed_update(
        bot,
        _cb_update(6, chat_id=ADMIN, user_id=ADMIN, data="adm:ext:700010:30"),
    )
    async with database.session() as db_sess:
        sub = await get_subscriber(db_sess, 700010)
        assert sub is not None and sub.expires_at is not None
        assert (
            sub.expires_at.astimezone(MSK).date().isoformat() == "2027-01-28"
        )

    await dp.feed_update(
        bot,
        _cb_update(7, chat_id=ADMIN, user_id=ADMIN, data="adm:ext:700010:inf"),
    )
    async with database.session() as db_sess:
        sub = await get_subscriber(db_sess, 700010)
        assert sub is not None and sub.expires_at is None

    await dp.feed_update(
        bot,
        _cb_update(8, chat_id=ADMIN, user_id=ADMIN, data="adm:term:700010"),
    )
    await dp.feed_update(
        bot, _msg_update(9, chat_id=ADMIN, user_id=ADMIN, text="5")
    )
    async with database.session() as db_sess:
        sub = await get_subscriber(db_sess, 700010)
        assert sub is not None and sub.expires_at is not None
        assert (
            sub.expires_at.astimezone(MSK).date().isoformat() == "2026-12-27"
        )
        # Queue an undelivered radar copy to verify revoke closes it.
        db_sess.add(
            YtRadarDelivery(
                video_id="fakeAdmV001",
                subscriber=subscriber_key(700010),
                passed_at=DAY,
            )
        )

    # Cancel delete keeps subscriber active.
    await dp.feed_update(
        bot,
        _cb_update(10, chat_id=ADMIN, user_id=ADMIN, data="adm:del:700010"),
    )
    await dp.feed_update(
        bot,
        _cb_update(11, chat_id=ADMIN, user_id=ADMIN, data="adm:sub:700010"),
    )
    async with database.session() as db_sess:
        assert await is_active_subscriber(db_sess, 700010, now=DAY)

    # Confirm delete revokes, closes radar copy, sends DM, keeps trial count.
    await dp.feed_update(
        bot,
        _cb_update(12, chat_id=ADMIN, user_id=ADMIN, data="adm:delyes:700010"),
    )
    assert any(
        m.chat_id == 700010 and m.text == SUBSCRIPTION_REVOKED
        for m in _sent(session)
    )
    async with database.session() as db_sess:
        assert not await is_active_subscriber(db_sess, 700010, now=DAY)
        outcome = await db_sess.scalar(
            text("SELECT outcome FROM yt_radar_deliveries")
        )
        assert outcome == YtRadarDeliveryOutcome.CLOSED.value
        assert (
            await remaining(db_sess, trial_key(700010, SECRET), limit=10) == 6
        )

    # Pressing 🔍 Поиск while inside an admin prompt exits the prompt cleanly.
    await dp.feed_update(
        bot, _cb_update(13, chat_id=ADMIN, user_id=ADMIN, data="adm:add")
    )
    await dp.feed_update(
        bot, _msg_update(14, chat_id=ADMIN, user_id=ADMIN, text=BTN_SEARCH)
    )
    assert "Напиши тему" in _sent(session)[-1].text


def _rows(markup: ReplyKeyboardMarkup) -> list[list[str]]:
    return [[btn.text for btn in row] for row in markup.keyboard]


async def test_the_admin_reads_who_turned_the_topics_off_apart_from_a_block(
    database: Database, admin_env: None
) -> None:
    turned_off, blocked, plain, awaiting = 700020, 700021, 700022, 700023
    async with database.session() as db_sess:
        db_sess.add_all(
            [
                BotSubscriber(
                    subscriber=subscriber_key(turned_off),
                    chat_id=turned_off,
                    username="turnedoff",
                    started_at=DAY,
                    hot_topics_off_at=DAY,
                ),
                BotSubscriber(
                    subscriber=subscriber_key(blocked),
                    chat_id=blocked,
                    username="blocked",
                    started_at=DAY,
                    stopped_at=DAY,
                ),
                BotSubscriber(
                    subscriber=subscriber_key(plain),
                    chat_id=plain,
                    username="plain",
                    started_at=DAY,
                ),
                BotSubscriber(
                    subscriber=subscriber_key(awaiting),
                    chat_id=awaiting,
                    username="awaiting",
                    started_at=None,
                ),
            ]
        )

    session = OfflineSession()
    bot = bot_on(session)
    dp = build_dispatcher(database, _dests(), admin_id=ADMIN, now=lambda: DAY)

    # The list names each state, and a subscriber's own choice is not a block.
    await dp.feed_update(
        bot, _msg_update(1, chat_id=ADMIN, user_id=ADMIN, text=BTN_MANAGE_SUBS)
    )
    listed = _sent(session)[-1].text
    for chat_id, username, label in (
        (turned_off, "turnedoff", "темы выключены"),
        (blocked, "blocked", "бот заблокирован"),
        (plain, "plain", "радар включён"),
        (awaiting, "awaiting", "ждёт /start"),
    ):
        assert (
            f"<code>@{username} · ID {chat_id}</code> · {label} · бессрочно"
            in listed
        )

    # So does the card.
    await dp.feed_update(
        bot,
        _cb_update(
            2, chat_id=ADMIN, user_id=ADMIN, data=f"adm:sub:{turned_off}"
        ),
    )
    card = _edits(session)[-1].text
    assert "темы выключены" in card
    assert "бот заблокирован" not in card

    # Revoked, then granted again by numeric ID: the choice survives the grant,
    # and the line the admin reads says so.
    async with database.session() as db_sess:
        await revoke_subscription(db_sess, chat_id=turned_off, at=DAY)
    await dp.feed_update(
        bot, _cb_update(3, chat_id=ADMIN, user_id=ADMIN, data="adm:add")
    )
    await dp.feed_update(
        bot, _msg_update(4, chat_id=ADMIN, user_id=ADMIN, text=str(turned_off))
    )
    assert (
        f"Подписка выдана: <code>@turnedoff · ID {turned_off}</code> · бессрочно · темы выключены."
        in _sent(session)[-1].text
    )
    async with database.session() as db_sess:
        view = await get_subscriber(db_sess, turned_off)
    assert view is not None and view.revoked_at is None
    assert view.hot_topics_off_at == DAY


async def test_an_admin_who_subscribes_returns_to_their_own_keyboard(
    database: Database, admin_env: None
) -> None:
    async with database.session() as db_sess:
        await grant_subscription(db_sess, chat_id=ADMIN, at=DAY)
        await start_subscriber(
            db_sess, subscriber=subscriber_key(ADMIN), at=DAY
        )

    session = OfflineSession()
    bot = bot_on(session)
    dp = build_dispatcher(database, _dests(), admin_id=ADMIN, now=lambda: DAY)
    search_row = [BTN_SEARCH, BTN_MCP]

    async def leave_menu(update_id: int) -> None:
        await dp.feed_update(
            bot,
            _msg_update(
                update_id, chat_id=ADMIN, user_id=ADMIN, text=BTN_ADMIN
            ),
        )
        await dp.feed_update(
            bot,
            _msg_update(
                update_id + 1, chat_id=ADMIN, user_id=ADMIN, text=BTN_BACK
            ),
        )

    await leave_menu(1)
    assert _rows(_sent(session)[-1].reply_markup) == [
        search_row,
        [BTN_TOPICS_ON, BTN_ABOUT],
        [BTN_ADMIN],
    ]

    # They turn the topics off in between: the keyboard they return to says so.
    await dp.feed_update(
        bot, _msg_update(3, chat_id=ADMIN, user_id=ADMIN, text=BTN_TOPICS_ON)
    )
    await leave_menu(4)
    assert _rows(_sent(session)[-1].reply_markup) == [
        search_row,
        [BTN_TOPICS_OFF, BTN_ABOUT],
        [BTN_ADMIN],
    ]


async def test_reset_queries_requires_exact_phrase_and_preserves_markers(
    database: Database, admin_env: None
) -> None:
    async with database.session() as db_sess:
        await grant_subscription(db_sess, chat_id=700020, at=DAY)
        sub_acc = trial_key(700020, SECRET)
        non_sub = trial_key(700021, SECRET)
        for _ in range(7):
            await spend(db_sess, sub_acc, limit=10, at=DAY)
        for _ in range(10):
            await spend(db_sess, non_sub, limit=10, at=DAY)
        await mark_requested(db_sess, non_sub, at=DAY)

    session = OfflineSession()
    bot = bot_on(session)
    dp = build_dispatcher(database, _dests(), admin_id=ADMIN, now=lambda: DAY)

    # Mismatch cancels.
    await dp.feed_update(
        bot,
        _msg_update(1, chat_id=ADMIN, user_id=ADMIN, text=BTN_RESET_QUERIES),
    )
    await dp.feed_update(
        bot, _msg_update(2, chat_id=ADMIN, user_id=ADMIN, text="да")
    )
    assert RESET_MISMATCH in _sent(session)[-1].text
    async with database.session() as db_sess:
        assert (
            await remaining(db_sess, trial_key(700021, SECRET), limit=10) == 0
        )

    # Cancel button cancels.
    await dp.feed_update(
        bot,
        _msg_update(3, chat_id=ADMIN, user_id=ADMIN, text=BTN_RESET_QUERIES),
    )
    await dp.feed_update(
        bot, _msg_update(4, chat_id=ADMIN, user_id=ADMIN, text=BTN_CANCEL)
    )
    async with database.session() as db_sess:
        assert (
            await remaining(db_sess, trial_key(700021, SECRET), limit=10) == 0
        )

    # Exact phrase resets non-subscriber alone and keeps marker.
    await dp.feed_update(
        bot,
        _msg_update(5, chat_id=ADMIN, user_id=ADMIN, text=BTN_RESET_QUERIES),
    )
    await dp.feed_update(
        bot,
        _msg_update(6, chat_id=ADMIN, user_id=ADMIN, text=RESET_PHRASE),
    )
    assert "<b>1</b>" in _sent(session)[-1].text
    async with database.session() as db_sess:
        assert (
            await remaining(db_sess, trial_key(700021, SECRET), limit=10) == 10
        )
        assert await was_requested(db_sess, trial_key(700021, SECRET))
        assert (
            await remaining(db_sess, trial_key(700020, SECRET), limit=10) == 3
        )


class _PrivateChatSession(OfflineSession):
    """Answers ``getChat`` for private users by id; refuses anything else."""

    def __init__(
        self,
        users: dict[int, str | None | Exception],
    ) -> None:
        super().__init__()
        self.users = users

    async def make_request(
        self, bot: object, method: object, timeout: int | None = None
    ) -> object:
        if isinstance(method, GetChat):
            self.calls.append(method)
            chat_id = int(method.chat_id)
            if chat_id not in self.users:
                raise TelegramBadRequest(method, "Bad Request: chat not found")
            entry = self.users[chat_id]
            if isinstance(entry, Exception):
                raise entry
            return ChatFullInfo(
                id=chat_id,
                type="private",
                username=entry,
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
        return await super().make_request(bot, method, timeout)  # type: ignore[arg-type]


def _get_chat_ids(session: OfflineSession) -> list[int]:
    return [int(c.chat_id) for c in session.calls if isinstance(c, GetChat)]


def _edits(session: OfflineSession) -> list[EditMessageText]:
    return [c for c in session.calls if isinstance(c, EditMessageText)]


async def test_lazy_get_chat_backfills_list_page_card_and_add_by_id(
    database: Database, admin_env: None
) -> None:
    started_id = 700101
    no_username_id = 700102
    refused_id = 700103
    unstarted_id = 700104
    known_id = 700105
    page2_id = 700112
    card_id = 700120
    add_hit_id = 700130
    add_miss_id = 700131

    async with database.session() as db_sess:
        # Page 1: 10 rows (started_id, no_username_id, refused_id,
        # unstarted_id, known_id, plus 5 already-named fillers).
        db_sess.add_all(
            [
                BotSubscriber(
                    subscriber=subscriber_key(started_id),
                    chat_id=started_id,
                    username=None,
                    added_at=DAY,
                    started_at=DAY,
                ),
                BotSubscriber(
                    subscriber=subscriber_key(no_username_id),
                    chat_id=no_username_id,
                    username=None,
                    added_at=DAY + timedelta(seconds=1),
                    started_at=DAY,
                ),
                BotSubscriber(
                    subscriber=subscriber_key(refused_id),
                    chat_id=refused_id,
                    username=None,
                    added_at=DAY + timedelta(seconds=2),
                    started_at=DAY,
                ),
                BotSubscriber(
                    subscriber=subscriber_key(unstarted_id),
                    chat_id=unstarted_id,
                    username=None,
                    added_at=DAY + timedelta(seconds=3),
                    started_at=None,
                ),
                BotSubscriber(
                    subscriber=subscriber_key(known_id),
                    chat_id=known_id,
                    username="alreadyknown",
                    added_at=DAY + timedelta(seconds=4),
                    started_at=DAY,
                ),
            ]
        )
        for offset in range(SUBS_PAGE_SIZE - 5):
            cid = 700106 + offset
            db_sess.add(
                BotSubscriber(
                    subscriber=subscriber_key(cid),
                    chat_id=cid,
                    username=f"filler{offset}",
                    added_at=DAY + timedelta(seconds=5 + offset),
                    started_at=DAY,
                )
            )
        # Page 2: one started subscriber missing username.
        db_sess.add(
            BotSubscriber(
                subscriber=subscriber_key(page2_id),
                chat_id=page2_id,
                username=None,
                added_at=DAY + timedelta(seconds=20),
                started_at=DAY,
            )
        )

    session = _PrivateChatSession(
        {
            started_id: "LegacyAlice",
            no_username_id: None,
            refused_id: TelegramForbiddenError(
                method=GetChat(chat_id=refused_id),
                message="Forbidden: bot was blocked by the user",
            ),
            unstarted_id: "ShouldNotBeAsked",
            known_id: "ChangedButSkipped",
            page2_id: "PageTwoUser",
            card_id: "CardUser",
            add_hit_id: "AddedByIdUser",
        }
    )
    bot = bot_on(session)
    dp = build_dispatcher(database, _dests(), admin_id=ADMIN, now=lambda: DAY)

    # 1) Opening 📋 Управление подписками queries only page 1 started rows
    # missing username, persists found usernames in bot_subscribers alone.
    await dp.feed_update(
        bot,
        _msg_update(1, chat_id=ADMIN, user_id=ADMIN, text=BTN_MANAGE_SUBS),
    )
    assert _get_chat_ids(session) == [started_id, no_username_id, refused_id]
    first_page = _sent(session)[-1].text
    assert "@legacyalice · ID 700101" in first_page
    assert "ID 700102" in first_page
    assert "ID 700103" in first_page
    assert "ID 700104" in first_page
    assert "alreadyknown" in first_page
    assert "@pagetwouser" not in first_page

    async with database.session() as db_sess:
        sub = await get_subscriber(db_sess, started_id)
        assert sub is not None and sub.username == "legacyalice"
        assert await lookup_username(db_sess, "legacyalice") == []
        known_rows = await db_sess.scalars(
            text("SELECT chat_id FROM bot_known_chats")
        )
        assert started_id not in set(known_rows)

    # 2) Opening page 2 fetches only page 2's missing started subscriber.
    before = len(session.calls)
    await dp.feed_update(
        bot,
        _cb_update(2, chat_id=ADMIN, user_id=ADMIN, data="adm:list:2"),
    )
    assert [
        int(c.chat_id)
        for c in session.calls[before:]
        if isinstance(c, GetChat)
    ] == [page2_id]
    assert "@pagetwouser · ID 700112" in _edits(session)[-1].text

    # 3) Opening adm:sub:<id> resolves a started subscriber missing username
    # and skips unstarted rows.
    async with database.session() as db_sess:
        db_sess.add(
            BotSubscriber(
                subscriber=subscriber_key(card_id),
                chat_id=card_id,
                username=None,
                added_at=DAY + timedelta(seconds=30),
                started_at=DAY,
            )
        )
    before = len(session.calls)
    await dp.feed_update(
        bot,
        _cb_update(
            3, chat_id=ADMIN, user_id=ADMIN, data=f"adm:sub:{unstarted_id}"
        ),
    )
    assert [
        int(c.chat_id)
        for c in session.calls[before:]
        if isinstance(c, GetChat)
    ] == []
    await dp.feed_update(
        bot,
        _cb_update(4, chat_id=ADMIN, user_id=ADMIN, data=f"adm:sub:{card_id}"),
    )
    assert [
        int(c.chat_id)
        for c in session.calls[before:]
        if isinstance(c, GetChat)
    ] == [card_id]
    assert f"@carduser · ID {card_id}" in _edits(session)[-1].text
    async with database.session() as db_sess:
        sub = await get_subscriber(db_sess, card_id)
        assert sub is not None and sub.username == "carduser"
        assert await lookup_username(db_sess, "carduser") == []

    # 4) Adding by numeric ID calls get_chat once when unknown: hit stores
    # username in bot_subscribers alone; miss still grants by ID.
    await dp.feed_update(
        bot, _cb_update(5, chat_id=ADMIN, user_id=ADMIN, data="adm:add")
    )
    await dp.feed_update(
        bot,
        _msg_update(6, chat_id=ADMIN, user_id=ADMIN, text=f"{add_hit_id} 7"),
    )
    assert f"@addedbyiduser · ID {add_hit_id}" in _sent(session)[-1].text
    async with database.session() as db_sess:
        sub = await get_subscriber(db_sess, add_hit_id)
        assert sub is not None and sub.username == "addedbyiduser"
        assert await lookup_username(db_sess, "addedbyiduser") == []

    await dp.feed_update(
        bot, _cb_update(7, chat_id=ADMIN, user_id=ADMIN, data="adm:add")
    )
    await dp.feed_update(
        bot,
        _msg_update(8, chat_id=ADMIN, user_id=ADMIN, text=f"{add_miss_id}"),
    )
    assert f"ID {add_miss_id}" in _sent(session)[-1].text
    async with database.session() as db_sess:
        sub = await get_subscriber(db_sess, add_miss_id)
        assert sub is not None and sub.username is None


async def test_grant_access_button_handles_day_night_active_and_blocked(
    database: Database, admin_env: None
) -> None:
    # 1) Daytime grants unlimited and sends welcome DM.
    session = OfflineSession()
    bot = bot_on(session)
    dp = build_dispatcher(database, _dests(), admin_id=ADMIN, now=lambda: DAY)
    await dp.feed_update(
        bot, _cb_update(1, chat_id=ADMIN, user_id=ADMIN, data="ea:700030")
    )
    async with database.session() as db_sess:
        assert await is_active_subscriber(db_sess, 700030, now=DAY)
    assert any(
        m.chat_id == 700030 and m.text == ACCESS_OPENED for m in _sent(session)
    )
    assert any(isinstance(c, EditMessageReplyMarkup) for c in session.calls)

    # 2) Repeat press answers already active.
    before = len(session.calls)
    await dp.feed_update(
        bot, _cb_update(2, chat_id=ADMIN, user_id=ADMIN, data="ea:700030")
    )
    assert any(
        getattr(c, "text", None) == ACCESS_ALREADY_ACTIVE
        for c in session.calls[before:]
    )

    # 3) Quiet hours activates without sending welcome DM.
    night_session = OfflineSession()
    night_dp = build_dispatcher(
        database, _dests(), admin_id=ADMIN, now=lambda: NIGHT
    )
    await night_dp.feed_update(
        bot_on(night_session),
        _cb_update(
            3, chat_id=ADMIN, user_id=ADMIN, data="ea:700031", at=NIGHT
        ),
    )
    async with database.session() as db_sess:
        assert await is_active_subscriber(db_sess, 700031, now=NIGHT)
    assert _sent(night_session) == []
    assert any(
        getattr(c, "text", None) == ACCESS_GRANTED_QUIET_HOURS
        for c in night_session.calls
    )

    # 4) Blocked user still gets activated and admin is informed.
    blocked_session = _BlockedSession()
    blocked_dp = build_dispatcher(
        database, _dests(), admin_id=ADMIN, now=lambda: DAY
    )
    await blocked_dp.feed_update(
        bot_on(blocked_session),
        _cb_update(4, chat_id=ADMIN, user_id=ADMIN, data="ea:700032"),
    )
    async with database.session() as db_sess:
        assert await is_active_subscriber(db_sess, 700032, now=DAY)
    assert any(
        getattr(c, "text", None) == ACCESS_BLOCKED
        for c in blocked_session.calls
    )
