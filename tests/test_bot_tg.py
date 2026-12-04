"""Rendering and delivery.

No aiogram, no network, no token. Everything worth asserting — what a
message says, when an alert is held, what happens when a send fails —
lives behind the `Sender` seam, which is the reason that seam exists.
"""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from test_tg_alerts_db import PUBLISHER, delivery_of, seed, seed_series

from itgraph.bot.app import BotStats, Sender, deliver_once
from itgraph.bot.destinations import Destination
from itgraph.bot.render import (
    MESSAGE_LIMIT,
    Carrier,
    digest_parts,
    render_cascade,
    render_spike,
    units,
)
from itgraph.config import settings
from itgraph.db.models import AlertKind
from itgraph.db.session import Database
from itgraph.db.tg_alerts import (
    claim_undelivered,
    outstanding_alerts,
    raise_cascades,
)
from itgraph.tg.alerts.cascade import Cascade

NOW = datetime(2026, 8, 4, 12, 0, tzinfo=UTC)
POST = 500
CHAT = 100000001
TOPIC = 901


class Recorder(Sender):
    """A sender that remembers instead of sending.

    ``fail_on`` fails the sends of those numbers, counted from one, and
    lets the rest through: a digest's second part failing is a case of
    its own. Each send answers with an id as Telegram does — the call's
    number, so that no two messages share one.
    """

    def __init__(
        self, *, fail: bool = False, fail_on: frozenset[int] = frozenset()
    ) -> None:
        self.messages: list[tuple[str, Destination]] = []
        self.fail = fail
        self.fail_on = fail_on
        self.calls = 0

    async def send(self, text: str, *, destination: Destination) -> int:
        self.calls += 1
        if self.fail or self.calls in self.fail_on:
            raise RuntimeError("telegram is unreachable")
        self.messages.append((text, destination))
        return self.calls


@pytest.fixture(autouse=True)
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """Telegram's topic of the chat alone, and quiet hours off.

    Off by default, so a test's outcome does not depend on the clock; the
    digest far from any NOW a test uses, so it does not fire by accident
    in tests about direct delivery. Quiet hours off also means no day
    for a summary to close.
    """
    monkeypatch.setattr(settings, "alert_chat_id", CHAT)
    monkeypatch.setattr(settings, "telegram_alert_topic", TOPIC)
    monkeypatch.setattr(settings, "youtube_alert_topic_en", None)
    monkeypatch.setattr(settings, "youtube_alert_topic_ru", None)
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 0)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 0)
    monkeypatch.setattr(settings, "alert_digest_hour", 23)


# --- rendering ------------------------------------------------------


def rendered(**overrides: object) -> str:
    kwargs: dict[str, object] = {
        "channel_title": "Example Channel",
        "channel_username": "example",
        "msg_id": 500,
        "published_at": NOW - timedelta(hours=3),
        "now": NOW,
        "families": 3,
        "carriers": [
            Carrier(title="One", username="one"),
            Carrier(title="Two", username="two"),
        ],
        "text": "смотрите, что нашли в опенсорсе",
    }
    kwargs.update(overrides)
    return render_cascade(**kwargs)  # type: ignore[arg-type]


def test_the_message_links_to_the_post() -> None:
    assert "https://t.me/example/500" in rendered()


def test_a_channel_without_a_username_gets_no_link() -> None:
    """No link beats a broken one for a channel nobody can reach."""
    assert "t.me" not in rendered(channel_username=None)


def test_the_message_states_the_posts_age() -> None:
    """The number a reader would otherwise assume wrongly.

    A cascade takes hours to form; someone expecting minutes concludes
    the system is broken.
    """
    assert "3 ч 00 мин назад" in rendered()


def test_the_message_names_the_carriers_once() -> None:
    text = rendered()
    assert "@one" in text
    assert "@two" in text
    # One message about the post, not one per carrier.
    assert text.count("https://t.me/example/500") == 1


def test_a_long_post_is_excerpted() -> None:
    long = "слово " * 200
    assert len(rendered(text=long)) < 600


def test_a_post_with_no_text_still_renders() -> None:
    assert "3" in rendered(text=None)


def test_what_a_post_says_is_escaped() -> None:
    """The messages are HTML. A `<` in a post's text, or `&` in a title,
    was a message Telegram refused on every retry."""
    text = rendered(channel_title="Dev & Ops", text="if a < b && c > d")

    assert "Dev &amp; Ops" in text
    assert "a &lt; b &amp;&amp; c &gt; d" in text
    assert "<b>3</b>" in text


def test_a_cascade_with_every_channel_carrying_it_still_fits() -> None:
    """Dropped from the end, a line at a time; the markup stays whole."""
    many = [
        Carrier(title=None, username=f"channel_number_{n:04d}")
        for n in range(400)
    ]
    text = rendered(carriers=many)

    assert units(text) <= MESSAGE_LIMIT
    assert text.endswith("…")
    assert "<b>3</b>" in text


def spike(**overrides: object) -> str:
    kwargs: dict[str, object] = {
        "kind": AlertKind.VIEWS_SPIKE,
        "channel_title": "Example Channel",
        "channel_username": "example",
        "msg_id": 500,
        "published_at": NOW - timedelta(minutes=40),
        "now": NOW,
        "z": 3.4,
        "text": "смотрите, что нашли в опенсорсе",
    }
    kwargs.update(overrides)
    return render_spike(**kwargs)  # type: ignore[arg-type]


def test_a_spike_says_which_metric_it_is_about() -> None:
    """The four kinds mean different things and a reader decides on that.

    Reach, approval, an endorsement strong enough to republish, and an
    argument — one wording covering all four would waste the distinction
    the kinds exist to carry.
    """
    assert "Просмотры" in spike()
    assert "Реакции" in spike(kind=AlertKind.REACTION_SPIKE)
    assert "Пересылки" in spike(kind=AlertKind.FORWARD_SPIKE)


def test_a_spike_is_not_worded_as_a_cascade() -> None:
    """The failure this dispatch exists to prevent.

    Before the scoring pass there was one renderer, so a view spike would
    have been delivered as "3 независимых источника репостят" — a
    sentence that is not merely awkward but false.
    """
    assert "репостят" not in spike()


def test_a_spike_states_the_posts_age() -> None:
    """It matters more here than on a cascade.

    A spike can fire fifteen minutes after publication, and a reader who
    has learned from cascades to expect hours misreads how early it is.
    """
    assert "40 мин назад" in spike()


def test_a_bigger_spike_reads_as_bigger() -> None:
    """Words, plus the z for whoever is calibrating rather than reading."""
    assert spike(z=3.2) != spike(z=8.0)
    assert "z 8.0" in spike(z=8.0)


def test_a_spike_links_to_the_post() -> None:
    assert "https://t.me/example/500" in spike()
    assert "t.me" not in spike(channel_username=None)


def test_a_head_says_the_whole_channel_moved() -> None:
    """Not "this post interests people" but "this channel's audience
    grew" — the finding a series of seven messages used to bury."""
    text = spike(folded=6)

    assert "ещё 6 пост" in text
    assert "всего канала" in text


def test_a_spike_with_nothing_folded_says_nothing_about_the_channel() -> None:
    assert "📶" not in spike()


def test_a_comment_alert_states_the_count_and_the_usual() -> None:
    text = spike(
        kind=AlertKind.COMMENT_SPIKE, z=14.2, observed=117.0, expected=0.5
    )
    assert text.splitlines()[0] == (
        "💬 Комментарии — 117, обычно меньше одного (z 14.2)"
    )


def test_a_comment_alert_rounds_the_usual() -> None:
    text = spike(
        kind=AlertKind.COMMENT_SPIKE, z=8.2, observed=1647.0, expected=9.3
    )
    assert "1647, обычно около 9 (z 8.2)" in text


def test_a_comment_alert_without_its_count_reads_like_the_others() -> None:
    """Raised before the count was kept: words, as every kind had."""
    text = spike(kind=AlertKind.COMMENT_SPIKE, z=5.0)
    assert "Комментарии — намного выше обычного (z 5.0)" in text


def test_the_other_kinds_never_state_a_count() -> None:
    text = spike(observed=900.0, expected=300.0)
    assert "900" not in text
    assert "выше обычного" in text


def test_the_longest_spike_fits_in_a_message() -> None:
    longest = spike(
        channel_title="Т" * 255,
        text="слово " * 5000,
        folded=999,
        kind=AlertKind.COMMENT_SPIKE,
        observed=10**9,
        expected=10.0**8,
    )
    assert units(longest) <= MESSAGE_LIMIT


# --- the digest ------------------------------------------------------


def test_the_digest_says_how_many_it_covers() -> None:
    """What separates a digest from a silent drop."""
    (part,) = digest_parts([rendered()], held=7)
    assert "7" in part.text
    assert part.entries == (0,)


def test_an_empty_digest_is_still_labelled() -> None:
    (part,) = digest_parts([], held=0)
    assert "0" in part.text


def test_a_long_digest_arrives_in_parts() -> None:
    """Thirty entries of a busy night: every one in some part, each part
    a message Telegram takes, the first saying how many the whole is."""
    entries = [spike(text="слово " * 40) for _ in range(30)]

    parts = digest_parts(entries, held=30)

    assert len(parts) > 1
    assert all(units(part.text) <= MESSAGE_LIMIT for part in parts)
    assert sorted(i for part in parts for i in part.entries) == list(range(30))
    assert "30 оповещение" in parts[0].text
    assert f"(1/{len(parts)})" in parts[0].text
    assert "Продолжение" in parts[1].text


def test_a_short_digest_is_one_message_without_numbering() -> None:
    (part,) = digest_parts([spike(), spike()], held=2)
    assert "(1/" not in part.text


# --- delivery -------------------------------------------------------


async def prepare(database: Database, bands: tuple[int, ...] = (2,)) -> None:
    await seed(database, reposters=len(bands) + 1)
    async with database.session() as session:
        await raise_cascades(
            session,
            [Cascade(post_key=(PUBLISHER, POST), band=bands[0], value=2)],
        )


async def raise_spikes(
    database: Database, *, count: int, raised_at: datetime, first: int = 1
) -> None:
    """Spikes on posts of their own, all raised at one moment."""
    async with database.session() as session:
        for offset in range(first, first + count):
            payload = {
                "_": "Message",
                "id": POST + offset,
                "date": (raised_at - timedelta(hours=1)).isoformat(),
                "message": "слово " * 40,
            }
            await session.execute(
                text(
                    "INSERT INTO tg_raw_messages (channel_id, msg_id, payload) "
                    "VALUES (:c, :m, CAST(:p AS jsonb))"
                ),
                {"c": PUBLISHER, "m": POST + offset, "p": json.dumps(payload)},
            )
            await session.execute(
                text(
                    "INSERT INTO tg_alerts (kind, channel_id, msg_id, band, "
                    "value, raised_at) VALUES "
                    "('views_spike', :c, :m, 1, 5.0, :at)"
                ),
                {"c": PUBLISHER, "m": POST + offset, "at": raised_at},
            )


async def waiting(database: Database) -> tuple[int, int]:
    """How many are outstanding, and how many of those are held."""
    async with database.session() as session:
        outstanding = await outstanding_alerts(session)
    return outstanding.total, outstanding.held


async def test_an_alert_is_sent_and_marked(database: Database) -> None:
    await prepare(database)
    sender = Recorder()

    await deliver_once(database, sender, BotStats(), now=NOW)

    assert len(sender.messages) == 1
    assert await waiting(database) == (0, 0)


async def test_the_message_goes_to_the_configured_chat(
    database: Database,
) -> None:
    await prepare(database)
    sender = Recorder()

    await deliver_once(database, sender, BotStats(), now=NOW)

    ((_, destination),) = sender.messages
    assert (destination.chat_id, destination.topic_id) == (CHAT, TOPIC)


async def test_an_alert_keeps_the_id_of_the_message_that_carried_it(
    database: Database,
) -> None:
    """What the top comments of its post are answered under. One message
    went out — the head's — and the folds were told through it."""
    await seed_series(database)
    sender = Recorder()

    await deliver_once(database, sender, BotStats(), now=NOW)

    assert len(sender.messages) == 1
    async with database.session() as session:
        carried = dict(
            (
                await session.execute(
                    text("SELECT msg_id, message_id FROM tg_alerts")
                )
            ).all()
        )
    assert carried == {POST: 1, POST + 1: None, POST + 2: None}


async def test_every_alert_of_a_digest_part_keeps_that_parts_id(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A part is one message, and each alert it carried is answered under
    that message."""
    await seed(database)
    monkeypatch.setattr(settings, "watch_timezone", "UTC")
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "alert_digest_hour", 9)
    night = NOW.replace(hour=3)
    await raise_spikes(database, count=30, raised_at=night)
    sender = Recorder()
    for _ in range(3):
        await deliver_once(database, sender, BotStats(), now=night)

    await deliver_once(database, sender, BotStats(), now=NOW.replace(hour=9))

    assert len(sender.messages) > 1
    async with database.session() as session:
        carried = (
            await session.execute(
                text("SELECT msg_id, message_id FROM tg_alerts")
            )
        ).all()
    assert len(carried) == 30
    for msg_id, message_id in carried:
        # The recorder's ids are its calls' numbers, from one.
        assert (
            f"https://t.me/example_{PUBLISHER}/{msg_id}"
            in (sender.messages[message_id - 1][0])
        )


async def test_a_failed_send_leaves_the_alert_outstanding(
    database: Database,
) -> None:
    """A send failing must not lose the alert, and must not stop the loop."""
    await prepare(database)
    stats = BotStats()

    await deliver_once(database, Recorder(fail=True), stats, now=NOW)

    assert stats.failed == 1
    async with database.session() as session:
        still = await claim_undelivered(session, limit=10)
    assert len(still) == 1
    assert still[0].attempts == 1


async def test_quiet_hours_hold_rather_than_drop(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    await prepare(database)
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "watch_timezone", "UTC")
    async with database.session() as session:
        await session.execute(
            text("UPDATE tg_alerts SET raised_at = :at"),
            {"at": NOW.replace(hour=3)},
        )
    sender = Recorder()

    await deliver_once(database, sender, BotStats(), now=NOW.replace(hour=3))

    assert sender.messages == []
    # Held, not dropped — still outstanding, for the digest.
    assert await waiting(database) == (1, 1)


async def test_the_cap_holds_rather_than_drops(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    await prepare(database)
    monkeypatch.setattr(settings, "alert_daily_cap", 1)
    # One already delivered today, so the cap is reached.
    async with database.session() as session:
        await session.execute(
            text(
                "UPDATE tg_alerts SET delivered_at = :at, delivery = 'direct'"
            ),
            {"at": NOW - timedelta(hours=1)},
        )
        await raise_cascades(
            session, [Cascade(post_key=(PUBLISHER, POST), band=3, value=3)]
        )
    sender = Recorder()

    await deliver_once(database, sender, BotStats(), now=NOW)

    assert sender.messages == []
    assert await waiting(database) == (1, 1)


async def test_held_stays_held_when_the_cap_frees_up(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once set aside for the summary, an alert arrives in the summary."""
    await prepare(database)
    monkeypatch.setattr(settings, "alert_daily_cap", 1)
    async with database.session() as session:
        await session.execute(
            text(
                "UPDATE tg_alerts SET delivered_at = :at, delivery = 'direct'"
            ),
            {"at": NOW - timedelta(hours=1)},
        )
        await raise_cascades(
            session, [Cascade(post_key=(PUBLISHER, POST), band=3, value=3)]
        )
    sender = Recorder()
    await deliver_once(database, sender, BotStats(), now=NOW)

    await deliver_once(
        database, sender, BotStats(), now=NOW + timedelta(hours=25)
    )

    assert sender.messages == []
    assert await waiting(database) == (1, 1)


async def test_a_busy_night_does_not_delay_the_morning(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Twelve held overnight, one raised at 08:00: it goes at once.

    Before held alerts were marked, the direct path claimed the ten
    oldest, found them all the digest's, and sent nothing until 09:00.
    """
    await seed(database)
    monkeypatch.setattr(settings, "watch_timezone", "UTC")
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "alert_digest_hour", 9)
    night = NOW.replace(hour=3)
    await raise_spikes(database, count=12, raised_at=night)
    sender = Recorder()
    stats = BotStats()
    await deliver_once(database, sender, stats, now=night)
    await deliver_once(database, sender, stats, now=night)

    morning = NOW.replace(hour=8)
    await raise_spikes(database, count=1, raised_at=morning, first=100)
    await deliver_once(database, sender, stats, now=morning)

    assert len(sender.messages) == 1
    assert str(POST + 100) in sender.messages[0][0]
    assert await waiting(database) == (12, 12)


async def test_the_digest_delivers_what_quiet_hours_held(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole reason quiet hours are a delay rather than a drop.

    The realistic configuration: quiet 02:00–07:00, digest at 09:00 —
    which the settings validator requires to be outside the window, so
    the summary can actually be sent.
    """
    await prepare(database)
    monkeypatch.setattr(settings, "watch_timezone", "UTC")
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "alert_digest_hour", 9)
    sender = Recorder()
    stats = BotStats()

    night = NOW.replace(hour=3)
    # `raised_at` defaults to the database clock, so a test about an
    # alert raised overnight has to say when overnight was.
    async with database.session() as session:
        await session.execute(
            text("UPDATE tg_alerts SET raised_at = :at"), {"at": night}
        )

    await deliver_once(database, sender, stats, now=night)
    assert sender.messages == []
    assert await waiting(database) == (1, 1)

    morning = NOW.replace(hour=9, minute=30)
    await deliver_once(database, sender, stats, now=morning)

    assert stats.digested == 1
    assert "оповещение" in sender.messages[0][0]
    assert await waiting(database) == (0, 0)


async def test_a_long_digest_goes_out_whole_in_parts(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Thirty held alerts: several messages, each one Telegram takes."""
    await seed(database)
    monkeypatch.setattr(settings, "watch_timezone", "UTC")
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "alert_digest_hour", 9)
    night = NOW.replace(hour=3)
    await raise_spikes(database, count=30, raised_at=night)
    sender = Recorder()
    stats = BotStats()
    for _ in range(3):
        await deliver_once(database, sender, stats, now=night)

    await deliver_once(database, sender, stats, now=NOW.replace(hour=9))

    assert len(sender.messages) > 1
    assert all(units(text) <= MESSAGE_LIMIT for text, _ in sender.messages)
    assert "30 оповещение" in sender.messages[0][0]
    assert stats.digested == 30
    assert await waiting(database) == (0, 0)


async def test_a_failed_part_is_sent_again_and_the_rest_are_not(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(database)
    monkeypatch.setattr(settings, "watch_timezone", "UTC")
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "alert_digest_hour", 9)
    night = NOW.replace(hour=3)
    await raise_spikes(database, count=30, raised_at=night)
    stats = BotStats()
    for _ in range(3):
        await deliver_once(database, Recorder(), stats, now=night)

    flaky = Recorder(fail_on=frozenset({2}))
    await deliver_once(database, flaky, stats, now=NOW.replace(hour=9))

    sent_first = len(flaky.messages)
    remaining, _ = await waiting(database)
    assert 0 < remaining < 30
    async with database.session() as session:
        attempts = await session.scalar(
            text("SELECT count(*) FROM tg_alerts WHERE attempts = 1")
        )
    assert attempts == remaining
    # The digest is not counted as sent, so the next pass tries the rest.
    assert "telegram" not in stats.last_digest_at

    retry = Recorder()
    await deliver_once(
        database, retry, stats, now=NOW.replace(hour=9, minute=1)
    )

    assert sent_first >= 1
    assert len(retry.messages) >= 1
    assert await waiting(database) == (0, 0)


async def test_the_digest_goes_at_its_hour_in_the_operators_zone(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """09:00 in Moscow, which is 06:00 UTC, not 09:00 UTC.

    Production's digests went out at 12:00 Moscow time until 2026-11-08:
    the hour was read against the UTC clock the bot is handed.
    """
    await prepare(database)
    monkeypatch.setattr(settings, "watch_timezone", "Europe/Moscow")
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "alert_digest_hour", 9)
    sender = Recorder()
    stats = BotStats()

    night = NOW.replace(hour=1)  # 04:00 in Moscow, inside quiet hours
    async with database.session() as session:
        await session.execute(
            text("UPDATE tg_alerts SET raised_at = :at"), {"at": night}
        )

    await deliver_once(database, sender, stats, now=night)
    await deliver_once(
        database, sender, stats, now=NOW.replace(hour=5, minute=30)
    )
    assert sender.messages == []  # 08:30 in Moscow: not yet

    await deliver_once(
        database, sender, stats, now=NOW.replace(hour=6, minute=30)
    )
    assert stats.digested == 1  # 09:30 in Moscow
    assert await waiting(database) == (0, 0)


async def test_a_digest_covering_nothing_is_not_sent(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A daily "nothing happened" trains the reader to ignore the channel."""
    monkeypatch.setattr(settings, "alert_digest_hour", 0)
    sender = Recorder()

    await deliver_once(database, sender, BotStats(), now=NOW)

    assert sender.messages == []


async def test_an_alert_whose_post_vanished_is_skipped(
    database: Database,
) -> None:
    """Should not happen; not worth taking a delivery loop down for."""
    await prepare(database)
    async with database.session() as session:
        # Cascades to the alert, so this leaves an empty queue rather
        # than a dangling one — which is itself the guarantee.
        await session.execute(text("DELETE FROM tg_raw_messages"))

    sender = Recorder()
    await deliver_once(database, sender, BotStats(), now=NOW)

    assert sender.messages == []


async def test_without_a_chat_nothing_is_sent(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    await prepare(database)
    monkeypatch.setattr(settings, "alert_chat_id", None)
    sender = Recorder()

    await deliver_once(database, sender, BotStats(), now=NOW)

    assert sender.messages == []
    assert await waiting(database) == (1, 0)


# --- supervision ----------------------------------------------------


async def test_a_sibling_that_raises_ends_the_wait() -> None:
    """The failure this exists for: delivery dies, the bot looks alive.

    Waiting only on `stop` left the exception unread inside a task
    object nobody awaited, and — because that object stayed referenced —
    asyncio never even logged it. The process kept answering /status
    while alerts piled up undelivered.
    """
    from itgraph.bot.app import supervise

    async def dies() -> None:
        raise RuntimeError("the delivery loop fell over")

    async def forever() -> None:
        await asyncio.Event().wait()

    stop = asyncio.Event()
    doomed = asyncio.create_task(dies())
    other = asyncio.create_task(forever())

    await asyncio.wait_for(supervise([doomed, other], stop=stop), timeout=2)

    assert stop.is_set()
    other.cancel()
    with pytest.raises(RuntimeError, match="fell over"):
        await doomed


async def test_a_sibling_that_returns_also_ends_the_wait() -> None:
    """Polling exiting cleanly is no more survivable than it crashing:
    what is left is a bot that delivers and hears nothing."""
    from itgraph.bot.app import supervise

    async def finishes() -> None:
        return None

    async def forever() -> None:
        await asyncio.Event().wait()

    stop = asyncio.Event()
    done = asyncio.create_task(finishes())
    other = asyncio.create_task(forever())

    await asyncio.wait_for(supervise([done, other], stop=stop), timeout=2)

    assert stop.is_set()
    other.cancel()


async def test_an_ordinary_shutdown_leaves_the_siblings_alone() -> None:
    """SIGTERM sets `stop`; nothing has failed and nothing may be
    reported as having failed."""
    from itgraph.bot.app import supervise

    async def forever() -> None:
        await asyncio.Event().wait()

    stop = asyncio.Event()
    first = asyncio.create_task(forever())
    second = asyncio.create_task(forever())

    async def ask_to_stop() -> None:
        await asyncio.sleep(0.01)
        stop.set()

    asyncio.create_task(ask_to_stop())
    await asyncio.wait_for(supervise([first, second], stop=stop), timeout=2)

    assert not first.done()
    assert not second.done()
    first.cancel()
    second.cancel()


# --- folds ----------------------------------------------------------


async def test_a_series_is_one_message_that_counts_the_rest(
    database: Database,
) -> None:
    """The 15 October series, as the reader now receives it."""
    await seed_series(database, folded=6)
    sender = Recorder()

    await deliver_once(database, sender, BotStats(), now=NOW)

    assert len(sender.messages) == 1
    assert "ещё 6 пост" in sender.messages[0][0]


async def test_folds_are_settled_with_their_head(database: Database) -> None:
    await seed_series(database)

    await deliver_once(database, Recorder(), BotStats(), now=NOW)

    assert set((await delivery_of(database)).values()) == {"direct", "folded"}


async def test_a_fold_after_its_head_was_sent_is_settled_silently(
    database: Database,
) -> None:
    """Part of an event the reader has already been told about."""
    head = await seed_series(database, folded=0)
    sender = Recorder()
    await deliver_once(database, sender, BotStats(), now=NOW)

    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO tg_raw_messages (channel_id, msg_id, payload) "
                'VALUES (:c, :m, \'{"_": "Message"}\'::jsonb)'
            ),
            {"c": PUBLISHER, "m": POST + 1},
        )
        await session.execute(
            text(
                "INSERT INTO tg_alerts (kind, channel_id, msg_id, band, value, "
                "folded_into) VALUES ('views_spike', :c, :m, 1, 4.0, :h)"
            ),
            {"c": PUBLISHER, "m": POST + 1, "h": head},
        )
    await deliver_once(database, sender, BotStats(), now=NOW)

    assert len(sender.messages) == 1
    assert (await delivery_of(database))[POST + 1] == "folded"


async def test_folds_of_a_held_head_wait_with_it(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Settled when the head goes out, not when it is held."""
    await seed_series(database)
    monkeypatch.setattr(settings, "alert_quiet_from_hour", 2)
    monkeypatch.setattr(settings, "alert_quiet_to_hour", 7)
    monkeypatch.setattr(settings, "watch_timezone", "UTC")

    await deliver_once(
        database, Recorder(), BotStats(), now=NOW.replace(hour=3)
    )

    assert set((await delivery_of(database)).values()) == {None}
