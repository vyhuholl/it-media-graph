"""The follow-ups' delivery: one message with the top comments of a post
or video, replied to the message that carried its alert, once.

The scenarios of "An Alert Is Answered Once With Its Top Comments", "The
Follow-Up Answers The Message That Carried The Alert", "An Alert Without A
Message Is Answered By Nothing", "A Post Is Answered Once", "A Follow-Up Is
Not An Alert" and "A video's topic" (alert-comment-followups), through
``deliver_once``, against real Postgres, as the alerts' delivery is.
Every alert was delivered with its message kept, as the bot records it;
every value is synthetic and looks it.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from test_bot_tg import Recorder
from test_comments_cli import comment as payload_of
from test_followups_db import (
    CHANNEL,
    MESSAGE,
    POST,
    READ,
    a_post,
    a_video,
    an_alert,
)
from yt_alert_seed import fake_video

from itgraph.bot.app import BATCH, BotStats, deliver_once
from itgraph.bot.destinations import Destination
from itgraph.config import settings
from itgraph.db.models import (
    RawComment,
    YtAlertRoute,
    YtLang,
    YtRawCommentThread,
)
from itgraph.db.session import Database
from itgraph.db.tg_alerts import outstanding_alerts

# 29 November 2026, 12:00 UTC; the zone is UTC in these tests, and the
# readings were taken an hour before (test_followups_db.READ).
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


class FollowupRecorder(Recorder):
    """A recorder that also remembers what each message replied to, and
    whether a preview was asked for."""

    def __init__(self, **options: Any) -> None:
        super().__init__(**options)
        self.replies: list[int | None] = []
        self.previews: list[bool] = []

    async def send(
        self,
        text: str,
        *,
        destination: Destination,
        preview: bool = True,
        reply_to: int | None = None,
    ) -> int:
        sent = await super().send(text, destination=destination)
        self.replies.append(reply_to)
        self.previews.append(preview)
        return sent


def followups(sender: FollowupRecorder) -> list[tuple[str, Destination]]:
    """The messages that answered an alert, in the order they were sent."""
    return [
        (text, destination)
        for (text, destination), reply in zip(sender.messages, sender.replies)
        if reply is not None
    ]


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


async def a_read_post(
    database: Database,
    msg_id: int = POST,
    *,
    read_at: datetime = READ,
    comments: Sequence[tuple[int, int]] = ((701, 5), (702, 1)),
) -> None:
    """A post whose comments were first read at ``read_at``, storing one
    comment per (number, reactions): the schedule row and the comment rows
    of one and the same reading."""
    await a_post(database, msg_id, stored=len(comments), read_at=read_at)
    async with database.session() as session:
        for number, reactions in comments:
            session.add(
                RawComment(
                    channel_id=CHANNEL,
                    msg_id=msg_id,
                    comment_id=number,
                    read_at=read_at,
                    payload=payload_of(
                        number,
                        reactions=reactions,
                        date="2026-11-20T13:00:00+00:00",
                    ),
                )
            )


async def read_again(database: Database, msg_id: int = POST) -> None:
    """A second reading of the post's thread, a week on."""
    later = READ + timedelta(days=5)
    async with database.session() as session:
        session.add(
            RawComment(
                channel_id=CHANNEL,
                msg_id=msg_id,
                comment_id=703,
                read_at=later,
                payload=payload_of(
                    703, reactions=9, date="2026-11-21T13:00:00+00:00"
                ),
            )
        )
        await session.execute(
            text(
                "UPDATE tg_comment_threads SET second_read_at = :r, "
                "second_stored = 3 WHERE msg_id = :m"
            ),
            {"r": later, "m": msg_id},
        )


async def kept(database: Database, alert_id: int) -> datetime | None:
    """When the alert was answered with the top comments of its post."""
    async with database.session() as session:
        return await session.scalar(
            text("SELECT comments_sent_at FROM tg_alerts WHERE id = :id"),
            {"id": alert_id},
        )


async def waiting(database: Database) -> tuple[int, int]:
    """How many Telegram alerts are outstanding, and how many are held."""
    async with database.session() as session:
        outstanding = await outstanding_alerts(session)
    return outstanding.total, outstanding.held


async def alerted_video(
    database: Database,
    number: int,
    *,
    lang: YtLang,
    route: YtAlertRoute,
) -> int:
    """A video alerted about to its topic, its comments read: a thread or
    two stored. Returns the alert's id."""
    alert = await a_video(database, number, lang=lang, route=route)
    async with database.session() as session:
        for position, (name, likes) in enumerate((("0001", 30), ("0002", 3))):
            session.add(
                YtRawCommentThread(
                    video_id=fake_video(number),
                    thread_id=f"fakethread{name}",
                    position=position,
                    read_at=READ,
                    payload={
                        "id": f"fakethread{name}",
                        "snippet": {
                            "topLevelComment": {
                                "snippet": {
                                    "textDisplay": f"a fake comment {name}",
                                    "likeCount": likes,
                                    "by_video_owner": False,
                                }
                            },
                            "totalReplyCount": 0,
                        },
                    },
                )
            )
    return alert


# --- what is answered ----------------------------------------------------


async def test_a_reading_arrives_for_an_alerted_post(
    database: Database,
) -> None:
    await a_read_post(database)
    alert = await an_alert(database)
    sender = FollowupRecorder()
    stats = BotStats()

    await deliver(database, sender, stats)

    ((message, destination),) = followups(sender)
    assert message.startswith(
        "👄 <b>Топ комментариев</b> к посту A Fake Channel\n"
        "https://t.me/fake_followups/700\n\n"
    )
    assert "5👍 <i>a fake comment 701</i>" in message
    assert "1👍 <i>a fake comment 702</i>" in message
    # Under the message that carried the alert, in its topic, with no
    # preview of any link.
    assert sender.replies == [MESSAGE]
    assert (destination.chat_id, destination.topic_id) == (CHAT, TOPIC)
    assert sender.previews == [False]
    assert await kept(database, alert) is not None
    assert (stats.followups, stats.sent, stats.digested) == (1, 0, 0)

    # Not for its second reading, and not from a bot that starts again.
    await read_again(database)
    again = FollowupRecorder()
    await deliver(database, again, BotStats())
    assert again.messages == []


async def test_a_reading_that_stored_nothing(database: Database) -> None:
    """Nothing to say, so nothing is due and nothing is marked."""
    await a_post(database, stored=0)
    alert = await an_alert(database)
    sender = FollowupRecorder()

    await deliver(database, sender, BotStats())

    assert sender.messages == []
    assert await kept(database, alert) is None


async def test_a_post_that_was_never_alerted_about(database: Database) -> None:
    await a_read_post(database)
    sender = FollowupRecorder()

    await deliver(database, sender, BotStats())

    assert sender.messages == []


async def test_a_post_with_one_comment(database: Database) -> None:
    await a_read_post(database, comments=((701, 5),))
    await an_alert(database)
    sender = FollowupRecorder()

    await deliver(database, sender, BotStats())

    ((message, _),) = followups(sender)
    assert message.count("👍") == 1
    assert message.endswith("<i>a fake comment 701</i>")
    assert "не показано" not in message


async def test_an_alert_delivered_after_the_reading(
    database: Database,
) -> None:
    """The alert goes out, and is answered under its own message."""
    await a_read_post(database)
    await an_alert(database, delivery=None, message_id=None, delivered_at=None)
    sender = FollowupRecorder()

    await deliver(database, sender, BotStats())
    await deliver(database, FollowupRecorder(), BotStats())

    ((message, _),) = followups(sender)
    # The alert was the first message; the answer replies to it, and
    # nothing more came on the next look.
    assert sender.replies == [None, 1]
    assert "Топ комментариев" in message
    assert len(sender.messages) == 2


# --- which message is answered -------------------------------------------


async def test_an_alert_carried_by_a_digest(database: Database) -> None:
    """The digest and its follow-up in one pass."""
    await a_read_post(database)
    await an_alert(database, delivery=None, message_id=None, delivered_at=None)
    async with database.session() as session:
        await session.execute(
            text("UPDATE tg_alerts SET held_at = :at"),
            {"at": NOW - timedelta(hours=2)},
        )
    sender = FollowupRecorder()
    stats = BotStats()

    await deliver(database, sender, stats, now=NOW.replace(hour=23))

    ((answer, _),) = followups(sender)
    # The digest's part was the first message; the answer is under it.
    assert "Топ комментариев" in answer
    assert sender.replies == [None, 1]
    assert "оповещение" in sender.messages[0][0]
    assert stats.digested == 1
    async with database.session() as session:
        carried = (
            await session.execute(
                text("SELECT delivery::text, message_id FROM tg_alerts")
            )
        ).one()
    assert tuple(carried) == ("digest", 1)


async def test_two_alerts_sent_on_their_own(database: Database) -> None:
    await a_read_post(database)
    await an_alert(database, message_id=7001)
    later = await an_alert(database, kind="reaction_spike", message_id=7002)
    sender = FollowupRecorder()

    await deliver(database, sender, BotStats())

    assert sender.replies == [7002]
    assert await kept(database, later) is not None


async def test_an_alert_of_its_own_and_one_in_a_digest(
    database: Database,
) -> None:
    """A post with an alert of its own and a later one in a digest: the
    one of its own is answered."""
    await a_read_post(database)
    own = await an_alert(database, message_id=7001)
    await an_alert(
        database,
        kind="reaction_spike",
        delivery="digest",
        message_id=7002,
        delivered_at=NOW,
    )
    sender = FollowupRecorder()

    await deliver(database, sender, BotStats())

    assert sender.replies == [7001]
    assert await kept(database, own) is not None


async def test_a_fold_is_not_answered(database: Database) -> None:
    """The fold keeps no message; its head's own post is answered."""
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
    sender = FollowupRecorder()

    await deliver(database, sender, BotStats())

    assert sender.replies == [MESSAGE]
    assert "fake_followups/701" in followups(sender)[0][0]


async def test_an_alert_whose_message_is_not_recorded(
    database: Database,
) -> None:
    """Sent before messages were kept: nothing to answer under."""
    await a_read_post(database)
    alert = await an_alert(database, message_id=None)
    sender = FollowupRecorder()

    await deliver(database, sender, BotStats())

    assert sender.messages == []
    assert await kept(database, alert) is None


async def test_a_video_is_answered_in_its_alerts_topic(
    database: Database,
) -> None:
    ru = await alerted_video(
        database, 2, lang=YtLang.RU, route=YtAlertRoute.RU
    )
    await alerted_video(database, 1, lang=YtLang.EN, route=YtAlertRoute.EN)
    sender = FollowupRecorder()

    await deliver(database, sender, BotStats())

    sent = followups(sender)
    assert [destination.topic_id for _, destination in sent] == [
        TOPIC_EN,
        TOPIC_RU,
    ]
    assert sender.replies == [MESSAGE, MESSAGE]
    assert "watch?v=" + fake_video(1) in sent[0][0]
    assert "30👍 <i>a fake comment 0001</i>" in sent[0][0]
    assert "watch?v=" + fake_video(2) in sent[1][0]
    async with database.session() as session:
        kept = await session.scalar(
            text(
                "SELECT comments_sent_at IS NOT NULL FROM yt_alerts WHERE id = :id"
            ),
            {"id": ru},
        )
    assert kept


# --- once, and what a failure costs --------------------------------------


async def test_a_later_alert_about_the_same_post(database: Database) -> None:
    await a_read_post(database)
    await an_alert(database)
    await deliver(database, FollowupRecorder(), BotStats())

    await an_alert(database, kind="reaction_spike", message_id=7002)
    again = FollowupRecorder()
    await deliver(database, again, BotStats())

    assert again.messages == []


async def test_the_send_fails(database: Database) -> None:
    """The other post's still goes in that pass; the failed one's on a
    later pass, once."""
    await a_read_post(database, POST + 1, read_at=READ - timedelta(hours=1))
    older = await an_alert(database, POST + 1, message_id=7001)
    await a_read_post(database)
    newer = await an_alert(database, message_id=7002)
    flaky = FollowupRecorder(fail_on=frozenset({1}))
    stats = BotStats()

    await deliver(database, flaky, stats)

    assert flaky.replies == [7002]
    assert (stats.failed, stats.followups) == (1, 1)
    assert await kept(database, older) is None
    assert await kept(database, newer) is not None

    retry = FollowupRecorder()
    await deliver(database, retry, BotStats())

    assert retry.replies == [7001]
    assert flaky.calls == 2


async def test_no_more_than_a_pass_takes(database: Database) -> None:
    """Twelve due: ten in a pass, the reading that has waited longest
    first, and the other two in the next."""
    for n in range(12):
        await a_read_post(
            database, POST + n, read_at=READ - timedelta(minutes=n)
        )
        await an_alert(database, POST + n, message_id=MESSAGE + n)

    sender = FollowupRecorder()
    await deliver(database, sender, BotStats())
    again = FollowupRecorder()
    await deliver(database, again, BotStats())

    assert BATCH == 10
    assert sender.replies == [MESSAGE + n for n in range(11, 1, -1)]
    assert again.replies == [MESSAGE + 1, MESSAGE]


async def test_a_render_with_no_comment_marks_and_sends_nothing(
    database: Database,
) -> None:
    """A thread emptied by a later reading before the bot came: the
    schedule says a comment was stored, and none is left to show."""
    await a_post(database, stored=1)
    alert = await an_alert(database)
    sender = FollowupRecorder()
    stats = BotStats()

    await deliver(database, sender, stats)

    assert sender.messages == []
    assert await kept(database, alert) is not None
    assert (stats.followups, stats.failed) == (0, 0)


def test_the_line_counts_the_followups() -> None:
    assert "follow-up" not in BotStats().line()
    assert BotStats(followups=2).line() == (
        "sent 0, digested 0, 2 top-comment follow-up(s)"
    )


# --- not an alert --------------------------------------------------------


def quiet_hours(monkeypatch: pytest.MonkeyPatch) -> None:
    """02:00 to 07:00, the digest at nine: so a day is 07:00 to 02:00."""
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "alert_digest_hour", 9)


async def test_the_cap_is_reached(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The follow-up goes, and no alert is held because of it."""
    monkeypatch.setattr(settings, "alert_daily_cap", 1)
    await a_read_post(database)
    await an_alert(database)
    await a_post(database, POST + 1, stored=None)
    await an_alert(
        database, POST + 1, delivery=None, message_id=None, delivered_at=None
    )
    sender = FollowupRecorder()
    stats = BotStats()

    await deliver(database, sender, stats)

    assert sender.replies == [MESSAGE]
    assert stats.sent == 0
    # The new alert is held by the cap the first alert spent — one
    # delivered today against a cap of one — and by nothing else.
    assert await waiting(database) == (1, 1)


async def test_a_reading_inside_quiet_hours(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    quiet_hours(monkeypatch)
    await a_read_post(database)
    await an_alert(database)
    night = FollowupRecorder()

    await deliver(database, night, BotStats(), now=NOW.replace(hour=3))
    assert night.messages == []

    morning = FollowupRecorder()
    await deliver(database, morning, BotStats(), now=NOW.replace(hour=8))
    ((message, _),) = followups(morning)
    assert morning.replies == [MESSAGE]
    assert "оповещение" not in message


async def test_the_day_summary_does_not_repeat_it(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recap of the day lists alerts alone."""
    quiet_hours(monkeypatch)
    await a_read_post(database)
    await an_alert(database)
    day = FollowupRecorder()

    await deliver(database, day, BotStats(), now=NOW.replace(hour=10))
    assert len(followups(day)) == 1

    night = FollowupRecorder()
    stats = BotStats()
    await deliver(
        database, night, stats, now=(NOW + timedelta(days=1)).replace(hour=2)
    )

    assert stats.summaries == 1
    (summary,) = night.messages
    assert night.replies == [None]
    assert "Сводка за" in summary[0]
    assert "A Fake Channel" in summary[0]
    assert "Топ комментариев" not in summary[0]
    assert "a fake comment" not in summary[0]
