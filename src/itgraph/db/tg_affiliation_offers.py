"""Telegram's affiliation offers: pairs raised for the bot, their cards,
their decisions.

A pair that awaits review with a seed on a side is raised here by the
unattended detection, once — one live offer per pair, by a partial unique
index — and the bot sends it as a card with «Да» and «Нет». An offer
holds the pair's score when it was raised, which is the order the cards
go in; the card's delivery; the decision pressed; whether the detection
pass could apply it; and the review of a ``candidate`` of a confirmed
pair. Never a name or a title — those are read from the inventory and
from the candidates at sending — and never who pressed.

What is the bot's role's is the claim, the marks and the records. What
raises or applies is the detection's, under the owner's role
(``derive/affiliation_offers.py``); what withdraws is a family command's
(``db/tg_channels.py``).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import (
    ColumnElement,
    ColumnExpressionArgument,
    Select,
    and_,
    exists,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Bundle, InstrumentedAttribute, aliased

from itgraph.db.models import (
    AboutDirection,
    AffiliationCandidate,
    AffiliationDecision,
    AffiliationOffer,
    Channel,
    ChannelKind,
    ChannelStatus,
    RejectReason,
    TokenField,
)
from itgraph.db.tg_channels import (
    confirm_affiliation,
    families_subquery,
    reject_affiliation,
    shown_pending,
)
from itgraph.db.tg_offers import STILL_OPEN, land_decision

__all__ = [
    "Card",
    "DecidedPair",
    "DecidedReview",
    "Evidence",
    "OfferState",
    "PendingReview",
    "Raised",
    "Side",
    "apply_pair_decision",
    "apply_review_decision",
    "card",
    "channel_awaiting_identity",
    "claim_cards",
    "claim_reviews",
    "decided_pairs_unapplied",
    "decided_reviews_unapplied",
    "mark_card_failed",
    "mark_card_lost",
    "mark_card_sent",
    "mark_review_failed",
    "mark_review_sent",
    "offer_state",
    "one_family",
    "raise_offers",
    "record_decision",
    "record_review",
    "stale_cards",
    "start_review",
]


def one_family(
    first: InstrumentedAttribute[int], second: InstrumentedAttribute[int]
) -> ColumnElement[bool]:
    """Whether two channels are already one family, as ``load_inventory``
    reads it: each one's key in the families view, or the channel itself
    where it is in none."""
    families = families_subquery()

    def key(channel: InstrumentedAttribute[int]) -> Any:
        return (
            select(families.c.family_key)
            .where(families.c.channel_id == channel)
            .scalar_subquery()
        )

    return func.coalesce(key(first), first) == func.coalesce(
        key(second), second
    )


# --- raised ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Raised:
    """A pair this run raised, and the offer it became."""

    id: int
    channel_a: int
    channel_b: int


async def raise_offers(session: AsyncSession) -> Sequence[Raised]:
    """Raise every pair the review list shows that has no live offer, in
    the caller's transaction; what this raised, strongest first.

    The list is ``--reject-all``'s (``shown_pending``). Left out are the
    pairs whose channels are already one family — decided in effect,
    though their row stays pending — and the pairs with a live offer,
    whatever came of their card. One statement, so that of two runs at
    once — the scheduled one and one by hand — only the first raises a
    pair: the second meets the live offer's index and writes nothing.

    A pair hidden for want of a seed needs no mark: the same statement
    raises it the moment a side becomes a seed.
    """
    side_a = aliased(Channel)
    side_b = aliased(Channel)
    live = exists().where(
        AffiliationOffer.channel_a == AffiliationCandidate.channel_a,
        AffiliationOffer.channel_b == AffiliationCandidate.channel_b,
        AffiliationOffer.withdrawn_at.is_(None),
    )
    proposed = (
        select(
            AffiliationCandidate.channel_a,
            AffiliationCandidate.channel_b,
            AffiliationCandidate.score,
        )
        .select_from(AffiliationCandidate, side_a, side_b)
        .where(
            shown_pending(side_a, side_b),
            ~live,
            ~one_family(
                AffiliationCandidate.channel_a, AffiliationCandidate.channel_b
            ),
        )
        # The order the pairs come back in, as the cards then go in.
        .order_by(
            AffiliationCandidate.score.desc(),
            AffiliationCandidate.channel_a,
            AffiliationCandidate.channel_b,
        )
    )
    statement = (
        insert(AffiliationOffer)
        .from_select(("channel_a", "channel_b", "score"), proposed)
        .on_conflict_do_nothing()
        .returning(
            AffiliationOffer.id,
            AffiliationOffer.channel_a,
            AffiliationOffer.channel_b,
        )
    )
    rows = await session.execute(statement)
    return [Raised(*row) for row in rows.tuples()]


# --- the poll loop's turn -------------------------------------------------


def _untried(side: type[Channel]) -> ColumnElement[bool]:
    """A channel with no identity that nobody has tried to give one: the
    resolution queue's own predicate, as ``channels_awaiting_resolution``
    reads it with no retry. A failed attempt makes a card due — naming
    the channel by its id — and is not tried again."""
    return and_(side.resolved_at.is_(None), side.resolve_attempts == 0)


async def channel_awaiting_identity(session: AsyncSession) -> int | None:
    """The channel a live, unsent card waits for, the strongest pair
    first; ``None`` when no card waits."""
    waiting: int | None = await session.scalar(
        select(Channel.tg_id)
        .join(
            AffiliationOffer,
            or_(
                Channel.tg_id == AffiliationOffer.channel_a,
                Channel.tg_id == AffiliationOffer.channel_b,
            ),
        )
        .where(
            AffiliationOffer.delivered_at.is_(None),
            AffiliationOffer.withdrawn_at.is_(None),
            _untried(Channel),
        )
        .order_by(
            AffiliationOffer.score.desc(),
            AffiliationOffer.channel_a,
            AffiliationOffer.channel_b,
            Channel.tg_id,
        )
        .limit(1)
    )
    return waiting


# --- what a card is drawn from and checked against -------------------------


@dataclass(frozen=True, slots=True)
class Side:
    """A channel of a pair as a card names and checks it."""

    status: ChannelStatus
    username: str | None
    title: str | None
    resolved_at: datetime | None
    resolve_attempts: int


@dataclass(frozen=True, slots=True)
class Evidence:
    """The signals that proposed a pair, as the candidates table measured
    them; ``None`` for one that did not fire. The shared token comes with
    the name it sat in, how many rare tokens the two names share there
    and how much of each name the recorded one is."""

    about_direction: AboutDirection | None
    shared_token: str | None
    shared_token_channels: int | None
    shared_token_field: TokenField | None
    shared_token_shared: int | None
    shared_token_coverage: float | None
    handle_token: str | None
    handle_token_channels: int | None
    out_share: float | None
    out_share_edges: int | None
    out_share_src: int | None
    edges_a_to_b: int | None
    edges_b_to_a: int | None


@dataclass(frozen=True, slots=True)
class Card:
    """A pair's offer with the pair as it stands now: what a card is drawn
    from, and what it is checked against before it goes."""

    id: int
    channel_a: int
    channel_b: int
    # The message that carried the card, once one did.
    message_id: int | None
    a: Side
    b: Side
    # The pair's own review — what the family commands write.
    decision: AffiliationDecision
    # Each channel's family, where it is in one.
    family_a: int | None
    family_b: int | None
    evidence: Evidence

    @property
    def one_family(self) -> bool:
        """Whether the two channels are already one family through other
        pairs: each one's key, or the channel itself where it is in none."""
        first = self.family_a if self.family_a is not None else self.channel_a
        second = self.family_b if self.family_b is not None else self.channel_b
        return first == second

    @property
    def has_seed(self) -> bool:
        """Whether a side is still a seed: what keeps the pair on the
        review list."""
        return (
            self.a.status is ChannelStatus.SEED
            or self.b.status is ChannelStatus.SEED
        )


async def _cards(
    session: AsyncSession,
    *due: ColumnExpressionArgument[bool],
    identity_known: bool = False,
) -> list[Card]:
    """The offers that are due, each with its pair as it stands now,
    strongest first. With ``identity_known`` only those naming no channel
    that is still waiting for its identity."""
    side_a = aliased(Channel)
    side_b = aliased(Channel)
    family_a = families_subquery().alias("family_a")
    family_b = families_subquery().alias("family_b")
    statement = (
        select(
            AffiliationOffer.id,
            AffiliationOffer.channel_a,
            AffiliationOffer.channel_b,
            AffiliationOffer.message_id,
            Bundle(
                "a",
                side_a.status,
                side_a.username,
                side_a.title,
                side_a.resolved_at,
                side_a.resolve_attempts,
            ),
            Bundle(
                "b",
                side_b.status,
                side_b.username,
                side_b.title,
                side_b.resolved_at,
                side_b.resolve_attempts,
            ),
            AffiliationCandidate.decision,
            family_a.c.family_key,
            family_b.c.family_key,
            Bundle(
                "evidence",
                AffiliationCandidate.about_direction,
                AffiliationCandidate.shared_token,
                AffiliationCandidate.shared_token_channels,
                AffiliationCandidate.shared_token_field,
                AffiliationCandidate.shared_token_shared,
                AffiliationCandidate.shared_token_coverage,
                AffiliationCandidate.handle_token,
                AffiliationCandidate.handle_token_channels,
                AffiliationCandidate.out_share,
                AffiliationCandidate.out_share_edges,
                AffiliationCandidate.out_share_src,
                AffiliationCandidate.edges_a_to_b,
                AffiliationCandidate.edges_b_to_a,
            ),
        )
        .join(side_a, side_a.tg_id == AffiliationOffer.channel_a)
        .join(side_b, side_b.tg_id == AffiliationOffer.channel_b)
        .join(
            AffiliationCandidate,
            and_(
                AffiliationCandidate.channel_a == AffiliationOffer.channel_a,
                AffiliationCandidate.channel_b == AffiliationOffer.channel_b,
            ),
        )
        .outerjoin(
            family_a, family_a.c.channel_id == AffiliationOffer.channel_a
        )
        .outerjoin(
            family_b, family_b.c.channel_id == AffiliationOffer.channel_b
        )
        .order_by(
            AffiliationOffer.score.desc(),
            AffiliationOffer.channel_a,
            AffiliationOffer.channel_b,
        )
    )
    if identity_known:
        statement = statement.where(~_untried(side_a), ~_untried(side_b))
    for condition in due:
        statement = statement.where(condition)
    rows = await session.execute(statement)
    return [
        Card(
            id=offer_id,
            channel_a=channel_a,
            channel_b=channel_b,
            message_id=message_id,
            a=Side(*a),
            b=Side(*b),
            decision=decision,
            family_a=key_a,
            family_b=key_b,
            evidence=Evidence(*evidence),
        )
        for (
            offer_id,
            channel_a,
            channel_b,
            message_id,
            a,
            b,
            decision,
            key_a,
            key_b,
            evidence,
        ) in rows
    ]


async def card(session: AsyncSession, offer_id: int) -> Card | None:
    """One offer with its pair as it stands now, or ``None`` for an id
    this database lacks."""
    cards = await _cards(session, AffiliationOffer.id == offer_id)
    return cards[0] if cards else None


async def claim_cards(session: AsyncSession) -> list[Card]:
    """The cards that are due — raised, unsent, live, and naming no
    channel still waiting for its identity — with no bound: there is no
    ceiling on a day."""
    return await _cards(
        session,
        AffiliationOffer.delivered_at.is_(None),
        AffiliationOffer.withdrawn_at.is_(None),
        identity_known=True,
    )


async def stale_cards(session: AsyncSession) -> list[Card]:
    """The sent cards that lost their question: nothing decided on them,
    and their pair decided some other way or made one family through
    other pairs. Not a withdrawn pair's: its card stays as sent."""
    return await _cards(
        session,
        AffiliationOffer.delivered_at.is_not(None),
        AffiliationOffer.message_id.is_not(None),
        AffiliationOffer.decision.is_(None),
        AffiliationOffer.lost_at.is_(None),
        AffiliationOffer.withdrawn_at.is_(None),
        or_(
            AffiliationCandidate.decision != AffiliationDecision.PENDING,
            one_family(AffiliationOffer.channel_a, AffiliationOffer.channel_b),
        ),
    )


async def mark_card_sent(
    session: AsyncSession,
    offer_id: int,
    *,
    at: datetime,
    message_id: int | None = None,
) -> None:
    """Record that the pair's card went out and which message carried it
    — or that it was closed unsent, when no message did."""
    await session.execute(
        update(AffiliationOffer)
        .where(AffiliationOffer.id == offer_id)
        .values(delivered_at=at, message_id=message_id, last_error=None)
    )


async def mark_card_failed(
    session: AsyncSession, offer_id: int, *, error: str
) -> None:
    """Record a failed send, leaving the card unsent."""
    await session.execute(
        update(AffiliationOffer)
        .where(AffiliationOffer.id == offer_id)
        .values(attempts=AffiliationOffer.attempts + 1, last_error=error[:500])
    )


async def mark_card_lost(
    session: AsyncSession, offer_id: int, *, at: datetime
) -> None:
    """Record that a sent card lost its question, and was retired."""
    await session.execute(
        update(AffiliationOffer)
        .where(AffiliationOffer.id == offer_id)
        .values(lost_at=at)
    )


# --- a press --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OfferState:
    """Where a pressed offer stands: whether its card is one the bot sent,
    whether it was withdrawn, the decision on it — and the same of the
    candidate's card."""

    sent: bool
    withdrawn: bool
    decision: AffiliationDecision | None
    review_sent: bool
    review_decision: ChannelStatus | None
    review_kind: ChannelKind | None
    review_reason: RejectReason | None


async def offer_state(
    session: AsyncSession, offer_id: int
) -> OfferState | None:
    """The offer's state, or ``None`` for an id this database lacks."""
    row = (
        await session.execute(
            select(
                AffiliationOffer.delivered_at.is_not(None),
                AffiliationOffer.withdrawn_at.is_not(None),
                AffiliationOffer.decision,
                AffiliationOffer.review_delivered_at.is_not(None),
                AffiliationOffer.review_decision,
                AffiliationOffer.review_kind,
                AffiliationOffer.review_reject_reason,
            ).where(AffiliationOffer.id == offer_id)
        )
    ).one_or_none()
    return OfferState(*row) if row is not None else None


async def record_decision(
    session: AsyncSession, offer_id: int, *, decision: AffiliationDecision
) -> bool:
    """Record a decision on a sent offer that has none; whether it did.

    One statement, so that of two presses at once one decision is
    recorded and the other finds it taken. Nothing about who pressed.
    """
    recorded = await session.execute(
        update(AffiliationOffer)
        .where(
            AffiliationOffer.id == offer_id,
            AffiliationOffer.decision.is_(None),
            AffiliationOffer.delivered_at.is_not(None),
            AffiliationOffer.withdrawn_at.is_(None),
        )
        .values(decision=decision, decided_at=func.now())
        .returning(AffiliationOffer.id)
    )
    return recorded.first() is not None


async def start_review(
    session: AsyncSession, offer_id: int, *, channel_id: int
) -> bool:
    """Say which channel of a confirmed pair is to be reviewed; whether
    it was said. Once: a second press, or a second run, finds it taken."""
    started = await session.execute(
        update(AffiliationOffer)
        .where(
            AffiliationOffer.id == offer_id,
            AffiliationOffer.decision == AffiliationDecision.CONFIRMED,
            AffiliationOffer.withdrawn_at.is_(None),
            AffiliationOffer.review_channel_id.is_(None),
        )
        .values(review_channel_id=channel_id)
        .returning(AffiliationOffer.id)
    )
    return started.first() is not None


@dataclass(frozen=True, slots=True)
class PendingReview:
    """A candidate's card to send, with its channel and the other of its
    pair as they stand now."""

    id: int
    review_channel_id: int
    # The other of the pair, the seed the channel is now a family with.
    other_channel_id: int
    # The pair's card, to go under as a reply where its message is known.
    message_id: int | None
    channel: Side
    other: Side

    @property
    def reviewed_elsewhere(self) -> bool:
        """Whether the channel's review was decided some other way since:
        the card has nothing left to ask."""
        return self.channel.status not in STILL_OPEN


async def claim_reviews(session: AsyncSession) -> list[PendingReview]:
    """The candidate's cards not yet sent, of live offers, oldest first."""
    side_a = aliased(Channel)
    side_b = aliased(Channel)
    statement: Select[Any] = (
        select(
            AffiliationOffer.id,
            AffiliationOffer.review_channel_id,
            AffiliationOffer.message_id,
            AffiliationOffer.channel_a,
            AffiliationOffer.channel_b,
            Bundle(
                "a",
                side_a.status,
                side_a.username,
                side_a.title,
                side_a.resolved_at,
                side_a.resolve_attempts,
            ),
            Bundle(
                "b",
                side_b.status,
                side_b.username,
                side_b.title,
                side_b.resolved_at,
                side_b.resolve_attempts,
            ),
        )
        .join(side_a, side_a.tg_id == AffiliationOffer.channel_a)
        .join(side_b, side_b.tg_id == AffiliationOffer.channel_b)
        .where(
            AffiliationOffer.review_channel_id.is_not(None),
            AffiliationOffer.review_delivered_at.is_(None),
            AffiliationOffer.withdrawn_at.is_(None),
        )
        .order_by(AffiliationOffer.decided_at, AffiliationOffer.id)
    )
    rows = await session.execute(statement)
    # The claim asks for a review that exists: the filter only says so to
    # the type checker.
    return [
        PendingReview(
            id=offer_id,
            review_channel_id=reviewed,
            other_channel_id=other_id,
            message_id=message_id,
            # The reviewed channel is one of the pair; the other is named
            # as what it is now a family with.
            channel=a if reviewed == channel_a else b,
            other=b if reviewed == channel_a else a,
        )
        for offer_id, reviewed, message_id, channel_a, channel_b, a, b in rows
        if reviewed is not None
        for other_id in (channel_b if reviewed == channel_a else channel_a,)
    ]


async def mark_review_sent(
    session: AsyncSession,
    offer_id: int,
    *,
    at: datetime,
    message_id: int | None = None,
) -> None:
    """Record that the candidate's card went out and which message carried
    it — or that it was closed unsent, when no message did."""
    await session.execute(
        update(AffiliationOffer)
        .where(AffiliationOffer.id == offer_id)
        .values(
            review_delivered_at=at,
            review_message_id=message_id,
            review_last_error=None,
        )
    )


async def mark_review_failed(
    session: AsyncSession, offer_id: int, *, error: str
) -> None:
    """Record a failed send, leaving the candidate's card unsent."""
    await session.execute(
        update(AffiliationOffer)
        .where(AffiliationOffer.id == offer_id)
        .values(
            review_attempts=AffiliationOffer.review_attempts + 1,
            review_last_error=error[:500],
        )
    )


async def record_review(
    session: AsyncSession,
    offer_id: int,
    *,
    status: ChannelStatus,
    kind: ChannelKind | None = None,
    reason: RejectReason | None = None,
) -> bool:
    """Record a review on a candidate's card that has none; whether it
    did. One statement, as ``record_decision``; nothing about who
    pressed."""
    recorded = await session.execute(
        update(AffiliationOffer)
        .where(
            AffiliationOffer.id == offer_id,
            AffiliationOffer.review_decision.is_(None),
            AffiliationOffer.review_delivered_at.is_not(None),
            AffiliationOffer.withdrawn_at.is_(None),
        )
        .values(
            review_decision=status,
            review_kind=kind,
            review_reject_reason=reason,
            review_decided_at=func.now(),
        )
        .returning(AffiliationOffer.id)
    )
    return recorded.first() is not None


# --- the decisions reach the inventory ------------------------------------


@dataclass(frozen=True, slots=True)
class DecidedPair:
    """A pair's decision taken in the bot and not yet applied."""

    id: int
    channel_a: int
    channel_b: int
    decision: AffiliationDecision
    # Whether a family command withdrew the pair's decision since the
    # press. The offer then no longer counts as an offer, and nothing of
    # it is applied.
    withdrawn: bool


async def decided_pairs_unapplied(session: AsyncSession) -> list[DecidedPair]:
    """Every pair's decision not yet applied, the oldest first."""
    rows = await session.execute(
        select(
            AffiliationOffer.id,
            AffiliationOffer.channel_a,
            AffiliationOffer.channel_b,
            AffiliationOffer.decision,
            AffiliationOffer.withdrawn_at.is_not(None),
        )
        .where(
            AffiliationOffer.decided_at.is_not(None),
            AffiliationOffer.applied_at.is_(None),
        )
        .order_by(AffiliationOffer.decided_at, AffiliationOffer.id)
    )
    # The check on the table holds a decision wherever `decided_at` is
    # set; the filter only says so to the type checker.
    return [
        DecidedPair(offer_id, channel_a, channel_b, decision, withdrawn)
        for offer_id, channel_a, channel_b, decision, withdrawn in rows
        if decision is not None
    ]


async def apply_pair_decision(
    session: AsyncSession, decided: DecidedPair
) -> bool:
    """Apply one pair's decision to its candidate, in the caller's
    transaction; whether it landed.

    Under the candidate's row lock, so a family command at the same
    moment is either before it or after it. It lands only on a pair that
    still awaits review and whose offer was not withdrawn, through
    ``confirm_affiliation`` or ``reject_affiliation`` as `itgraph tg
    family` records it; otherwise it is recorded as not applied. Either
    way the offer is applied once.
    """
    landed = False
    if not decided.withdrawn:
        candidate = await session.get(
            AffiliationCandidate,
            (decided.channel_a, decided.channel_b),
            with_for_update=True,
            populate_existing=True,
        )
        landed = (
            candidate is not None
            and candidate.decision is AffiliationDecision.PENDING
        )
    if landed:
        if decided.decision is AffiliationDecision.CONFIRMED:
            await confirm_affiliation(
                session, [decided.channel_a, decided.channel_b]
            )
        else:
            await reject_affiliation(
                session, decided.channel_a, decided.channel_b
            )
    await session.execute(
        update(AffiliationOffer)
        .where(AffiliationOffer.id == decided.id)
        .values(applied_at=func.now(), applied=landed)
    )
    return landed


@dataclass(frozen=True, slots=True)
class DecidedReview:
    """A channel's review taken on a candidate's card and not yet
    applied."""

    id: int
    channel_id: int
    decision: ChannelStatus
    kind: ChannelKind | None
    reason: RejectReason | None
    # Whether a family command withdrew the pair's decision since. The
    # review was asked by that decision, and goes with it.
    withdrawn: bool


async def decided_reviews_unapplied(
    session: AsyncSession,
) -> list[DecidedReview]:
    """Every review not yet applied, the oldest first."""
    rows = await session.execute(
        select(
            AffiliationOffer.id,
            AffiliationOffer.review_channel_id,
            AffiliationOffer.review_decision,
            AffiliationOffer.review_kind,
            AffiliationOffer.review_reject_reason,
            AffiliationOffer.withdrawn_at.is_not(None),
        )
        .where(
            AffiliationOffer.review_decided_at.is_not(None),
            AffiliationOffer.review_applied_at.is_(None),
        )
        .order_by(AffiliationOffer.review_decided_at, AffiliationOffer.id)
    )
    # The check on the table holds a review wherever `review_decided_at`
    # is set, and names the channel it is of.
    return [
        DecidedReview(offer_id, channel_id, review, kind, reason, withdrawn)
        for offer_id, channel_id, review, kind, reason, withdrawn in rows
        if review is not None and channel_id is not None
    ]


async def apply_review_decision(
    session: AsyncSession, decided: DecidedReview
) -> bool:
    """Apply one review to its channel, in the caller's transaction;
    whether it landed.

    By ``land_decision``'s rule, a rising offer's: under the channel's
    row lock, and only while the channel is still a candidate or a maybe
    — through ``mark_channel`` as `itgraph tg mark` would — and only on
    an offer that was not withdrawn. Either way the review is applied
    once.
    """
    landed = not decided.withdrawn and await land_decision(
        session,
        decided.channel_id,
        status=decided.decision,
        kind=decided.kind,
        reason=decided.reason,
    )
    await session.execute(
        update(AffiliationOffer)
        .where(AffiliationOffer.id == decided.id)
        .values(review_applied_at=func.now(), review_applied=landed)
    )
    return landed
