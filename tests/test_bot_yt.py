"""YouTube's alerts: the queue, the topics, the wording.

Against a real Postgres, because routing is a join through the video to
its channel's current label, and an alert's life is a chain of cascades —
a fake would prove neither. Everything here is synthetic and looks it.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from test_bot_tg import Recorder
from yt_alert_seed import delivery_of, fake_video, seed_alert, seed_channel
from yt_summaries_seed import store_track, written

from itgraph.bot.app import BotStats, deliver_once
from itgraph.bot.destinations import (
    Destination,
    Platform,
)
from itgraph.bot.queues import TelegramQueue, YoutubeQueue
from itgraph.bot.render import (
    MESSAGE_LIMIT,
    SUMMARY_CHARS,
    render_youtube,
    units,
)
from itgraph.config import settings
from itgraph.db import yt_alerts
from itgraph.db.models import (
    YtAlertKind,
    YtAlertRoute,
    YtLang,
    YtSubtitleLang,
)
from itgraph.db.session import Database
from itgraph.db.yt_videos import remove_videos

NOW = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)
CHAT = -100000000000017
TOPIC_EN = 11
TOPIC_RU = 12


@pytest.fixture(autouse=True)
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """The chat and both YouTube topics, quiet hours off, the digest far."""
    monkeypatch.setattr(settings, "alert_chat_id", CHAT)
    monkeypatch.setattr(settings, "telegram_alert_topic", None)
    monkeypatch.setattr(settings, "youtube_alert_topic_en", TOPIC_EN)
    monkeypatch.setattr(settings, "youtube_alert_topic_ru", TOPIC_RU)
    monkeypatch.setattr(settings, "youtube_alert_quiet_from_hour", 0)
    monkeypatch.setattr(settings, "youtube_alert_quiet_to_hour", 0)
    monkeypatch.setattr(settings, "youtube_alert_digest_hour", 23)
    monkeypatch.setattr(settings, "youtube_alert_timezone", "UTC")


def topics(sender: Recorder) -> list[int | None]:
    return [destination.topic_id for _, destination in sender.messages]


async def deliver(
    database: Database, sender: Recorder, *, now: datetime = NOW
) -> BotStats:
    stats = BotStats()
    await deliver_once(database, sender, stats, now=now)
    return stats


# --- routing --------------------------------------------------------


async def test_each_language_goes_to_its_topic(database: Database) -> None:
    async with database.session() as session:
        en = await seed_channel(session, 1, lang=YtLang.EN, fetched_at=NOW)
        ru = await seed_channel(session, 2, lang=YtLang.RU, fetched_at=NOW)
        await seed_alert(session, channel_id=en, video=1, now=NOW)
        await seed_alert(session, channel_id=ru, video=2, now=NOW)
    sender = Recorder()

    await deliver(database, sender)

    assert sorted(topics(sender)) == [TOPIC_EN, TOPIC_RU]
    assert {d.chat_id for _, d in sender.messages} == {CHAT}
    async with database.session() as session:
        assert await delivery_of(session) == {
            fake_video(1): ("direct", "en"),
            fake_video(2): ("direct", "ru"),
        }


async def test_the_label_at_sending_decides(database: Database) -> None:
    """Relabelled while it waited for the digest: it follows the label."""
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        alert = await seed_alert(session, channel_id=channel, video=1, now=NOW)
        await session.execute(
            text("UPDATE yt_alerts SET held_at = :at WHERE id = :id"),
            {"at": NOW, "id": alert},
        )
        await session.execute(text("UPDATE yt_channels SET lang = 'ru'"))
    sender = Recorder()

    await deliver(database, sender, now=NOW.replace(hour=23, minute=30))

    assert topics(sender) == [TOPIC_RU]
    assert "📋" in sender.messages[0][0]
    async with database.session() as session:
        assert (await delivery_of(session))[fake_video(1)] == ("digest", "ru")


async def test_a_channel_out_of_scope_since_still_gets_its_alert(
    database: Database,
) -> None:
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.RU, fetched_at=NOW
        )
        await seed_alert(session, channel_id=channel, video=1, now=NOW)
        await session.execute(
            text(
                "UPDATE yt_channels SET status = 'rejected', "
                "reject_reason = 'not_it'"
            )
        )
    sender = Recorder()

    await deliver(database, sender)

    assert topics(sender) == [TOPIC_RU]


async def test_another_language_is_excluded_not_sent(
    database: Database,
) -> None:
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        head = await seed_alert(session, channel_id=channel, video=1, now=NOW)
        await seed_alert(
            session, channel_id=channel, video=2, now=NOW, folded_into=head
        )
        await session.execute(text("UPDATE yt_channels SET lang = 'other'"))
    sender = Recorder()

    stats = await deliver(database, sender)

    assert sender.messages == []
    assert stats.excluded == 1
    async with database.session() as session:
        assert await delivery_of(session) == {
            fake_video(1): ("excluded", None),
            fake_video(2): ("excluded", None),
        }
        assert (await yt_alerts.outstanding(session)).total == 0
        totals, _ = await yt_alerts.route_counts(session, failing_after=3)
    assert totals["excluded"] == 1


async def test_a_video_no_inventory_channel_owns_is_excluded(
    database: Database,
) -> None:
    """Reattributed by YouTube to a channel not in the inventory: there is
    no label to route by, and waiting forever would read as stuck."""
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await seed_alert(session, channel_id=channel, video=1, now=NOW)
        await session.execute(
            text(
                "UPDATE yt_raw_videos SET payload = jsonb_set(payload, "
                "'{snippet,channelId}', '\"UCfakeChannel99999999999\"')"
            )
        )
    sender = Recorder()

    await deliver(database, sender)

    assert sender.messages == []
    async with database.session() as session:
        assert (await delivery_of(session))[fake_video(1)][0] == "excluded"


async def test_without_youtube_configured_nothing_is_sent(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "alert_chat_id", None)
    monkeypatch.setattr(settings, "telegram_alert_topic", None)
    monkeypatch.setattr(settings, "youtube_alert_topic_en", None)
    monkeypatch.setattr(settings, "youtube_alert_topic_ru", None)
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await seed_alert(session, channel_id=channel, video=1, now=NOW)
    sender = Recorder()

    await deliver(database, sender)

    assert sender.messages == []
    async with database.session() as session:
        assert (await yt_alerts.outstanding(session)).total == 1


# --- each destination's account -------------------------------------


async def test_one_topics_cap_spends_nothing_of_the_other(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "youtube_alert_daily_cap", 1)
    async with database.session() as session:
        en = await seed_channel(session, 1, lang=YtLang.EN, fetched_at=NOW)
        ru = await seed_channel(session, 2, lang=YtLang.RU, fetched_at=NOW)
        for video in (1, 2):
            await seed_alert(session, channel_id=en, video=video, now=NOW)
        await seed_alert(session, channel_id=ru, video=3, now=NOW)
    sender = Recorder()

    await deliver(database, sender)

    assert sorted(topics(sender)) == [TOPIC_EN, TOPIC_RU]
    async with database.session() as session:
        _, waiting = await yt_alerts.route_counts(session, failing_after=3)
    assert waiting[YtAlertRoute.EN].held == 1
    assert waiting[YtAlertRoute.RU].undelivered == 0


async def test_telegrams_cap_spends_nothing_of_youtubes(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A burst on Telegram does not hold YouTube's alerts back."""
    from test_tg_alerts_db import seed

    from itgraph.db.tg_alerts import raise_cascades
    from itgraph.tg.alerts.cascade import Cascade

    monkeypatch.setattr(settings, "alert_chat_id", 4242)
    monkeypatch.setattr(settings, "alert_daily_cap", 1)
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 0)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 0)
    monkeypatch.setattr(settings, "alert_digest_hour", 23)
    monkeypatch.setattr(settings, "watch_timezone", "UTC")
    await seed(database, reposters=3)
    async with database.session() as session:
        await raise_cascades(
            session,
            [
                Cascade(post_key=(1000000001, 500), band=2, value=2),
                Cascade(post_key=(1000000001, 500), band=3, value=3),
            ],
        )
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await seed_alert(session, channel_id=channel, video=1, now=NOW)
    sender = Recorder()

    await deliver(database, sender)

    platforms = [d.platform for _, d in sender.messages]
    assert platforms.count(Platform.TELEGRAM) == 1
    assert platforms.count(Platform.YOUTUBE) == 1


async def test_each_topic_gets_a_summary_of_its_own(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "youtube_alert_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "youtube_alert_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "youtube_alert_digest_hour", 9)
    night = NOW.replace(hour=3)
    async with database.session() as session:
        en = await seed_channel(session, 1, lang=YtLang.EN, fetched_at=night)
        ru = await seed_channel(session, 2, lang=YtLang.RU, fetched_at=night)
        await seed_alert(session, channel_id=en, video=1, now=night)
        await seed_alert(session, channel_id=en, video=2, now=night)
        await seed_alert(session, channel_id=ru, video=3, now=night)
    sender = Recorder()
    stats = BotStats()
    await deliver_once(database, sender, stats, now=night)
    assert sender.messages == []

    await deliver_once(database, sender, stats, now=NOW.replace(hour=9))

    by_topic = {d.topic_id: text for text, d in sender.messages}
    assert sorted(by_topic) == [TOPIC_EN, TOPIC_RU]
    assert "2 оповещение" in by_topic[TOPIC_EN]
    assert by_topic[TOPIC_EN].count("https://www.youtube.com/watch?v=") == 2
    assert fake_video(3) in by_topic[TOPIC_RU]
    assert fake_video(3) not in by_topic[TOPIC_EN]


# --- failing and missing --------------------------------------------


class RefusesTopic(Recorder):
    """Telegram refusing one topic, as a deleted one is refused."""

    def __init__(self, topic: int) -> None:
        super().__init__()
        self.topic = topic

    async def send(self, text: str, *, destination: Destination) -> None:
        if destination.topic_id == self.topic:
            raise RuntimeError("Bad Request: message thread not found")
        return await super().send(text, destination=destination)


async def test_a_refused_topic_fails_and_goes_nowhere_else(
    database: Database,
) -> None:
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await seed_alert(session, channel_id=channel, video=1, now=NOW)
    sender = RefusesTopic(TOPIC_EN)

    for _ in range(3):
        await deliver(database, sender)

    assert sender.messages == []
    async with database.session() as session:
        assert await yt_alerts.failing(session, attempts=3) == 1
        _, waiting = await yt_alerts.route_counts(session, failing_after=3)
    assert waiting[YtAlertRoute.EN].failing == 1
    assert waiting[YtAlertRoute.RU].failing == 0


async def test_an_old_channel_payload_still_names_the_channel(
    database: Database,
) -> None:
    async with database.session() as session:
        channel = await seed_channel(
            session,
            1,
            lang=YtLang.EN,
            fetched_at=NOW - timedelta(days=31),
            title="A stale fake channel",
        )
        await seed_alert(session, channel_id=channel, video=1, now=NOW)
    sender = Recorder()

    await deliver(database, sender)

    ((message, _),) = sender.messages
    assert "A stale fake channel" in message
    assert "<b>A fake video's title</b>" in message


async def test_an_old_video_payload_is_shown(database: Database) -> None:
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await seed_alert(
            session,
            channel_id=channel,
            video=1,
            now=NOW,
            fetched_ago=timedelta(days=31),
        )
    sender = Recorder()

    await deliver(database, sender)

    ((message, _),) = sender.messages
    assert "<b>A fake video's title</b>" in message


# --- the queue's life -----------------------------------------------


async def test_an_alert_goes_when_youtube_stops_returning_its_video(
    database: Database,
) -> None:
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await seed_alert(session, channel_id=channel, video=1, now=NOW)
        await remove_videos(session, [fake_video(1)])
        assert await delivery_of(session) == {}


async def test_a_head_takes_its_folds(database: Database) -> None:
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        head = await seed_alert(session, channel_id=channel, video=1, now=NOW)
        for video in (2, 3):
            await seed_alert(
                session,
                channel_id=channel,
                video=video,
                now=NOW,
                folded_into=head,
            )
        await remove_videos(session, [fake_video(1)])
        assert await delivery_of(session) == {}


async def test_the_head_is_told_and_its_folds_settled(
    database: Database,
) -> None:
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.RU, fetched_at=NOW
        )
        head = await seed_alert(session, channel_id=channel, video=1, now=NOW)
        for video in (2, 3):
            await seed_alert(
                session,
                channel_id=channel,
                video=video,
                now=NOW,
                folded_into=head,
            )
    sender = Recorder()

    await deliver(database, sender)

    ((message, _),) = sender.messages
    assert message == (
        "👁 Просмотры — намного выше обычного (z 4.2)\n"
        "<b>A fake video's title</b> — A fake channel 1 · опубликовано "
        "5 ч 00 мин назад\n\n"
        "https://www.youtube.com/watch?v=fakeVid0001\n\n"
        "📶 Вместе с ним выше нормы ещё 2 видео канала — похоже, вырос "
        "охват всего канала, а не интерес к этому видео."
    )
    async with database.session() as session:
        assert set((await delivery_of(session)).values()) == {
            ("direct", "ru"),
            ("folded", "ru"),
        }


async def test_routes_are_claimed_apart(database: Database) -> None:
    async with database.session() as session:
        en = await seed_channel(session, 1, lang=YtLang.EN, fetched_at=NOW)
        ru = await seed_channel(session, 2, lang=YtLang.RU, fetched_at=NOW)
        await seed_alert(session, channel_id=en, video=1, now=NOW)
        await seed_alert(session, channel_id=ru, video=2, now=NOW)

        claimed = await yt_alerts.claim(
            session, YtAlertRoute.RU, held=False, limit=None
        )

    assert [alert.video_id for alert in claimed] == [fake_video(2)]


# --- the wording ----------------------------------------------------


def youtube(**overrides: object) -> str:
    kwargs: dict[str, object] = {
        "kind": YtAlertKind.VIEWS_SPIKE,
        "video_id": "fakeVid0001",
        "title": "A fake video's title",
        "channel_title": "A fake channel",
        "started_at": NOW - timedelta(hours=5),
        "z": 4.2,
        "now": NOW,
    }
    kwargs.update(overrides)
    return render_youtube(**kwargs)  # type: ignore[arg-type]


HEADLINE = "👁 Просмотры — намного выше обычного (z 4.2)"
ABOUT = (
    "<b>A fake video's title</b> — A fake channel · опубликовано "
    "5 ч 00 мин назад"
)
LINK = "https://www.youtube.com/watch?v=fakeVid0001"


def test_a_views_alert_is_the_signal_the_video_and_the_link() -> None:
    assert youtube() == f"{HEADLINE}\n{ABOUT}\n\n{LINK}"


def test_a_likes_alert_opens_with_likes() -> None:
    assert youtube(kind=YtAlertKind.LIKE_SPIKE, z=7.1) == (
        f"👍 Лайки — исключительно много (z 7.1)\n{ABOUT}\n\n{LINK}"
    )


def test_a_comment_alert_states_its_count() -> None:
    assert youtube(
        kind=YtAlertKind.COMMENT_SPIKE, observed=117, expected=0.5
    ) == (
        "💬 Комментарии — 117, обычно меньше одного (z 4.2)\n"
        f"{ABOUT}\n\n{LINK}"
    )


def test_a_stored_summary_is_quoted_before_the_link() -> None:
    assert youtube(summary="A fake summary of the video.") == (
        f"{HEADLINE}\n{ABOUT}\n\n📝 <i>A fake summary of the video.</i>\n\n"
        f"{LINK}"
    )


def test_a_broadcasts_age_counts_from_its_start() -> None:
    """The evidence hands over the actual start where there is one."""
    assert youtube(started_at=NOW - timedelta(hours=2)) == (
        f"{HEADLINE}\n"
        "<b>A fake video's title</b> — A fake channel · опубликовано "
        "2 ч 00 мин назад\n\n"
        f"{LINK}"
    )


def test_a_title_a_channel_and_a_summary_are_escaped() -> None:
    """Each inside its own tag: a message Telegram refuses is refused on
    every retry, for as long as the alert lives."""
    assert youtube(
        title="Tips & <tricks>",
        channel_title="R&D",
        summary="A <fake> & short one.",
    ) == (
        f"{HEADLINE}\n"
        "<b>Tips &amp; &lt;tricks&gt;</b> — R&amp;D · опубликовано "
        "5 ч 00 мин назад\n\n"
        "📝 <i>A &lt;fake&gt; &amp; short one.</i>\n\n"
        f"{LINK}"
    )


def test_the_longest_alert_is_sent_whole() -> None:
    """The longest title and channel, a summary at its bound and a fold
    note: all of it. A message that does not fit is given up from its
    end, and the end is the link."""
    text = youtube(
        title="T" * 100,
        channel_title="C" * 50,
        folded=999,
        z=40.0,
        summary="S" * SUMMARY_CHARS,
    )

    assert units(text) <= MESSAGE_LIMIT
    assert text.endswith(
        f"{LINK}\n\n📶 Вместе с ним выше нормы ещё 999 видео канала — "
        "похоже, вырос охват всего канала, а не интерес к этому видео."
    )


def test_a_summary_past_its_bound_is_cut_and_the_link_kept() -> None:
    assert youtube(summary="S" * (SUMMARY_CHARS + 1)) == (
        f"{HEADLINE}\n{ABOUT}\n\n📝 <i>{'S' * (SUMMARY_CHARS - 1)}…</i>\n\n"
        f"{LINK}"
    )


def test_a_summary_of_two_paragraphs_reads_as_one() -> None:
    assert youtube(summary="First paragraph.\n\nSecond   paragraph.") == (
        f"{HEADLINE}\n{ABOUT}\n\n"
        "📝 <i>First paragraph. Second paragraph.</i>\n\n"
        f"{LINK}"
    )


async def test_the_evidence_takes_a_broadcasts_start(
    database: Database,
) -> None:
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        alert = await seed_alert(session, channel_id=channel, video=1, now=NOW)
        started = NOW - timedelta(hours=2)
        await session.execute(
            text(
                "UPDATE yt_raw_videos SET payload = payload || "
                "jsonb_build_object('liveStreamingDetails', "
                "jsonb_build_object('actualStartTime', CAST(:at AS text)))"
            ),
            {"at": started.isoformat()},
        )
        (pending,) = await yt_alerts.claim(
            session, YtAlertRoute.EN, held=False, limit=None
        )
        evidence = await yt_alerts.yt_alert_evidence(session, pending)

    assert pending.id == alert
    assert evidence is not None
    assert evidence.started_at == started


def test_the_queues_know_their_platforms() -> None:
    assert TelegramQueue.platform is Platform.TELEGRAM
    assert YoutubeQueue.platform is Platform.YOUTUBE


# --- the summary ----------------------------------------------------


SUMMARY = "A fake summary of the video."

# The alert the seeders make, as it goes to its topic: alone, and with
# the summary of its video quoted.
VIDEO_LINE = (
    "<b>A fake video's title</b> — A fake channel 1 · опубликовано "
    "5 ч 00 мин назад"
)
ALONE = f"{HEADLINE}\n{VIDEO_LINE}\n\n{LINK}"
WITH_SUMMARY = f"{HEADLINE}\n{VIDEO_LINE}\n\n📝 <i>{SUMMARY}</i>\n\n{LINK}"


async def test_an_alert_carries_the_summary_stored_while_it_waited(
    database: Database,
) -> None:
    """Raised while its video had no summary, and one stored before the
    bot ran: read when the message is rendered, the alert carries it."""
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await seed_alert(session, channel_id=channel, video=1, now=NOW)
    await store_track(database, fake_video(1))
    await written(
        database, fake_video(1), text=SUMMARY, at=NOW - timedelta(minutes=30)
    )
    sender = Recorder()

    await deliver(database, sender)

    ((message, _),) = sender.messages
    assert message == WITH_SUMMARY


async def test_no_summary_gives_the_alert_alone_and_nothing_follows(
    database: Database,
) -> None:
    """A video with no summary gives the alert alone — and one stored
    after the alert was sent is answered by nothing."""
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await seed_alert(session, channel_id=channel, video=1, now=NOW)
    sender = Recorder()

    await deliver(database, sender)

    assert [message for message, _ in sender.messages] == [ALONE]

    await store_track(database, fake_video(1))
    await written(database, fake_video(1), text=SUMMARY)

    await deliver(database, sender)

    assert len(sender.messages) == 1


async def test_an_english_summary_reaches_the_russian_topic(
    database: Database,
) -> None:
    """A Russian channel's video, summarized from the English track it
    has: the alert goes by the channel's label and carries the summary as
    it is stored."""
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.RU, fetched_at=NOW
        )
        await seed_alert(session, channel_id=channel, video=1, now=NOW)
    await store_track(database, fake_video(1), lang=YtSubtitleLang.EN)
    await written(database, fake_video(1), text=SUMMARY)
    sender = Recorder()

    await deliver(database, sender)

    ((message, destination),) = sender.messages
    assert destination.topic_id == TOPIC_RU
    assert message == WITH_SUMMARY


async def test_each_entry_of_a_digest_is_an_alert_of_its_own(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No one line for a whole digest: each entry links its own video and
    quotes the summary of that video, where it has one."""
    monkeypatch.setattr(settings, "youtube_alert_digest_hour", 9)
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        for video in (1, 2, 3):
            alert = await seed_alert(
                session, channel_id=channel, video=video, now=NOW
            )
            await session.execute(
                text("UPDATE yt_alerts SET held_at = :at WHERE id = :id"),
                {"at": NOW, "id": alert},
            )
    for video in (1, 3):
        await store_track(database, fake_video(video))
        await written(database, fake_video(video), text=SUMMARY)
    sender = Recorder()

    await deliver(database, sender, now=NOW.replace(hour=9, minute=5))

    def entry(number: int, summary: str | None = None) -> str:
        quoted = f"📝 <i>{summary}</i>\n\n" if summary else ""
        return (
            f"{HEADLINE}\n<b>A fake video's title</b> — A fake channel 1 · "
            f"опубликовано 2 ч 05 мин назад\n\n{quoted}"
            f"https://www.youtube.com/watch?v={fake_video(number)}"
        )

    ((message, destination),) = sender.messages
    assert destination == replace(destination, topic_id=TOPIC_EN)
    assert message == "\n\n———\n\n".join(
        [
            "📋 За прошедший период — 3 оповещение(й)\n\n" + entry(1, SUMMARY),
            entry(2),
            entry(3, SUMMARY),
        ]
    )


async def test_an_alert_keeps_the_id_of_the_message_that_carried_it(
    database: Database,
) -> None:
    """What the top comments of its video are answered under: each alert,
    the message that went to its own topic."""
    async with database.session() as session:
        en = await seed_channel(session, 1, lang=YtLang.EN, fetched_at=NOW)
        ru = await seed_channel(session, 2, lang=YtLang.RU, fetched_at=NOW)
        await seed_alert(session, channel_id=en, video=1, now=NOW)
        await seed_alert(session, channel_id=ru, video=2, now=NOW)
    sender = Recorder()

    await deliver(database, sender)

    assert [destination.topic_id for _, destination in sender.messages] == [
        TOPIC_EN,
        TOPIC_RU,
    ]
    async with database.session() as session:
        carried = dict(
            (
                await session.execute(
                    text("SELECT video_id, message_id FROM yt_alerts")
                )
            ).all()
        )
    # The recorder's ids are its calls' numbers: the English topic's
    # message went first.
    assert carried == {fake_video(1): 1, fake_video(2): 2}


async def test_every_alert_of_a_digest_part_keeps_that_parts_id(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A part is one message, and each alert it carried is answered under
    that message."""
    monkeypatch.setattr(settings, "youtube_alert_digest_hour", 9)
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        for video in range(1, 31):
            alert = await seed_alert(
                session,
                channel_id=channel,
                video=video,
                now=NOW,
                title="A fake video's long title, to fill a digest part ",
            )
            await session.execute(
                text("UPDATE yt_alerts SET held_at = :at WHERE id = :id"),
                {"at": NOW, "id": alert},
            )
    sender = Recorder()

    await deliver(database, sender, now=NOW.replace(hour=9, minute=5))

    assert len(sender.messages) > 1
    async with database.session() as session:
        carried = (
            await session.execute(
                text("SELECT video_id, message_id FROM yt_alerts")
            )
        ).all()
    assert len(carried) == 30
    for video, message_id in carried:
        assert f"watch?v={video}" in sender.messages[message_id - 1][0]


async def test_an_alert_row_holds_nothing_youtube_said(
    database: Database,
) -> None:
    async with database.session() as session:
        columns = set(
            await session.scalars(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'yt_alerts'"
                )
            )
        )

    assert columns == {
        "id",
        "kind",
        "video_id",
        "scored_at",
        "band",
        "value",
        "expected",
        "raised_at",
        "held_at",
        "delivered_at",
        "delivery",
        "route",
        "attempts",
        "last_error",
        "folded_into",
        # The bot's: the message that carried the alert, and when it was
        # answered with the video's top comments — an id and a moment.
        "message_id",
        "comments_sent_at",
    }


async def test_a_comment_alert_counts_from_the_reading_it_was_scored_on(
    database: Database,
) -> None:
    """The count that crossed, not the newest: the score is about it."""
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await seed_alert(
            session,
            channel_id=channel,
            video=1,
            now=NOW,
            kind=YtAlertKind.COMMENT_SPIKE,
            expected=0.5,
            readings=(
                (timedelta(hours=2), 100, 1, 17),
                (timedelta(minutes=15), 900, 9, 40),
            ),
        )
    sender = Recorder()

    await deliver(database, sender)

    ((message, _),) = sender.messages
    assert message == (
        "💬 Комментарии — 17, обычно меньше одного (z 4.2)\n"
        f"{VIDEO_LINE}\n\n{LINK}"
    )
