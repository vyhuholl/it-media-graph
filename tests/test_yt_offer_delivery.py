"""Delivering YouTube's rising offers to the admin DM (`youtube-rising-review`).

Checks rendering, rank order, quiet hours, independence from alert caps,
retry on refusal, and closing offers already reviewed elsewhere.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from yt_alert_seed import seed_alert, seed_channel

from itgraph.bot.app import BotStats, Sender, deliver_once
from itgraph.bot.destinations import Destination
from itgraph.bot.tg_review import Keyboard
from itgraph.config import settings
from itgraph.db.models import (
    ChannelStatus,
    YtChannelKind,
    YtLang,
    YtRisingOffer,
    YtRisingOfferDay,
)
from itgraph.db.session import Database
from itgraph.db.yt_channels import Review, mark_channel

NOW = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)
DAY = NOW.date()
CHAT = -1001
ADMIN = 700099
TOPIC_EN = 11
TOPIC_RU = 12
LINKED_RU = "UCfakeRisingLinks0000001"
LINKED_NEW = "UCfakeRisingLinks0000002"


class CardRecorder(Sender):
    """Records each card sent to the admin DM; raises when ``fail`` is set."""

    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[
            tuple[str, Destination, str | None, Keyboard | None]
        ] = []
        self.alerts: list[Destination] = []
        self.fail = fail
        self.calls = 0

    async def send(
        self,
        text: str,
        *,
        destination: Destination,
        preview: bool = True,
        preview_url: str | None = None,
        keyboard: Keyboard | None = None,
    ) -> None:
        self.calls += 1
        if self.fail:
            raise RuntimeError("admin DM unreachable")
        if destination.chat_id == CHAT:
            self.alerts.append(destination)
            return
        assert destination.chat_id == ADMIN
        assert destination.topic_id is None
        self.sent.append((text, destination, preview_url, keyboard))


@pytest.fixture(autouse=True)
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """The chat, both YouTube topics, and admin DM; quiet hours off."""
    monkeypatch.setattr(settings, "alert_chat_id", CHAT)
    monkeypatch.setattr(settings, "bot_admin_id", ADMIN)
    monkeypatch.setattr(settings, "telegram_alert_topic", None)
    monkeypatch.setattr(settings, "youtube_alert_topic_en", TOPIC_EN)
    monkeypatch.setattr(settings, "youtube_alert_topic_ru", TOPIC_RU)
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 0)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 0)
    monkeypatch.setattr(settings, "alert_digest_hour", 23)
    monkeypatch.setattr(settings, "watch_timezone", "UTC")
    monkeypatch.setattr(settings, "youtube_alert_quiet_from_hour", 0)
    monkeypatch.setattr(settings, "youtube_alert_quiet_to_hour", 0)
    monkeypatch.setattr(settings, "youtube_alert_digest_hour", 23)
    monkeypatch.setattr(settings, "youtube_alert_timezone", "UTC")


async def arrange(database: Database) -> None:
    async with database.session() as session:
        session.add(YtRisingOfferDay(day=DAY, computed_at=NOW, size_links=3))
        await session.commit()


async def an_offer(
    database: Database,
    channel: str,
    *,
    topic: str,
    payload: dict | None = None,
    families: int | None = None,
    families_before: int | None = None,
) -> None:
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO yt_channels (channel_id, discovered_via) "
                "VALUES (:id, 'telegram')"
            ),
            {"id": channel},
        )
        if payload is not None:
            await session.execute(
                text(
                    "INSERT INTO yt_raw_channels "
                    "(channel_id, payload, fetched_at) "
                    "VALUES (:id, CAST(:payload AS jsonb), :now)"
                ),
                {"id": channel, "payload": json.dumps(payload), "now": NOW},
            )
        session.add(
            YtRisingOffer(
                day=DAY,
                channel_id=channel,
                families=families,
                families_before=families_before,
                first_in_window=NOW - timedelta(days=2),
                discovered_via="telegram",
                topic=topic,
                offered_at=NOW,
            )
        )
        await session.commit()


def payload_of(
    title: str | None,
    *,
    handle: str | None = None,
    language: str | None = None,
) -> dict:
    snippet: dict = {"title": title}
    if handle:
        snippet["customUrl"] = f"@{handle}"
    if language:
        snippet["defaultLanguage"] = language
    return json.loads(json.dumps({"snippet": snippet}))


async def deliver(
    database: Database, sender: Sender, *, now: datetime = NOW
) -> BotStats:
    stats = BotStats()
    await deliver_once(database, sender, stats, now=now)
    return stats


async def state_of(database: Database, channel: str) -> tuple[bool, int]:
    async with database.session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT delivered_at IS NOT NULL, attempts "
                    "FROM yt_rising_offers WHERE channel_id = :id"
                ),
                {"id": channel},
            )
        ).one()
    return (row[0], row[1])


async def offer_ids(database: Database) -> list[int]:
    async with database.session() as session:
        return list(
            await session.scalars(
                text("SELECT id FROM yt_rising_offers ORDER BY channel_id")
            )
        )


def topic_of(sender: CardRecorder) -> list[int | None]:
    return [destination.topic_id for _, destination, _, _ in sender.sent]


async def test_a_russian_offer_goes_to_the_admin_dm(
    database: Database,
) -> None:
    await arrange(database)
    await an_offer(
        database,
        LINKED_RU,
        topic="ru",
        payload=payload_of(
            "Fake <Rising> & Co", handle="fake_handle", language="ru"
        ),
        families=3,
        families_before=1,
    )
    sender = CardRecorder()

    await deliver(database, sender)

    assert topic_of(sender) == [None]
    card, _, preview_url, _ = sender.sent[0]
    assert "Fake &lt;Rising&gt; &amp; Co" in card
    assert "3 семьи за 14 дней, 1 раньше" in card
    assert "Язык" not in card
    assert preview_url == "https://www.youtube.com/@fake_handle"


async def test_a_payload_less_link_offer_goes_to_the_admin_dm(
    database: Database,
) -> None:
    await arrange(database)
    await an_offer(
        database,
        LINKED_NEW,
        topic="en",
        families=2,
        families_before=0,
    )
    sender = CardRecorder()

    await deliver(database, sender)

    assert topic_of(sender) == [None]
    card, _, preview_url, _ = sender.sent[0]
    assert "раньше ни одной" in card
    assert "Язык: не определён" in card
    assert LINKED_NEW in card
    assert preview_url == f"https://www.youtube.com/channel/{LINKED_NEW}"
    for _, _, _, keyboard in sender.sent:
        assert keyboard is not None
        assert [label for row in keyboard for label, _ in row] == [
            "🌱 В сиды",
            "🤔 Может быть",
            "🚫 Отклонить",
        ]


async def test_nothing_in_quiet_hours(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "watch_timezone", "Europe/Moscow")
    await arrange(database)
    await an_offer(database, LINKED_NEW, topic="en", families=2)
    sender = CardRecorder()

    stats = await deliver(
        database, sender, now=datetime(2026, 11, 19, 3, 0, tzinfo=UTC)
    )

    assert stats.offers == 0
    assert sender.sent == []


async def test_the_cards_spend_nothing_of_the_topic_s_cap(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "youtube_alert_daily_cap", 1)
    await arrange(database)
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        for video in (1, 2):
            await seed_alert(session, channel_id=channel, video=video, now=NOW)
    await an_offer(database, LINKED_NEW, topic="en", families=2)
    sender = CardRecorder()

    stats = await deliver(database, sender)

    assert stats.sent == 1
    assert stats.offers == 1
    assert [d.topic_id for d in sender.alerts] == [TOPIC_EN]
    assert [d.chat_id for _, d, _, _ in sender.sent] == [ADMIN]
    async with database.session() as session:
        held = await session.scalar(
            text("SELECT count(*) FROM yt_alerts WHERE held_at IS NOT NULL")
        )
    assert held == 1


async def test_a_refused_admin_dm_fails_and_reaches_nowhere_else(
    database: Database,
) -> None:
    await arrange(database)
    await an_offer(database, LINKED_NEW, topic="en", families=2)
    await an_offer(
        database,
        LINKED_RU,
        topic="ru",
        payload=payload_of("Fake Rising RU", language="ru"),
        families=2,
    )
    sender = CardRecorder(fail=True)

    stats = await deliver(database, sender)

    assert stats.offers == 0
    assert sender.sent == []
    assert await state_of(database, LINKED_NEW) == (False, 1)
    assert await state_of(database, LINKED_RU) == (False, 1)


async def test_a_failed_card_is_tried_again_and_the_sent_are_not(
    database: Database,
) -> None:
    await arrange(database)
    await an_offer(
        database,
        LINKED_RU,
        topic="ru",
        payload=payload_of("Fake Rising RU", language="ru"),
        families=2,
    )
    refusing = CardRecorder(fail=True)

    await deliver(database, refusing)

    assert await state_of(database, LINKED_RU) == (False, 1)

    again = CardRecorder()
    await deliver(database, again)

    assert topic_of(again) == [None]
    assert await state_of(database, LINKED_RU) == (True, 1)


async def test_an_offer_reviewed_elsewhere_is_closed_unsent(
    database: Database,
) -> None:
    await arrange(database)
    await an_offer(database, LINKED_NEW, topic="en", families=2)
    async with database.session() as session:
        await mark_channel(
            session,
            LINKED_NEW,
            Review(
                status=ChannelStatus.SEED,
                kind=YtChannelKind.MEDIA,
                lang=YtLang.EN,
            ),
        )
    sender = CardRecorder()

    stats = await deliver(database, sender)

    assert stats.offers == 0
    assert sender.sent == []
    assert await state_of(database, LINKED_NEW) == (True, 0)


async def test_a_missing_admin_id_leaves_offers_waiting(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "bot_admin_id", None)
    await arrange(database)
    await an_offer(database, LINKED_NEW, topic="en", families=2)
    sender = CardRecorder()

    stats = await deliver(database, sender)

    assert stats.offers == 0
    assert sender.sent == []
    assert await state_of(database, LINKED_NEW) == (False, 0)
