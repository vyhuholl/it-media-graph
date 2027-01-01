"""The bot's aiogram binding for subscribers: who is admitted, and /start.

Driven through a real dispatcher with an offline bot, as `test_bot_handlers`
does, and reusing its harness: what matters is the outcome for a chat, not
that a filter was written.
"""

from datetime import UTC, datetime

import numpy as np
from aiogram.dispatcher.event.bases import UNHANDLED
from embedfakes import vector
from sqlalchemy import text
from test_alert_buttons_db import alerted_video
from test_bot_handlers import (
    ALL,
    OfflineSession,
    bot_on,
    command_from,
    feed,
    press_from,
)

from itgraph.bot.handlers import build_dispatcher
from itgraph.config import settings
from itgraph.db.models import (
    YtAlertRoute,
    YtLang,
    YtRawSubtitle,
    YtSubtitleKind,
    YtSubtitleLang,
    YtVideoEmbedding,
    YtVideoSummary,
)
from itgraph.db.session import Database
from itgraph.embed.model import MODEL_KEY
from itgraph.embed.rank import EVERY, Lists
from itgraph.embed.search import YOUTUBE, Hit
from itgraph.yt.radar import SUMMARY_WEIGHT

CHAT = 4242
SUBSCRIBER = 777000111
STRANGER = 9999


async def subscribers(database_url: str) -> list[str]:
    database = Database(database_url)
    try:
        async with database.session() as session:
            rows = await session.execute(
                text("SELECT subscriber FROM bot_subscribers")
            )
            return list(rows.scalars())
    finally:
        await database.dispose()


async def _grant(
    database_url: str, chat_id: int, *, started: bool = False
) -> None:
    from itgraph.db.bot_subscriptions import grant_subscription, subscriber_key
    from itgraph.db.yt_radar import start_subscriber

    database = Database(database_url)
    try:
        async with database.session() as session:
            await grant_subscription(
                session,
                chat_id=chat_id,
                at=datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
            )
            if started:
                await start_subscriber(
                    session,
                    subscriber=subscriber_key(chat_id),
                    at=datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
                )
    finally:
        await database.dispose()


async def test_a_listed_start_is_answered_and_recorded(
    database_url: str, monkeypatch
) -> None:
    await _grant(database_url, SUBSCRIBER)

    _, session = await feed(
        database_url, command_from(SUBSCRIBER, text="/start")
    )

    assert len(session.sent) == 1
    assert "Готово" in session.sent[0]
    assert len(await subscribers(database_url)) == 1


async def test_a_stranger_s_start_onboards_without_subscribing(
    database_url: str, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "bot_subscriber_ids", (SUBSCRIBER,))

    outcome, session = await feed(
        database_url, command_from(STRANGER, text="/start")
    )

    assert outcome is not UNHANDLED
    assert len(session.sent) == 1
    assert "10 поисковых запросов" in session.sent[0]
    assert "Хочу подписку" not in session.sent[0]
    assert await subscribers(database_url) == []


async def test_a_stranger_s_press_does_nothing(
    database_url: str, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "bot_subscriber_ids", (SUBSCRIBER,))

    outcome, session = await feed(
        database_url, press_from(STRANGER, data="yt:1")
    )

    assert outcome is UNHANDLED
    assert session.calls == []


async def test_a_start_in_the_alert_chat_starts_nothing(
    database_url: str, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "bot_subscriber_ids", (SUBSCRIBER,))

    _, session = await feed(
        database_url,
        command_from(CHAT, text="/start", kind="supergroup"),
    )

    assert session.sent == []
    assert await subscribers(database_url) == []


async def test_a_press_in_a_listed_chat_is_answered_there(
    database_url: str, monkeypatch
) -> None:
    await _grant(database_url, SUBSCRIBER, started=True)
    alert = await alerted_video(
        Database(database_url), 1, lang=YtLang.EN, route=YtAlertRoute.EN
    )

    _, session = await feed(
        database_url,
        press_from(
            SUBSCRIBER,
            data=f"yt:{alert}",
            user_id=SUBSCRIBER,
            chat_type="private",
        ),
    )

    sent = [
        method
        for method in session.calls
        if type(method).__name__ == "SendMessage"
    ]
    assert sent
    assert sent[0].chat_id == SUBSCRIBER
    assert "a fake comment" in sent[0].text


class _VectorCaptureSearcher:
    def __init__(self, hits: tuple[Hit, ...] = ()) -> None:
        self.vectors: list[tuple[str, np.ndarray]] = []
        self.lists = Lists(
            posts={key: () for key in EVERY},
            videos={key: hits for key in EVERY},
        )

    async def search(
        self, query: str, *, top: int = 20, now: datetime | None = None
    ) -> Lists:
        return self.lists

    async def similar(
        self,
        vec: np.ndarray,
        *,
        without: str,
        top: int = 5,
        now: datetime | None = None,
    ) -> Lists:
        self.vectors.append((without, vec))
        return self.lists


async def test_similar_button_blends_summary_and_title_and_handles_missing(
    database_url: str, monkeypatch
) -> None:
    await _grant(database_url, SUBSCRIBER, started=True)
    monkeypatch.setattr(settings, "youtube_summaries_model", "fake-summarizer")
    database = Database(database_url)
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    title_vec = vector(1.0, 0.0)
    summary_vec = vector(0.0, 1.0)
    try:
        alert_with = await alerted_video(
            database, 1, lang=YtLang.EN, route=YtAlertRoute.EN
        )
        alert_without = await alerted_video(
            database, 2, lang=YtLang.EN, route=YtAlertRoute.EN
        )
        async with database.session() as db_session:
            vid_with = await db_session.scalar(
                text("SELECT video_id FROM yt_alerts WHERE id = :id"),
                {"id": alert_with},
            )
            vid_without = await db_session.scalar(
                text("SELECT video_id FROM yt_alerts WHERE id = :id"),
                {"id": alert_without},
            )
            db_session.add_all(
                [
                    YtVideoEmbedding(
                        video_id=vid_with,
                        model_key=MODEL_KEY,
                        content_hash="a" * 64,
                        vec=title_vec,
                    ),
                    YtVideoEmbedding(
                        video_id=vid_without,
                        model_key=MODEL_KEY,
                        content_hash="b" * 64,
                        vec=title_vec,
                    ),
                    YtRawSubtitle(
                        video_id=vid_with,
                        lang=YtSubtitleLang.EN,
                        language="en",
                        kind=YtSubtitleKind.ASR,
                        lines=[{"start": 0, "duration": 1000, "text": "line"}],
                        fetched_at=now,
                    ),
                ]
            )
            await db_session.flush()
            db_session.add(
                YtVideoSummary(
                    video_id=vid_with,
                    lang=YtSubtitleLang.EN,
                    track_read_at=now,
                    summarizer_key="fake-summarizer",
                    text="Summary text",
                    input_tokens=1,
                    output_tokens=1,
                    summarized_at=now,
                    model_key=MODEL_KEY,
                    vec=summary_vec,
                )
            )

        hits = tuple(
            Hit(
                platform=YOUTUBE,
                channel="Chan",
                date="2026-12-20",
                body_head=f"Similar {i}",
                title=f"Similar {i}",
                excerpt=f"Similar {i}",
                link=f"https://www.youtube.com/watch?v=fakeSim{i:04d}",
                score=0.9 - i * 0.01,
                published_at=now,
            )
            for i in range(5)
        )
        searcher = _VectorCaptureSearcher(hits)
        dp = build_dispatcher(
            database, ALL, searcher=searcher, now=lambda: now
        )
        session = OfflineSession()
        bot = bot_on(session)
        try:
            # With summary: blended at SUMMARY_WEIGHT.
            await dp.feed_update(
                bot,
                press_from(
                    SUBSCRIBER,
                    data=f"sm:{vid_with}",
                    user_id=SUBSCRIBER,
                    chat_type="private",
                ),
            )
            expected = SUMMARY_WEIGHT * np.array(
                [0.0, 1.0, 0, 0, 0, 0, 0, 0], dtype=np.float32
            ) + (1.0 - SUMMARY_WEIGHT) * np.array(
                [1.0, 0.0, 0, 0, 0, 0, 0, 0], dtype=np.float32
            )
            expected /= np.linalg.norm(expected)
            assert searcher.vectors[0][0] == vid_with
            assert np.allclose(searcher.vectors[0][1], expected, atol=1e-3)
            sent = [
                m for m in session.calls if type(m).__name__ == "SendMessage"
            ]
            assert "Similar 0" in sent[-1].text
            assert "Similar 4" in sent[-1].text
            assert sent[-1].reply_markup is None

            # Without summary: title vector alone.
            await dp.feed_update(
                bot,
                press_from(
                    SUBSCRIBER,
                    data=f"sm:{vid_without}",
                    user_id=SUBSCRIBER,
                    chat_type="private",
                ),
            )
            assert searcher.vectors[1][0] == vid_without
            assert np.allclose(
                searcher.vectors[1][1],
                np.array([1.0, 0.0, 0, 0, 0, 0, 0, 0], dtype=np.float32),
                atol=1e-3,
            )

            # Stranger press is UNHANDLED.
            outcome = await dp.feed_update(
                bot,
                press_from(
                    STRANGER,
                    data=f"sm:{vid_with}",
                    user_id=STRANGER,
                    chat_type="private",
                ),
            )
            assert outcome is UNHANDLED
        finally:
            await bot.session.close()

        # Empty similar result gets the short copy.
        empty_dp = build_dispatcher(
            database, ALL, searcher=_VectorCaptureSearcher(()), now=lambda: now
        )
        s_empty = OfflineSession()
        b_empty = bot_on(s_empty)
        try:
            await empty_dp.feed_update(
                b_empty,
                press_from(
                    SUBSCRIBER,
                    data=f"sm:{vid_with}",
                    user_id=SUBSCRIBER,
                    chat_type="private",
                ),
            )
            assert "не нашлось" in s_empty.sent[-1]
        finally:
            await b_empty.session.close()
    finally:
        await database.dispose()
