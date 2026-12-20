"""A summary written into the message of an alert sent without one: its
delivery.

The scenarios of "A Summary Stored Later Is Written Into An Alert Sent On
Its Own", "An Alert Is Edited For A Summary Once" and "A Digest And An
Alert Without A Recorded Message Are Not Edited" (youtube-alerts),
through ``deliver_once``, against real Postgres, as the alerts' delivery
is. Every alert was delivered with its message kept, as the bot records
it; every value is synthetic and looks it.

Two scenarios of "An Alert Carries The Chapter List Of Its Video's
Description" are delivered here too: a message drawn again for a summary
carries the chapters listed since it was sent, and an entry of a daily
summary carries none.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from test_alert_buttons_db import MESSAGE, NOW, a_video
from test_alert_buttons_delivery import deliver
from test_alert_summaries_db import (
    SCORED,
    SUMMARY,
    another_alert,
    summarized_again,
    when_added,
)
from test_alert_summaries_db import (
    an_alerted_video as seed_alerted_video,
)
from test_bot_tg import Recorder
from yt_alert_seed import CHAPTERS, describe, fake_video
from yt_summaries_fakes import RUSSIAN
from yt_summaries_seed import store_track, written

from itgraph.bot.app import BATCH, BotStats, Edit, configured_queues
from itgraph.bot.destinations import Destination
from itgraph.bot.queues import YoutubeQueue
from itgraph.bot.tg_review import Keyboard
from itgraph.config import settings
from itgraph.db import yt_alerts as yt
from itgraph.db.models import YtAlertKind, YtAlertRoute, YtLang
from itgraph.db.session import Database

EN, RU = YtAlertRoute.EN, YtAlertRoute.RU
CHAT = 100000002
TOPIC_EN = 21
TOPIC_RU = 22
# The alert went three hours before NOW, its video two hours old; a
# summary of the video was stored an hour before NOW.
DELIVERED = NOW - timedelta(hours=3)
SUMMARIZED = NOW - timedelta(hours=1)


@pytest.fixture(autouse=True)
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """The chat with both of YouTube's topics and none of Telegram's,
    quiet hours off and the digest far from any NOW a test uses, so that
    nothing here depends on the clock or fires by accident."""
    monkeypatch.setattr(settings, "alert_chat_id", CHAT)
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


class EditRecorder(Recorder):
    """A sender that remembers every edit, of a keyboard and of a text,
    instead of making it.

    ``outcomes`` is what the text edits are answered with in turn, the
    last one repeating. ``fail_on`` fails the text edits of those numbers,
    counted from one, and lets the rest through.
    """

    def __init__(
        self,
        *,
        outcomes: Sequence[Edit] = (),
        fail_on: frozenset[int] = frozenset(),
        **options: Any,
    ) -> None:
        super().__init__(**options)
        self.texts: list[tuple[Destination, int, str]] = []
        self.keyboards: list[tuple[Destination, int, Keyboard]] = []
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
        self.keyboards.append((destination, message_id, keyboard))
        return Edit.PUT

    async def edit_text(
        self, destination: Destination, message_id: int, text: str
    ) -> Edit:
        self.attempts += 1
        if self.attempts in self.fail_on:
            raise RuntimeError("telegram is unreachable")
        self.texts.append((destination, message_id, text))
        return self.outcomes[min(len(self.texts), len(self.outcomes)) - 1]


def rewritten(sender: EditRecorder) -> list[tuple[int, str]]:
    """The messages whose text the pass rewrote, and what each was made
    to carry, in the order the pass took them."""
    return [(message_id, text) for _, message_id, text in sender.texts]


def message(number: int, *, summary: str | None = SUMMARY) -> str:
    """The alert about the video as its topic gets it: the video two hours
    old, as it was when the alert went, with the video's summary where
    one is given."""
    quoted = f"\n\n📝 <i>{summary}</i>" if summary else ""
    return (
        "👁 Просмотры — намного выше обычного (z 4.2)\n"
        f"<b>A fake video's title</b> — A fake channel {number} · "
        f"опубликовано 2 ч 00 мин назад{quoted}\n\n"
        f"https://www.youtube.com/watch?v={fake_video(number)}"
    )


def claimed(alert: int, number: int) -> yt.YtPendingAlert:
    """The alert as a claim hands it to the renderer."""
    return yt.YtPendingAlert(
        id=alert,
        kind=YtAlertKind.VIEWS_SPIKE,
        video_id=fake_video(number),
        scored_at=SCORED,
        band=1,
        value=4.2,
        expected=None,
        raised_at=SCORED,
        attempts=0,
    )


def topic(route: YtAlertRoute) -> Destination:
    """One of the chat's configured YouTube topics, by its route. (Telegram's
    destination is among the configured ones too, and first.)"""
    return next(
        destination
        for _, destinations in configured_queues()
        for destination in destinations
        if destination.route is route
    )


async def alerted_video(
    database: Database,
    number: int = 1,
    *,
    summarized_at: datetime | None = SUMMARIZED,
    delivered_at: datetime | None = DELIVERED,
    **options: Any,
) -> int:
    """A seed channel's video with an alert about it, sent on its own
    three hours before NOW with its message kept, and a summary of the
    video stored an hour before NOW — as said otherwise. Returns the
    alert's id."""
    return await seed_alerted_video(
        database,
        number,
        summarized_at=summarized_at,
        delivered_at=delivered_at,
        **options,
    )


# --- what gets the summary ----------------------------------------------


async def test_a_summary_arrives_after_the_alert(database: Database) -> None:
    """The alert went without one; one is stored; the message that carried
    it is made to carry it, and no message is sent."""
    alert = await alerted_video(
        database, delivered_at=DELIVERED, summarized_at=None
    )
    sender = EditRecorder()
    stats = BotStats()

    await deliver(database, sender, stats)

    assert sender.texts == []
    assert await when_added(database, alert) is None

    await store_track(database, fake_video(1))
    await written(database, fake_video(1), text=SUMMARY, at=SUMMARIZED)

    await deliver(database, sender, stats)

    ((where, message_id, text),) = sender.texts
    assert (message_id, text) == (MESSAGE, message(1))
    assert (where.chat_id, where.topic_id) == (CHAT, TOPIC_EN)
    assert sender.messages == []
    assert (
        stats.summaries_in,
        stats.sent,
        stats.digested,
        stats.failed,
        stats.given_up,
    ) == (1, 0, 0, 0, 0)
    assert await when_added(database, alert) is not None


async def test_only_the_summary_is_added(database: Database) -> None:
    """The message as it was sent, with the two lines of the summary in
    their place. The video is as old as it was when the alert told of it,
    two hours, and not the five hours it is now."""
    alert = await alerted_video(
        database, delivered_at=DELIVERED, summarized_at=None
    )
    sent = await YoutubeQueue().render(
        database, claimed(alert, 1), topic(EN), now=DELIVERED
    )
    assert sent == message(1, summary=None)

    await store_track(database, fake_video(1))
    await written(database, fake_video(1), text=SUMMARY, at=SUMMARIZED)
    sender = EditRecorder()

    await deliver(database, sender, BotStats())

    ((_, _, text),) = sender.texts
    assert text == sent.replace(
        "\n\nhttps://", "\n\n📝 <i>An invented summary.</i>\n\nhttps://"
    )


# A Russian channel's video, its summary made from an English track as
# most of them are, and the same in Russian beside it where said.
async def a_russian_video(
    database: Database, *, in_russian: str | None = RUSSIAN
) -> int:
    """A `ru` channel's video with an alert about it, delivered to the
    Russian topic without a summary, and a summary of the video stored
    since — with the same in Russian beside it where ``in_russian`` is
    given. Returns the alert's id."""
    alert = await alerted_video(
        database, 1, lang=YtLang.RU, route=RU, summarized_at=None
    )
    await store_track(database, fake_video(1))
    await written(
        database,
        fake_video(1),
        text=SUMMARY,
        in_russian=in_russian,
        at=SUMMARIZED,
    )
    return alert


async def test_the_russian_topic_is_sent_the_russian_text(
    database: Database,
) -> None:
    """Where one is stored beside the summary, it is what the Russian
    topic quotes, and the English summary is not in the message."""
    alert = await a_russian_video(database)

    sent = await YoutubeQueue().render(
        database, claimed(alert, 1), topic(RU), now=DELIVERED
    )

    assert sent == message(1, summary=RUSSIAN)


async def test_the_english_topic_is_sent_the_english_summary(
    database: Database,
) -> None:
    """The same stored summary, to the topic that reads English."""
    alert = await a_russian_video(database)

    sent = await YoutubeQueue().render(
        database, claimed(alert, 1), topic(EN), now=DELIVERED
    )

    assert sent == message(1, summary=SUMMARY)


async def test_the_russian_topic_is_sent_the_english_summary_alone(
    database: Database,
) -> None:
    """A summary stored with no Russian text beside it, as every one was
    before there were two: the Russian topic carries it as it is."""
    alert = await a_russian_video(database, in_russian=None)

    sent = await YoutubeQueue().render(
        database, claimed(alert, 1), topic(RU), now=DELIVERED
    )

    assert sent == message(1, summary=SUMMARY)


async def test_a_russian_text_is_written_into_the_russian_topic_s_message(
    database: Database,
) -> None:
    """Stored after the alert went: the edit that writes the summary in
    writes the Russian text, and not the English summary."""
    await alerted_video(
        database, 1, lang=YtLang.RU, route=RU, summarized_at=None
    )
    sender = EditRecorder()

    await deliver(database, sender, BotStats())
    assert sender.texts == []

    await store_track(database, fake_video(1))
    await written(
        database,
        fake_video(1),
        text=SUMMARY,
        in_russian=RUSSIAN,
        at=SUMMARIZED,
    )

    await deliver(database, sender, BotStats())

    ((where, message_id, text),) = sender.texts
    assert (message_id, text) == (MESSAGE, message(1, summary=RUSSIAN))
    assert (where.chat_id, where.topic_id) == (CHAT, TOPIC_RU)
    assert sender.messages == []


# The chapter list of the first video's description, as its alert carries it.
CHAPTER_LIST = (
    "🕐 Таймкоды\n"
    '<a href="https://www.youtube.com/watch?v=fakeVid0001&amp;t=0">0:00</a>'
    " An invented opening\n"
    '<a href="https://www.youtube.com/watch?v=fakeVid0001&amp;t=90">1:30</a>'
    " An invented middle\n"
    '<a href="https://www.youtube.com/watch?v=fakeVid0001&amp;t=180">3:00</a>'
    " An invented end"
)


async def test_a_list_added_after_the_message_was_sent(
    database: Database,
) -> None:
    """The alert went while its video's description listed no chapters.
    The description lists chapters since, and a summary is stored since:
    written in, the summary brings the list with it — the message is drawn
    again from what is stored now."""
    alert = await alerted_video(
        database, delivered_at=DELIVERED, summarized_at=None
    )
    sent = await YoutubeQueue().render(
        database, claimed(alert, 1), topic(EN), now=DELIVERED
    )
    assert sent == message(1, summary=None)

    async with database.session() as session:
        await describe(session, 1, CHAPTERS)
    await store_track(database, fake_video(1))
    await written(database, fake_video(1), text=SUMMARY, at=SUMMARIZED)
    sender = EditRecorder()

    await deliver(database, sender, BotStats())

    assert rewritten(sender) == [(MESSAGE, message(1) + "\n\n" + CHAPTER_LIST)]
    assert sender.messages == []
    assert await when_added(database, alert) is not None


async def test_the_button_stays_under_a_message_given_a_summary(
    database: Database,
) -> None:
    """One message due both, its video's comments read and its summary
    stored since the alert went: the keyboard's edit and the text's are
    each made on it, once. Each asks for one thing — the text's names no
    keyboard, as `tests/test_bot_handlers.py` shows — so neither undoes
    the other."""
    await alerted_video(database, delivered_at=DELIVERED, stored=2)
    sender = EditRecorder()

    await deliver(database, sender, BotStats())

    assert [message_id for _, message_id, _ in sender.keyboards] == [MESSAGE]
    assert rewritten(sender) == [(MESSAGE, message(1))]


async def test_an_alert_sent_long_before_is_edited_as_a_later_one(
    database: Database,
) -> None:
    """What counts is the summary's moment against the delivery's, not a
    release: an alert that went twenty days before NOW is edited as one
    that went three hours before, and first, its delivery being older."""
    old = await alerted_video(
        database,
        1,
        delivered_at=NOW - timedelta(days=20),
        summarized_at=NOW - timedelta(days=19),
    )
    new = await alerted_video(database, 2)
    sender = EditRecorder()

    await deliver(database, sender, BotStats())

    assert len(sender.texts) == 2
    assert await when_added(database, old) is not None
    assert await when_added(database, new) is not None


async def test_two_alerts_sent_on_their_own_are_each_edited(
    database: Database,
) -> None:
    views = await alerted_video(database)
    likes = await another_alert(
        database, 1, message_id=MESSAGE + 1, delivered_at=DELIVERED
    )
    sender = EditRecorder()

    await deliver(database, sender, BotStats())

    assert [message_id for message_id, _ in rewritten(sender)] == [
        MESSAGE,
        MESSAGE + 1,
    ]
    assert await when_added(database, views) is not None
    assert await when_added(database, likes) is not None


# --- which message gets it ----------------------------------------------


async def test_an_alert_carried_by_a_digest_is_not_edited(
    database: Database,
) -> None:
    """Its video's summary is stored since, as its own alert's would be:
    the digest's message is left as it was sent, and nothing is sent."""
    digest = await alerted_video(database, delivery="digest")
    sender = EditRecorder()

    await deliver(database, sender, BotStats())

    assert sender.texts == []
    assert sender.messages == []
    assert await when_added(database, digest) is None


async def test_a_fold_is_not_edited(database: Database) -> None:
    """The fold was told through its head's message. The head's own video
    gets its summary written in; the folded alert's is not, however
    summarized its video is since. The fold being counted as the message
    is drawn again, the head's message comes to state it too."""
    head = await alerted_video(database, 1)
    fold = await alerted_video(database, 2, delivery="folded", message_id=None)
    async with database.session() as session:
        await session.execute(
            text("UPDATE yt_alerts SET folded_into = :head WHERE id = :fold"),
            {"head": head, "fold": fold},
        )
    sender = EditRecorder()

    await deliver(database, sender, BotStats())

    assert rewritten(sender) == [
        (
            MESSAGE,
            message(1)
            + "\n\n📶 Вместе с ним выше нормы ещё 1 видео канала — похоже, "
            "вырос охват всего канала, а не интерес к этому видео.",
        )
    ]
    assert await when_added(database, head) is not None
    assert await when_added(database, fold) is None


@pytest.mark.parametrize(
    "delivered",
    [
        {"message_id": None},
        {"delivery": "excluded", "message_id": None},
    ],
    ids=["message not recorded", "no topic takes it"],
)
async def test_no_other_alert_is_edited(
    database: Database, delivered: dict[str, Any]
) -> None:
    alert = await alerted_video(database, **delivered)
    sender = EditRecorder()

    await deliver(database, sender, BotStats())

    assert sender.texts == []
    assert sender.messages == []
    assert await when_added(database, alert) is None


async def test_each_topic_gets_its_summaries_in_its_own_messages(
    database: Database,
) -> None:
    """An alert's message is edited in the topic its alert went to."""
    await alerted_video(database, 1)
    await alerted_video(database, 2, lang=YtLang.RU, route=RU)
    sender = EditRecorder()

    await deliver(database, sender, BotStats())

    assert [(where.topic_id, text) for where, _, text in sender.texts] == [
        (TOPIC_EN, message(1)),
        (TOPIC_RU, message(2)),
    ]


# --- once, and what a failure costs --------------------------------------


async def test_the_summary_made_again_is_not_written_in(
    database: Database,
) -> None:
    """The video's track was replaced and it was summarized again: the
    message keeps the summary it was given, once."""
    alert = await alerted_video(database)
    await deliver(database, EditRecorder(), BotStats())
    await summarized_again(database, 1, at=NOW - timedelta(minutes=30))
    again = EditRecorder()

    await deliver(database, again, BotStats())

    assert again.texts == []
    assert await when_added(database, alert) is not None


async def test_the_bot_restarts_and_edits_nothing_again(
    database: Database,
) -> None:
    await alerted_video(database)
    await deliver(database, EditRecorder(), BotStats())
    again = EditRecorder()

    await deliver(database, again, BotStats())

    assert again.texts == []


async def test_the_edit_fails(database: Database) -> None:
    """The other alert's summary is still written in in that pass; the
    failed one's on a later pass, once."""
    older = await alerted_video(
        database, 1, delivered_at=DELIVERED - timedelta(hours=1)
    )
    newer = await alerted_video(database, 2)
    flaky = EditRecorder(fail_on=frozenset({1}))
    stats = BotStats()

    await deliver(database, flaky, stats)

    assert rewritten(flaky) == [(MESSAGE, message(2))]
    assert (stats.failed, stats.summaries_in) == (1, 1)
    assert await when_added(database, older) is None
    assert await when_added(database, newer) is not None

    retry = EditRecorder()
    await deliver(database, retry, BotStats())

    assert len(retry.texts) == 1
    assert flaky.attempts == 2


async def test_the_message_was_deleted(database: Database) -> None:
    """The chat no longer holds it: given up, marked, and never asked for
    again."""
    alert = await alerted_video(database)
    sender = EditRecorder(outcomes=[Edit.GONE])
    stats = BotStats()

    await deliver(database, sender, stats)

    assert len(sender.texts) == 1
    assert (stats.summaries_in, stats.given_up, stats.failed) == (0, 1, 0)
    assert await when_added(database, alert) is not None

    again = EditRecorder()
    await deliver(database, again, BotStats())
    assert again.texts == []


async def test_a_summary_already_in_the_message_counts_as_written_in(
    database: Database,
) -> None:
    """Two bots on one database, or a bot that died between an edit and
    its mark: Telegram's "not modified" is the summary there."""
    alert = await alerted_video(database)
    sender = EditRecorder(outcomes=[Edit.ALREADY])
    stats = BotStats()

    await deliver(database, sender, stats)

    assert (stats.summaries_in, stats.given_up) == (1, 0)
    assert await when_added(database, alert) is not None


async def test_no_more_than_a_pass_takes(database: Database) -> None:
    """Twelve due: ten in a pass, the delivery that has waited longest
    first, and the other two in the next. Each message carries its own
    video's summary."""
    for number in range(12):
        await alerted_video(
            database,
            number + 1,
            delivered_at=DELIVERED - timedelta(minutes=number),
            message_id=MESSAGE + number,
        )
    sender = EditRecorder()
    again = EditRecorder()

    await deliver(database, sender, BotStats())
    await deliver(database, again, BotStats())

    assert BATCH == 10
    assert [message_id for message_id, _ in rewritten(sender)] == [
        MESSAGE + number for number in range(11, 1, -1)
    ]
    assert [message_id for message_id, _ in rewritten(again)] == [
        MESSAGE + 1,
        MESSAGE,
    ]
    for message_id, carried in [*rewritten(sender), *rewritten(again)]:
        assert f"watch?v={fake_video(message_id - MESSAGE + 1)}" in carried
        assert "📝 <i>" in carried


def test_the_line_counts_the_summaries_written_in() -> None:
    assert "written in" not in BotStats().line()
    assert (
        BotStats(summaries_in=1).line()
        == "sent 0, digested 0, 1 summar(ies) written in"
    )
    assert (
        BotStats(summaries_in=2).line()
        == "sent 0, digested 0, 2 summar(ies) written in"
    )


# --- not an alert -------------------------------------------------------


def quiet_hours(monkeypatch: pytest.MonkeyPatch) -> None:
    """02:00 to 07:00 for YouTube's topics, the digest at nine: so a day
    is 07:00 to 02:00."""
    monkeypatch.setattr(settings, "youtube_alert_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "youtube_alert_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "youtube_alert_digest_hour", 9)


async def test_inside_quiet_hours(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The edit waits for no hour: nothing is sent, for it to be quiet
    about."""
    quiet_hours(monkeypatch)
    await alerted_video(database)
    night = EditRecorder()

    await deliver(database, night, BotStats(), now=NOW.replace(hour=3))

    assert rewritten(night) == [(MESSAGE, message(1))]
    assert night.messages == []


async def test_an_edit_counts_towards_no_cap(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the day's cap at one, an alert still goes out in a pass that
    wrote a summary in: the edit is no alert, and the edited one was
    delivered a day and more ago, outside what the cap counts."""
    monkeypatch.setattr(settings, "youtube_alert_daily_cap", 1)
    await alerted_video(database, 1, delivered_at=NOW - timedelta(hours=25))
    await a_video(
        database,
        2,
        lang=YtLang.EN,
        route=EN,
        delivery=None,
        message_id=None,
        delivered_at=None,
        stored=None,
    )
    sender = EditRecorder()
    stats = BotStats()

    await deliver(database, sender, stats)

    assert len(sender.texts) == 1
    assert stats.sent == 1
    assert len(sender.messages) == 1


async def test_the_day_summary_lists_the_alert_as_it_was_sent(
    database: Database,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The recap of a day in which a message was edited for a summary
    carries the alert alone, as every entry of a daily summary does."""
    quiet_hours(monkeypatch)
    await alerted_video(database)
    day = EditRecorder()
    await deliver(database, day, BotStats(), now=NOW.replace(hour=10))
    assert len(day.texts) == 1

    night = EditRecorder()
    stats = BotStats()
    await deliver(
        database, night, stats, now=(NOW + timedelta(days=1)).replace(hour=2)
    )

    assert stats.summaries == 1
    ((recap, _),) = night.messages
    assert "Сводка за" in recap
    assert "A fake video's title" in recap
    assert "📝" not in recap
    assert SUMMARY not in recap


async def test_an_entry_of_a_daily_summary_carries_no_chapter(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The video's description lists chapters, and the message that carried
    the alert to the topic carries them. The recap's entry carries the
    signal, the video with its channel and the link, and no chapter."""
    quiet_hours(monkeypatch)
    alert = await alerted_video(
        database, delivered_at=DELIVERED, summarized_at=None
    )
    async with database.session() as session:
        await describe(session, 1, CHAPTERS)
    sent = await YoutubeQueue().render(
        database, claimed(alert, 1), topic(EN), now=DELIVERED
    )
    assert sent == message(1, summary=None) + "\n\n" + CHAPTER_LIST

    night = EditRecorder()
    stats = BotStats()
    await deliver(
        database, night, stats, now=(NOW + timedelta(days=1)).replace(hour=2)
    )

    assert night.texts == []
    assert stats.summaries == 1
    ((recap, _),) = night.messages
    assert "Сводка за" in recap
    assert "A fake video's title" in recap
    assert fake_video(1) in recap
    assert "🕐 Таймкоды" not in recap
    assert "&amp;t=" not in recap
