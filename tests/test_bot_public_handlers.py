"""Public bot handlers (`bot.public`) driven through a real dispatcher.

Uses an offline aiogram session, a real `_test` database, and a fake
`Searcher` returning prepared `Lists` so every scenario of `bot-search`
and `bot-subscriptions` runs end to end without loading the model or
hitting the network.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from aiogram import Bot
from aiogram.dispatcher.event.bases import UNHANDLED
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText, SendMessage, TelegramMethod
from aiogram.types import (
    CallbackQuery,
    Chat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReplyKeyboardMarkup,
    Update,
    User,
)
from pydantic import SecretStr
from sqlalchemy import select, text
from test_bot_handlers import ALL, CHAT, OfflineSession, bot_on, command_from

from itgraph.bot.app import Sender
from itgraph.bot.applications import Applications
from itgraph.bot.copy import (
    APPLICATION_ALREADY_SENT,
    APPLICATION_SENT,
    BTN_ABOUT,
    BTN_CANCEL,
    BTN_MCP,
    BTN_REQUEST_ACCESS,
    BTN_SEARCH,
    BTN_TOPICS_OFF,
    BTN_TOPICS_ON,
    PLAIN_TEXT_OUTSIDE_MODE,
    PRIVACY_URL,
    START_SUBSCRIBER,
    START_SUBSCRIBER_TOPICS_OFF,
    STATUS_LISTED_UNSTARTED,
    STATUS_SUBSCRIBER,
    STATUS_SUBSCRIBER_TOPICS_OFF,
    TERMS_URL,
    TOPICS_TURNED_OFF,
    TOPICS_TURNED_ON,
    status_non_subscriber,
)
from itgraph.bot.destinations import Destination
from itgraph.bot.handlers import build_dispatcher
from itgraph.bot.search import REQUEST_ACCESS_DATA, trial_key
from itgraph.bot.searching import Busy
from itgraph.config import settings
from itgraph.db.bot_trials import spend
from itgraph.db.models import BotSearchTrial, BotSubscriber
from itgraph.db.session import Database
from itgraph.embed.rank import EVERY, Lists, Period
from itgraph.embed.search import TELEGRAM, YOUTUBE, Hit, Lang

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
STRANGER = 9999001
LISTED = 777000111
HASH_KEY = "test-search-hash-key-0001"


class FakeSearcher:
    def __init__(
        self,
        lists: Lists | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.lists = lists or _empty_lists()
        self.error = error
        self.calls: list[str] = []

    async def search(
        self, query: str, *, top: int = 20, now: datetime | None = None
    ) -> Lists:
        self.calls.append(query)
        if self.error is not None:
            raise self.error
        return self.lists

    async def similar(
        self,
        vector: Any,
        *,
        without: str,
        top: int = 5,
        now: datetime | None = None,
    ) -> Lists:
        return self.lists


class RecordingSender(Sender):
    def __init__(self) -> None:
        self.sent: list[tuple[str, Destination, object]] = []

    async def send(
        self,
        text: str,
        *,
        destination: Destination,
        keyboard: object = None,
        **_: object,
    ) -> int:
        self.sent.append((text, destination, keyboard))
        return 500 + len(self.sent)


class DeletingEditSession(OfflineSession):
    async def make_request(
        self, bot: Bot, method: TelegramMethod[Any], timeout: int | None = None
    ) -> Any:
        if isinstance(method, EditMessageText):
            self.calls.append(method)
            raise TelegramBadRequest(
                method, "Bad Request: message to edit not found"
            )
        return await super().make_request(bot, method, timeout=timeout)


def _hit(platform: str, index: int, *, title: str = "Item") -> Hit:
    link = (
        f"https://t.me/fake_c/{index}"
        if platform == TELEGRAM
        else f"https://www.youtube.com/watch?v=fakevideo{index:02d}"
    )
    return Hit(
        platform=platform,
        channel="Fake Channel",
        date="2026-12-20",
        body_head=f"{title} {index}",
        title=f"{title} {index}" if platform == YOUTUBE else None,
        excerpt=f"Excerpt for {title} {index}",
        link=link,
        score=1.0 - index * 0.01,
        published_at=NOW - timedelta(days=1),
    )


def _empty_lists() -> Lists:
    return Lists(
        posts={key: () for key in EVERY},
        videos={key: () for key in EVERY},
    )


def _sample_lists(*, post_count: int = 7, video_count: int = 7) -> Lists:
    posts = tuple(
        _hit(TELEGRAM, i, title="Post") for i in range(1, post_count + 1)
    )
    videos = tuple(
        _hit(YOUTUBE, i, title="Video") for i in range(1, video_count + 1)
    )
    posts_map = {key: posts for key in EVERY}
    videos_map = {key: videos for key in EVERY}
    posts_map[Period.ALL, Lang.RU] = posts[:2]
    videos_map[Period.ALL, Lang.RU] = ()
    posts_map[Period.DAYS_7, Lang.ALL] = posts[:1]
    videos_map[Period.DAYS_7, Lang.ALL] = ()
    return Lists(posts=posts_map, videos=videos_map)


def _text_from(
    chat_id: int,
    text_value: str,
    *,
    kind: str = "private",
    update_id: int = 1,
    message_id: int = 10,
) -> Update:
    return Update(
        update_id=update_id,
        message=Message(
            message_id=message_id,
            date=NOW,
            chat=Chat(id=chat_id, type=kind),
            from_user=User(id=chat_id, is_bot=False, first_name="Test"),
            text=text_value,
        ),
    )


def _callback_from(
    chat_id: int,
    data: str,
    *,
    message_id: int = 2,
    username: str | None = "fakeuser",
    full_name: str = "Fake User",
    reply_markup: InlineKeyboardMarkup | None = None,
    update_id: int = 20,
) -> Update:
    parts = full_name.split(" ", 1)
    first = parts[0]
    last = parts[1] if len(parts) > 1 else None
    return Update(
        update_id=update_id,
        callback_query=CallbackQuery(
            id=str(update_id),
            from_user=User(
                id=chat_id,
                is_bot=False,
                first_name=first,
                last_name=last,
                username=username,
            ),
            chat_instance="1",
            data=data,
            message=Message(
                message_id=message_id,
                date=NOW,
                chat=Chat(id=chat_id, type="private"),
                text="msg",
                reply_markup=reply_markup,
            ),
        ),
    )


@pytest.fixture(autouse=True)
def public_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "bot_search_hash_key", SecretStr(HASH_KEY))
    monkeypatch.setattr(settings, "bot_search_trial_queries", 10)
    monkeypatch.setattr(settings, "bot_subscriber_ids", (LISTED,))


def _sent_messages(session: OfflineSession) -> list[SendMessage]:
    return [c for c in session.calls if isinstance(c, SendMessage)]


def _edits(session: OfflineSession) -> list[EditMessageText]:
    return [c for c in session.calls if isinstance(c, EditMessageText)]


def _inline_labels(markup: object) -> list[str]:
    if not isinstance(markup, InlineKeyboardMarkup):
        return []
    return [btn.text for row in markup.inline_keyboard for btn in row]


def _reply_labels(markup: object) -> list[str]:
    if not isinstance(markup, ReplyKeyboardMarkup):
        return []
    return [btn.text for row in markup.keyboard for btn in row]


async def test_group_and_unknown_commands_are_ignored(
    database_url: str,
) -> None:
    database = Database(database_url)
    try:
        dp = build_dispatcher(database, ALL, searcher=FakeSearcher())
        session = OfflineSession()
        bot = bot_on(session)
        try:
            for update in (
                command_from(CHAT, text="/start", kind="supergroup"),
                _text_from(CHAT, BTN_SEARCH, kind="supergroup"),
                _text_from(CHAT, BTN_ABOUT, kind="supergroup"),
                _text_from(CHAT, BTN_CANCEL, kind="supergroup"),
                _text_from(CHAT, "plain group text", kind="supergroup"),
                command_from(STRANGER, text="/foo"),
            ):
                outcome = await dp.feed_update(bot, update)
                assert outcome is UNHANDLED
        finally:
            await bot.session.close()
        assert session.calls == []
    finally:
        await database.dispose()


async def test_stranger_start_and_search_mode_and_cancel(
    database_url: str,
) -> None:
    database = Database(database_url)
    searcher = FakeSearcher(_sample_lists())
    try:
        dp = build_dispatcher(
            database, ALL, searcher=searcher, now=lambda: NOW
        )
        session = OfflineSession()
        bot = bot_on(session)
        try:
            await dp.feed_update(bot, command_from(STRANGER, text="/start"))
            first = _sent_messages(session)[0]
            assert "10 поисковых запросов" in first.text
            assert BTN_REQUEST_ACCESS not in first.text
            assert _reply_labels(first.reply_markup) == [BTN_SEARCH, BTN_ABOUT]

            # Plain text outside search mode does not run search or spend.
            await dp.feed_update(bot, _text_from(STRANGER, "Привет"))
            assert searcher.calls == []
            assert "🔍 Поиск" in _sent_messages(session)[-1].text

            # Enter search mode -> swapped reply keyboard + examples + count.
            await dp.feed_update(bot, _text_from(STRANGER, BTN_SEARCH))
            prompt = _sent_messages(session)[-1]
            assert "Осталось запросов: 10 из 10" in prompt.text
            assert isinstance(prompt.reply_markup, ReplyKeyboardMarkup)
            assert _reply_labels(prompt.reply_markup) == [BTN_CANCEL]
            assert (
                prompt.reply_markup.input_field_placeholder
                == "Тема или вопрос"
            )

            # Cancel exits mode and restores default keyboard.
            await dp.feed_update(bot, _text_from(STRANGER, BTN_CANCEL))
            cancelled = _sent_messages(session)[-1]
            assert "отменён" in cancelled.text
            assert _reply_labels(cancelled.reply_markup) == [
                BTN_SEARCH,
                BTN_ABOUT,
            ]
            assert searcher.calls == []
        finally:
            await bot.session.close()

        async with database.session() as db_session:
            assert (
                await db_session.execute(select(BotSubscriber))
            ).all() == []
            assert (
                await db_session.execute(select(BotSearchTrial))
            ).all() == []
    finally:
        await database.dispose()


async def test_query_validation_search_spend_and_no_query_in_db(
    database_url: str,
) -> None:
    database = Database(database_url)
    searcher = FakeSearcher(_sample_lists(post_count=7, video_count=7))
    try:
        dp = build_dispatcher(
            database, ALL, searcher=searcher, now=lambda: NOW
        )
        session = OfflineSession()
        bot = bot_on(session)
        try:
            await dp.feed_update(bot, _text_from(STRANGER, BTN_SEARCH))
            # Greeting & one word refused, mode kept, nothing spent.
            await dp.feed_update(bot, _text_from(STRANGER, "привет"))
            assert "хотя бы два слова" in _sent_messages(session)[-1].text
            assert "не списался" in _sent_messages(session)[-1].text
            assert searcher.calls == []

            await dp.feed_update(bot, _text_from(STRANGER, "Docker"))
            assert "хотя бы два слова" in _sent_messages(session)[-1].text
            assert searcher.calls == []

            # Two words runs: one placeholder sent with default keyboard, edited in place.
            sent_before = len(_sent_messages(session))
            await dp.feed_update(bot, _text_from(STRANGER, "Rust вместо C++"))
            sent_after = _sent_messages(session)
            assert len(sent_after) == sent_before + 1
            placeholder = sent_after[-1]
            assert placeholder.text == "🔍 Ищу…"
            assert _reply_labels(placeholder.reply_markup) == [
                BTN_SEARCH,
                BTN_ABOUT,
            ]

            edit = _edits(session)[-1]
            assert "Осталось запросов: 9 из 10" in edit.text
            labels = _inline_labels(edit.reply_markup)
            assert "📄 1/3" in labels
            assert len(searcher.calls) == 1

            # Switching source, lang, period, and page edits in place; zero extra searches or spends.
            for data in (
                "q:s:yt",
                "q:s:all",
                "q:l:ru",
                "q:l:all",
                "q:p:7",
                "q:p:all",
                "q:n:2",
            ):
                await dp.feed_update(
                    bot, _callback_from(STRANGER, data, message_id=2)
                )
            assert len(searcher.calls) == 1
            assert "Осталось запросов: 9 из 10" in _edits(session)[-1].text
            assert "📄 2/3" in _inline_labels(_edits(session)[-1].reply_markup)
        finally:
            await bot.session.close()

        # Verify query text never reached the database, while count is 1.
        async with database.session() as db_session:
            row = (
                await db_session.execute(select(BotSearchTrial))
            ).scalar_one()
            assert row.used == 1
            assert row.account == trial_key(STRANGER, secret=HASH_KEY)
            assert "Rust" not in str(row.account)
            rows = (
                await db_session.execute(
                    text("SELECT account, used::text FROM bot_search_trials")
                )
            ).all()
            assert "Rust" not in repr(rows)
    finally:
        await database.dispose()


async def test_empty_error_busy_and_deleted_placeholder(
    database_url: str,
) -> None:
    database = Database(database_url)
    try:
        # Empty result spends nothing and keeps filter rows.
        dp = build_dispatcher(
            database,
            ALL,
            searcher=FakeSearcher(_empty_lists()),
            now=lambda: NOW,
        )
        session = OfflineSession()
        bot = bot_on(session)
        try:
            await dp.feed_update(bot, _text_from(STRANGER, BTN_SEARCH))
            await dp.feed_update(bot, _text_from(STRANGER, "пустая тема"))
            assert "не нашлось" in _edits(session)[-1].text
            assert "не списался" in _edits(session)[-1].text
            assert "✅ Всё" in _inline_labels(_edits(session)[-1].reply_markup)
            assert not any(
                lbl.startswith("📄 ")
                for lbl in _inline_labels(_edits(session)[-1].reply_markup)
            )
        finally:
            await bot.session.close()

        # Technical error spends nothing.
        dp_err = build_dispatcher(
            database,
            ALL,
            searcher=FakeSearcher(error=RuntimeError("boom")),
            now=lambda: NOW,
        )
        session_err = OfflineSession()
        bot_err = bot_on(session_err)
        try:
            await dp_err.feed_update(bot_err, _text_from(STRANGER, BTN_SEARCH))
            await dp_err.feed_update(
                bot_err, _text_from(STRANGER, "ошибка поиска")
            )
            assert (
                "Не получилось выполнить поиск" in _edits(session_err)[-1].text
            )
        finally:
            await bot_err.session.close()

        # Busy spends nothing.
        dp_busy = build_dispatcher(
            database, ALL, searcher=FakeSearcher(error=Busy()), now=lambda: NOW
        )
        session_busy = OfflineSession()
        bot_busy = bot_on(session_busy)
        try:
            await dp_busy.feed_update(
                bot_busy, _text_from(STRANGER, BTN_SEARCH)
            )
            await dp_busy.feed_update(
                bot_busy, _text_from(STRANGER, "очередь занята")
            )
            assert "Поиск сейчас занят" in _edits(session_busy)[-1].text
        finally:
            await bot_busy.session.close()

        async with database.session() as db_session:
            assert (
                await db_session.execute(select(BotSearchTrial))
            ).all() == []

        # Deleted placeholder falls back to sending results anew.
        dp_del = build_dispatcher(
            database,
            ALL,
            searcher=FakeSearcher(_sample_lists(post_count=2, video_count=2)),
            now=lambda: NOW,
        )
        del_session = DeletingEditSession()
        bot_del = bot_on(del_session)
        try:
            await dp_del.feed_update(bot_del, _text_from(STRANGER, BTN_SEARCH))
            await dp_del.feed_update(
                bot_del, _text_from(STRANGER, "новая тема")
            )
            assert (
                "Осталось запросов: 9 из 10"
                in _sent_messages(del_session)[-1].text
            )
            # Four results hide pagination.
            assert not any(
                lbl.startswith("📄 ")
                for lbl in _inline_labels(
                    _sent_messages(del_session)[-1].reply_markup
                )
            )
        finally:
            await bot_del.session.close()
    finally:
        await database.dispose()


async def test_restart_makes_previous_results_stale(database_url: str) -> None:
    database = Database(database_url)
    searcher = FakeSearcher(_sample_lists())
    try:
        dp1 = build_dispatcher(
            database, ALL, searcher=searcher, now=lambda: NOW
        )
        s1 = OfflineSession()
        b1 = bot_on(s1)
        try:
            await dp1.feed_update(b1, _text_from(STRANGER, BTN_SEARCH))
            await dp1.feed_update(b1, _text_from(STRANGER, "тема перезапуска"))
        finally:
            await b1.session.close()

        # New dispatcher simulates a restart.
        dp2 = build_dispatcher(
            database, ALL, searcher=searcher, now=lambda: NOW
        )
        s2 = OfflineSession()
        b2 = bot_on(s2)
        try:
            await dp2.feed_update(
                b2, _callback_from(STRANGER, "q:s:yt", message_id=2)
            )
            assert "устарели" in _sent_messages(s2)[-1].text
        finally:
            await b2.session.close()

        async with database.session() as db_session:
            row = (
                await db_session.execute(select(BotSearchTrial))
            ).scalar_one()
            assert row.used == 1
    finally:
        await database.dispose()


async def test_quota_exhausted_listed_unstarted_and_removed_from_list(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = Database(database_url)
    searcher = FakeSearcher(_sample_lists(post_count=2, video_count=0))
    listed_account = trial_key(LISTED, secret=HASH_KEY)
    try:
        # Seed 7 spent queries and an active unstarted subscription for LISTED.
        from itgraph.db.bot_subscriptions import (
            grant_subscription,
            revoke_subscription,
        )

        async with database.session() as db_session:
            await grant_subscription(db_session, chat_id=LISTED, at=NOW)
            for _ in range(7):
                await spend(db_session, listed_account, limit=10, at=NOW)

        dp = build_dispatcher(
            database, ALL, searcher=searcher, now=lambda: NOW
        )
        s = OfflineSession()
        b = bot_on(s)
        try:
            await dp.feed_update(b, _text_from(LISTED, BTN_ABOUT))
            assert STATUS_LISTED_UNSTARTED in _sent_messages(s)[-1].text
            assert BTN_REQUEST_ACCESS not in _inline_labels(
                _sent_messages(s)[-1].reply_markup
            )

            # Listed unstarted chat searches with no counter and no write.
            await dp.feed_update(b, _text_from(LISTED, BTN_SEARCH))
            await dp.feed_update(b, _text_from(LISTED, "тема подписчика"))
            assert "Осталось запросов" not in _edits(s)[-1].text

            # Still 7 spent.
            async with database.session() as db_session:
                row = (
                    await db_session.execute(select(BotSearchTrial))
                ).scalar_one()
                assert row.used == 7

            # Now revoke LISTED: 3 left, 4th refused at 0/10.
            async with database.session() as db_session:
                await revoke_subscription(db_session, chat_id=LISTED, at=NOW)
            for i in range(3):
                await dp.feed_update(
                    b, _text_from(LISTED, BTN_SEARCH, update_id=100 + i)
                )
                await dp.feed_update(
                    b, _text_from(LISTED, "остаток квоты", update_id=200 + i)
                )
            assert "Осталось запросов: 0 из 10" in _edits(s)[-1].text
            assert BTN_REQUEST_ACCESS in _inline_labels(
                _edits(s)[-1].reply_markup
            )

            await dp.feed_update(
                b, _text_from(LISTED, BTN_SEARCH, update_id=300)
            )
            refused = _sent_messages(s)[-1]
            assert "закончились" in refused.text
            assert BTN_REQUEST_ACCESS in _inline_labels(refused.reply_markup)
        finally:
            await b.session.close()
    finally:
        await database.dispose()


async def test_about_for_non_subscriber_and_subscriber(
    database_url: str,
) -> None:
    database = Database(database_url)
    try:
        from itgraph.db.bot_subscriptions import grant_subscription

        async with database.session() as db_session:
            await grant_subscription(db_session, chat_id=LISTED, at=NOW)
            for _ in range(4):
                await spend(
                    db_session,
                    trial_key(STRANGER, secret=HASH_KEY),
                    limit=10,
                    at=NOW,
                )
        dp = build_dispatcher(
            database, ALL, searcher=FakeSearcher(), now=lambda: NOW
        )
        s = OfflineSession()
        b = bot_on(s)
        try:
            await dp.feed_update(b, _text_from(STRANGER, BTN_ABOUT))
            about = _sent_messages(s)[-1]
            assert status_non_subscriber(6, 10) in about.text
            assert TERMS_URL in about.text
            assert PRIVACY_URL in about.text
            assert BTN_REQUEST_ACCESS in _inline_labels(about.reply_markup)
            assert not isinstance(about.reply_markup, ReplyKeyboardMarkup)

            await dp.feed_update(b, command_from(LISTED, text="/start"))
            await dp.feed_update(b, _text_from(LISTED, BTN_ABOUT))
            sub_about = _sent_messages(s)[-1]
            assert STATUS_SUBSCRIBER in sub_about.text
            assert TERMS_URL in sub_about.text
            assert PRIVACY_URL in sub_about.text
            assert BTN_REQUEST_ACCESS not in _inline_labels(
                sub_about.reply_markup
            )
        finally:
            await b.session.close()
    finally:
        await database.dispose()


async def test_a_subscriber_turns_the_topics_off_and_on_from_the_keyboard(
    database_url: str,
) -> None:
    database = Database(database_url)
    try:
        from itgraph.db.bot_subscriptions import (
            get_subscriber,
            grant_subscription,
            set_duration,
        )

        async with database.session() as db_session:
            await grant_subscription(db_session, chat_id=LISTED, at=NOW)
            # Dated, so a second `/start` can be seen to keep its term.
            await set_duration(db_session, chat_id=LISTED, days=7, now=NOW)
            granted = await get_subscriber(db_session, LISTED)
        assert granted is not None and granted.expires_at is not None
        dp = build_dispatcher(
            database, ALL, searcher=FakeSearcher(), now=lambda: NOW
        )
        s = OfflineSession()
        b = bot_on(s)
        search_row = [BTN_SEARCH, BTN_MCP]
        try:
            await dp.feed_update(b, command_from(LISTED, text="/start"))
            started = _sent_messages(s)[-1]
            assert started.text == START_SUBSCRIBER
            assert _reply_labels(started.reply_markup) == [
                *search_row,
                BTN_TOPICS_ON,
                BTN_ABOUT,
            ]

            # Started twice: the same answer, the same term.
            await dp.feed_update(b, command_from(LISTED, text="/start"))
            assert _sent_messages(s)[-1].text == START_SUBSCRIBER
            async with database.session() as db_session:
                twice = await get_subscriber(db_session, LISTED)
            assert twice.expires_at == granted.expires_at
            assert twice.revoked_at is None

            # The label shown while on turns them off; the block column stays empty.
            await dp.feed_update(b, _text_from(LISTED, BTN_TOPICS_ON))
            off = _sent_messages(s)[-1]
            assert off.text == TOPICS_TURNED_OFF
            assert _reply_labels(off.reply_markup) == [
                *search_row,
                BTN_TOPICS_OFF,
                BTN_ABOUT,
            ]
            async with database.session() as db_session:
                view = await get_subscriber(db_session, LISTED)
            assert view.hot_topics_off_at == NOW
            assert view.stopped_at is None

            # A start while off says so, and leaves them off.
            await dp.feed_update(b, command_from(LISTED, text="/start"))
            again = _sent_messages(s)[-1]
            assert again.text == START_SUBSCRIBER_TOPICS_OFF
            assert _reply_labels(again.reply_markup) == [
                *search_row,
                BTN_TOPICS_OFF,
                BTN_ABOUT,
            ]

            # About reads the same state.
            await dp.feed_update(b, _text_from(LISTED, BTN_ABOUT))
            assert STATUS_SUBSCRIBER_TOPICS_OFF in _sent_messages(s)[-1].text

            # The other label turns them on.
            await dp.feed_update(b, _text_from(LISTED, BTN_TOPICS_OFF))
            on = _sent_messages(s)[-1]
            assert on.text == TOPICS_TURNED_ON
            assert _reply_labels(on.reply_markup) == [
                *search_row,
                BTN_TOPICS_ON,
                BTN_ABOUT,
            ]
            async with database.session() as db_session:
                view = await get_subscriber(db_session, LISTED)
            assert view.hot_topics_off_at is None
        finally:
            await b.session.close()
    finally:
        await database.dispose()


async def test_an_unstarted_subscriber_turns_the_topics_off_and_a_start_keeps_them_off(
    database_url: str,
) -> None:
    database = Database(database_url)
    try:
        from itgraph.db.bot_subscriptions import (
            get_subscriber,
            grant_subscription,
        )

        async with database.session() as db_session:
            await grant_subscription(db_session, chat_id=LISTED, at=NOW)
        dp = build_dispatcher(
            database, ALL, searcher=FakeSearcher(), now=lambda: NOW
        )
        s = OfflineSession()
        b = bot_on(s)
        try:
            await dp.feed_update(b, _text_from(LISTED, BTN_TOPICS_ON))
            assert _sent_messages(s)[-1].text == TOPICS_TURNED_OFF
            async with database.session() as db_session:
                view = await get_subscriber(db_session, LISTED)
            assert view.started_at is None
            assert view.hot_topics_off_at == NOW

            # The keyboard reaches an unstarted subscriber too (after a cancelled
            # search, say): the start then sets `started_at` and keeps the topics off.
            await dp.feed_update(b, command_from(LISTED, text="/start"))
            started = _sent_messages(s)[-1]
            assert started.text == START_SUBSCRIBER_TOPICS_OFF
            assert _reply_labels(started.reply_markup) == [
                BTN_SEARCH,
                BTN_MCP,
                BTN_TOPICS_OFF,
                BTN_ABOUT,
            ]
            async with database.session() as db_session:
                view = await get_subscriber(db_session, LISTED)
            assert view.started_at == NOW
            assert view.hot_topics_off_at == NOW
        finally:
            await b.session.close()
    finally:
        await database.dispose()


@pytest.mark.parametrize("ended", ["revoked", "expired"])
async def test_a_toggle_label_from_a_non_subscriber_changes_nothing(
    database_url: str, ended: str
) -> None:
    database = Database(database_url)
    searcher = FakeSearcher(_sample_lists())
    former = 777000222
    try:
        from itgraph.db.bot_subscriptions import (
            get_subscriber,
            grant_subscription,
            revoke_subscription,
            subscriber_key,
        )
        from itgraph.db.yt_radar import start_subscriber

        async with database.session() as db_session:
            if ended == "revoked":
                await grant_subscription(db_session, chat_id=former, at=NOW)
                await start_subscriber(
                    db_session, subscriber=subscriber_key(former), at=NOW
                )
                await revoke_subscription(db_session, chat_id=former, at=NOW)
            else:
                await grant_subscription(
                    db_session,
                    chat_id=former,
                    days=1,
                    at=NOW - timedelta(days=3),
                )
        dp = build_dispatcher(
            database, ALL, searcher=searcher, now=lambda: NOW
        )
        s = OfflineSession()
        b = bot_on(s)
        try:
            # A stranger, inside search mode: the label is not a query, the mode
            # ends with the keyboard that answers, and nothing is written or spent.
            await dp.feed_update(b, _text_from(STRANGER, BTN_SEARCH))
            await dp.feed_update(b, _text_from(STRANGER, BTN_TOPICS_ON))
            answered = _sent_messages(s)[-1]
            assert answered.text == PLAIN_TEXT_OUTSIDE_MODE
            assert _reply_labels(answered.reply_markup) == [
                BTN_SEARCH,
                BTN_ABOUT,
            ]
            await dp.feed_update(b, _text_from(STRANGER, BTN_TOPICS_OFF))
            assert _sent_messages(s)[-1].text == PLAIN_TEXT_OUTSIDE_MODE
            assert searcher.calls == []
            async with database.session() as db_session:
                assert (await get_subscriber(db_session, STRANGER)) is None
                assert (
                    await db_session.execute(select(BotSearchTrial))
                ).all() == []

            # A subscriber whose subscription ended, whose client still shows the
            # keyboard they were given: the stale button is replaced, the row untouched.
            for label in (BTN_TOPICS_ON, BTN_TOPICS_OFF):
                await dp.feed_update(b, _text_from(former, label))
                answered = _sent_messages(s)[-1]
                assert answered.text == PLAIN_TEXT_OUTSIDE_MODE
                assert _reply_labels(answered.reply_markup) == [
                    BTN_SEARCH,
                    BTN_ABOUT,
                ]
            async with database.session() as db_session:
                view = await get_subscriber(db_session, former)
            assert view.hot_topics_off_at is None
            assert (view.revoked_at is not None) == (ended == "revoked")
            assert (view.expires_at is not None) == (ended == "expired")
            assert searcher.calls == []
        finally:
            await b.session.close()
    finally:
        await database.dispose()


async def test_request_early_access_with_and_without_username_and_repeat(
    database_url: str,
) -> None:
    database = Database(database_url)
    sender = RecordingSender()
    apps = Applications(
        database,
        sender,
        ALL[0],
        sleep=lambda _d: _noop(),
        clock=lambda: 0.0,
        now=lambda: NOW,
    )
    try:
        dp = build_dispatcher(
            database,
            ALL,
            searcher=FakeSearcher(),
            applications=apps,
            now=lambda: NOW,
        )
        s = OfflineSession()
        b = bot_on(s)
        try:
            about_markup = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="📄 Условия", url=TERMS_URL)],
                    [
                        InlineKeyboardButton(
                            text=BTN_REQUEST_ACCESS,
                            callback_data=REQUEST_ACCESS_DATA,
                        )
                    ],
                ]
            )
            await dp.feed_update(
                b,
                _callback_from(
                    STRANGER,
                    REQUEST_ACCESS_DATA,
                    username="alice_it",
                    full_name="Alice <Dev>",
                    reply_markup=about_markup,
                ),
            )
            assert apps.qsize() == 1
            # Process delivery -> operator topic gets mention, @username, id, button.
            app = apps._queue.get_nowait()
            assert await apps.process_one(app) is True
            op_text, op_dest, op_kb = sender.sent[0]
            assert op_dest == ALL[0]
            assert f"tg://user?id={STRANGER}" in op_text
            assert "Alice &lt;Dev&gt;" in op_text
            assert "@alice_it" in op_text
            assert str(STRANGER) in op_text
            assert op_kb == ((("✅ Выдать доступ", f"ea:{STRANGER}"),),)
            # Confirmation sent to applicant.
            assert sender.sent[1][0] == APPLICATION_SENT

            # Repeat press does not enqueue again.
            await dp.feed_update(
                b, _callback_from(STRANGER, REQUEST_ACCESS_DATA, update_id=21)
            )
            assert apps.qsize() == 0
            assert _sent_messages(s)[-1].text == APPLICATION_ALREADY_SENT

            # User without username succeeds the same way.
            other = STRANGER + 1
            await dp.feed_update(
                b,
                _callback_from(
                    other,
                    REQUEST_ACCESS_DATA,
                    username=None,
                    full_name="No Handle",
                    update_id=22,
                ),
            )
            app2 = apps._queue.get_nowait()
            assert await apps.process_one(app2) is True
            assert "(без @username)" in sender.sent[2][0]
            assert str(other) in sender.sent[2][0]
        finally:
            await b.session.close()
    finally:
        await database.dispose()


async def _noop() -> None:
    return None
