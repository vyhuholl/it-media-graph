"""The decisions taken on the cards of pairs across the platforms reaching
the inventory, against a `_test` database.

`itgraph apply-reviews` applies them — the `reviews` container of
`itgraph-detect`, within fifteen minutes of a press: the pairs first,
through the family commands' own functions — a confirmation making the
record of a YouTube channel the inventory does not hold — then the
reviews of the candidates on their cards, of either platform, through a
rising decision's rule, and only under a pair's decision that landed.
What is read here is what the inventory holds afterwards, and what the
offer recorded of it.

Every channel, id, handle and title is invented.
"""

from typing import Any

import pytest
from sqlalchemy import text
from xplat import (
    CANDIDATE,
    CONFIRMED,
    OUTSIDE,
    SEED,
    X1,
    X2,
    A,
    B,
    keys,
    marked_a_seed,
    offered,
    offered_row,
    records,
    reviewed_on,
    stored,
    telegram,
    telegram_review,
    youtube,
    youtube_review,
)

from itgraph.db import affiliation_offers as cross
from itgraph.db.affiliation import reject_affiliation, withdraw_affiliation
from itgraph.db.models import (
    AffiliationDecision,
    ChannelStatus,
    RejectReason,
    YtRejectReason,
)
from itgraph.db.session import Database
from itgraph.derive.affiliation_offers import apply_cross

REJECTED = AffiliationDecision.REJECTED
MAYBE, REJECTED_CHANNEL = ChannelStatus.MAYBE, ChannelStatus.REJECTED
NOTES = (A, "fake_notes", "Fake Notes", SEED)
POD = (B, "fake_pod", "Fake Pod", CANDIDATE)

# What an offer recorded of applying: the pair's decision and the review
# on the same row. `None` is a review never decided on the card.
PAIR_APPLIED = {
    "applied": True,
    "at": True,
    "review_applied": None,
    "review_at": False,
}
PAIR_NOT_APPLIED = {
    "applied": False,
    "at": True,
    "review_applied": None,
    "review_at": False,
}
BOTH_APPLIED = {
    "applied": True,
    "at": True,
    "review_applied": True,
    "review_at": True,
}
BOTH_NOT_APPLIED = {
    "applied": False,
    "at": True,
    "review_applied": False,
    "review_at": True,
}
REVIEW_NOT_APPLIED = {
    "applied": True,
    "at": True,
    "review_applied": False,
    "review_at": True,
}


async def apply(database: Database) -> Any:
    """`itgraph apply-reviews`' step for the pairs across the platforms."""
    return await apply_cross(database)


async def press(database: Database, offer_id: int, decision: Any) -> None:
    """«Да» or «Нет» on the pair's card, as the bot records it."""
    async with database.session() as session:
        assert await cross.record_decision(
            session, offer_id, decision=decision
        )


async def recorded(database: Database, offer_id: int) -> dict[str, Any]:
    """What the offer recorded of applying: the pair's decision and the
    review's — in the group of the platform it is of — on the same row."""
    row = await offered_row(database, offer_id)
    review = "tg" if row["review_tg_channel_id"] is not None else "yt"
    return {
        "applied": row["applied"],
        "at": row["applied_at"] is not None,
        "review_applied": row[f"review_{review}_applied"],
        "review_at": row[f"review_{review}_applied_at"] is not None,
    }


async def the_pair(database: Database) -> tuple[Any, ...]:
    """The stored pair's decision and when it was decided."""
    async with database.session() as session:
        row = await session.execute(
            text(
                "SELECT decision::text, decided_at FROM affiliation_candidates"
            )
        )
        return tuple(row.one())


# --- a pair's decision -----------------------------------------------------


@pytest.mark.parametrize(
    ("decision", "spelled"),
    [(CONFIRMED, "confirmed"), (REJECTED, "rejected")],
    ids=["yes", "no"],
)
async def test_a_pair_decided_in_the_bot_is_recorded(
    database: Database, decision: Any, spelled: str
) -> None:
    """As a family command records the same decision, with when it was
    decided; and a confirmed pair makes its channels one family."""
    await telegram(database, NOTES)
    await youtube(database, (X1, CANDIDATE))
    offer_id = await offered(database, (A, X1))
    await press(database, offer_id, decision)

    summary = await apply(database)

    assert (summary.pairs_applied, summary.pairs_not_applied) == (1, 0)
    assert await stored(database) == {(A, X1): spelled}
    families = await keys(database)
    assert families == (
        {f"tg:{A}": f"tg:{A}", f"yt:{X1}": f"tg:{A}"}
        if decision is CONFIRMED
        else {}
    )
    assert await recorded(database, offer_id) == PAIR_APPLIED


async def test_a_confirmation_makes_the_record_of_a_channel_the_inventory_does_not_hold(
    database: Database,
) -> None:
    """«Да» on a pair whose YouTube channel the inventory does not hold:
    the pass creates it a `candidate` under `affiliation`, records the
    pair confirmed, and its channels are one family."""
    await telegram(database, NOTES)
    offer_id = await offered(database, (A, OUTSIDE))
    await press(database, offer_id, CONFIRMED)

    summary = await apply(database)

    assert (summary.pairs_applied, summary.pairs_not_applied) == (1, 0)
    assert await records(database) == {OUTSIDE: ("candidate", "affiliation")}
    assert await stored(database) == {(A, OUTSIDE): "confirmed"}
    assert await keys(database) == {
        f"tg:{A}": f"tg:{A}",
        f"yt:{OUTSIDE}": f"tg:{A}",
    }
    assert await recorded(database, offer_id) == PAIR_APPLIED


async def test_a_rejection_on_a_card_makes_no_record(
    database: Database,
) -> None:
    await telegram(database, NOTES)
    offer_id = await offered(database, (A, OUTSIDE))
    await press(database, offer_id, REJECTED)

    summary = await apply(database)

    assert (summary.pairs_applied, summary.pairs_not_applied) == (1, 0)
    assert await stored(database) == {(A, OUTSIDE): "rejected"}
    assert await records(database) == {}


async def test_a_pair_decided_some_other_way_first_keeps_that_decision(
    database: Database,
) -> None:
    """«Да» pressed, and the pair rejected with a family command before
    the pass: it stays rejected, no record is created, and the bot's
    decision is recorded as not applied."""
    await telegram(database, NOTES)
    offer_id = await offered(database, (A, OUTSIDE))
    await press(database, offer_id, CONFIRMED)
    async with database.session() as session:
        await reject_affiliation(session, (A, OUTSIDE))

    summary = await apply(database)

    assert (summary.pairs_applied, summary.pairs_not_applied) == (0, 1)
    assert await stored(database) == {(A, OUTSIDE): "rejected"}
    assert await records(database) == {}
    assert await recorded(database, offer_id) == PAIR_NOT_APPLIED


async def test_a_withdrawn_pair_s_decision_is_not_applied(
    database: Database,
) -> None:
    """«Да» pressed, and the pair's decision withdrawn by a family command
    before the pass: the offer no longer counts as an offer, so nothing is
    applied — and the row is settled as not applied, not left waiting."""
    await telegram(database, NOTES)
    await youtube(database, (X1, CANDIDATE))
    offer_id = await offered(database, (A, X1))
    await press(database, offer_id, CONFIRMED)
    async with database.session() as session:
        await withdraw_affiliation(session, (A, X1))

    summary = await apply(database)

    assert (summary.pairs_applied, summary.pairs_not_applied) == (0, 1)
    assert await the_pair(database) == ("pending", None)
    assert await recorded(database, offer_id) == PAIR_NOT_APPLIED


async def test_a_pair_s_decision_is_applied_once(database: Database) -> None:
    await telegram(database, NOTES)
    await youtube(database, (X1, CANDIDATE))
    offer_id = await offered(database, (A, X1))
    await press(database, offer_id, CONFIRMED)
    await apply(database)
    before = await the_pair(database)

    again = await apply(database)

    assert (again.pairs_applied, again.pairs_not_applied) == (0, 0)
    # Untouched: written again, it would carry a later moment.
    assert await the_pair(database) == before


async def test_an_undecided_card_decides_nothing(database: Database) -> None:
    await telegram(database, NOTES)
    await youtube(database, (X1, CANDIDATE))
    await offered(database, (A, X1))

    summary = await apply(database)

    assert (
        summary.pairs_applied,
        summary.pairs_not_applied,
        summary.reviews_applied,
        summary.reviews_not_applied,
    ) == (0, 0, 0, 0)
    assert await the_pair(database) == ("pending", None)


# --- the candidate's review ------------------------------------------------


@pytest.mark.parametrize("platform", ["tg", "yt"], ids=["telegram", "youtube"])
async def test_a_seed_decided_on_a_candidate_s_card_is_recorded(
    database: Database, platform: str
) -> None:
    """As the platform's `mark` command records it: a seed of its kind,
    reviewed at that moment — on YouTube with its language. The candidate
    is the pair's channel of that platform."""
    await telegram(database, NOTES, POD)
    await youtube(database, (X1, SEED), (X2, CANDIDATE))
    offer_id, channel = (
        (await offered(database, (B, X1)), B)
        if platform == "tg"
        else (await offered(database, (A, X2)), X2)
    )
    await reviewed_on(database, offer_id, platform, channel)

    summary = await apply(database)

    assert (
        summary.pairs_applied,
        summary.reviews_applied,
        summary.reviews_not_applied,
    ) == (1, 1, 0)
    if platform == "tg":
        assert await telegram_review(database, channel) == (
            "seed",
            "media",
            True,
        )
    else:
        assert await youtube_review(database, channel) == (
            "seed",
            "media",
            "en",
            True,
        )
    assert await recorded(database, offer_id) == BOTH_APPLIED


async def test_a_missing_channel_s_review_lands_once_its_pair_made_the_record(
    database: Database,
) -> None:
    """«Да» on a pair whose YouTube channel the inventory does not hold,
    and a seed of kind media decided on the card under it: the pass makes
    the record, then writes the review onto it."""
    await telegram(database, NOTES)
    offer_id = await offered(database, (A, OUTSIDE))
    await reviewed_on(database, offer_id, "yt", OUTSIDE)

    summary = await apply(database)

    assert (summary.pairs_applied, summary.reviews_applied) == (1, 1)
    assert (summary.pairs_not_applied, summary.reviews_not_applied) == (0, 0)
    assert await youtube_review(database, OUTSIDE) == (
        "seed",
        "media",
        "en",
        True,
    )
    assert (await records(database))[OUTSIDE] == ("seed", "affiliation")
    assert await recorded(database, offer_id) == BOTH_APPLIED


async def test_a_review_under_a_pair_whose_decision_did_not_land_is_not_applied(
    database: Database,
) -> None:
    """A seed decided under a pair, and the pair rejected with a family
    command before the pass: no record is made, and the review is recorded
    as not applied."""
    await telegram(database, NOTES)
    offer_id = await offered(database, (A, OUTSIDE))
    await reviewed_on(database, offer_id, "yt", OUTSIDE)
    async with database.session() as session:
        await reject_affiliation(session, (A, OUTSIDE))

    summary = await apply(database)

    assert (
        summary.pairs_applied,
        summary.pairs_not_applied,
        summary.reviews_applied,
        summary.reviews_not_applied,
    ) == (0, 1, 0, 1)
    assert await records(database) == {}
    assert await recorded(database, offer_id) == BOTH_NOT_APPLIED


async def test_a_channel_reviewed_some_other_way_first_keeps_its_review(
    database: Database,
) -> None:
    """A rejection decided on a candidate's card, and the channel marked a
    seed with a `mark` command before the pass: it stays a seed, and the
    decision is recorded as not applied."""
    await telegram(database, NOTES)
    await youtube(database, (X1, CANDIDATE))
    offer_id = await offered(database, (A, X1))
    await reviewed_on(
        database,
        offer_id,
        "yt",
        X1,
        REJECTED_CHANNEL,
        reason=YtRejectReason.NOT_IT,
    )
    await marked_a_seed(database, X1)

    summary = await apply(database)

    assert (summary.pairs_applied, summary.reviews_applied) == (1, 0)
    assert summary.reviews_not_applied == 1
    assert await youtube_review(database, X1) == (
        "seed",
        "personal",
        "en",
        True,
    )
    assert await recorded(database, offer_id) == REVIEW_NOT_APPLIED


@pytest.mark.parametrize(
    ("status", "spelled", "reason"),
    [(MAYBE, "maybe", None), (REJECTED_CHANNEL, "rejected", "crypto")],
    ids=["maybe", "rejected"],
)
async def test_a_maybe_and_a_rejection_land_as_marked(
    database: Database,
    status: ChannelStatus,
    spelled: str,
    reason: str | None,
) -> None:
    """The candidate is the pair's Telegram channel here."""
    await telegram(database, POD)
    await youtube(database, (X1, SEED))
    offer_id = await offered(database, (B, X1))
    await reviewed_on(
        database,
        offer_id,
        "tg",
        B,
        status,
        reason=RejectReason(reason) if reason else None,
    )

    await apply(database)

    assert await telegram_review(database, B) == (spelled, None, True)


async def test_a_review_is_applied_once(database: Database) -> None:
    await telegram(database, NOTES)
    await youtube(database, (X1, CANDIDATE))
    offer_id = await offered(database, (A, X1))
    await reviewed_on(database, offer_id, "yt", X1, MAYBE)
    await apply(database)
    before = await youtube_review(database, X1)

    again = await apply(database)

    assert (
        again.pairs_applied,
        again.pairs_not_applied,
        again.reviews_applied,
        again.reviews_not_applied,
    ) == (0, 0, 0, 0)
    assert await youtube_review(database, X1) == before


async def test_a_withdrawn_pair_s_review_is_not_applied(
    database: Database,
) -> None:
    """The review a withdrawn decision asked for goes with it: the channel
    is left a candidate, and the review is recorded as not applied."""
    await telegram(database, NOTES)
    await youtube(database, (X1, CANDIDATE))
    offer_id = await offered(database, (A, X1))
    await reviewed_on(database, offer_id, "yt", X1)
    async with database.session() as session:
        await withdraw_affiliation(session, (A, X1))

    summary = await apply(database)

    assert (
        summary.pairs_applied,
        summary.pairs_not_applied,
        summary.reviews_applied,
        summary.reviews_not_applied,
    ) == (0, 1, 0, 1)
    assert await youtube_review(database, X1) == (
        "candidate",
        None,
        None,
        False,
    )
    assert await recorded(database, offer_id) == BOTH_NOT_APPLIED
