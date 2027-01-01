"""The radar's delivery loop to subscribers.

A sender that records instead of sending, and a real database. Each copy is
a subscriber's own, so the tests are about one refusal not stopping another,
a sent copy never going twice, and a block stopping the subscription.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from yt_summaries_fakes import RUSSIAN

from itgraph.bot.app import Blocked, BotStats, Edit, Sender
from itgraph.bot.destinations import Destination
from itgraph.bot.radar import RADAR_HEADING, deliver_radar, subscriber_key
from itgraph.bot.tg_review import Keyboard
from itgraph.config import settings
from itgraph.db.models import (
    BotSubscriber,
    YtRawSubtitle,
    YtSubtitleKind,
    YtSubtitleLang,
    YtVideoSummary,
)
from itgraph.db.session import Database
from itgraph.db.yt_radar import (
    start_subscriber,
    turn_hot_topics_off,
    turn_hot_topics_on,
)

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
CHAT_A = 1_000_000_001
CHAT_B = 1_000_000_002
SUMMARY = "An invented summary."


class Recorder(Sender):
    """A sender that remembers, and can refuse the n-th send."""

    def __init__(
        self,
        *,
        refuse: frozenset[int] = frozenset(),
        block: bool = False,
    ) -> None:
        self.messages: list[tuple[str, Destination]] = []
        self.keyboards: list[Keyboard | None] = []
        self.edits: list[tuple[int, Keyboard]] = []
        self.refuse = refuse
        self.block = block
        self.calls = 0

    async def send(
        self,
        text: str,
        *,
        destination: Destination,
        keyboard: Keyboard | None = None,
        **_: object,
    ) -> int:
        self.calls += 1
        if self.block:
            raise Blocked("bot was blocked by the user")
        if self.calls in self.refuse:
            raise RuntimeError("telegram is unreachable")
        self.messages.append((text, destination))
        self.keyboards.append(keyboard)
        return self.calls

    async def edit_keyboard(
        self, destination: Destination, message_id: int, keyboard: Keyboard
    ) -> Edit:
        self.edits.append((message_id, keyboard))
        return Edit.PUT


@pytest.fixture(autouse=True)
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "youtube_radar_quiet_from_hour", 0)
    monkeypatch.setattr(settings, "youtube_radar_quiet_to_hour", 0)


async def seed_video(database: Database, number: int = 101) -> int:
    video = f"fakevid{number:04d}"
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO yt_raw_videos (video_id, payload, fetched_at, "
                "discovered_at, discovered_via) VALUES (:video, "
                "CAST(:payload AS jsonb), :now, :now, 'count')"
            ),
            {
                "video": video,
                "payload": (
                    '{"snippet": {"channelId": "UCfake' + "0" * 18 + '", '
                    '"title": "A Fake Video", "description": "", '
                    '"publishedAt": "2026-12-08T00:00:00Z"}, '
                    '"contentDetails": {"duration": "PT12M30S"}}'
                ),
                "now": NOW,
            },
        )
        await session.execute(
            text(
                "INSERT INTO yt_raw_video_stats (video_id, observed_at, views) "
                "VALUES (:video, :now, 100)"
            ),
            {"video": video, "now": NOW},
        )
        alert = await session.scalar(
            text(
                "INSERT INTO yt_alerts (kind, video_id, scored_at, band, value, "
                "raised_at) VALUES ('views_spike', :video, :now, 1, 4, :now) "
                "RETURNING id"
            ),
            {"video": video, "now": NOW},
        )
        await session.execute(
            text(
                "INSERT INTO yt_radar_candidates (video_id, alert_id, "
                "checked_at, verdict) VALUES (:video, :alert, :now, 'passed')"
            ),
            {"video": video, "alert": alert, "now": NOW},
        )
    return int(alert)


async def start(database: Database, *chat_ids: int) -> None:
    async with database.session() as session:
        session.add_all(
            BotSubscriber(
                subscriber=subscriber_key(chat_id),
                chat_id=chat_id,
                started_at=NOW,
            )
            for chat_id in chat_ids
        )


async def copy(
    database: Database, *, alert_id: int, subscribers: list[int]
) -> None:
    async with database.session() as session:
        for chat_id in subscribers:
            await session.execute(
                text(
                    "INSERT INTO yt_radar_deliveries (video_id, subscriber, "
                    "passed_at) VALUES ((SELECT video_id FROM yt_alerts "
                    "WHERE id = :alert), :subscriber, :now)"
                ),
                {
                    "alert": alert_id,
                    "subscriber": subscriber_key(chat_id),
                    "now": NOW,
                },
            )


async def copies(database: Database) -> list[tuple[str, str, int, str | None]]:
    async with database.session() as session:
        rows = await session.execute(
            text(
                "SELECT subscriber, outcome::text, attempts, message_id "
                "FROM yt_radar_deliveries ORDER BY subscriber, video_id"
            )
        )
        return [
            (
                row[0],
                row[1],
                row[2],
                str(row[3]) if row[3] is not None else None,
            )
            for row in rows
        ]


async def test_two_subscribers_and_one_refusal(database: Database) -> None:
    alert = await seed_video(database)
    await start(database, CHAT_A, CHAT_B)
    await copy(database, alert_id=alert, subscribers=[CHAT_A, CHAT_B])
    stats = BotStats()
    # A's copy is first: it fails, and B's is still sent in the same pass.
    sender = Recorder(refuse=frozenset({1}))

    await deliver_radar(database, sender, stats, now=NOW)

    assert [destination.chat_id for _, destination in sender.messages] == [
        CHAT_B
    ]
    assert stats.radar == 1
    assert (await copies(database))[0][:3] == (subscriber_key(CHAT_A), None, 1)

    again = Recorder()
    await deliver_radar(database, again, stats, now=NOW)
    assert [destination.chat_id for _, destination in again.messages] == [
        CHAT_A
    ]
    # B's went once, and is not sent again.
    assert len(again.messages) == 1


async def test_a_sent_copy_is_not_sent_again(database: Database) -> None:
    alert = await seed_video(database)
    await start(database, CHAT_A)
    await copy(database, alert_id=alert, subscribers=[CHAT_A])
    stats = BotStats()

    await deliver_radar(database, Recorder(), stats, now=NOW)
    second = Recorder()
    await deliver_radar(database, second, stats, now=NOW)

    assert second.messages == []
    assert (await copies(database))[0][1] == "direct"


async def test_a_subscriber_who_started_later_gets_nothing_old(
    database: Database,
) -> None:
    alert = await seed_video(database)
    await start(database, CHAT_A)
    await copy(database, alert_id=alert, subscribers=[CHAT_A])
    await start(database, CHAT_B)
    sender = Recorder()

    await deliver_radar(database, sender, BotStats(), now=NOW)

    assert [destination.chat_id for _, destination in sender.messages] == [
        CHAT_A
    ]


async def test_the_quiet_hours_hold_everything(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "youtube_radar_quiet_from_hour", 0)
    monkeypatch.setattr(settings, "youtube_radar_quiet_to_hour", 23)
    alert = await seed_video(database)
    await start(database, CHAT_A)
    await copy(database, alert_id=alert, subscribers=[CHAT_A])
    sender = Recorder()

    await deliver_radar(database, sender, BotStats(), now=NOW)

    assert sender.messages == []

    # Equal hours switch them off: the same copy goes out.
    monkeypatch.setattr(settings, "youtube_radar_quiet_to_hour", 0)
    await deliver_radar(database, sender, BotStats(), now=NOW)
    assert len(sender.messages) == 1


async def test_three_in_an_hour_are_three_messages(
    database: Database,
) -> None:
    await start(database, CHAT_A)
    for number in (101, 102, 103):
        alert = await seed_video(database, number)
        await copy(database, alert_id=alert, subscribers=[CHAT_A])
    sender = Recorder()

    await deliver_radar(database, sender, BotStats(), now=NOW)

    assert len(sender.messages) == 3
    assert all(text.startswith(RADAR_HEADING) for text, _ in sender.messages)


async def store_summary(
    database: Database, number: int = 101, *, in_russian: str | None = None
) -> None:
    """A track of the video and a summary of it, as the passes leave
    them: the English summary, and the same in Russian beside it where
    ``in_russian`` is given."""
    video = f"fakevid{number:04d}"
    async with database.session() as session:
        session.add(
            YtRawSubtitle(
                video_id=video,
                lang=YtSubtitleLang.EN,
                language="en",
                kind=YtSubtitleKind.ASR,
                lines=[{"start": 0, "duration": 1000, "text": "A line."}],
                fetched_at=NOW,
            )
        )
        session.add(
            YtVideoSummary(
                video_id=video,
                lang=YtSubtitleLang.EN,
                track_read_at=NOW,
                summarizer_key="fake-summarizer",
                text=SUMMARY,
                text_ru=in_russian,
                input_tokens=400,
                output_tokens=60,
                summarized_at=NOW,
            )
        )


async def _the_message(database: Database) -> str:
    """The one message the radar sends the subscriber started for it."""
    await start(database, CHAT_A)
    sender = Recorder()

    await deliver_radar(database, sender, BotStats(), now=NOW)

    ((text, _),) = sender.messages
    return text


async def test_the_message_quotes_the_russian_text(database: Database) -> None:
    """A Russian text stored beside the passed video's summary: it is what
    the subscriber reads, and the English summary is not in the message."""
    alert = await seed_video(database)
    await store_summary(database, in_russian=RUSSIAN)
    await copy(database, alert_id=alert, subscribers=[CHAT_A])

    text = await _the_message(database)

    assert text.startswith(RADAR_HEADING)
    assert f"\n\n📝 <i>{RUSSIAN}</i>\n\n" in text
    assert SUMMARY not in text


async def test_the_message_quotes_the_english_summary_where_no_russian_text_is(
    database: Database,
) -> None:
    """A summary stored alone, as every one was before there were two."""
    alert = await seed_video(database)
    await store_summary(database)
    await copy(database, alert_id=alert, subscribers=[CHAT_A])

    text = await _the_message(database)

    assert f"\n\n📝 <i>{SUMMARY}</i>\n\n" in text


async def test_a_block_stops_the_subscriber_and_a_start_restarts(
    database: Database,
) -> None:
    alert = await seed_video(database)
    await start(database, CHAT_A)
    await copy(database, alert_id=alert, subscribers=[CHAT_A])
    stats = BotStats()

    await deliver_radar(database, Recorder(block=True), stats, now=NOW)

    assert stats.stopped == 1
    assert (await copies(database))[0][1] == "closed"
    async with database.session() as session:
        stopped = await session.scalar(
            text("SELECT stopped_at FROM bot_subscribers")
        )
    assert stopped is not None

    async with database.session() as session:
        await start_subscriber(
            session, subscriber=subscriber_key(CHAT_A), at=NOW
        )
    later = await seed_video(database, 102)
    await copy(database, alert_id=later, subscribers=[CHAT_A])
    sender = Recorder()
    await deliver_radar(database, sender, stats, now=NOW)
    assert len(sender.messages) == 1
    # The copy closed by the block stayed closed.
    assert [row[1] for row in await copies(database)].count("closed") == 1


async def test_turning_the_topics_off_closes_the_queued_copy(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "youtube_radar_quiet_from_hour", 0)
    monkeypatch.setattr(settings, "youtube_radar_quiet_to_hour", 23)
    alert = await seed_video(database)
    await start(database, CHAT_A)
    await copy(database, alert_id=alert, subscribers=[CHAT_A])
    key = subscriber_key(CHAT_A)

    # The copy waits for the quiet hours; they turn the topics off meanwhile.
    async with database.session() as session:
        assert await turn_hot_topics_off(session, subscriber=key, at=NOW) == 1
    async with database.session() as session:
        stopped = await session.scalar(
            text("SELECT stopped_at FROM bot_subscribers")
        )
    assert stopped is None

    # The quiet hours end. A pass on an older image has made one more copy
    # for them meanwhile: nothing reaches them, and the first is closed.
    monkeypatch.setattr(settings, "youtube_radar_quiet_to_hour", 0)
    later = await seed_video(database, 102)
    await copy(database, alert_id=later, subscribers=[CHAT_A])
    sender = Recorder()
    await deliver_radar(database, sender, BotStats(), now=NOW)
    assert sender.messages == []
    assert (await copies(database)) == [
        (key, "closed", 0, None),
        (key, None, 0, None),
    ]

    # Turned on again: the copy that slipped in is closed, not sent, and
    # what passes from now on reaches them.
    async with database.session() as session:
        assert await turn_hot_topics_on(session, subscriber=key, at=NOW) == 1
    newest = await seed_video(database, 103)
    await copy(database, alert_id=newest, subscribers=[CHAT_A])
    resumed = Recorder()
    await deliver_radar(database, resumed, BotStats(), now=NOW)
    assert len(resumed.messages) == 1
    assert (await copies(database)) == [
        (key, "closed", 0, None),
        (key, "closed", 0, None),
        (key, "direct", 0, "1"),
    ]


async def read_comments(database: Database, alert_id: int) -> None:
    """A stored reading with one thread, as the comments job leaves it."""
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO yt_raw_comment_threads (video_id, thread_id, "
                "position, read_at, payload) SELECT video_id, "
                "'fakethread0001', 0, :now, '{}' FROM yt_alerts "
                "WHERE id = :alert"
            ),
            {"alert": alert_id, "now": NOW},
        )


async def buttoned(database: Database) -> list[str]:
    async with database.session() as session:
        rows = await session.execute(
            text(
                "SELECT subscriber FROM yt_radar_deliveries "
                "WHERE comments_button_at IS NOT NULL ORDER BY subscriber"
            )
        )
        return list(rows.scalars())


class ButtonRecorder(Recorder):
    """A recorder whose edits can find a message gone."""

    def __init__(self, *, gone: frozenset[int] = frozenset()) -> None:
        super().__init__()
        self.gone = gone

    async def edit_keyboard(
        self, destination: Destination, message_id: int, keyboard: Keyboard
    ) -> Edit:
        if message_id in self.gone:
            return Edit.GONE
        return await super().edit_keyboard(destination, message_id, keyboard)


async def test_a_reading_already_there_buttons_in_the_sending_pass(
    database: Database,
) -> None:
    alert = await seed_video(database)
    await start(database, CHAT_A)
    await copy(database, alert_id=alert, subscribers=[CHAT_A])
    await read_comments(database, alert)
    sender = Recorder()

    await deliver_radar(database, sender, BotStats(), now=NOW)

    assert len(sender.messages) == 1
    assert sender.keyboards[0] == ((("🔎 Похожее", "sm:fakevid0101"),),)
    assert len(sender.edits) == 1
    # Both buttons sit on one row.
    assert len(sender.edits[0][1]) == 1
    assert [label for label, _ in sender.edits[0][1][0]] == [
        "🔎 Похожее",
        "👄 Топ комментариев",
    ]


async def test_a_reading_stored_after_the_message_buttons_later(
    database: Database,
) -> None:
    alert = await seed_video(database)
    await start(database, CHAT_A)
    await copy(database, alert_id=alert, subscribers=[CHAT_A])
    sender = Recorder()

    await deliver_radar(database, sender, BotStats(), now=NOW)
    assert sender.edits == []

    await read_comments(database, alert)
    await deliver_radar(database, sender, BotStats(), now=NOW)
    assert len(sender.edits) == 1
    # And never again.
    await deliver_radar(database, sender, BotStats(), now=NOW)
    assert len(sender.edits) == 1


async def test_one_subscriber_s_message_gone_is_given_up(
    database: Database,
) -> None:
    alert = await seed_video(database)
    await start(database, CHAT_A, CHAT_B)
    await copy(database, alert_id=alert, subscribers=[CHAT_A, CHAT_B])
    stats = BotStats()
    await deliver_radar(database, Recorder(), stats, now=NOW)

    await read_comments(database, alert)
    sender = ButtonRecorder(gone=frozenset({1}))
    await deliver_radar(database, sender, stats, now=NOW)

    assert len(sender.edits) == 1
    assert (stats.given_up, stats.buttons) == (1, 1)
    assert len(await buttoned(database)) == 2


async def test_nothing_stored_means_no_button(database: Database) -> None:
    alert = await seed_video(database)
    await start(database, CHAT_A)
    await copy(database, alert_id=alert, subscribers=[CHAT_A])
    sender = Recorder()

    await deliver_radar(database, sender, BotStats(), now=NOW)

    assert sender.edits == []


@pytest.mark.parametrize("topics_off", [False, True])
async def test_lifecycle_closes_expired_copies_and_sends_notices_once(
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
    topics_off: bool,
) -> None:
    from itgraph.bot.copy import SUBSCRIPTION_EXPIRED, SUBSCRIPTION_LAST_DAY
    from itgraph.bot.radar import process_subscription_lifecycle
    from itgraph.db.bot_subscriptions import compute_expires_at

    monkeypatch.setattr(settings, "youtube_radar_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "youtube_radar_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "youtube_radar_timezone", "Europe/Moscow")

    # 2026-12-21 15:00 MSK + 1 day -> last active day 2026-12-22, expires 2026-12-23 00:00 MSK
    granted_at = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    expires_at = compute_expires_at(1, now=granted_at)
    async with database.session() as session:
        session.add(
            BotSubscriber(
                subscriber=subscriber_key(CHAT_A),
                chat_id=CHAT_A,
                started_at=granted_at,
                # A subscriber who turned the topics off is told of their
                # subscription's end as anyone else is.
                hot_topics_off_at=granted_at if topics_off else None,
                expires_at=expires_at,
            )
        )
    alert_id = await seed_video(database, 901)
    await copy(database, alert_id=alert_id, subscribers=[CHAT_A])

    # Before 10:00 MSK on last day -> nothing sent.
    sender = Recorder()
    stats = BotStats()
    await process_subscription_lifecycle(
        database, sender, stats, now=datetime(2026, 12, 22, 6, 59, tzinfo=UTC)
    )
    assert sender.messages == []

    # At 10:00 MSK on last day -> one reminder.
    await process_subscription_lifecycle(
        database, sender, stats, now=datetime(2026, 12, 22, 7, 0, tzinfo=UTC)
    )
    await process_subscription_lifecycle(
        database, sender, stats, now=datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
    )
    assert [text for text, _ in sender.messages] == [SUBSCRIPTION_LAST_DAY]
    assert stats.last_day_notices == 1

    # Waking at 03:00 MSK after expiry -> closes copy immediately, holds DM.
    night_sender = Recorder()
    night_stats = BotStats()
    await process_subscription_lifecycle(
        database,
        night_sender,
        night_stats,
        now=datetime(2026, 12, 23, 0, 0, tzinfo=UTC),
    )
    assert night_sender.messages == []
    assert night_stats.expired_closed == 1
    assert (await copies(database))[0][:2] == (
        subscriber_key(CHAT_A),
        "closed",
    )

    # At 07:00 MSK -> expiry DM goes out once.
    morning_sender = Recorder()
    morning_stats = BotStats()
    await process_subscription_lifecycle(
        database,
        morning_sender,
        morning_stats,
        now=datetime(2026, 12, 23, 4, 0, tzinfo=UTC),
    )
    await process_subscription_lifecycle(
        database,
        morning_sender,
        morning_stats,
        now=datetime(2026, 12, 23, 5, 0, tzinfo=UTC),
    )
    assert [text for text, _ in morning_sender.messages] == [
        SUBSCRIPTION_EXPIRED
    ]
    assert morning_stats.expiry_notices == 1
