"""The decisions the bot records on the two offer tables, under their own
guards.

A handler reads an offer before it records, but two presses at once can
both read "nothing decided": what makes one of them land is the statement
— one `UPDATE … WHERE decision IS NULL`, so the second finds it taken —
and what keeps a press on a card the bot never sent, or on a pair
withdrawn since, from recording anything. Those are read here by the
statements themselves: the dispatcher's tests cannot see them, a handler
refusing the same press one step earlier (`test_bot_family_handlers`).

Ids, usernames, handles and titles are fake and spelled so.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from test_family_delivery import BOTH, SEED, Platform, read

from itgraph.db import tg_affiliation_offers as telegram
from itgraph.db import yt_affiliation_offers as youtube
from itgraph.db.models import (
    AffiliationDecision,
    ChannelKind,
    ChannelStatus,
    RejectReason,
    YtChannelKind,
    YtLang,
    YtRejectReason,
)
from itgraph.db.session import Database

CONFIRMED, REJECTED = (
    AffiliationDecision.CONFIRMED,
    AffiliationDecision.REJECTED,
)
MAYBE = ChannelStatus.MAYBE


async def decide(
    session: AsyncSession,
    platform: Platform,
    offer_id: int,
    decision: AffiliationDecision,
) -> bool:
    """«Да» or «Нет» on the pair's card."""
    if platform.youtube:
        return await youtube.record_decision(
            session, offer_id, decision=decision
        )
    return await telegram.record_decision(session, offer_id, decision=decision)


async def review(
    session: AsyncSession,
    platform: Platform,
    offer_id: int,
    status: ChannelStatus,
    *,
    kind: str = "personal",
    reason: str | None = None,
    language: str | None = "ru",
) -> bool:
    """A deciding press on the candidate's card: a seed — with its kind,
    and on YouTube with its language too — a maybe, or a rejection with
    its reason."""
    seed = status is SEED
    if platform.youtube:
        return await youtube.record_review(
            session,
            offer_id,
            status=status,
            kind=YtChannelKind(kind) if seed else None,
            language=YtLang(language) if seed else None,
            reason=YtRejectReason(reason) if reason else None,
        )
    return await telegram.record_review(
        session,
        offer_id,
        status=status,
        kind=ChannelKind(kind) if seed else None,
        reason=RejectReason(reason) if reason else None,
    )


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_of_two_presses_at_once_one_decision_is_recorded(
    database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered(database)

    async with database.session() as session:
        first = await decide(session, platform, offer_id, CONFIRMED)
        second = await decide(session, platform, offer_id, REJECTED)

    assert (first, second) == (True, False)
    (row,) = await read(
        database, f"SELECT decision::text FROM {platform.offers}"
    )
    assert row["decision"] == "confirmed"


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_nothing_is_decided_on_a_card_whose_pair_was_withdrawn(
    database: Database, platform: Platform
) -> None:
    """A card still undecided, under a pair a family command decided and
    then withdrew: the card stays in the chat, and decides nothing."""
    offer_id = await platform.offered(database, other=SEED)
    await platform.withdrawn(database)

    async with database.session() as session:
        press = await decide(session, platform, offer_id, CONFIRMED)

    assert press is False
    (row,) = await read(
        database, f"SELECT decision::text FROM {platform.offers}"
    )
    assert row["decision"] is None


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_nothing_is_decided_on_a_card_the_bot_did_not_send(
    database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered(database, sent=False)

    async with database.session() as session:
        recorded = await decide(session, platform, offer_id, CONFIRMED)

    assert recorded is False
    (row,) = await read(
        database, f"SELECT decision::text, decided_at FROM {platform.offers}"
    )
    assert (row["decision"], row["decided_at"]) == (None, None)


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_nothing_is_recorded_on_a_withdrawn_offer(
    database: Database, platform: Platform
) -> None:
    """The pair confirmed on its card, the candidate's card sent under it,
    and the decision withdrawn by a family command since: both cards stay
    in the chat, and neither records anything any more."""
    offer_id = await platform.offered_for_review(database)
    await platform.withdrawn(database)

    async with database.session() as session:
        press = await decide(session, platform, offer_id, REJECTED)
        on_review = await review(session, platform, offer_id, SEED)

    assert (press, on_review) == (False, False)


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_review_is_started_once_and_only_after_yes(
    database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered(database)
    channel = platform.key(2)

    async with database.session() as session:
        before = (
            await youtube.start_review(session, offer_id, channel_id=channel)
            if platform.youtube
            else await telegram.start_review(
                session, offer_id, channel_id=channel
            )
        )
        await decide(session, platform, offer_id, CONFIRMED)
        after = (
            await youtube.start_review(session, offer_id, channel_id=channel)
            if platform.youtube
            else await telegram.start_review(
                session, offer_id, channel_id=channel
            )
        )
        again = (
            await youtube.start_review(session, offer_id, channel_id=channel)
            if platform.youtube
            else await telegram.start_review(
                session, offer_id, channel_id=channel
            )
        )

    assert (before, after, again) == (False, True, False)


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_of_two_presses_at_once_one_review_is_recorded(
    database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered_for_review(database)

    async with database.session() as session:
        first = await review(session, platform, offer_id, SEED)
        second = await review(session, platform, offer_id, MAYBE)

    assert (first, second) == (True, False)
    (row,) = await read(
        database,
        f"SELECT review_decision::text, review_kind::text FROM {platform.offers}",
    )
    assert (row["review_decision"], row["review_kind"]) == ("seed", "personal")


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_no_review_is_recorded_on_a_card_the_bot_did_not_send(
    database: Database, platform: Platform
) -> None:
    """The pair confirmed on its card, so the review asked — and its card
    not sent yet."""
    offer_id = await platform.offered(database)
    await platform.review_asked(database, offer_id, 2)

    async with database.session() as session:
        recorded = await review(session, platform, offer_id, SEED)

    assert recorded is False
    (row,) = await read(
        database, f"SELECT review_decision::text FROM {platform.offers}"
    )
    assert row["review_decision"] is None
