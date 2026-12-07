"""The top-comments button's delivery: put under the message that carried
the alert by an edit that sends nothing, once — and never under a digest.

The scenarios of "A Button Is Put Under An Alert Once Its Top Comments
Are Stored", "The Button Goes Under An Alert Sent On Its Own", "An Alert
Without A Recorded Message Gets No Button", "A Button Is Put Once",
"Putting The Button Sends Nothing" and "Not in the day summary"
(alert-comment-followups), and of "Alerts Carry No Buttons"
(alert-delivery), through ``deliver_once``, against real Postgres, as the
alerts' delivery is. Every alert was delivered with its message kept, as
the bot records it; every value is synthetic and looks it.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from test_alert_buttons_db import (
    MESSAGE,
    POST,
    READ,
    a_post,
    a_read_post,
    a_video,
    alerted_video,
    an_alert,
    kept,
    read_again,
)
from test_bot_handlers import button_press, calls, feed
from test_bot_tg import Recorder

from itgraph.bot.app import (
    BATCH,
    BotStats,
    Edit,
    configured_queues,
    deliver_once,
)
from itgraph.bot.destinations import Destination, Platform
from itgraph.bot.tg_review import Keyboard
from itgraph.bot.top_comments import TOP_COMMENTS, button
from itgraph.config import settings
from itgraph.db.models import YtAlertRoute, YtLang
from itgraph.db.session import Database
from itgraph.db.tg_alerts import outstanding_alerts

# 29 November 2026, 12:00 UTC; the zone is UTC in these tests, and the
# readings were taken an hour before (test_alert_buttons_db.READ).
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
CHAT = 100000001
TOPIC = 901
TOPIC_EN = 11
TOPIC_RU = 12


@pytest.fixture(autouse=True)
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """The chat with Telegram's topic and both of YouTube's, quiet hours
    off and the digest far from any NOW a test uses, so that nothing here
    depends on the clock or fires by accident."""
    monkeypatch.setattr(settings, "alert_chat_id", CHAT)
    monkeypatch.setattr(settings, "telegram_alert_topic", TOPIC)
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


class ButtonRecorder(Recorder):
    """A sender that remembers every edit instead of making it.

    ``outcomes`` is what the edits are answered with in turn, the last one
    repeating. ``fail_on`` fails the edits of those numbers, counted from
    one, and lets the rest through.
    """

    def __init__(
        self,
        *,
        outcomes: Sequence[Edit] = (),
        fail_on: frozenset[int] = frozenset(),
        **options: Any,
    ) -> None:
        super().__init__(**options)
        self.edits: list[tuple[Destination, int, Keyboard]] = []
        self.outcomes = list(outcomes) or [Edit.PUT]
        self.fail_on = fail_on
        self.attempts = 0

    async def send(
        self,
        text: str,
        *,
        destination: Destination,
        preview: bool = True,
        preview_url: str | None = None,
        keyboard: Keyboard | None = None,
    ) -> int:
        return await super().send(text, destination=destination)

    async def edit_keyboard(
        self, destination: Destination, message_id: int, keyboard: Keyboard
    ) -> Edit:
        self.attempts += 1
        if self.attempts in self.fail_on:
            raise RuntimeError("telegram is unreachable")
        self.edits.append((destination, message_id, keyboard))
        return self.outcomes[min(len(self.edits), len(self.outcomes)) - 1]


def edited(sender: ButtonRecorder) -> list[int]:
    """The messages the pass edited, in the order it edited them."""
    return [message_id for _, message_id, _ in sender.edits]


async def deliver(
    database: Database,
    sender: Recorder,
    stats: BotStats | None = None,
    *,
    now: datetime = NOW,
) -> BotStats:
    """One pass; the stats it was given, or its own, back."""
    stats = stats if stats is not None else BotStats()
    await deliver_once(database, sender, stats, now=now)
    return stats


async def waiting(database: Database) -> tuple[int, int]:
    """How many Telegram alerts are outstanding, and how many are held."""
    async with database.session() as session:
        outstanding = await outstanding_alerts(session)
    return outstanding.total, outstanding.held


# --- what gets the button ----------------------------------------------


async def test_a_reading_arrives_for_an_alerted_post(
    database: Database,
) -> None:
    await a_read_post(database)
    alert = await an_alert(database)
    sender = ButtonRecorder()
    stats = BotStats()

    await deliver(database, sender, stats)

    # The message that carried the alert, in its topic, gets the one
    # button — by an edit, and no message is sent.
    ((where, message_id, keyboard),) = sender.edits
    assert (where.chat_id, where.topic_id) == (CHAT, TOPIC)
    assert message_id == MESSAGE
    assert keyboard == button(Platform.TELEGRAM, alert)
    assert [label for row in keyboard for label, _ in row] == [TOP_COMMENTS]
    assert sender.messages == []
    assert await kept(database, alert) is not None
    assert (stats.buttons, stats.sent, stats.digested, stats.failed) == (
        1,
        0,
        0,
        0,
    )

    # Not again for its second reading, and not from a bot that starts
    # again.
    await read_again(database)
    again = ButtonRecorder()
    await deliver(database, again, BotStats())
    assert again.edits == []


async def test_a_reading_that_stored_nothing(database: Database) -> None:
    """Nothing to show, so nothing is due and nothing is marked."""
    await a_post(database, stored=0)
    alert = await an_alert(database)
    sender = ButtonRecorder()

    await deliver(database, sender, BotStats())

    assert sender.edits == []
    assert await kept(database, alert) is None


async def test_a_post_that_was_never_alerted_about(database: Database) -> None:
    await a_read_post(database)
    sender = ButtonRecorder()

    await deliver(database, sender, BotStats())

    assert sender.edits == []
    assert sender.messages == []


async def test_an_alert_sent_after_the_reading(database: Database) -> None:
    """The alert goes out under the id the send answered with, and the
    same pass puts the button under that message."""
    await a_read_post(database)
    alert = await an_alert(
        database, delivery=None, message_id=None, delivered_at=None
    )
    sender = ButtonRecorder()

    await deliver(database, sender, BotStats())
    await deliver(database, ButtonRecorder(), BotStats())

    ((sent, _),) = sender.messages
    assert "A Fake Channel" in sent
    assert TOP_COMMENTS not in sent
    assert sender.edits[0][1:] == (1, button(Platform.TELEGRAM, alert))
    assert await kept(database, alert) is not None


# --- which message gets it ----------------------------------------------


async def test_an_alert_carried_by_a_digest_gets_no_button(
    database: Database,
) -> None:
    """The digest goes, and its message is not edited, however read the
    post is."""
    await a_read_post(database)
    await an_alert(database, delivery=None, message_id=None, delivered_at=None)
    async with database.session() as session:
        await session.execute(
            text("UPDATE tg_alerts SET held_at = :at"),
            {"at": NOW - timedelta(hours=2)},
        )
    sender = ButtonRecorder()
    stats = BotStats()

    await deliver(database, sender, stats, now=NOW.replace(hour=23))

    ((digest, _),) = sender.messages
    assert "оповещение" in digest
    assert sender.edits == []
    assert stats.digested == 1
    async with database.session() as session:
        carried = (
            await session.execute(
                text(
                    "SELECT delivery::text, message_id, comments_button_at "
                    "FROM tg_alerts"
                )
            )
        ).one()
    # The digest's part is still remembered — one fact about a delivery —
    # and the alert is not marked.
    assert tuple(carried) == ("digest", 1, None)


async def test_two_alerts_sent_on_their_own_each_get_a_button(
    database: Database,
) -> None:
    await a_read_post(database)
    first = await an_alert(database, message_id=7001)
    second = await an_alert(database, kind="reaction_spike", message_id=7002)
    sender = ButtonRecorder()

    await deliver(database, sender, BotStats())

    assert sender.edits[0][1:] == (7001, button(Platform.TELEGRAM, first))
    assert sender.edits[1][1:] == (7002, button(Platform.TELEGRAM, second))
    assert await kept(database, first) is not None
    assert await kept(database, second) is not None


async def test_an_alert_of_its_own_and_one_in_a_digest(
    database: Database,
) -> None:
    """Only the one of its own has a message of its own to edit."""
    await a_read_post(database)
    own = await an_alert(database, message_id=7001)
    await an_alert(
        database,
        kind="reaction_spike",
        delivery="digest",
        message_id=7002,
        delivered_at=NOW,
    )
    sender = ButtonRecorder()

    await deliver(database, sender, BotStats())

    assert sender.edits[0][1:] == (7001, button(Platform.TELEGRAM, own))
    assert await kept(database, own) is not None


async def test_a_fold_gets_no_button(database: Database) -> None:
    """The fold keeps no message; its head's own post is due."""
    await a_read_post(database, POST + 1)
    head = await an_alert(database, POST + 1)
    await a_read_post(database)
    await an_alert(
        database,
        kind="reaction_spike",
        delivery="folded",
        message_id=None,
        folded_into=head,
    )
    sender = ButtonRecorder()

    await deliver(database, sender, BotStats())

    assert sender.edits[0][1:] == (MESSAGE, button(Platform.TELEGRAM, head))


async def test_an_alert_whose_message_is_not_recorded_gets_no_button(
    database: Database,
) -> None:
    """Sent before messages were kept: nothing to edit."""
    await a_read_post(database)
    alert = await an_alert(database, message_id=None)
    sender = ButtonRecorder()

    await deliver(database, sender, BotStats())

    assert sender.edits == []
    assert await kept(database, alert) is None


async def test_a_video_gets_its_button_in_its_alerts_topic(
    database: Database,
) -> None:
    ru = await alerted_video(
        database, 2, lang=YtLang.RU, route=YtAlertRoute.RU
    )
    en = await alerted_video(
        database, 1, lang=YtLang.EN, route=YtAlertRoute.EN
    )
    sender = ButtonRecorder()

    await deliver(database, sender, BotStats())

    assert [
        (where.topic_id, keyboard) for where, _, keyboard in sender.edits
    ] == [
        (TOPIC_EN, button(Platform.YOUTUBE, en)),
        (TOPIC_RU, button(Platform.YOUTUBE, ru)),
    ]
    assert edited(sender) == [MESSAGE, MESSAGE]
    assert sender.messages == []


async def test_an_alert_no_topic_takes_gets_no_button(
    database: Database,
) -> None:
    await a_video(
        database,
        1,
        lang=YtLang.EN,
        route=YtAlertRoute.EN,
        delivery="excluded",
        message_id=None,
    )
    sender = ButtonRecorder()

    await deliver(database, sender, BotStats())

    assert sender.edits == []


# --- once, and what a failure costs --------------------------------------


async def test_the_edit_fails(database: Database) -> None:
    """The other alert's button is still put in that pass; the failed
    one's on a later pass, once."""
    await a_read_post(database, POST + 1, read_at=READ - timedelta(hours=1))
    older = await an_alert(database, POST + 1, message_id=7001)
    await a_read_post(database)
    newer = await an_alert(database, message_id=7002)
    flaky = ButtonRecorder(fail_on=frozenset({1}))
    stats = BotStats()

    await deliver(database, flaky, stats)

    assert edited(flaky) == [7002]
    assert (stats.failed, stats.buttons) == (1, 1)
    assert await kept(database, older) is None
    assert await kept(database, newer) is not None

    retry = ButtonRecorder()
    await deliver(database, retry, BotStats())

    assert edited(retry) == [7001]
    assert flaky.attempts == 2


async def test_the_message_was_deleted(database: Database) -> None:
    """The chat no longer holds it: given up, marked, and never asked for
    again."""
    await a_read_post(database)
    alert = await an_alert(database)
    sender = ButtonRecorder(outcomes=[Edit.GONE])
    stats = BotStats()

    await deliver(database, sender, stats)

    assert edited(sender) == [MESSAGE]
    assert (stats.buttons, stats.given_up, stats.failed) == (0, 1, 0)
    assert await kept(database, alert) is not None

    again = ButtonRecorder()
    await deliver(database, again, BotStats())
    assert again.edits == []


async def test_a_button_already_on_the_message_counts_as_put(
    database: Database,
) -> None:
    """Two bots on one database, or a bot that died between an edit and
    its mark: Telegram's "not modified" is the button there."""
    await a_read_post(database)
    alert = await an_alert(database)
    sender = ButtonRecorder(outcomes=[Edit.ALREADY])
    stats = BotStats()

    await deliver(database, sender, stats)

    assert (stats.buttons, stats.given_up) == (1, 0)
    assert await kept(database, alert) is not None


async def test_no_more_than_a_pass_takes(database: Database) -> None:
    """Twelve due: ten in a pass, the reading that has waited longest
    first, and the other two in the next."""
    for n in range(12):
        await a_read_post(
            database, POST + n, read_at=READ - timedelta(minutes=n)
        )
        await an_alert(database, POST + n, message_id=MESSAGE + n)

    sender = ButtonRecorder()
    await deliver(database, sender, BotStats())
    again = ButtonRecorder()
    await deliver(database, again, BotStats())

    assert BATCH == 10
    assert edited(sender) == [MESSAGE + n for n in range(11, 1, -1)]
    assert edited(again) == [MESSAGE + 1, MESSAGE]


def test_the_line_counts_the_buttons() -> None:
    assert "button" not in BotStats().line()
    assert (
        BotStats(buttons=2).line()
        == "sent 0, digested 0, 2 top-comments button(s)"
    )
    assert BotStats(given_up=1).line() == "sent 0, digested 0, 1 given up"


# --- not an alert --------------------------------------------------------


def quiet_hours(monkeypatch: pytest.MonkeyPatch) -> None:
    """02:00 to 07:00, the digest at nine: so a day is 07:00 to 02:00."""
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "alert_digest_hour", 9)


async def test_the_cap_is_reached(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The button is put, and no alert is held because of it."""
    monkeypatch.setattr(settings, "alert_daily_cap", 1)
    await a_read_post(database)
    await an_alert(database)
    await a_post(database, POST + 1, stored=None)
    await an_alert(
        database, POST + 1, delivery=None, message_id=None, delivered_at=None
    )
    sender = ButtonRecorder()
    stats = BotStats()

    await deliver(database, sender, stats)

    assert edited(sender) == [MESSAGE]
    assert stats.sent == 0
    # The new alert is held by the cap the first alert spent — one
    # delivered today against a cap of one — and by nothing else.
    assert await waiting(database) == (1, 1)


async def test_inside_quiet_hours(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The edit waits for no hour: nothing is sent, for it to be quiet
    about."""
    quiet_hours(monkeypatch)
    await a_read_post(database)
    await an_alert(database)
    night = ButtonRecorder()

    await deliver(database, night, BotStats(), now=NOW.replace(hour=3))

    assert edited(night) == [MESSAGE]
    assert night.messages == []


async def test_the_day_summary_does_not_repeat_a_press(
    database: Database,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The recap of a day in which a button was put and pressed lists the
    alerts alone: a press writes nothing for it to repeat."""
    quiet_hours(monkeypatch)
    await a_read_post(database)
    alert = await an_alert(database)

    day = ButtonRecorder()
    await deliver(database, day, BotStats(), now=NOW.replace(hour=10))
    assert edited(day) == [MESSAGE]
    # The press goes through the real dispatcher, in this chat.
    (_, pressed) = await feed(
        database_url,
        button_press(CHAT, f"tg:{alert}", topic=TOPIC),
        destinations=[d for _, ds in configured_queues() for d in ds],
    )
    assert len(calls(pressed, "SendMessage")) == 1

    night = ButtonRecorder()
    stats = BotStats()
    await deliver(
        database, night, stats, now=(NOW + timedelta(days=1)).replace(hour=2)
    )

    assert stats.summaries == 1
    ((summary, _),) = night.messages
    assert "Сводка за" in summary
    assert "A Fake Channel" in summary
    assert TOP_COMMENTS not in summary
    assert "a fake comment" not in summary
