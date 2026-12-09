"""The unattended detection that offers the pairs across the platforms.

`run_cross` is what `itgraph offer-families` runs for the pairs across the
platforms: the detection over what is stored, then the raising, buying —
where a key is configured — a payload for each channel about to be named
on a card that has a record and none stored. Offline by construction, and
where a YouTube key is configured the one buy rides a fake API. What the
command prints with its sources is `test_offer_families_cli.py`'s, and
what each statement raises is `test_cross_affiliation_offers.py`'.

Every channel, id, handle and title is invented.
"""

import logging
from typing import Any

import pytest
from conftest import fake_api
from sqlalchemy import select, text
from tglinks import tg_posts
from xplat import (
    CANDIDATE,
    OUTSIDE,
    SEED,
    X1,
    A,
    a_lookup,
    a_video,
    linking_posts,
    records,
    telegram,
    youtube,
)
from ytfakes import FakeYouTube, channel_resource, use_key

from itgraph.config import settings
from itgraph.db import tg_session_lease as session_lease_module
from itgraph.db.models import YtCommand, YtRawChannel, YtRequest
from itgraph.db.session import Database
from itgraph.derive.affiliation_offers import RunSummary, run_cross
from itgraph.tg import client as tg_client

NOTES = (A, "fake_notes", "Fake Notes", SEED)
RAISED = "cross: 1 pair(s) proposed, 1 raised for the bot"


async def run(database: Database) -> RunSummary:
    return await run_cross(database)


async def a_pair_naming_a_channel_the_inventory_does_not_hold(
    database: Database,
) -> None:
    """A seed whose posts link a handle that a stored lookup answers with
    a channel the inventory does not hold: proposed, with nothing to buy
    a payload for."""
    await telegram(database, NOTES)
    await tg_posts(database, A, *linking_posts(10, "fakepodcast"))
    await a_lookup(database, days_ago=1)


async def a_pair_naming_a_channel_with_a_record_and_no_payload(
    database: Database,
) -> None:
    """A seed, and a YouTube channel the inventory holds a record of and
    no payload: five of its stored videos link the seed. Proposed, with a
    payload to buy."""
    await telegram(database, NOTES)
    await youtube(database, (X1, CANDIDATE))
    async with database.session() as session:
        session.add_all(
            [
                a_video(
                    number, X1, title="A talk", description="t.me/fake_notes"
                )
                for number in range(1, 6)
            ]
        )


async def raised(database: Database) -> list[tuple[int, str]]:
    """The pairs raised, strongest first."""
    async with database.session() as session:
        rows = await session.execute(
            text(
                "SELECT tg_channel_id, yt_channel_id FROM affiliation_offers"
                " ORDER BY score DESC, id"
            )
        )
        return [(tg_id, yt_id) for tg_id, yt_id in rows.all()]


async def stored_payloads(database: Database) -> set[str]:
    """The channels a payload is stored for."""
    async with database.session() as session:
        return set(await session.scalars(select(YtRawChannel.channel_id)))


async def journal(database: Database) -> list[tuple[Any, Any, Any]]:
    """What the YouTube journal holds: the command, the method, the units."""
    async with database.session() as session:
        rows = await session.execute(
            select(
                YtRequest.command, YtRequest.method, YtRequest.units
            ).order_by(YtRequest.id)
        )
        return [tuple(row) for row in rows.all()]


# --- what a run buys ------------------------------------------------------


async def test_nothing_is_bought_for_a_channel_the_inventory_does_not_hold(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pair about to be raised naming a channel with no record, in an
    environment with a key: raised, and no request made for it."""
    await a_pair_naming_a_channel_the_inventory_does_not_hold(database)
    use_key(monkeypatch)
    fake = FakeYouTube(channel_resource(9))
    fake_api(monkeypatch, fake)

    summary = await run(database)

    assert summary.line("cross") == RAISED
    assert fake.requests == []
    assert await raised(database) == [(A, OUTSIDE)]
    assert await records(database) == {}


async def test_a_channel_with_a_record_and_no_payload_is_bought_with_the_raising(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In one request, for that channel alone, booked under the command
    that raised the pair; the payload is stored, and titles its card."""
    await a_pair_naming_a_channel_with_a_record_and_no_payload(database)
    use_key(monkeypatch)
    fake = FakeYouTube(
        channel_resource(1, handle="fake_notes", title="Video One")
    )
    fake_api(monkeypatch, fake)

    summary = await run(database)

    assert summary.line("cross") == RAISED
    [asked] = fake.calls("channels")
    assert asked["id"].split(",") == [X1]
    assert await stored_payloads(database) == {X1}
    assert await journal(database) == [
        (YtCommand.OFFER_FAMILIES, "channels.list", 1)
    ]
    assert await raised(database) == [(A, X1)]


async def test_with_no_key_nothing_is_asked_and_the_pairs_are_raised(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A test environment's: the pair is raised all the same, and its
    card names the channel by its id until the refresh."""
    await a_pair_naming_a_channel_with_a_record_and_no_payload(database)
    monkeypatch.setattr(settings, "youtube_api_key", None)
    fake = FakeYouTube(channel_resource(1))
    fake_api(monkeypatch, fake)

    summary = await run(database)

    assert summary.line("cross") == RAISED
    assert fake.requests == []
    assert await stored_payloads(database) == set()
    assert await journal(database) == []
    assert await raised(database) == [(A, X1)]


# --- what a run takes and says --------------------------------------------


async def test_no_session_is_taken(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No request to Telegram and no lease: a run reads what is stored."""

    async def refuse(*_: Any, **__: Any) -> Any:
        raise AssertionError("a request left the process")

    monkeypatch.setattr(tg_client, "connected", refuse)
    monkeypatch.setattr(session_lease_module, "session_lease", refuse)
    monkeypatch.setattr(settings, "youtube_api_key", None)
    await a_pair_naming_a_channel_with_a_record_and_no_payload(database)

    assert (await run(database)).line("cross") == RAISED


async def test_a_run_says_counts_alone(
    database: Database, caplog: pytest.LogCaptureFixture
) -> None:
    """Names nothing, in the summary or in the log: a job's output is
    kept, and the inventory's names are the operator's subscriptions."""
    await a_pair_naming_a_channel_with_a_record_and_no_payload(database)

    with caplog.at_level(logging.DEBUG):
        summary = await run(database)

    assert summary.line("cross") == RAISED
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for said in ("fake_notes", "Fake Notes", "A talk", "fakehandle"):
        assert said not in logged, said
