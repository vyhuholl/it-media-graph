"""Sending the possible families raised for the bot: a pair's card each,
to its place, with buttons; a candidate's under its pair's; and the sweep
that retires the cards which lost their question.

The Bot API is a recorder. Ids, usernames, handles and titles are fake
and spelled so.
"""

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from test_tg_offer_delivery import a_cap_reached, sent_directly
from ytfakes import channel_id, channel_resource

from itgraph.bot import family
from itgraph.bot.app import (
    BotStats,
    Edit,
    Sender,
    configured_queues,
    deliver_once,
    send_family_review,
)
from itgraph.bot.destinations import Destination
from itgraph.bot.family import first_step, pair_step
from itgraph.bot.tg_review import Keyboard
from itgraph.config import settings
from itgraph.db.models import (
    AboutDirection,
    AffiliationCandidate,
    AffiliationOffer,
    ChannelKind,
    ChannelStatus,
    DiscoverySource,
    RejectReason,
    YtAffiliationCandidate,
    YtAffiliationOffer,
    YtChannel,
    YtChannelKind,
    YtLang,
    YtRefDirection,
    YtRejectReason,
)
from itgraph.db.session import Database
from itgraph.db.tg_channels import (
    DiscoveredChannel,
    mark_channel,
    record_channel_resolve_failure,
    record_channel_resolved,
    upsert_channels,
)
from itgraph.db.tg_channels import (
    confirm_affiliation as confirm_telegram,
)
from itgraph.db.tg_channels import (
    reject_affiliation as reject_telegram,
)
from itgraph.db.tg_channels import (
    withdraw_affiliation as withdraw_telegram,
)
from itgraph.db.tg_edges import create_discovered_channels
from itgraph.db.yt_channels import (
    confirm_affiliation as confirm_youtube,
)
from itgraph.db.yt_channels import (
    create_channels,
    store_payloads,
)
from itgraph.db.yt_channels import (
    reject_affiliation as reject_youtube,
)
from itgraph.db.yt_channels import (
    withdraw_affiliation as withdraw_youtube,
)

CHAT = -1000000000000113
TOPIC_TELEGRAM = 10
TOPIC_EN = 11
TOPIC_RU = 12
NOW = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)  # 12:00 in Moscow
NIGHT = datetime(2026, 11, 18, 0, 30, tzinfo=UTC)  # 03:30 in Moscow

SEED, CANDIDATE, REJECTED = (
    ChannelStatus.SEED,
    ChannelStatus.CANDIDATE,
    ChannelStatus.REJECTED,
)
# A channel's number on either platform: 1 is the seed of every pair.
SEED_N = 1


@dataclass(frozen=True, slots=True)
class Platform:
    """One platform, as its table and its topic name it."""

    said: str
    topic: int
    offers: str
    youtube: bool = False

    def key(self, n: int) -> Any:
        """Channel ``n``'s id: a number no channel has, or a fake ``UC…``."""
        return channel_id(n) if self.youtube else 1000000000 + n

    def number(self, channel: Any) -> int:
        """A stored channel id, back as the test numbers it."""
        return int(channel[-9:]) if self.youtube else channel - 1000000000

    @property
    def pair_button(self) -> str:
        """The prefix of a pair's card's buttons."""
        return family.YT_PAIR if self.youtube else family.TG_PAIR

    @property
    def review_button(self) -> str:
        """The prefix of a candidate's card's buttons."""
        return family.YT_REVIEW if self.youtube else family.TG_REVIEW

    @property
    def candidates(self) -> str:
        """The platform's table of proposed pairs, which a pair's decision
        is written into."""
        return self.offers.replace("_offers", "_candidates")

    @property
    def pressed_on(self) -> family.Offers:
        """Which offers a press on the platform's cards is on."""
        return (
            family.Offers.YOUTUBE if self.youtube else family.Offers.TELEGRAM
        )

    @property
    def inventory(self) -> str:
        """The platform's table of channels, which a review is written
        into."""
        return "yt_channels" if self.youtube else "tg_channels"

    @property
    def id_column(self) -> str:
        """How the inventory's table names a channel's id."""
        return "channel_id" if self.youtube else "tg_id"

    async def review_decided(
        self,
        database: Database,
        offer_id: int,
        status: str,
        *,
        kind: str | None = None,
        reason: str | None = None,
        language: str | None = None,
    ) -> None:
        """The candidate's review decided on its card, as the press
        records it: a seed with its kind — on YouTube with its language
        too — a maybe, or a rejection with its reason."""
        chosen = {
            "review_kind": kind,
            "review_reject_reason": reason,
            "review_language": language,
        }
        async with database.session() as session:
            await session.execute(
                text(
                    f"UPDATE {self.offers} SET review_decision = :status, "
                    "review_decided_at = :at, "
                    + ", ".join(
                        f"{column} = :{column}"
                        for column, value in chosen.items()
                        if value is not None
                    )
                    + " WHERE id = :id"
                ),
                {
                    "status": status,
                    "at": NOW,
                    "id": offer_id,
                    **{
                        column: value
                        for column, value in chosen.items()
                        if value is not None
                    },
                },
            )

    async def channels(
        self,
        database: Database,
        *specs: tuple[int, str, ChannelStatus],
        ru: int = 0,
    ) -> None:
        """Channels by their names — a username on Telegram, a title on
        YouTube — reviewed as asked; ``ru`` the one of language ``ru``."""
        async with database.session() as session:
            if self.youtube:
                await create_channels(
                    session, [channel_id(n) for n, _, _ in specs]
                )
                await store_payloads(
                    session,
                    {
                        channel_id(n): channel_resource(
                            n,
                            handle=f"fakehandle{n}",
                            title=f"Fake {name}",
                            language="ru" if n == ru else "en",
                        )
                        for n, name, _ in specs
                    },
                    fetched_at=NOW,
                )
            else:
                await upsert_channels(
                    session,
                    [
                        DiscoveredChannel(
                            1000000000 + n, f"fake_{name}", None, False
                        )
                        for n, name, _ in specs
                    ],
                    discovered_via=DiscoverySource.OWN_SUBSCRIPTIONS,
                )
            for n, _, status in specs:
                if status is CANDIDATE:
                    continue
                if self.youtube:
                    record = await session.get(YtChannel, channel_id(n))
                    assert record is not None
                    record.status = status
                    record.kind = YtChannelKind.PERSONAL
                    record.lang = YtLang.RU if n == ru else YtLang.EN
                    record.reviewed_at = NOW
                    if status is REJECTED:
                        record.reject_reason = YtRejectReason.NOT_IT
                else:
                    await mark_channel(
                        session,
                        1000000000 + n,
                        status=status,
                        kind=ChannelKind.PERSONAL if status is SEED else None,
                        reject_reason=(
                            RejectReason.NOT_IT if status is REJECTED else None
                        ),
                    )

    async def marked(
        self, database: Database, n: int, status: ChannelStatus
    ) -> None:
        """The channel reviewed by hand, as `itgraph <platform> mark`
        records it."""
        async with database.session() as session:
            if self.youtube:
                record = await session.get(YtChannel, channel_id(n))
                assert record is not None
                record.status = status
                if status is not CANDIDATE:
                    record.kind = YtChannelKind.PERSONAL
                    record.lang = YtLang.EN
                    record.reviewed_at = NOW
                if status is REJECTED:
                    record.reject_reason = YtRejectReason.NOT_IT
            else:
                await mark_channel(
                    session,
                    1000000000 + n,
                    status=status,
                    kind=(ChannelKind.PERSONAL if status is SEED else None),
                    reject_reason=(
                        RejectReason.NOT_IT if status is REJECTED else None
                    ),
                )

    async def pair(
        self, database: Database, a: int, b: int, *, score: float = 1.0
    ) -> int:
        """A pair raised for the bot on its candidate row, proposed by a
        description reference; the offer's id."""
        first, second = sorted((self.key(a), self.key(b)))
        async with database.session() as session:
            if self.youtube:
                session.add(
                    YtAffiliationCandidate(
                        channel_a=first,
                        channel_b=second,
                        score=score,
                        ref_direction=YtRefDirection.A_TO_B,
                    )
                )
                session.add(
                    YtAffiliationOffer(
                        channel_a=first, channel_b=second, score=score
                    )
                )
            else:
                session.add(
                    AffiliationCandidate(
                        channel_a=first,
                        channel_b=second,
                        score=score,
                        about_direction=AboutDirection.A_TO_B,
                    )
                )
                session.add(
                    AffiliationOffer(
                        channel_a=first, channel_b=second, score=score
                    )
                )
            await session.commit()
        return int(
            await scalar(
                database,
                f"SELECT id FROM {self.offers} "
                "WHERE channel_a = :a AND channel_b = :b",
                {"a": first, "b": second},
            )
        )

    async def sent(
        self, database: Database, *offers: int, from_id: int = 501
    ) -> None:
        """The pairs' cards went out, in messages of their own."""
        async with database.session() as session:
            for message_id, offer_id in enumerate(offers, start=from_id):
                await session.execute(
                    text(
                        f"UPDATE {self.offers} SET delivered_at = :at, "
                        "message_id = :mid WHERE id = :id"
                    ),
                    {"at": NOW, "mid": message_id, "id": offer_id},
                )

    async def decide(
        self, database: Database, a: int, b: int, decision: str
    ) -> None:
        """What `itgraph <platform> family` records for a pair."""
        async with database.session() as session:
            if self.youtube:
                confirmed, rejected = confirm_youtube, reject_youtube
            else:
                confirmed, rejected = confirm_telegram, reject_telegram
            if decision == "confirmed":
                await confirmed(session, [self.key(a), self.key(b)])
            else:
                await rejected(session, self.key(a), self.key(b))

    async def offered(
        self,
        database: Database,
        *,
        other: ChannelStatus = CANDIDATE,
        ru: bool = False,
        sent: bool = True,
    ) -> int:
        """A seed and another channel proposed as a family and raised for
        the bot — the pair's card sent unless said otherwise, and ``ru`` a
        seed of the Russian topic; the offer's id."""
        await self.channels(
            database,
            (SEED_N, "seed", SEED),
            (2, "other", other),
            ru=SEED_N if ru else 0,
        )
        offer_id = await self.pair(database, SEED_N, 2)
        if sent:
            await self.sent(database, offer_id)
        return offer_id

    async def offered_for_review(self, database: Database) -> int:
        """A pair with a candidate: its card sent, the pair confirmed on
        it and the candidate's card sent under it; the offer's id."""
        offer_id = await self.offered(database)
        await self.review_asked(database, offer_id, 2)
        await self.review_sent(database, offer_id)
        return offer_id

    async def withdrawn(self, database: Database) -> None:
        """The pair confirmed by a family command, and its decision
        withdrawn since — which withdraws the offer with it."""
        await self.decide(database, SEED_N, 2, "confirmed")
        async with database.session() as session:
            undo = withdraw_youtube if self.youtube else withdraw_telegram
            await undo(session, self.key(SEED_N), self.key(2))

    async def review_asked(
        self, database: Database, offer_id: int, channel: int
    ) -> None:
        """The pair was confirmed on its card and its candidate's review
        asked for, as the press records it."""
        async with database.session() as session:
            await session.execute(
                text(
                    f"UPDATE {self.offers} SET decision = 'confirmed', "
                    "decided_at = :at, review_channel_id = :channel "
                    "WHERE id = :id"
                ),
                {"at": NOW, "channel": self.key(channel), "id": offer_id},
            )

    async def review_sent(
        self, database: Database, offer_id: int, *, message_id: int = 502
    ) -> None:
        """The candidate's card went out, under the pair's."""
        async with database.session() as session:
            await session.execute(
                text(
                    f"UPDATE {self.offers} SET review_delivered_at = :at, "
                    "review_message_id = :mid WHERE id = :id"
                ),
                {"at": NOW, "mid": message_id, "id": offer_id},
            )

    async def rows(self, database: Database) -> list[dict[str, Any]]:
        """What the offers hold, oldest row first."""
        return await read(
            database,
            "SELECT id, delivered_at IS NOT NULL AS card_sent, message_id, "
            "attempts, lost_at IS NOT NULL AS retired, "
            "review_delivered_at IS NOT NULL AS review_sent, "
            "review_message_id, review_attempts "
            f"FROM {self.offers} ORDER BY id",
        )


TELEGRAM = Platform("telegram", TOPIC_TELEGRAM, "tg_affiliation_offers")
YOUTUBE = Platform("youtube", TOPIC_EN, "yt_affiliation_offers", youtube=True)
BOTH = (TELEGRAM, YOUTUBE)


class Recorder(Sender):
    """Remembers each message with its destination, its preview, its
    buttons and what it replies to. A send numbered in ``fail_on`` and a
    closing of a message in ``refuse`` raise, as a refusal does; closing
    one in ``gone`` answers that the chat no longer holds it."""

    def __init__(
        self,
        *,
        fail_on: frozenset[int] = frozenset(),
        gone: frozenset[int] = frozenset(),
        refuse: frozenset[int] = frozenset(),
    ) -> None:
        self.sent: list[
            tuple[str, Destination, bool, Keyboard | None, int | None]
        ] = []
        self.closed: list[tuple[int, str]] = []
        self.fail_on = fail_on
        self.gone = gone
        self.refuse = refuse
        self.calls = 0

    async def send(
        self,
        text: str,
        *,
        destination: Destination,
        preview: bool = True,
        preview_url: str | None = None,
        keyboard: Keyboard | None = None,
        reply_to: int | None = None,
    ) -> int:
        self.calls += 1
        if self.calls in self.fail_on:
            raise RuntimeError("telegram is unreachable")
        self.sent.append((text, destination, preview, keyboard, reply_to))
        return 7000 + len(self.sent)

    async def close_card(
        self, destination: Destination, message_id: int, text: str
    ) -> Edit:
        if message_id in self.refuse:
            raise RuntimeError("telegram is unreachable")
        self.closed.append((message_id, text))
        return Edit.GONE if message_id in self.gone else Edit.PUT


@pytest.fixture(autouse=True)
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """The chat and its three topics, quiet hours as in production on
    both platforms, the smallest cap there is."""
    monkeypatch.setattr(settings, "alert_chat_id", CHAT)
    monkeypatch.setattr(settings, "bot_admin_id", 700099)
    monkeypatch.setattr(settings, "telegram_alert_topic", TOPIC_TELEGRAM)
    monkeypatch.setattr(settings, "youtube_alert_topic_en", TOPIC_EN)
    monkeypatch.setattr(settings, "youtube_alert_topic_ru", TOPIC_RU)
    for prefix in ("alert", "youtube_alert"):
        monkeypatch.setattr(settings, f"{prefix}_quiet_from_hour", 2)
        monkeypatch.setattr(settings, f"{prefix}_quiet_to_hour", 7)
        monkeypatch.setattr(settings, f"{prefix}_digest_hour", 23)
        monkeypatch.setattr(settings, f"{prefix}_daily_cap", 1)
    monkeypatch.setattr(settings, "watch_timezone", "Europe/Moscow")
    monkeypatch.setattr(settings, "youtube_alert_timezone", "Europe/Moscow")


async def scalar(database: Database, statement: str, params: dict) -> Any:
    async with database.session() as session:
        return await session.scalar(text(statement), params)


async def read(database: Database, statement: str) -> list[dict[str, Any]]:
    async with database.session() as session:
        rows = await session.execute(text(statement))
        return [dict(row) for row in rows.mappings()]


async def deliver(
    database: Database, sender: Sender, *, now: datetime = NOW
) -> BotStats:
    stats = BotStats()
    await deliver_once(database, sender, stats, now=now)
    return stats


def offers_of(
    sent: Iterable[tuple[str, Destination, bool, Keyboard | None, int | None]],
) -> list[int]:
    """The offers the pair's cards belong to, by their buttons' data."""
    return [
        int(keyboard[0][0][1].split(":")[1]) for _, _, _, keyboard, _ in sent
    ]


def headings(
    sent: Iterable[tuple[str, Destination, bool, Keyboard | None, int | None]],
) -> list[str]:
    """The first line of each sent card."""
    return [card.splitlines()[0] for card, _, _, _, _ in sent]


# --- a card per pair outside quiet hours -----------------------------------


async def test_forty_pairs_are_sent_whatever_the_cap(
    database: Database,
) -> None:
    """The cap of one spent by an alert sent an hour ago, and another
    alert waiting behind it: forty cards go all the same, strongest
    first, and the cap is unchanged."""
    await TELEGRAM.channels(
        database,
        (SEED_N, "seed", SEED),
        *[(10 + n, f"other_{n}", CANDIDATE) for n in range(40)],
    )
    ids = [
        await TELEGRAM.pair(database, SEED_N, 10 + n, score=n + 1)
        for n in range(40)
    ]
    await a_cap_reached(database)
    sender = Recorder()

    stats = await deliver(database, sender)

    assert stats.sent == 0
    assert await sent_directly(database) == 1
    assert stats.families == 40
    assert ", 40 family card(s)" in stats.line()
    # Strongest first: the fortieth pair scored highest.
    assert offers_of(sender.sent) == list(reversed(ids))
    assert headings(sender.sent)[-1] == (
        "🌳 Возможно, семья: "
        '<a href="https://t.me/fake_seed">@fake_seed</a> и '
        '<a href="https://t.me/fake_other_0">@fake_other_0</a>'
    )
    first = sender.sent[0]
    assert first[1].chat_id == 700099
    assert first[1].topic_id is None
    # No link preview: a card of two links previews neither.
    assert first[2] is False
    assert first[3] == pair_step(ids[-1])
    assert first[4] is None
    assert all(
        row["card_sent"] and row["message_id"]
        for row in await TELEGRAM.rows(database)
    )


@pytest.mark.parametrize("platform", BOTH)
async def test_nothing_goes_in_quiet_hours(
    database: Database, platform: Platform
) -> None:
    await platform.channels(
        database, (SEED_N, "seed", SEED), (2, "other", CANDIDATE)
    )
    await platform.pair(database, SEED_N, 2)
    sender = Recorder()

    night = await deliver(database, sender, now=NIGHT)

    assert sender.sent == []
    assert night.families == 0
    assert not (await platform.rows(database))[0]["card_sent"]

    await deliver(database, sender, now=NOW)

    assert len(sender.sent) == 1
    assert (await platform.rows(database))[0]["card_sent"]


@pytest.mark.parametrize("platform", BOTH)
async def test_a_refused_card_is_tried_again_and_the_earlier_ones_are_not_resent(
    database: Database, platform: Platform
) -> None:
    await platform.channels(
        database,
        (SEED_N, "seed", SEED),
        (2, "other_2", CANDIDATE),
        (3, "other_3", CANDIDATE),
        (4, "other_4", CANDIDATE),
    )
    first = await platform.pair(database, SEED_N, 2, score=3.0)
    second = await platform.pair(database, SEED_N, 3, score=2.0)
    third = await platform.pair(database, SEED_N, 4, score=1.0)

    refused = await deliver(database, Recorder(fail_on=frozenset({2})))

    assert refused.failed == 1
    assert refused.families == 1
    rows = {row["id"]: row for row in await platform.rows(database)}
    assert (rows[first]["card_sent"], rows[first]["attempts"]) == (True, 0)
    assert (rows[second]["card_sent"], rows[second]["attempts"]) == (False, 1)
    assert (rows[third]["card_sent"], rows[third]["attempts"]) == (False, 0)

    sender = Recorder()
    stats = await deliver(database, sender)

    assert stats.families == 2
    assert offers_of(sender.sent) == [second, third]
    assert [row["card_sent"] for row in await platform.rows(database)] == [
        True
    ] * 3


@pytest.mark.parametrize("ru", [0, 2])
async def test_a_youtube_pair_goes_to_the_topic_of_its_seed_s_language(
    database: Database, ru: int
) -> None:
    """The Russian topic when a seed on a side is `ru`, the English one
    otherwise; a `ru` channel that is not the seed moves nothing."""
    await YOUTUBE.channels(
        database, (SEED_N, "seed", SEED), (2, "other", CANDIDATE), ru=ru
    )
    await YOUTUBE.pair(database, SEED_N, 2)
    sender = Recorder()

    await deliver(database, sender)

    [card] = sender.sent
    assert card[1].chat_id == 700099
    assert card[1].topic_id is None
    assert headings(sender.sent) == [headings_from(YOUTUBE)]
    assert (
        card[0].splitlines()[1] == "В описании "
        '<a href="https://www.youtube.com/@fakehandle1">Fake seed</a> есть '
        'ссылка на <a href="https://www.youtube.com/@fakehandle2">Fake other'
        "</a>."
    )


# --- an unresolved channel is resolved before the card ---------------------


async def unresolved(database: Database, *tg_ids: int) -> None:
    """Channels the inventory knows only by id."""
    async with database.session() as session:
        await create_discovered_channels(
            session,
            tg_ids=list(tg_ids),
            discovered_via=DiscoverySource.FORWARD,
        )


async def test_a_pair_waiting_for_a_channel_sends_no_card(
    database: Database,
) -> None:
    """The channel has no identity and was never tried: the poll loop
    resolves it before the card."""
    await TELEGRAM.channels(database, (SEED_N, "seed", SEED))
    await unresolved(database, 1000000002)
    await TELEGRAM.pair(database, SEED_N, 2)
    sender = Recorder()

    stats = await deliver(database, sender)

    assert sender.sent == []
    assert stats.families == 0
    assert not (await TELEGRAM.rows(database))[0]["card_sent"]


async def test_resolved_then_sent_naming_the_channel_by_its_username(
    database: Database,
) -> None:
    await TELEGRAM.channels(database, (SEED_N, "seed", SEED))
    await unresolved(database, 1000000002)
    await TELEGRAM.pair(database, SEED_N, 2)
    sender = Recorder()
    assert (await deliver(database, sender)).families == 0

    async with database.session() as session:
        await record_channel_resolved(
            session,
            1000000002,
            username="fake_resolved",
            title="Fake Resolved",
            is_chat=False,
        )
    stats = await deliver(database, sender)

    assert stats.families == 1
    assert headings(sender.sent) == [
        headings_from(TELEGRAM).replace("fake_other", "fake_resolved")
    ]


async def test_a_resolution_that_gave_a_title_and_no_username_names_the_channel_by_it(
    database: Database,
) -> None:
    """A channel with no username has no link to give, but the title it
    resolved to is what the card says: an id alone is nothing a person can
    open."""
    await TELEGRAM.channels(database, (SEED_N, "seed", SEED))
    await unresolved(database, 1000000002)
    async with database.session() as session:
        await record_channel_resolved(
            session,
            1000000002,
            username=None,
            title="Fake Untitled",
            is_chat=False,
        )
    await TELEGRAM.pair(database, SEED_N, 2)
    sender = Recorder()

    stats = await deliver(database, sender)

    assert stats.families == 1
    assert sender.sent[0][0] == (
        "🌳 Возможно, семья: "
        '<a href="https://t.me/fake_seed">@fake_seed</a> и «Fake Untitled»\n'
        "В описании "
        '<a href="https://t.me/fake_seed">@fake_seed</a> есть ссылка на '
        "«Fake Untitled»."
    )


async def test_a_resolution_that_failed_does_not_hold_the_card(
    database: Database,
) -> None:
    """Tried and failed: the card goes, naming the channel by its id."""
    await TELEGRAM.channels(database, (SEED_N, "seed", SEED))
    await unresolved(database, 1000000002)
    async with database.session() as session:
        await record_channel_resolve_failure(
            session, 1000000002, "no entity for id"
        )
    await TELEGRAM.pair(database, SEED_N, 2)
    sender = Recorder()

    await deliver(database, sender)

    assert sender.sent[0][0] == (
        "🌳 Возможно, семья: "
        '<a href="https://t.me/fake_seed">@fake_seed</a> и 1000000002\n'
        "В описании "
        '<a href="https://t.me/fake_seed">@fake_seed</a> есть ссылка на '
        "1000000002."
    )


# --- a pair reviewed elsewhere is not sent ---------------------------------


@pytest.mark.parametrize("platform", BOTH)
@pytest.mark.parametrize("decision", ("confirmed", "rejected"))
async def test_a_pair_decided_from_the_command_line_first_is_closed_unsent(
    database: Database, platform: Platform, decision: str
) -> None:
    await platform.channels(
        database, (SEED_N, "seed", SEED), (2, "other", CANDIDATE)
    )
    await platform.pair(database, SEED_N, 2)
    await platform.decide(database, SEED_N, 2, decision)

    stats = await deliver(database, Recorder())

    assert stats.families == 0
    [row] = await platform.rows(database)
    assert (row["card_sent"], row["message_id"]) == (True, None)


@pytest.mark.parametrize("platform", BOTH)
async def test_a_pair_made_one_family_through_other_pairs_is_closed_unsent(
    database: Database, platform: Platform
) -> None:
    """The pair of the seed and the second channel still awaits review,
    and a third channel linked them into one family."""
    await platform.channels(
        database,
        (SEED_N, "seed", SEED),
        (2, "other", CANDIDATE),
        (3, "bridge", CANDIDATE),
    )
    await platform.pair(database, SEED_N, 2)
    await platform.decide(database, SEED_N, 3, "confirmed")
    await platform.decide(database, 3, 2, "confirmed")

    stats = await deliver(database, Recorder())

    assert stats.families == 0
    [row] = await platform.rows(database)
    assert (row["card_sent"], row["message_id"]) == (True, None)


@pytest.mark.parametrize("platform", BOTH)
async def test_a_pair_with_no_seed_left_waits(
    database: Database, platform: Platform
) -> None:
    """Its seed rejected some other way: no card now, and none closed —
    the review list no longer shows the pair, and would again."""
    await platform.channels(
        database, (SEED_N, "seed", SEED), (2, "other", CANDIDATE)
    )
    await platform.pair(database, SEED_N, 2)
    await platform.marked(database, SEED_N, REJECTED)

    stats = await deliver(database, Recorder())

    assert stats.families == 0
    [row] = await platform.rows(database)
    assert (row["card_sent"], row["attempts"]) == (False, 0)


# --- a candidate of a confirmed pair is reviewed at once --------------------


def candidate_card(platform: Platform) -> str:
    """The candidate's card as the platform draws it."""
    if platform.youtube:
        return (
            "🌱 Канал из новой семьи\n"
            '<a href="https://www.youtube.com/@fakehandle2">Fake candidate</a>'
            " — @fakehandle2\n"
            "Теперь в одной семье с "
            '<a href="https://www.youtube.com/@fakehandle1">Fake seed</a>.'
            " Разметить?"
        )
    return (
        "🌱 Канал из новой семьи\n"
        '<a href="https://t.me/fake_candidate">@fake_candidate</a>\n'
        "Теперь в одной семье с "
        '<a href="https://t.me/fake_seed">@fake_seed</a>. Разметить?'
    )


@pytest.mark.parametrize("platform", BOTH)
async def test_a_candidate_s_card_a_press_could_not_send_is_sent_under_the_pair(
    database: Database, platform: Platform
) -> None:
    """Telegram refused it at the press: the next pass sends it, as a
    reply into the pair's topic, with the rising review's buttons — and
    no pass sends it twice."""
    await platform.channels(
        database, (SEED_N, "seed", SEED), (2, "candidate", CANDIDATE)
    )
    offer_id = await platform.pair(database, SEED_N, 2)
    await platform.sent(database, offer_id)
    await platform.review_asked(database, offer_id, channel=2)
    sender = Recorder(fail_on=frozenset({1}))

    refused = await deliver(database, sender)

    assert refused.failed == 1
    [row] = await platform.rows(database)
    assert (row["review_sent"], row["review_attempts"]) == (False, 1)

    sender = Recorder()
    stats = await deliver(database, sender)

    assert stats.families == 1
    [card] = sender.sent
    assert card[0] == candidate_card(platform)
    assert card[1].chat_id == 700099
    assert card[1].topic_id is None
    assert card[2] is False
    assert card[3] == first_step(offer_id, offers=platform.pressed_on)
    assert card[4] == 501
    [row] = await platform.rows(database)
    assert (row["review_sent"], row["review_message_id"]) == (True, 7001)

    # Marked sent: a later pass sends none of it again.
    again = Recorder()
    assert (await deliver(database, again)).families == 0
    assert again.sent == []


@pytest.mark.parametrize("platform", BOTH)
async def test_a_candidate_s_card_goes_whatever_the_hour(
    database: Database, platform: Platform
) -> None:
    """A press is the operator's own act, whenever it was made."""
    await platform.channels(
        database, (SEED_N, "seed", SEED), (2, "candidate", CANDIDATE)
    )
    offer_id = await platform.pair(database, SEED_N, 2)
    await platform.sent(database, offer_id)
    await platform.review_asked(database, offer_id, channel=2)

    stats = await deliver(database, Recorder(), now=NIGHT)

    assert stats.families == 1


class Held(Recorder):
    """A recorder whose first send waits for ``gate``: its sender is
    inside the send of a card, still to mark it, when the other one
    comes."""

    def __init__(self) -> None:
        super().__init__()
        self.entered = asyncio.Event()
        self.gate = asyncio.Event()

    async def send(
        self,
        text: str,
        *,
        destination: Destination,
        preview: bool = True,
        preview_url: str | None = None,
        keyboard: Keyboard | None = None,
        reply_to: int | None = None,
    ) -> int:
        if not self.entered.is_set():
            self.entered.set()
            await self.gate.wait()
        return await super().send(
            text,
            destination=destination,
            preview=preview,
            preview_url=preview_url,
            keyboard=keyboard,
            reply_to=reply_to,
        )


@pytest.mark.parametrize("platform", BOTH)
async def test_a_press_and_a_pass_at_once_send_the_candidate_once(
    database: Database, platform: Platform
) -> None:
    """A candidate's card has two senders: the press that asked for it,
    and a pass retrying a send that failed. Each reads the card as due
    before it sends it and marks it after — so with a pass inside its
    send of the card when the press's own comes, the press waits for its
    turn, finds the card marked, and the candidate gets one card."""
    await platform.channels(
        database, (SEED_N, "seed", SEED), (2, "candidate", CANDIDATE)
    )
    offer_id = await platform.pair(database, SEED_N, 2)
    await platform.sent(database, offer_id)
    await platform.review_asked(database, offer_id, channel=2)
    [destination] = [
        place
        for _, destinations in configured_queues()
        for place in destinations
        if place.topic_id == platform.topic
    ]
    sender = Held()
    a_pass = asyncio.create_task(deliver(database, sender))
    await asyncio.wait_for(sender.entered.wait(), timeout=10)
    pressed = asyncio.create_task(
        send_family_review(
            database,
            destination,
            sender,
            offer_id,
            offers=platform.pressed_on,
        )
    )

    # A second is far more than a press's own send takes, unheld.
    done, _ = await asyncio.wait({pressed}, timeout=1)
    sender.gate.set()
    await asyncio.wait_for(a_pass, timeout=10)
    await asyncio.wait_for(pressed, timeout=10)

    assert len(sender.sent) == 1, "the candidate's card was sent twice"
    assert not done, "the press did not wait for the pass to finish its send"
    [row] = await platform.rows(database)
    assert (row["review_sent"], row["review_message_id"]) == (True, 7001)


@pytest.mark.parametrize("platform", BOTH)
async def test_a_candidate_reviewed_some_other_way_is_closed_unsent(
    database: Database, platform: Platform
) -> None:
    """Marked a seed by hand before its card went."""
    await platform.channels(
        database, (SEED_N, "seed", SEED), (2, "candidate", CANDIDATE)
    )
    offer_id = await platform.pair(database, SEED_N, 2)
    await platform.sent(database, offer_id)
    await platform.review_asked(database, offer_id, channel=2)
    await platform.marked(database, 2, SEED)

    stats = await deliver(database, Recorder())

    assert stats.families == 0
    [row] = await platform.rows(database)
    assert (row["review_sent"], row["review_message_id"]) == (True, None)


# --- a card that lost its question says so ---------------------------------


def closing(text: str) -> str:
    """The line a retired card ends with."""
    return text.rsplit("\n\n", 1)[1]


@pytest.mark.parametrize("platform", BOTH)
async def test_the_other_cards_of_a_group_say_already_one_family(
    database: Database, platform: Platform
) -> None:
    """Cards sent for three pairs of one group of channels — two families
    the operator knows — none answered; one of them confirmed from the
    command line joins the families, and the other two are one family
    through it."""
    await platform.channels(
        database,
        (1, "a", SEED),
        (2, "b", SEED),
        (3, "x", CANDIDATE),
        (4, "y", CANDIDATE),
    )
    await platform.decide(database, 1, 2, "confirmed")
    await platform.decide(database, 3, 4, "confirmed")
    first = await platform.pair(database, 1, 3, score=3.0)
    second = await platform.pair(database, 2, 3, score=2.0)
    third = await platform.pair(database, 1, 4, score=1.0)
    await platform.sent(database, first, second, third)
    await platform.decide(database, 1, 3, "confirmed")
    sender = Recorder()

    stats = await deliver(database, sender)

    assert {
        message_id: closing(text) for message_id, text in sender.closed
    } == {
        501: "Семья — размечено не в боте",
        502: "Уже в одной семье",
        503: "Уже в одной семье",
    }
    assert ", 3 family card(s) closed" in stats.line()
    assert all(row["retired"] for row in await platform.rows(database))

    # Marked: no pass edits them again.
    again = Recorder()
    await deliver(database, again)
    assert again.closed == []


@pytest.mark.parametrize("platform", BOTH)
@pytest.mark.parametrize("now", [NOW, NIGHT], ids=["by day", "at night"])
@pytest.mark.parametrize(
    ("decision", "line"),
    [
        ("confirmed", "Семья — размечено не в боте"),
        ("rejected", "Не семья — размечено не в боте"),
    ],
)
async def test_a_card_whose_pair_was_decided_from_the_command_line_says_so(
    database: Database,
    platform: Platform,
    now: datetime,
    decision: str,
    line: str,
) -> None:
    """The card is drawn again as it would be drawn now, with the line
    that says its question is closed under it — whatever the hour."""
    await platform.channels(
        database, (SEED_N, "seed", SEED), (2, "other", CANDIDATE)
    )
    offer_id = await platform.pair(database, SEED_N, 2)
    await platform.sent(database, offer_id)
    await platform.decide(database, SEED_N, 2, decision)
    sender = Recorder()

    stats = await deliver(database, sender, now=now)

    [(message_id, text)] = sender.closed
    assert message_id == 501
    assert text.endswith(f"\n\n{line}")
    assert text.splitlines()[0] == headings_from(platform)
    assert stats.closed == 1
    assert (await platform.rows(database))[0]["retired"]


def headings_from(platform: Platform) -> str:
    """A pair's card heading, as the platform draws it."""
    if platform.youtube:
        return (
            "🌳 Возможно, семья: "
            '<a href="https://www.youtube.com/@fakehandle1">Fake seed</a> и '
            '<a href="https://www.youtube.com/@fakehandle2">Fake other</a>'
        )
    return (
        "🌳 Возможно, семья: "
        '<a href="https://t.me/fake_seed">@fake_seed</a> и '
        '<a href="https://t.me/fake_other">@fake_other</a>'
    )


@pytest.mark.parametrize("platform", BOTH)
async def test_a_message_the_chat_no_longer_holds_is_given_up(
    database: Database, platform: Platform
) -> None:
    await platform.channels(
        database, (SEED_N, "seed", SEED), (2, "other", CANDIDATE)
    )
    offer_id = await platform.pair(database, SEED_N, 2)
    await platform.sent(database, offer_id)
    await platform.decide(database, SEED_N, 2, "rejected")
    sender = Recorder(gone=frozenset({501}))

    stats = await deliver(database, sender)

    assert len(sender.closed) == 1
    assert (stats.given_up, stats.closed) == (1, 0)
    assert (await platform.rows(database))[0]["retired"]

    # Recorded, so that it is not asked for again.
    again = Recorder()
    await deliver(database, again)
    assert again.closed == []


@pytest.mark.parametrize("platform", BOTH)
async def test_an_edit_that_cannot_be_made_waits_for_the_next_pass(
    database: Database, platform: Platform
) -> None:
    await platform.channels(
        database, (SEED_N, "seed", SEED), (2, "other", CANDIDATE)
    )
    offer_id = await platform.pair(database, SEED_N, 2)
    await platform.sent(database, offer_id)
    await platform.decide(database, SEED_N, 2, "rejected")

    refused = await deliver(database, Recorder(refuse=frozenset({501})))

    assert (refused.failed, refused.closed) == (1, 0)
    assert not (await platform.rows(database))[0]["retired"]

    sender = Recorder()
    await deliver(database, sender)
    assert len(sender.closed) == 1


@pytest.mark.parametrize("platform", BOTH)
async def test_a_decided_card_is_never_touched(
    database: Database, platform: Platform
) -> None:
    """Decided on the card, and its pair made one family through other
    pairs afterwards: the card says what was pressed, and stays so."""
    await platform.channels(
        database,
        (SEED_N, "seed", SEED),
        (2, "other", CANDIDATE),
        (3, "third", CANDIDATE),
    )
    offer_id = await platform.pair(database, SEED_N, 2)
    await platform.sent(database, offer_id)
    async with database.session() as session:
        await session.execute(
            text(
                f"UPDATE {platform.offers} SET decision = 'confirmed', "
                "decided_at = :at WHERE id = :id"
            ),
            {"at": NOW, "id": offer_id},
        )
    await platform.decide(database, SEED_N, 3, "confirmed")
    await platform.decide(database, 3, 2, "confirmed")
    sender = Recorder()

    stats = await deliver(database, sender)

    assert sender.closed == []
    assert stats.closed == 0
    assert not (await platform.rows(database))[0]["retired"]


@pytest.mark.parametrize("platform", BOTH)
async def test_a_withdrawn_pair_s_card_is_left_as_sent(
    database: Database, platform: Platform
) -> None:
    """The pair's decision was withdrawn with a family command: the card
    keeps its buttons, and they answer that."""
    await platform.channels(
        database, (SEED_N, "seed", SEED), (2, "other", CANDIDATE)
    )
    offer_id = await platform.pair(database, SEED_N, 2)
    await platform.sent(database, offer_id)
    await platform.decide(database, SEED_N, 2, "confirmed")
    async with database.session() as session:
        undo = withdraw_youtube if platform.youtube else withdraw_telegram
        await undo(session, platform.key(SEED_N), platform.key(2))

    stats = await deliver(database, Recorder())

    assert stats.closed == 0
    assert not (await platform.rows(database))[0]["retired"]
