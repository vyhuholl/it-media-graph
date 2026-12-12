"""YouTube's alerts: the queue, the topics, the wording.

Against a real Postgres, because routing is a join through the video to
its channel's current label, and an alert's life is a chain of cascades —
a fake would prove neither. Everything here is synthetic and looks it.
"""

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from test_bot_tg import Recorder
from yt_alert_seed import (
    CHAPTERS,
    delivery_of,
    describe,
    fake_video,
    seed_alert,
    seed_channel,
)
from yt_summaries_seed import store_track, written

from itgraph.bot import render
from itgraph.bot.app import BotStats, deliver_once
from itgraph.bot.destinations import (
    Destination,
    Platform,
)
from itgraph.bot.queues import TelegramQueue, YoutubeQueue
from itgraph.bot.render import (
    ENTITIES_PER_MESSAGE,
    ENTRY_LIMIT,
    MESSAGE_LIMIT,
    SEPARATOR,
    SUMMARY_CHARS,
    entities,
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
from itgraph.derive.yt_videos import Chapter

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


async def test_the_evidence_carries_the_chapters_the_description_lists(
    database: Database,
) -> None:
    """Read from the stored description, as the title and the summary are;
    and none where the description lists none."""
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await seed_alert(session, channel_id=channel, video=1, now=NOW)
        await seed_alert(session, channel_id=channel, video=2, now=NOW)
        await describe(session, 1, CHAPTERS)
        first, second = await yt_alerts.claim(
            session, YtAlertRoute.EN, held=False, limit=None
        )
        listed = await yt_alerts.yt_alert_evidence(session, first)
        bare = await yt_alerts.yt_alert_evidence(session, second)

    assert listed is not None
    assert listed.chapters == (
        Chapter(seconds=0, stamp="0:00", title="An invented opening"),
        Chapter(seconds=90, stamp="1:30", title="An invented middle"),
        Chapter(seconds=180, stamp="3:00", title="An invented end"),
    )
    assert bare is not None
    assert bare.chapters == ()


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


async def test_a_video_with_no_summary_gives_the_alert_alone(
    database: Database,
) -> None:
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await seed_alert(session, channel_id=channel, video=1, now=NOW)
    sender = Recorder()

    await deliver(database, sender)

    assert [message for message, _ in sender.messages] == [ALONE]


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


# --- the chapter list ----------------------------------------------------
#
# The scenarios of "An Alert Carries The Chapter List Of Its Video's
# Description" and "A Chapter List Is Cut At Thirty Lines Or A Thousand
# Characters" (youtube-alerts): first the wording's, on lists handed to the
# renderer; then the delivery's, on descriptions a stored payload holds.

HEADING = "🕐 Таймкоды"


def chapters(count: int, title: str | None = None) -> list[Chapter]:
    """``count`` chapters of the suite's own, a minute apart from 0:00,
    each titled as ``title`` says — ``{n}`` its number — where it says."""
    return [
        Chapter(
            seconds=60 * number,
            stamp=f"{number // 60:02d}:{number % 60:02d}",
            title=(
                title if title is not None else "An invented chapter {n}"
            ).format(n=number + 1),
        )
        for number in range(count)
    ]


# How the last line of a cut list counts, in the forms Russian puts it.
LEFT_OUT = {
    1: "…и ещё 1 таймкод",
    2: "…и ещё 2 таймкода",
    3: "…и ещё 3 таймкода",
    4: "…и ещё 4 таймкода",
    9: "…и ещё 9 таймкодов",
    12: "…и ещё 12 таймкодов",
    31: "…и ещё 31 таймкод",
    45: "…и ещё 45 таймкодов",
    46: "…и ещё 46 таймкодов",
}


def listed(
    read: Sequence[Chapter], *, video: str = "fakeVid0001", left: int = 0
) -> str:
    """The list an alert about ``video`` carries for ``read``: the
    heading, a line a chapter, and the last line where ``left`` are out."""
    lines = [HEADING]
    for chapter in read:
        line = (
            f'<a href="https://www.youtube.com/watch?v={video}'
            f'&amp;t={chapter.seconds}">{chapter.stamp}</a>'
        )
        lines.append(f"{line} {chapter.title}" if chapter.title else line)
    if left:
        lines.append(LEFT_OUT[left])
    return "\n".join(lines)


def test_a_video_that_lists_chapters() -> None:
    """After the link: each timestamp as its author wrote it, a link to
    that moment of the video, and its chapter's title."""
    read = [
        Chapter(seconds=0, stamp="0:00", title="An invented opening"),
        Chapter(seconds=376, stamp="06:16", title="An invented guest"),
        Chapter(seconds=4565, stamp="1:16:05", title="An invented topic"),
        Chapter(seconds=2712, stamp="45:12", title="An invented aside"),
        Chapter(seconds=59, stamp="00:59", title="An invented end"),
    ]

    assert youtube(chapters=read) == (
        f"{HEADLINE}\n{ABOUT}\n\n{LINK}\n\n"
        "🕐 Таймкоды\n"
        '<a href="https://www.youtube.com/watch?v=fakeVid0001&amp;t=0">0:00</a>'
        " An invented opening\n"
        '<a href="https://www.youtube.com/watch?v=fakeVid0001&amp;t=376">'
        "06:16</a> An invented guest\n"
        '<a href="https://www.youtube.com/watch?v=fakeVid0001&amp;t=4565">'
        "1:16:05</a> An invented topic\n"
        '<a href="https://www.youtube.com/watch?v=fakeVid0001&amp;t=2712">'
        "45:12</a> An invented aside\n"
        '<a href="https://www.youtube.com/watch?v=fakeVid0001&amp;t=59">00:59</a>'
        " An invented end"
    )


def test_a_chapter_without_a_title_is_its_timestamp_alone() -> None:
    read = [
        Chapter(seconds=0, stamp="0:00", title="An invented opening"),
        Chapter(seconds=90, stamp="1:30", title=""),
        Chapter(seconds=180, stamp="3:00", title="An invented end"),
    ]

    assert youtube(chapters=read) == (
        f"{HEADLINE}\n{ABOUT}\n\n{LINK}\n\n🕐 Таймкоды\n"
        '<a href="https://www.youtube.com/watch?v=fakeVid0001&amp;t=0">0:00</a>'
        " An invented opening\n"
        '<a href="https://www.youtube.com/watch?v=fakeVid0001&amp;t=90">1:30</a>\n'
        '<a href="https://www.youtube.com/watch?v=fakeVid0001&amp;t=180">3:00</a>'
        " An invented end"
    )


def test_chapters_and_a_summary() -> None:
    """The summary between the video and the link; the list after it."""
    assert youtube(
        summary="A fake summary of the video.", chapters=chapters(3)
    ) == (
        f"{HEADLINE}\n{ABOUT}\n\n📝 <i>A fake summary of the video.</i>\n\n"
        f"{LINK}\n\n{listed(chapters(3))}"
    )


FOLD = (
    "📶 Вместе с ним выше нормы ещё {n} видео канала — похоже, вырос охват "
    "всего канала, а не интерес к этому видео."
)


def test_chapters_and_a_fold() -> None:
    assert youtube(folded=2, chapters=chapters(3)) == (
        f"{HEADLINE}\n{ABOUT}\n\n{LINK}\n\n{listed(chapters(3))}"
        f"\n\n{FOLD.format(n=2)}"
    )


def test_a_title_with_markup_characters() -> None:
    """Shown as it is written — escaped, as all of a video is — and its
    link whole: a message Telegram refuses is refused on every retry."""
    read = [Chapter(seconds=376, stamp="06:16", title="Q&A <live>")]

    assert youtube(chapters=read) == (
        f"{HEADLINE}\n{ABOUT}\n\n{LINK}\n\n🕐 Таймкоды\n"
        '<a href="https://www.youtube.com/watch?v=fakeVid0001&amp;t=376">'
        "06:16</a> Q&amp;A &lt;live&gt;"
    )


def test_past_the_bound_of_lines() -> None:
    assert youtube(chapters=chapters(61)) == (
        f"{HEADLINE}\n{ABOUT}\n\n{LINK}\n\n{listed(chapters(30), left=31)}"
    )


@pytest.mark.parametrize(
    ("count", "left"),
    [(4, 1), (5, 2), (15, 12)],
)
def test_the_last_line_counts_in_the_forms_russian_puts_it(
    monkeypatch: pytest.MonkeyPatch, count: int, left: int
) -> None:
    """Three lines a list, for this test alone: what its last line says of
    the rest."""
    monkeypatch.setattr(render, "CHAPTER_LINES", 3)

    assert youtube(chapters=chapters(count)).endswith(
        f"\n{listed(chapters(3), left=left)}"
    )


def test_past_the_bound_of_length() -> None:
    """Twenty chapters longer together than a thousand characters: as many
    as fit, the heading and the last line counted in. Twelve lines would
    fit, was the last line left out of the count."""
    long = "T" * 74

    assert youtube(chapters=chapters(20, long)) == (
        f"{HEADLINE}\n{ABOUT}\n\n{LINK}\n\n{listed(chapters(11, long), left=9)}"
    )


def test_a_long_title() -> None:
    title = "Word " * 18

    assert youtube(
        chapters=[Chapter(seconds=0, stamp="0:00", title=title)]
    ) == (
        f"{HEADLINE}\n{ABOUT}\n\n{LINK}\n\n🕐 Таймкоды\n"
        '<a href="https://www.youtube.com/watch?v=fakeVid0001&amp;t=0">0:00</a> '
        + "Word " * 15
        + "Word…"
    )


def test_a_list_and_a_long_summary() -> None:
    """A summary at its bound, a fold note and thirty lines: the list takes
    only the room the rest of the message leaves under the alert's own
    bound, its links' markup counted — twenty-six bare timestamps here —
    and its last line counts those with the rest. The note stays last."""
    text = youtube(
        summary="S" * SUMMARY_CHARS, folded=999, chapters=chapters(30, "")
    )

    assert text == (
        f"{HEADLINE}\n{ABOUT}\n\n📝 <i>{'S' * SUMMARY_CHARS}</i>\n\n"
        f"{LINK}\n\n{listed(chapters(26, ''), left=4)}\n\n{FOLD.format(n=999)}"
    )
    assert units(text) <= ENTRY_LIMIT
    # One line more, and the message would pass its bound.
    longer = text.replace(
        listed(chapters(26, ""), left=4), listed(chapters(27, ""), left=3)
    )
    assert units(longer) > ENTRY_LIMIT


def test_the_longest_alert_with_a_list_is_sent_whole() -> None:
    """The longest title and channel, a summary at its bound, a fold note,
    and a list cut at each of its three bounds — sixty-one chapters that
    pass the thirty lines, then the thousand, then the room. All of it:
    the link, the list's last line, and the note after it, the message
    within one alert's bound and within the bound on entities."""
    long = "T" * 43
    text = youtube(
        title="T" * 100,
        channel_title="C" * 50,
        folded=999,
        z=40.0,
        summary="S" * SUMMARY_CHARS,
        chapters=chapters(61, long),
    )
    assert text.count("<a href=") == 15

    assert text == (
        f"👁 Просмотры — исключительно много (z 40.0)\n"
        f"<b>{'T' * 100}</b> — {'C' * 50} · опубликовано 5 ч 00 мин назад\n\n"
        f"📝 <i>{'S' * SUMMARY_CHARS}</i>\n\n"
        f"{LINK}\n\n{listed(chapters(15, long), left=46)}\n\n{FOLD.format(n=999)}"
    )
    assert units(text) <= ENTRY_LIMIT
    assert entities(text) <= ENTITIES_PER_MESSAGE
    # One line more, and the message would pass its bound.
    longer = text.replace(
        listed(chapters(15, long), left=46),
        listed(chapters(16, long), left=45),
    )
    assert units(longer) > ENTRY_LIMIT


# What a description of the suite's lists, and what is read from it.
READ = (
    Chapter(seconds=0, stamp="0:00", title="An invented opening"),
    Chapter(seconds=90, stamp="1:30", title="An invented middle"),
    Chapter(seconds=180, stamp="3:00", title="An invented end"),
)
ANOTHER_LISTED = (
    "0:00 Another invented opening\n"
    "2:00 Another invented middle\n"
    "4:00 Another invented end"
)
ANOTHER = (
    Chapter(seconds=0, stamp="0:00", title="Another invented opening"),
    Chapter(seconds=120, stamp="2:00", title="Another invented middle"),
    Chapter(seconds=240, stamp="4:00", title="Another invented end"),
)


def a_description(count: int) -> str:
    """A description listing ``count`` chapters of the suite's own, a
    minute apart — as ``read_from_a_description`` reads it."""
    return "\n".join(
        f"{c.stamp} {c.title}" for c in read_from_a_description(count)
    )


def read_from_a_description(count: int) -> tuple[Chapter, ...]:
    return tuple(
        Chapter(
            seconds=60 * number,
            stamp=f"{number:02d}:00",
            title=f"An invented chapter {number + 1}",
        )
        for number in range(count)
    )


async def held_alerts(
    session: AsyncSession,
    channel_id: str,
    videos: Sequence[int],
    **options: Any,
) -> None:
    """Alerts about ``videos`` of the channel, each set aside for the
    digest."""
    for video in videos:
        alert = await seed_alert(
            session, channel_id=channel_id, video=video, now=NOW, **options
        )
        await session.execute(
            text("UPDATE yt_alerts SET held_at = :at WHERE id = :id"),
            {"at": NOW, "id": alert},
        )


def digest_entry(number: int, read: Sequence[Chapter] = ()) -> str:
    """The alert about video ``number`` as the digest at 09:05 carries it:
    alone, or with the chapter list of its description after its link."""
    video = fake_video(number)
    list_ = f"\n\n{listed(read, video=video)}" if read else ""
    return (
        f"{HEADLINE}\n<b>A fake video's title</b> — A fake channel 1 · "
        f"опубликовано 2 ч 05 мин назад\n\n"
        f"https://www.youtube.com/watch?v={video}{list_}"
    )


async def test_each_entry_of_a_digest_carries_its_own_list(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two alerts held, each about a video whose description lists
    chapters: one message, each entry with its own list after its own
    link, and every timestamp linking the video of its entry."""
    monkeypatch.setattr(settings, "youtube_alert_digest_hour", 9)
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await held_alerts(session, channel, (1, 2))
        await describe(session, 1, CHAPTERS)
        await describe(session, 2, ANOTHER_LISTED)
    sender = Recorder()

    await deliver(database, sender, now=NOW.replace(hour=9, minute=5))

    ((message, destination),) = sender.messages
    assert destination == replace(destination, topic_id=TOPIC_EN)
    assert message == SEPARATOR.join(
        [
            "📋 За прошедший период — 2 оповещение(й)\n\n"
            + digest_entry(1, READ),
            digest_entry(2, ANOTHER),
        ]
    )


# --- no message carries more than sixty entities --------------------------
#
# The scenarios of "No Message Carries More Than Sixty Entities"
# (alert-delivery).


async def test_a_digest_that_fits_arrives_as_one_message(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three alerts, one carrying five timestamps, whose text fits in one
    message."""
    monkeypatch.setattr(settings, "youtube_alert_digest_hour", 9)
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await held_alerts(session, channel, (1, 2, 3))
        await describe(session, 2, a_description(5))
    sender = Recorder()

    await deliver(database, sender, now=NOW.replace(hour=9, minute=5))

    ((message, _),) = sender.messages
    assert (
        message
        == "📋 За прошедший период — 3 оповещение(й)\n\n"
        + SEPARATOR.join(
            [
                digest_entry(1),
                digest_entry(2, read_from_a_description(5)),
                digest_entry(3),
            ]
        )
    )


async def test_two_long_lists_in_one_digest_arrive_as_two_messages(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each message one entry whole, with its list, and neither past sixty
    entities. The length divides them: two such entries are about 6,200
    units with their links' markup, and a message takes 4,096."""
    monkeypatch.setattr(settings, "youtube_alert_digest_hour", 9)
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=NOW
        )
        await held_alerts(session, channel, (1, 2))
        await describe(session, 1, a_description(30))
        await describe(session, 2, a_description(30))
    sender = Recorder()

    await deliver(database, sender, now=NOW.replace(hour=9, minute=5))

    assert [message for message, _ in sender.messages] == [
        "📋 За прошедший период — 2 оповещение(й) (1/2)\n\n"
        + digest_entry(1, read_from_a_description(30)),
        "📋 Продолжение (2/2)\n\n"
        + digest_entry(2, read_from_a_description(30)),
    ]
    assert [entities(message) for message, _ in sender.messages] == [32, 32]


async def test_a_digest_of_thirty_one_short_alerts_is_split_by_its_entities(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bound alone at work. Thirty-one alerts whose entry is as short
    as one gets — a one-letter title, no stored channel — are sixty-two
    entities, a bold and a link each, and fit one message by their length:
    only the bound makes them two."""
    monkeypatch.setattr(settings, "youtube_alert_digest_hour", 9)
    async with database.session() as session:
        channel = await seed_channel(
            session, 1, lang=YtLang.EN, fetched_at=None
        )
        await held_alerts(
            session,
            channel,
            range(1, 32),
            kind=YtAlertKind.LIKE_SPIKE,
            title="T",
            value=3.1,
            published_ago=timedelta(days=3),
        )
    sender = Recorder()

    await deliver(database, sender, now=NOW.replace(hour=9, minute=5))

    assert len(sender.messages) == 2
    (first, _), (second, _) = sender.messages
    assert first.count("<b>T</b>") == 30
    assert fake_video(31) not in first
    assert second.count("<b>T</b>") == 1
    assert fake_video(31) in second
    assert [entities(message) for message, _ in sender.messages] == [60, 2]
    # The length had room for the thirty-first in the first message.
    alone = second.partition("\n\n")[2]
    assert units(first) + units(SEPARATOR) + units(alone) <= MESSAGE_LIMIT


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
        # The bot's: the message that carried the alert, when the
        # top-comments button was put under it and when a summary of the
        # video was written into it — an id and two moments.
        "message_id",
        "comments_button_at",
        "summary_added_at",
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
