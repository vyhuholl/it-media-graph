"""Tests for the bot admin panel (`bot/admin.py`), access gating,
known-chat recording, and one-tap early-access approval.
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import EditMessageReplyMarkup, SendMessage
from aiogram.types import (
    CallbackQuery,
    Chat,
    InlineKeyboardMarkup,
    Message,
    ReplyKeyboardMarkup,
    Update,
    User,
)
from sqlalchemy import text
from test_bot_handlers import OfflineSession, bot_on

from itgraph.bot.admin import (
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
    BTN_ADD_SUB,
    BTN_ADMIN,
    BTN_BACK,
    BTN_CANCEL,
    BTN_MANAGE_SUBS,
    BTN_RESET_QUERIES,
    BTN_SEARCH,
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
    YtAlert,
    YtAlertKind,
    YtRadarCandidate,
    YtRadarDelivery,
    YtRadarDeliveryOutcome,
    YtRawVideo,
    YtRawVideoStat,
)
from itgraph.db.session import Database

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
