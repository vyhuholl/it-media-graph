"""`itgraph offer-families` end to end, against a `_test` database.

The unattended detection on each platform: what it says, what it stores,
and the pairs it raises once. Offline by construction — a Telegram
client cannot be had and the session lease cannot be taken — and, where
a YouTube key is configured, the one buy rides a fake API. Every id and
name is fake and spelled so.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from conftest import fake_api
from sqlalchemy import select, text
from test_cross_offer_families import (
    a_pair_naming_a_channel_with_a_record_and_no_payload,
)
from typer.testing import CliRunner
from ytfakes import (
    FakeYouTube,
    channel_id,
    channel_resource,
    error_body,
    use_key,
)

from itgraph.cli import app
from itgraph.config import settings
from itgraph.db import tg_affiliation_offers as telegram_offers
from itgraph.db import tg_session_lease as session_lease_module
from itgraph.db import yt_affiliation_offers as youtube_offers
from itgraph.db.models import (
    AffiliationCandidate,
    AffiliationDecision,
    AffiliationOffer,
    ChannelKind,
    ChannelStatus,
    DiscoverySource,
    RejectReason,
    YtAffiliationCandidate,
    YtAffiliationOffer,
    YtChannel,
    YtChannelKind,
    YtCommand,
    YtLang,
    YtRejectReason,
    YtRequest,
)
from itgraph.db.session import Database
from itgraph.db.tg_channels import (
    DiscoveredChannel,
    mark_channel,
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
from itgraph.tg import client as tg_client

runner = CliRunner()


@dataclass(frozen=True, slots=True)
class Platform:
    """One platform, as the command, the output and the tables name it."""

    source: str
    said: str
    offers: str
    candidates: str
    runs: str


TELEGRAM = Platform(
    "tg",
    "telegram",
    "tg_affiliation_offers",
    "tg_affiliation_candidates",
    "tg_affiliation_runs",
)
YOUTUBE = Platform(
    "yt",
    "youtube",
    "yt_affiliation_offers",
    "yt_affiliation_candidates",
    "yt_affiliation_runs",
)
BOTH = (TELEGRAM, YOUTUBE)

# Three channels sharing one token — the first names it in its
# description — and two sharing nothing with anyone. The detection
# proposes every pair of the three, and no other pair, on each platform.
GROUP = (1, 2, 3)
PAIRS = [(1, 2), (1, 3), (2, 3)]
SEED = ChannelStatus.SEED
CANDIDATE = ChannelStatus.CANDIDATE

# Telegram: usernames of the token the group shares, and a description
# that names it as a handle. YouTube: titles of that token, and a
# description that names the second channel of the group by its id.
NAMES = {
    1: "fake_kindred",
    2: "fake_kindred_logs",
    3: "fake_kindred_files",
    4: "fake_lone",
    5: "fake_quiet",
}
TITLES = {
    1: "Kindred Hub",
    2: "Kindred Blog",
    3: "Kindred Files",
    4: "Lone Diary",
    5: "Quiet Essays",
}


def key(platform: Platform, n: int) -> Any:
    """Channel ``n``'s id on the platform: a number no channel has, or a
    fake ``UC…``."""
    return 2000000000 + n if platform is TELEGRAM else channel_id(n)


def number(platform: Platform, channel: Any) -> int:
    """A stored channel id, back as the test numbers it."""
    return channel - 2000000000 if platform is TELEGRAM else int(channel[-9:])


def resource(n: int) -> dict[str, Any]:
    """A channel payload as the detection reads it: a title, and for the
    hub a description naming a channel of the group."""
    payload = channel_resource(n, handle=f"fakehandle{n}", title=TITLES[n])
    if n == 1:
        payload["snippet"]["description"] = (
            f"We also run youtube.com/channel/{channel_id(2)}"
        )
    return payload


async def _review(
    session: Any, platform: Platform, n: int, status: ChannelStatus
) -> None:
    """Review channel ``n`` to ``status``, as a mark command records it."""
    if platform is TELEGRAM:
        if status is not CANDIDATE:
            await mark_channel(
                session,
                key(platform, n),
                status=status,
                kind=ChannelKind.PERSONAL if status is SEED else None,
                reject_reason=(
                    RejectReason.NOT_IT
                    if status is ChannelStatus.REJECTED
                    else None
                ),
            )
        return
    record = await session.get(YtChannel, channel_id(n))
    assert record is not None
    record.status = status
    if status is not CANDIDATE:
        record.kind = YtChannelKind.PERSONAL
        record.lang = YtLang.EN
        record.reviewed_at = datetime.now(UTC)
    if status is ChannelStatus.REJECTED:
        record.reject_reason = YtRejectReason.NOT_IT


async def seed(
    url: str,
    platform: Platform,
    statuses: dict[int, ChannelStatus],
    *,
    payload_less: Iterable[int] = (),
) -> None:
    """The channels reviewed to the statuses named, with what the
    detection reads — on YouTube a payload for each channel but the
    ones named ``payload_less``."""
    database = Database(url)
    try:
        async with database.session() as session:
            if platform is TELEGRAM:
                await upsert_channels(
                    session,
                    [
                        DiscoveredChannel(
                            key(platform, n), NAMES[n], "Fake", False
                        )
                        for n in statuses
                    ],
                    discovered_via=DiscoverySource.OWN_SUBSCRIPTIONS,
                )
                if 1 in statuses:
                    await session.execute(
                        text(
                            "INSERT INTO tg_raw_channels "
                            "(channel_id, payload) VALUES (:hub, :payload)"
                        ),
                        {
                            "hub": key(platform, 1),
                            "payload": '{"full_chat": {"about": "Блогер @kindred"}}',
                        },
                    )
            else:
                await create_channels(
                    session, [channel_id(n) for n in statuses]
                )
                await store_payloads(
                    session,
                    {
                        channel_id(n): resource(n)
                        for n in statuses
                        if n not in payload_less
                    },
                    fetched_at=datetime.now(UTC),
                )
            for n, status in statuses.items():
                await _review(session, platform, n, status)
    finally:
        await database.dispose()


def reviewed(*reviews: tuple[int, ChannelStatus]) -> dict[int, ChannelStatus]:
    return dict(reviews)


async def review(
    url: str, platform: Platform, n: int, status: ChannelStatus
) -> None:
    """Review a channel later: `itgraph <platform> mark`."""
    database = Database(url)
    try:
        async with database.session() as session:
            await _review(session, platform, n, status)
    finally:
        await database.dispose()


async def decide_pair(
    url: str, platform: Platform, a: int, b: int, decision: str
) -> None:
    """What `itgraph <platform> family` records for a pair."""
    database = Database(url)
    try:
        async with database.session() as session:
            if platform is TELEGRAM:
                confirmed, rejected = confirm_telegram, reject_telegram
            else:
                confirmed, rejected = confirm_youtube, reject_youtube
            if decision == "confirmed":
                await confirmed(session, [key(platform, a), key(platform, b)])
            else:
                await rejected(session, key(platform, a), key(platform, b))
    finally:
        await database.dispose()


async def stored_pair(
    url: str, platform: Platform, a: int, b: int, score: float = 0.5
) -> None:
    """A pair a hand command proposed under other thresholds, awaiting
    review: a stored candidate the unattended run's own detection does
    not propose."""
    database = Database(url)
    try:
        async with database.session() as session:
            if platform is TELEGRAM:
                session.add(
                    AffiliationCandidate(
                        channel_a=key(platform, a),
                        channel_b=key(platform, b),
                        score=score,
                    )
                )
            else:
                session.add(
                    YtAffiliationCandidate(
                        channel_a=key(platform, a),
                        channel_b=key(platform, b),
                        score=score,
                    )
                )
    finally:
        await database.dispose()


async def table(
    url: str, platform: Platform, name: str, order: str = "id"
) -> list[dict[str, Any]]:
    """What a table holds, by its columns' names, ordered as asked —
    oldest row first by default."""
    database = Database(url)
    try:
        async with database.session() as session:
            rows = await session.execute(
                text(f"SELECT * FROM {name} ORDER BY {order}")
            )
            return [dict(row) for row in rows.mappings()]
    finally:
        await database.dispose()


@asynccontextmanager
async def _session(url: str) -> AsyncIterator[Any]:
    database = Database(url)
    try:
        async with database.session() as session:
            yield session
    finally:
        await database.dispose()


async def confirmed_on_a_card(
    url: str, platform: Platform, a: int, b: int
) -> None:
    """The pair decided on its card, as the pass applies the press: the
    card sent, «Да» recorded, the confirmation landed."""
    offers = telegram_offers if platform is TELEGRAM else youtube_offers
    offer = AffiliationOffer if platform is TELEGRAM else YtAffiliationOffer
    async with _session(url) as session:
        offer_id = await session.scalar(
            select(offer.id).where(
                offer.channel_a == key(platform, a),
                offer.channel_b == key(platform, b),
                offer.withdrawn_at.is_(None),
            )
        )
        await offers.mark_card_sent(
            session, offer_id, at=datetime.now(UTC), message_id=501
        )
        assert await offers.record_decision(
            session, offer_id, decision=AffiliationDecision.CONFIRMED
        )
    async with _session(url) as session:
        [decided] = await offers.decided_pairs_unapplied(session)
        assert await offers.apply_pair_decision(session, decided)


async def offered(
    url: str, platform: Platform
) -> list[tuple[int, int, str | None, bool, bool]]:
    """The offers, oldest first: the pair, the decision on its card,
    whether the card was sent, and whether the offer was withdrawn."""
    rows = await table(url, platform, platform.offers)
    return [
        (
            number(platform, row["channel_a"]),
            number(platform, row["channel_b"]),
            row["decision"],
            row["delivered_at"] is not None,
            row["withdrawn_at"] is not None,
        )
        for row in rows
    ]


def pairs_of(offers: Iterable[tuple[Any, ...]]) -> list[tuple[int, int]]:
    return [(row[0], row[1]) for row in offers]


def line(platform: Platform, proposed: int, raised: int) -> str:
    return (
        f"{platform.said}: {proposed} pair(s) proposed, "
        f"{raised} raised for the bot"
    )


def run(source: Platform | None = None) -> Any:
    args = ["offer-families"]
    if source is not None:
        args += ["--source", source.source]
    return runner.invoke(app, args)


# --- what a run says and stores -------------------------------------------


@pytest.mark.parametrize("platform", BOTH)
def test_a_run_says_counts_alone(
    cli_database: str,
    platform: Platform,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Names nothing, on the output or in the log: a job's output is
    kept, and the inventory's names are the operator's subscriptions."""
    asyncio.run(seed(cli_database, platform, {n: SEED for n in GROUP}))

    with caplog.at_level(logging.DEBUG):
        result = run(platform)

    assert result.exit_code == 0, result.output
    assert result.output == line(platform, 3, 3) + "\n"
    logged = "\n".join(entry.getMessage() for entry in caplog.records)
    for said in ("fake_kindred", "Kindred", "fakehandle", "kindred"):
        assert said not in logged, said


def test_both_sources_say_a_line_each(cli_database: str) -> None:
    """And under `all` the pairs across the platforms say theirs, last:
    nothing proposes one here."""
    for platform in BOTH:
        asyncio.run(seed(cli_database, platform, {n: SEED for n in GROUP}))

    result = run()

    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == [
        line(TELEGRAM, 3, 3),
        line(YOUTUBE, 3, 3),
        "cross: 0 pair(s) proposed, 0 raised for the bot",
    ]


@pytest.mark.parametrize("platform", BOTH)
def test_a_source_leaves_the_other_platform_alone(
    cli_database: str, platform: Platform
) -> None:
    other = YOUTUBE if platform is TELEGRAM else TELEGRAM
    for seeded in BOTH:
        asyncio.run(seed(cli_database, seeded, {n: SEED for n in GROUP}))

    result = run(platform)

    assert result.exit_code == 0, result.output
    assert result.output == line(platform, 3, 3) + "\n"
    assert asyncio.run(table(cli_database, other, other.offers)) == []
    assert asyncio.run(table(cli_database, other, other.runs)) == []


def test_the_pairs_across_the_platforms_say_a_line_of_their_own(
    cli_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--source cross` raises the pairs across the platforms alone and
    says so; where no key is configured, nothing is asked for them."""
    monkeypatch.setattr(settings, "youtube_api_key", None)
    asyncio.run(
        a_pair_naming_a_channel_with_a_record_and_no_payload(
            Database(cli_database)
        )
    )

    result = runner.invoke(app, ["offer-families", "--source", "cross"])

    assert result.exit_code == 0, result.output
    assert result.output == "cross: 1 pair(s) proposed, 1 raised for the bot\n"
    assert asyncio.run(table(cli_database, TELEGRAM, TELEGRAM.offers)) == []


@pytest.mark.parametrize("platform", BOTH)
def test_the_run_stores_what_the_hand_command_stores(
    cli_database: str, platform: Platform
) -> None:
    """The same detection, on the hand command's defaults: the same
    candidates, under a run of the same parameters."""
    asyncio.run(
        seed(
            cli_database,
            platform,
            reviewed((1, SEED), (2, CANDIDATE), (3, SEED)),
        )
    )

    unattended = run(platform)
    assert unattended.exit_code == 0, unattended.output
    stored = asyncio.run(
        table(cli_database, platform, platform.candidates, "channel_a")
    )
    [first_run] = asyncio.run(table(cli_database, platform, platform.runs))

    hand = runner.invoke(app, ["affiliates", "--source", platform.source])

    assert hand.exit_code == 0, hand.output
    # Each run points the candidates at itself; all else is the same.
    assert _without(
        asyncio.run(
            table(cli_database, platform, platform.candidates, "channel_a")
        ),
        "run_id",
    ) == _without(stored, "run_id")
    *_, hand_run = asyncio.run(table(cli_database, platform, platform.runs))
    assert _without([hand_run], "id", "ran_at") == _without(
        [first_run], "id", "ran_at"
    )


def _without(
    rows: list[dict[str, Any]], *columns: str
) -> list[dict[str, Any]]:
    return [
        {name: value for name, value in row.items() if name not in columns}
        for row in rows
    ]


def test_no_session_is_taken(
    cli_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Everything the run reads was collected by earlier passes: it makes
    no request to Telegram and must not even ask for the session."""

    def refuse() -> None:
        raise AssertionError("offer-families must not connect to Telegram")

    @asynccontextmanager
    async def held(command: str, **_: Any) -> AsyncIterator[None]:
        raise AssertionError("offer-families took the session lease")
        yield  # pragma: no cover - unreachable by design

    monkeypatch.setattr(tg_client, "connected", refuse)
    monkeypatch.setattr(session_lease_module, "session_lease", held)
    for platform in BOTH:
        asyncio.run(seed(cli_database, platform, {n: SEED for n in GROUP}))

    result = run()

    assert result.exit_code == 0, result.output


# --- a pair is offered once -----------------------------------------------


@pytest.mark.parametrize("platform", BOTH)
def test_a_new_pair_is_raised(cli_database: str, platform: Platform) -> None:
    asyncio.run(
        seed(
            cli_database,
            platform,
            reviewed((1, SEED), (2, CANDIDATE), (3, CANDIDATE)),
        )
    )

    result = run(platform)

    assert result.exit_code == 0, result.output
    assert result.output == line(platform, 3, 2) + "\n"
    assert pairs_of(asyncio.run(offered(cli_database, platform))) == [
        (1, 2),
        (1, 3),
    ]


@pytest.mark.parametrize("platform", BOTH)
def test_a_pair_with_no_seed_is_stored_and_not_raised(
    cli_database: str, platform: Platform
) -> None:
    asyncio.run(seed(cli_database, platform, {n: CANDIDATE for n in GROUP}))

    result = run(platform)

    assert result.exit_code == 0, result.output
    assert result.output == line(platform, 3, 0) + "\n"
    assert asyncio.run(offered(cli_database, platform)) == []
    stored = asyncio.run(
        table(cli_database, platform, platform.candidates, "channel_a")
    )
    assert [
        (
            number(platform, row["channel_a"]),
            number(platform, row["channel_b"]),
        )
        for row in stored
    ] == PAIRS


@pytest.mark.parametrize("platform", BOTH)
def test_a_seed_accepted_later_raises_the_stored_pairs(
    cli_database: str, platform: Platform
) -> None:
    asyncio.run(seed(cli_database, platform, {n: CANDIDATE for n in GROUP}))
    first = run(platform)
    assert first.output == line(platform, 3, 0) + "\n"
    asyncio.run(review(cli_database, platform, 1, SEED))

    result = run(platform)

    assert result.exit_code == 0, result.output
    assert result.output == line(platform, 3, 2) + "\n"
    assert pairs_of(asyncio.run(offered(cli_database, platform))) == [
        (1, 2),
        (1, 3),
    ]


@pytest.mark.parametrize("platform", BOTH)
@pytest.mark.parametrize("decision", ("confirmed", "rejected"))
def test_a_decided_pair_is_not_raised(
    cli_database: str, platform: Platform, decision: str
) -> None:
    asyncio.run(seed(cli_database, platform, {n: SEED for n in GROUP}))
    runner.invoke(app, ["affiliates", "--source", platform.source])
    asyncio.run(decide_pair(cli_database, platform, 1, 2, decision))

    result = run(platform)

    assert result.exit_code == 0, result.output
    # A confirmed pair is no longer proposed; a rejected one still is.
    assert result.output.endswith("2 raised for the bot\n")
    assert pairs_of(asyncio.run(offered(cli_database, platform))) == [
        (1, 3),
        (2, 3),
    ]


@pytest.mark.parametrize("platform", BOTH)
def test_two_channels_already_in_one_family_are_not_raised(
    cli_database: str, platform: Platform
) -> None:
    """The pair of the hub and the second channel was proposed, and still
    awaits review; both belong to one family through the fourth channel."""
    asyncio.run(seed(cli_database, platform, {n: SEED for n in range(1, 6)}))
    runner.invoke(app, ["affiliates", "--source", platform.source])
    asyncio.run(decide_pair(cli_database, platform, 1, 4, "confirmed"))
    asyncio.run(decide_pair(cli_database, platform, 4, 2, "confirmed"))

    result = run(platform)

    assert result.exit_code == 0, result.output
    assert result.output == line(platform, 2, 2) + "\n"
    assert pairs_of(asyncio.run(offered(cli_database, platform))) == [
        (1, 3),
        (2, 3),
    ]


@pytest.mark.parametrize("platform", BOTH)
def test_the_first_run_raises_every_pair_awaiting_review(
    cli_database: str, platform: Platform
) -> None:
    """Three of the detection's own, and one a hand command proposed —
    none offered before."""
    asyncio.run(seed(cli_database, platform, {n: SEED for n in range(1, 5)}))
    asyncio.run(stored_pair(cli_database, platform, 1, 4, score=0.5))

    result = run(platform)

    assert result.exit_code == 0, result.output
    assert result.output == line(platform, 3, 4) + "\n"
    assert sorted(
        pairs_of(asyncio.run(offered(cli_database, platform)))
    ) == sorted([*PAIRS, (1, 4)])


@pytest.mark.parametrize("platform", BOTH)
def test_an_unanswered_card_is_not_raised_again(
    cli_database: str, platform: Platform
) -> None:
    asyncio.run(seed(cli_database, platform, {n: SEED for n in GROUP}))
    run(platform)

    async def cards_sent() -> None:
        offers = telegram_offers if platform is TELEGRAM else youtube_offers
        async with _session(cli_database) as session:
            for offer_id in await _ids(session, platform):
                await offers.mark_card_sent(
                    session, offer_id, at=datetime.now(UTC), message_id=501
                )

    asyncio.run(cards_sent())
    again = run(platform)

    assert again.exit_code == 0, again.output
    assert again.output == line(platform, 3, 0) + "\n"
    assert [
        (a, b, sent, withdrawn)
        for a, b, _, sent, withdrawn in asyncio.run(
            offered(cli_database, platform)
        )
    ] == [(*pair, True, False) for pair in PAIRS]


async def _ids(session: Any, platform: Platform) -> list[int]:
    offer = AffiliationOffer if platform is TELEGRAM else YtAffiliationOffer
    return list(await session.scalars(select(offer.id).order_by(offer.id)))


@pytest.mark.parametrize("platform", BOTH)
def test_a_hand_run_s_pair_is_raised(
    cli_database: str, platform: Platform
) -> None:
    # The rest of the inventory is left unreviewed, so its pairs — which
    # the detection proposes — have no seed on a side.
    asyncio.run(
        seed(
            cli_database,
            platform,
            reviewed((4, SEED), *[(n, CANDIDATE) for n in (1, 2, 3, 5)]),
        )
    )
    asyncio.run(stored_pair(cli_database, platform, 4, 5))

    result = run(platform)

    assert result.exit_code == 0, result.output
    assert result.output == line(platform, 3, 1) + "\n"
    assert pairs_of(asyncio.run(offered(cli_database, platform))) == [(4, 5)]


# --- a withdrawn pair is offered again ------------------------------------


@pytest.mark.parametrize("platform", BOTH)
def test_a_withdrawn_pair_is_raised_again_and_the_earlier_row_stays(
    cli_database: str, platform: Platform
) -> None:
    asyncio.run(seed(cli_database, platform, {n: SEED for n in GROUP}))
    run(platform)
    asyncio.run(confirmed_on_a_card(cli_database, platform, 1, 2))

    async def withdraw() -> None:
        database = Database(cli_database)
        try:
            async with database.session() as session:
                undo = (
                    withdraw_telegram
                    if platform is TELEGRAM
                    else withdraw_youtube
                )
                await undo(session, key(platform, 1), key(platform, 2))
        finally:
            await database.dispose()

    asyncio.run(withdraw())
    again = run(platform)

    assert again.exit_code == 0, again.output
    assert again.output == line(platform, 3, 1) + "\n"
    offers = asyncio.run(offered(cli_database, platform))
    assert offers == [
        (1, 2, "confirmed", True, True),
        (1, 3, None, False, False),
        (2, 3, None, False, False),
        (1, 2, None, False, False),
    ]


# --- the YouTube buy ------------------------------------------------------


async def stored_payloads(url: str) -> set[str]:
    """The channels a payload is stored for."""
    return {
        row["channel_id"]
        for row in await table(
            url, YOUTUBE, "yt_raw_channels", order="channel_id"
        )
    }


async def journal(url: str) -> list[tuple[Any, str, int]]:
    database = Database(url)
    try:
        async with database.session() as session:
            rows = await session.execute(
                select(YtRequest.command, YtRequest.method, YtRequest.units)
            )
            return [(row[0], row[1], row[2]) for row in rows]
    finally:
        await database.dispose()


def test_the_raising_buys_the_payload_less_in_one_request(
    cli_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One call for every channel the pairs to raise name that has no
    payload, booked under the command that raised them."""
    asyncio.run(
        seed(
            cli_database,
            YOUTUBE,
            reviewed((1, SEED), (2, CANDIDATE), (3, CANDIDATE)),
            payload_less=(2, 3),
        )
    )
    asyncio.run(stored_pair(cli_database, YOUTUBE, 1, 2))
    asyncio.run(stored_pair(cli_database, YOUTUBE, 1, 3))
    use_key(monkeypatch)
    fake = FakeYouTube(channel_resource(2), channel_resource(3))
    fake_api(monkeypatch, fake)

    result = run(YOUTUBE)

    assert result.exit_code == 0, result.output
    assert result.output == line(YOUTUBE, 1, 2) + "\n"
    [asked] = fake.calls("channels")
    assert set(asked["id"].split(",")) == {channel_id(2), channel_id(3)}
    assert {channel_id(2), channel_id(3)} <= asyncio.run(
        stored_payloads(cli_database)
    )
    assert asyncio.run(journal(cli_database)) == [
        (YtCommand.OFFER_FAMILIES, "channels.list", 1)
    ]


def test_with_no_key_nothing_is_asked_and_the_pairs_are_raised(
    cli_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio.run(
        seed(
            cli_database,
            YOUTUBE,
            reviewed((1, SEED), (2, CANDIDATE)),
            payload_less=(2,),
        )
    )
    asyncio.run(stored_pair(cli_database, YOUTUBE, 1, 2))
    monkeypatch.setattr(settings, "youtube_api_key", None)
    fake = FakeYouTube(channel_resource(2))
    fake_api(monkeypatch, fake)

    result = run(YOUTUBE)

    assert result.exit_code == 0, result.output
    assert result.output == line(YOUTUBE, 1, 1) + "\n"
    assert fake.requests == []
    assert channel_id(2) not in asyncio.run(stored_payloads(cli_database))
    assert asyncio.run(journal(cli_database)) == []


def test_a_refused_buy_still_raises_the_pairs(
    cli_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call is refused three times over: the pairs are raised as
    ever, and their cards link by id until the refresh."""
    asyncio.run(
        seed(
            cli_database,
            YOUTUBE,
            reviewed((1, SEED), (2, CANDIDATE), (3, CANDIDATE)),
            payload_less=(2, 3),
        )
    )
    asyncio.run(stored_pair(cli_database, YOUTUBE, 1, 2))
    asyncio.run(stored_pair(cli_database, YOUTUBE, 1, 3))
    use_key(monkeypatch)
    fake = FakeYouTube()
    fake.queued = [
        httpx.Response(500, json=error_body(500, "backendError"))
    ] * 3
    fake_api(monkeypatch, fake)

    result = run(YOUTUBE)

    assert result.exit_code == 0, result.output
    assert result.output == line(YOUTUBE, 1, 2) + "\n"
    assert len(fake.calls("channels")) == 3
    assert channel_id(2) not in asyncio.run(stored_payloads(cli_database))
    assert pairs_of(asyncio.run(offered(cli_database, YOUTUBE))) == [
        (1, 2),
        (1, 3),
    ]
