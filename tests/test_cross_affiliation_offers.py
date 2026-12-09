"""The offers of the pairs across the platforms: raised, claimed, pressed
and reviewed.

Both platforms' offers carry the same properties over a pair of a
Telegram channel and a YouTube one: a pair is raised once whatever came of
its card, a card is sent once and not twice, of two presses at once one
decision is recorded, and a review is recorded once on a card that went.
What is the pairs' own is a YouTube channel the inventory does not hold —
its card names it by its id and waits for nothing, and its review's card
goes under the pair's card — and a review that is of either platform, each
with its own kinds and reasons.

Each function's own statement is read here. What a whole run does with
them is `test_cross_offer_families.py`'s, what the applying pass
`test_apply_cross_decisions.py`'s, and what the bot's pass and its press
handlers `test_cross_family_delivery.py`'s. Every channel, id, handle and
title is invented.
"""

import pytest
from sqlalchemy.exc import IntegrityError
from xplat import (
    CANDIDATE,
    CONFIRMED,
    MESSAGE,
    NOW,
    OUTSIDE,
    SEED,
    X1,
    X2,
    X3,
    A,
    B,
    C,
    a_payload,
    marked_a_seed,
    offered,
    offered_row,
    proposed,
    raising,
    reviewed_on,
    store,
    stored,
    telegram,
    youtube,
)

from itgraph.db import affiliation_offers as cross
from itgraph.db.affiliation import (
    confirm_affiliation,
    reject_affiliation,
    withdraw_affiliation,
)
from itgraph.db.models import (
    AffiliationDecision,
    ChannelKind,
    ChannelStatus,
    DiscoverySource,
    YtChannelKind,
    YtLang,
)
from itgraph.db.session import Database
from itgraph.db.tg_channels import (
    confirm_affiliation as confirm_telegram,
)
from itgraph.db.tg_channels import (
    record_channel_resolve_failure,
    record_channel_resolved,
)
from itgraph.db.tg_edges import create_discovered_channels

REJECTED = AffiliationDecision.REJECTED
PENDING = AffiliationDecision.PENDING
MAYBE = ChannelStatus.MAYBE
NOTES = (A, "fake_notes", "Fake Notes", SEED)
POD = (B, "fake_pod", "Fake Pod", SEED)
QUIET = (C, "fake_quiet", "Quiet Notes", SEED)


def pairs(raised: list[cross.Raised]) -> list[tuple[int, str]]:
    return [(offer.tg_channel_id, offer.yt_channel_id) for offer in raised]


async def raised(
    database: Database, *scored: tuple[tuple[int, str], float]
) -> list[cross.Raised]:
    """The pairs stored as a run leaves them — awaiting review, with their
    scores — and raised."""
    await store(database, [proposed(pair, score) for pair, score in scored])
    return await raising(database)


# --- raised --------------------------------------------------------------


async def test_a_pair_is_raised_once_whatever_came_of_its_card(
    database: Database,
) -> None:
    """The first run raises every shown pair, strongest first. A card sent
    and never answered and a card the bot has not claimed yet alike hold
    the pair to that offer: the next run raises nothing."""
    await telegram(database, NOTES, POD)
    await youtube(database, (X1, SEED))

    first = await raised(database, ((A, X1), 0.8), ((B, X1), 0.9))

    assert pairs(first) == [(B, X1), (A, X1)]
    async with database.session() as session:
        await cross.mark_card_sent(
            session, first[0].id, at=NOW, message_id=MESSAGE
        )
    assert await raising(database) == []


async def test_a_pair_with_no_seed_is_raised_the_day_a_side_becomes_one(
    database: Database,
) -> None:
    """Stored and not raised while neither channel is a seed; the same
    statement raises it once one is accepted, with no run in between."""
    await telegram(database, (A, "fake_notes", "Fake Notes", CANDIDATE))
    await youtube(database, (X1, CANDIDATE))

    assert await raised(database, ((A, X1), 0.9)) == []

    await youtube(database, (X1, SEED))

    assert pairs(await raising(database)) == [(A, X1)]


async def test_a_decided_pair_and_one_already_one_family_are_not_raised(
    database: Database,
) -> None:
    """Each for its own reason: the first confirmed before any run raised
    it, the second's channels made one family by other pairs."""
    await telegram(database, NOTES, POD)
    await youtube(database, (X1, SEED), (X2, SEED))
    async with database.session() as session:
        await confirm_affiliation(session, (A, X1))
        await confirm_telegram(session, [A, B])
        await confirm_affiliation(session, (A, X2))

    assert await raised(database, ((A, X1), 0.9), ((B, X2), 0.8)) == []

    # The first pair's decision withdrawn: its channels are two families
    # again, and it is raised. The second's stay one.
    async with database.session() as session:
        await withdraw_affiliation(session, (A, X1))

    assert pairs(await raising(database)) == [(A, X1)]


async def test_a_withdrawn_decision_is_raised_again_and_its_card_left_as_sent(
    database: Database,
) -> None:
    """A pair confirmed on its card and withdrawn with a family command: it
    awaits review again, a new offer is raised, and the card in the chat
    keeps its message and decides nothing more."""
    await telegram(database, NOTES)
    await youtube(database, (X1, SEED))
    offer_id = await offered(database, (A, X1))
    async with database.session() as session:
        await cross.record_decision(session, offer_id, decision=CONFIRMED)
        await withdraw_affiliation(session, (A, X1))

    [again] = await raising(database)

    assert again.id != offer_id
    before = await offered_row(database, offer_id)
    assert before["message_id"] == MESSAGE
    assert before["decision"] == "confirmed"
    assert before["withdrawn_at"] is not None
    async with database.session() as session:
        press = await cross.record_decision(
            session, offer_id, decision=REJECTED
        )
    assert press is False
    assert await stored(database) == {(A, X1): "pending"}


async def test_a_pair_reviewed_elsewhere_is_not_sent(
    database: Database,
) -> None:
    """Raised, and then decided with a family command, or made one family
    through other pairs, before its card went: the claim reads the card
    with the pair as it stands now — by which the pass closes it unsent —
    and no offer is raised again."""
    await telegram(database, NOTES, POD)
    await youtube(database, (X1, SEED), (X2, SEED))
    decided, one_family = await raised(
        database, ((A, X1), 0.9), ((B, X2), 0.8)
    )

    async with database.session() as session:
        await reject_affiliation(session, (A, X1))
        await confirm_telegram(session, [A, B])
        await confirm_affiliation(session, (A, X2))
        cards = await cross.claim_cards(session)

    assert [(card.id, card.decision, card.one_family) for card in cards] == [
        (decided.id, REJECTED, False),
        (one_family.id, PENDING, True),
    ]

    # Closed as sent, no message carrying it: nothing is due and nothing
    # is raised.
    async with database.session() as session:
        for card in cards:
            await cross.mark_card_sent(session, card.id, at=NOW)
        assert await cross.claim_cards(session) == []
    assert await raising(database) == []


async def test_nothing_is_bought_for_a_channel_the_inventory_does_not_hold(
    database: Database,
) -> None:
    """A channel with no record is not among the channels to buy a payload
    for; one with a record and none stored is, while its pair is about to
    be raised."""
    await telegram(database, NOTES, (B, "fake_pod", "Fake Pod", CANDIDATE))
    await youtube(
        database,
        (X1, SEED),
        (X2, SEED),
        (X3, CANDIDATE),
        payloads={X2: a_payload(2, handle="fake_two", title="Video Two")},
    )
    await store(
        database,
        [
            proposed((A, OUTSIDE), 0.9),
            proposed((A, X1), 0.8),
            proposed((A, X2), 0.7),
            # Hidden: neither channel a seed.
            proposed((B, X3), 0.6),
        ],
    )

    async with database.session() as session:
        assert await cross.payload_less(session) == [X1]
        await cross.raise_offers(session)
        # Nothing about to be raised any more: nothing to buy.
        assert await cross.payload_less(session) == []


# --- the cards -----------------------------------------------------------


async def test_a_card_names_a_missing_youtube_channel_by_its_id_and_waits_for_nothing(
    database: Database,
) -> None:
    """The YouTube channel has no record and no payload: the card carries
    the pair's measured evidence and the channel's id alone, and is due at
    once. Once sent it is not due again."""
    await telegram(database, NOTES)
    await store(
        database,
        [
            proposed(
                (A, OUTSIDE), 0.9, link_posts=12, link_days=11, link_share=0.8
            )
        ],
    )
    [only] = await raising(database)

    async with database.session() as session:
        assert await cross.channel_awaiting_identity(session) is None
        [card] = await cross.claim_cards(session)
        again = await cross.card(session, only.id)

    assert card == again
    assert (
        card.tg_channel_id,
        card.yt_channel_id,
        card.message_id,
    ) == (A, OUTSIDE, None)
    assert (card.telegram.status, card.telegram.username) == (
        SEED,
        "fake_notes",
    )
    assert card.youtube == cross.YoutubeSide(None, None, None)
    assert (card.evidence.link_posts, card.evidence.link_days) == (12, 11)
    assert (card.one_family, card.has_seed) == (False, True)

    async with database.session() as session:
        await cross.mark_card_sent(
            session, card.id, at=NOW, message_id=MESSAGE
        )
        assert await cross.claim_cards(session) == []


async def test_a_card_waits_for_its_telegram_channel_s_identity(
    database: Database,
) -> None:
    """A Telegram channel with no identity nobody has tried to give one
    holds its pair's card; one whose resolution was tried and failed holds
    nothing — its card goes naming the channel by its id — and a resolved
    one lets its card go naming the username."""
    await youtube(
        database,
        (X1, SEED),
        payloads={X1: a_payload(1, handle="fake_one", title="Video One")},
    )
    async with database.session() as session:
        await create_discovered_channels(
            session, tg_ids=[A, B], discovered_via=DiscoverySource.FORWARD
        )
    waited_for = await offered(database, (A, X1), 0.9, sent=False)
    failed = await offered(database, (B, X1), 0.8, sent=False)

    async with database.session() as session:
        assert await cross.channel_awaiting_identity(session) == A
        assert await cross.claim_cards(session) == []

        await record_channel_resolve_failure(session, B, "connection reset")
        [card] = await cross.claim_cards(session)
        assert card.id == failed
        assert (card.telegram.username, card.telegram.resolve_attempts) == (
            None,
            1,
        )
        await cross.mark_card_sent(session, failed, at=NOW, message_id=MESSAGE)

        await record_channel_resolved(
            session,
            A,
            username="fake_notes",
            title="Fake Notes",
            is_chat=False,
        )
        [card] = await cross.claim_cards(session)
        assert await cross.channel_awaiting_identity(session) is None

    assert (card.id, card.telegram.username) == (waited_for, "fake_notes")


async def test_a_sent_card_that_lost_its_question_is_stale(
    database: Database,
) -> None:
    """Its pair decided some other way, or made one family through other
    pairs — not one decided on the card itself, and not once retired."""
    await telegram(database, NOTES, POD, QUIET)
    await youtube(database, (X1, SEED), (X2, SEED), (X3, SEED))
    decided, family, own = await raised(
        database, ((A, X1), 0.9), ((B, X2), 0.8), ((C, X3), 0.7)
    )

    async with database.session() as session:
        for offer in (decided.id, family.id, own.id):
            await cross.mark_card_sent(
                session, offer, at=NOW, message_id=MESSAGE
            )
        assert await cross.stale_cards(session) == []

        await reject_affiliation(session, (A, X1))
        await confirm_telegram(session, [A, B])
        await confirm_affiliation(session, (A, X2))
        await cross.record_decision(session, own.id, decision=REJECTED)
        stale = await cross.stale_cards(session)

        assert [
            (card.id, card.decision, card.one_family) for card in stale
        ] == [(decided.id, REJECTED, False), (family.id, PENDING, True)]

        await cross.mark_card_lost(session, decided.id, at=NOW)
        assert [card.id for card in await cross.stale_cards(session)] == [
            family.id
        ]


# --- a press -------------------------------------------------------------


async def test_of_two_presses_at_once_one_decision_is_recorded(
    database: Database,
) -> None:
    await telegram(database, NOTES)
    await youtube(database, (X1, SEED))
    offer_id = await offered(database, (A, X1))

    async with database.session() as session:
        first = await cross.record_decision(
            session, offer_id, decision=CONFIRMED
        )
        second = await cross.record_decision(
            session, offer_id, decision=REJECTED
        )

    assert (first, second) == (True, False)
    assert (await offered_row(database, offer_id))["decision"] == "confirmed"


async def test_nothing_is_decided_on_a_card_the_bot_did_not_send(
    database: Database,
) -> None:
    """Nor on a card under a pair withdrawn since — and no review starts
    under it."""
    await telegram(database, NOTES, POD)
    await youtube(database, (X1, SEED), (X2, SEED))
    unsent = await offered(database, (A, X1), sent=False)
    withdrawn = await offered(database, (B, X2))
    async with database.session() as session:
        await cross.record_decision(session, withdrawn, decision=CONFIRMED)
        await withdraw_affiliation(session, (B, X2))

    async with database.session() as session:
        press = await cross.record_decision(
            session, unsent, decision=CONFIRMED
        )
        on_withdrawn = await cross.record_decision(
            session, withdrawn, decision=REJECTED
        )
        review = await cross.start_review(
            session, withdrawn, platform="tg", channel_id=B
        )

    assert (press, on_withdrawn, review) == (False, False, False)
    assert (await offered_row(database, unsent))["decision"] is None
    assert (await offered_row(database, withdrawn))["decision"] == "confirmed"


async def test_a_review_is_started_once_and_only_after_yes(
    database: Database,
) -> None:
    """Before «Да» nothing starts, after it one group does — and no second
    one, of the other platform either. A rejection asks for none."""
    await telegram(database, NOTES, POD)
    await youtube(database, (X1, CANDIDATE), (X2, SEED))
    offer_id = await offered(database, (A, X1))
    rejected = await offered(database, (B, X2))

    async with database.session() as session:
        before = await cross.start_review(
            session, offer_id, platform="yt", channel_id=X1
        )
        await cross.record_decision(session, offer_id, decision=CONFIRMED)
        after = await cross.start_review(
            session, offer_id, platform="yt", channel_id=X1
        )
        again = await cross.start_review(
            session, offer_id, platform="yt", channel_id=X1
        )
        other = await cross.start_review(
            session, offer_id, platform="tg", channel_id=A
        )
        await cross.record_decision(session, rejected, decision=REJECTED)
        no_review = await cross.start_review(
            session, rejected, platform="tg", channel_id=B
        )

    assert (before, after, again, other, no_review) == (
        False,
        True,
        False,
        False,
        False,
    )


async def test_a_review_naming_a_channel_not_of_its_pair_is_refused(
    database: Database,
) -> None:
    """By the table, whatever the caller passed: the review's channel is
    the pair's own."""
    await telegram(database, NOTES, QUIET)
    await youtube(database, (X1, SEED))
    offer_id = await offered(database, (A, X1))
    async with database.session() as session:
        await cross.record_decision(session, offer_id, decision=CONFIRMED)

    with pytest.raises(IntegrityError, match="review_tg_names_the_pair"):
        async with database.session() as session:
            await cross.start_review(
                session, offer_id, platform="tg", channel_id=C
            )

    assert (await offered_row(database, offer_id))[
        "review_tg_channel_id"
    ] is None


async def test_the_state_reads_both_cards_and_the_reviewed_channel_s_language(
    database: Database,
) -> None:
    """What the handlers redraw and route by: the pair's card, the
    candidate's — of its platform — and the reviewed YouTube channel's
    payload language where it has one. Another channel's payload, of
    another language, is stored beside it."""
    await telegram(database, NOTES)
    await youtube(
        database,
        (X1, CANDIDATE),
        (X2, CANDIDATE),
        payloads={
            X1: a_payload(
                1, handle="fake_one", title="Video One", language="ru"
            ),
            X2: a_payload(
                2, handle="fake_two", title="Video Two", language="en"
            ),
        },
    )
    offer_id = await offered(database, (A, X1))
    await reviewed_on(database, offer_id, "yt", X1)

    async with database.session() as session:
        state = await cross.offer_state(session, offer_id)
        missing = await cross.offer_state(session, offer_id + 1)

    assert state == cross.OfferState(
        sent=True,
        withdrawn=False,
        decision=CONFIRMED,
        review_platform="yt",
        review_sent=True,
        review_decision=SEED,
        review_kind=None,
        review_reason=None,
        review_yt_kind=YtChannelKind.MEDIA,
        review_language=YtLang.EN,
        review_yt_reason=None,
        known_language=YtLang.RU,
    )
    assert missing is None


# --- the candidate's card ------------------------------------------------


async def test_the_candidates_cards_are_claimed_oldest_first_and_sent_once(
    database: Database,
) -> None:
    """Of either platform. One that failed to send is claimed again and
    one sent is not; a review is recorded once, on a card that went."""
    await telegram(database, NOTES, (B, "fake_pod", "Fake Pod", CANDIDATE))
    await youtube(database, (X1, SEED), (X2, CANDIDATE))
    first = await offered(database, (B, X1))
    second = await offered(database, (A, X2))

    async with database.session() as session:
        await cross.record_decision(session, first, decision=CONFIRMED)
        await cross.record_decision(session, second, decision=CONFIRMED)
        await cross.start_review(session, first, platform="tg", channel_id=B)
        await cross.start_review(session, second, platform="yt", channel_id=X2)
        both = await cross.claim_reviews(session)

        await cross.mark_review_sent(
            session, first, platform="tg", at=NOW, message_id=MESSAGE
        )
        await cross.mark_review_failed(
            session, second, platform="yt", error="chat not found"
        )

    # The attempt is counted, and the card is due again.
    failed = await offered_row(database, second)
    assert (failed["review_yt_attempts"], failed["review_yt_last_error"]) == (
        1,
        "chat not found",
    )

    async with database.session() as session:
        unsent = await cross.record_youtube_review(
            session,
            second,
            status=SEED,
            kind=YtChannelKind.MEDIA,
            language=YtLang.EN,
        )
        [retry] = await cross.claim_reviews(session)
        await cross.mark_review_sent(
            session, second, platform="yt", at=NOW, message_id=MESSAGE + 1
        )
        done = await cross.record_telegram_review(
            session, first, status=SEED, kind=ChannelKind.MEDIA
        )
        twice = await cross.record_telegram_review(
            session, first, status=MAYBE
        )
        assert await cross.claim_reviews(session) == []

    assert [
        (
            review.id,
            review.platform,
            review.review_channel_id,
            review.other_channel_id,
            review.message_id,
        )
        for review in both
    ] == [
        (first, "tg", B, X1, MESSAGE),
        (second, "yt", X2, A, MESSAGE),
    ]
    assert retry.id == second
    assert (unsent, done, twice) == (False, True, False)
    telegram_row = await offered_row(database, first)
    assert (
        telegram_row["review_tg_decision"],
        telegram_row["review_tg_kind"],
    ) == (
        "seed",
        "media",
    )


async def test_a_missing_youtube_channel_is_reviewed_on_the_pairs_card(
    database: Database,
) -> None:
    """Its card is due at once under the pair's, naming the channel by its
    id as the pair's card does. Reviewed nowhere: it has no record."""
    await telegram(database, NOTES)
    offer_id = await offered(database, (A, OUTSIDE))
    async with database.session() as session:
        await cross.record_decision(session, offer_id, decision=CONFIRMED)
        started = await cross.start_review(
            session, offer_id, platform="yt", channel_id=OUTSIDE
        )
        [review] = await cross.claim_reviews(session)

    assert started is True
    assert (
        review.id,
        review.platform,
        review.review_channel_id,
        review.other_channel_id,
        review.message_id,
    ) == (offer_id, "yt", OUTSIDE, A, MESSAGE)
    assert review.youtube == cross.YoutubeSide(None, None, None)
    assert review.reviewed_elsewhere is False


async def test_a_channel_reviewed_elsewhere_is_not_asked_again(
    database: Database,
) -> None:
    """The review was decided with a mark command before its card went:
    the claim says so, and the card closed unsent is not due again."""
    await telegram(database, NOTES)
    await youtube(database, (X1, CANDIDATE))
    offer_id = await offered(database, (A, X1))
    async with database.session() as session:
        await cross.record_decision(session, offer_id, decision=CONFIRMED)
        await cross.start_review(
            session, offer_id, platform="yt", channel_id=X1
        )

    await marked_a_seed(database, X1)

    async with database.session() as session:
        [review] = await cross.claim_reviews(session)
        await cross.mark_review_sent(session, offer_id, platform="yt", at=NOW)
        assert await cross.claim_reviews(session) == []

    assert (review.reviewed_elsewhere, review.youtube.status) == (True, SEED)


# --- what is stored of a card's delivery --------------------------------

# The reads above are each a statement's own; this is what a card's failed
# send leaves, as the bot retries it.


async def test_a_failed_send_is_counted_and_left_due(
    database: Database,
) -> None:
    """A card Telegram refused: the attempt and the error are stored, the
    card stays due, and a later send clears the error."""
    await telegram(database, NOTES)
    await youtube(database, (X1, SEED))
    offer_id = await offered(database, (A, X1), sent=False)

    async with database.session() as session:
        await cross.mark_card_failed(session, offer_id, error="chat not found")
    failed = await offered_row(database, offer_id)
    assert (
        failed["attempts"],
        failed["last_error"],
        failed["delivered_at"],
    ) == (
        1,
        "chat not found",
        None,
    )
    async with database.session() as session:
        [card] = await cross.claim_cards(session)
        assert card.id == offer_id
        await cross.mark_card_sent(
            session, offer_id, at=NOW, message_id=MESSAGE
        )

    sent = await offered_row(database, offer_id)
    assert (
        sent["attempts"],
        sent["last_error"],
        sent["message_id"],
        sent["delivered_at"] is not None,
    ) == (1, None, MESSAGE, True)
