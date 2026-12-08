"""YouTube's affiliation offers: pairs raised for the bot, their cards,
their decisions.

``db/tg_affiliation_offers.py``'s design carried over whole: one live
offer per pair, the bot's claim, marks and records, the detection's
raising and application. What is YouTube's own: a card goes to a topic,
by the language of the seed on a side; a channel's name is not in its
record but in its payload, which a card carries — bought with the
raising where a key is configured, and absent without one, when the card
links the channel by its id; and a seed's review carries a language, as
``itgraph yt mark`` records one.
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
    AffiliationDecision,
    ChannelStatus,
    YtAffiliationCandidate,
    YtAffiliationOffer,
    YtAlertRoute,
    YtChannel,
    YtChannelKind,
    YtLang,
    YtRawChannel,
    YtRefDirection,
    YtRejectReason,
    YtTokenField,
)
from itgraph.db.yt_channels import (
    Payload,
    Review,
    confirm_affiliation,
    families_subquery,
    reject_affiliation,
    shown_pending,
)
from itgraph.db.yt_offers import STILL_OPEN, default_language, land_decision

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
    "payload_less",
    "raise_offers",
    "record_decision",
    "record_review",
    "stale_cards",
    "start_review",
]


def one_family(
    first: InstrumentedAttribute[str], second: InstrumentedAttribute[str]
) -> ColumnElement[bool]:
    """Whether two channels are already one family, as ``load_inventory``
    reads it: each one's key in the families view, or the channel itself
    where it is in none. Compared under ``"C"``, for the reason the
    candidates table orders its pairs under it: an id is what was
    written, not what a linguistic collation makes of it."""
    families = families_subquery()

    def key(channel: InstrumentedAttribute[str]) -> ColumnElement[str]:
        return (
            select(families.c.family_key)
            .where(families.c.channel_id == channel)
            .scalar_subquery()
        )

    left = func.coalesce(key(first), first).collate("C")
    right = func.coalesce(key(second), second).collate("C")
    return left == right


# --- raised ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Raised:
    """A pair this run raised, and the offer it became."""

    id: int
    channel_a: str
    channel_b: str


def _proposed() -> Select[Any]:
    """The pairs the raising takes, strongest first: the review list's,
    less a pair with a live offer and a pair whose channels are already
    one family. The raising's one source — and what says which channels
    a run buys a payload for."""
    side_a = aliased(YtChannel)
    side_b = aliased(YtChannel)
    live = exists().where(
        YtAffiliationOffer.channel_a == YtAffiliationCandidate.channel_a,
        YtAffiliationOffer.channel_b == YtAffiliationCandidate.channel_b,
        YtAffiliationOffer.withdrawn_at.is_(None),
    )
    return (
        select(
            YtAffiliationCandidate.channel_a,
            YtAffiliationCandidate.channel_b,
            YtAffiliationCandidate.score,
        )
        .select_from(YtAffiliationCandidate, side_a, side_b)
        .where(
            shown_pending(side_a, side_b),
            ~live,
            ~one_family(
                YtAffiliationCandidate.channel_a,
                YtAffiliationCandidate.channel_b,
            ),
        )
        # The order the pairs come back in, as the cards then go in.
        .order_by(
            YtAffiliationCandidate.score.desc(),
            YtAffiliationCandidate.channel_a,
            YtAffiliationCandidate.channel_b,
        )
    )


async def raise_offers(session: AsyncSession) -> Sequence[Raised]:
    """Raise every pair the review list shows that has no live offer, in
    the caller's transaction; what this raised, strongest first.

    ``db/tg_affiliation_offers.py``'s rule, pair for pair: the list is
    the bulk rejection's (``shown_pending``); a pair whose channels are
    already one family is left out, and so is one with a live offer,
    whatever came of its card. One statement, so that of two runs at
    once only the first raises a pair.
    """
    statement = (
        insert(YtAffiliationOffer)
        .from_select(("channel_a", "channel_b", "score"), _proposed())
        .on_conflict_do_nothing()
        .returning(
            YtAffiliationOffer.id,
            YtAffiliationOffer.channel_a,
            YtAffiliationOffer.channel_b,
        )
    )
    rows = await session.execute(statement)
    return [Raised(*row) for row in rows.tuples()]


async def payload_less(session: AsyncSession) -> list[str]:
    """The channels with no stored payload among the pairs the raising is
    about to raise, by id.

    Read before a run buys, so that the payloads can land in the same
    transaction as the offers and the bot never claims a card whose
    payload could have been there.
    """
    rows = await session.execute(_proposed())
    ids = sorted(
        {
            channel_id
            for channel_a, channel_b, _ in rows
            for channel_id in (channel_a, channel_b)
        }
    )
    if not ids:
        return []
    return list(
        await session.scalars(
            select(YtChannel.channel_id)
            .outerjoin(
                YtRawChannel, YtRawChannel.channel_id == YtChannel.channel_id
            )
            .where(
                YtChannel.channel_id.in_(ids),
                YtRawChannel.channel_id.is_(None),
            )
        )
    )


# --- what a card is drawn from and checked against -------------------------


@dataclass(frozen=True, slots=True)
class Side:
    """A channel of a pair as a card names and checks it: its review, and
    the payload its title and handle are read from — ``None`` when the
    raising could not buy one and the refresh has not fetched it since,
    when the card links the channel by its id."""

    status: ChannelStatus
    lang: YtLang | None
    payload: Payload | None


@dataclass(frozen=True, slots=True)
class Evidence:
    """The signals that proposed a pair, as the candidates table measured
    them; ``None`` for one that did not fire. The shared token comes with
    the name it sat in, how many rare tokens the two names share there
    and how much of each name the recorded one is."""

    ref_direction: YtRefDirection | None
    shared_token: str | None
    shared_token_channels: int | None
    shared_token_field: YtTokenField | None
    shared_token_shared: int | None
    shared_token_coverage: float | None
    corroborated_token: str | None
    corroborated_token_channels: int | None


@dataclass(frozen=True, slots=True)
class Card:
    """A pair's offer with the pair as it stands now: what a card is drawn
    from, and what it is checked against before it goes."""

    id: int
    channel_a: str
    channel_b: str
    # The message that carried the card, once one did.
    message_id: int | None
    a: Side
    b: Side
    # The pair's own review — what the family commands write.
    decision: AffiliationDecision
    # Each channel's family, where it is in one.
    family_a: str | None
    family_b: str | None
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


def _russian(
    side_a: type[YtChannel], side_b: type[YtChannel]
) -> ColumnElement[bool]:
    """Whether a seed on a side is of language ``ru`` — the operator's own
    label, since a pair always has a seed."""
    return or_(
        and_(side_a.status == ChannelStatus.SEED, side_a.lang == YtLang.RU),
        and_(side_b.status == ChannelStatus.SEED, side_b.lang == YtLang.RU),
    )


def _of_topic(
    route: YtAlertRoute, side_a: type[YtChannel], side_b: type[YtChannel]
) -> ColumnElement[bool]:
    """The offers whose cards go to this topic: a pair's to the Russian
    one when a seed on a side is ``ru``, and to the English one otherwise,
    so each topic claims its own."""
    russian = _russian(side_a, side_b)
    return russian if route is YtAlertRoute.RU else ~russian


async def _cards(
    session: AsyncSession,
    *due: ColumnExpressionArgument[bool],
    route: YtAlertRoute | None = None,
) -> list[Card]:
    """The offers that are due, each with its pair as it stands now,
    strongest first. With ``route``, only the cards of that topic."""
    side_a = aliased(YtChannel)
    side_b = aliased(YtChannel)
    raw_a = aliased(YtRawChannel)
    raw_b = aliased(YtRawChannel)
    family_a = families_subquery().alias("family_a")
    family_b = families_subquery().alias("family_b")
    statement: Select[Any] = (
        select(
            YtAffiliationOffer.id,
            YtAffiliationOffer.channel_a,
            YtAffiliationOffer.channel_b,
            YtAffiliationOffer.message_id,
            Bundle("a", side_a.status, side_a.lang, raw_a.payload),
            Bundle("b", side_b.status, side_b.lang, raw_b.payload),
            YtAffiliationCandidate.decision,
            family_a.c.family_key,
            family_b.c.family_key,
            Bundle(
                "evidence",
                YtAffiliationCandidate.ref_direction,
                YtAffiliationCandidate.shared_token,
                YtAffiliationCandidate.shared_token_channels,
                YtAffiliationCandidate.shared_token_field,
                YtAffiliationCandidate.shared_token_shared,
                YtAffiliationCandidate.shared_token_coverage,
                YtAffiliationCandidate.corroborated_token,
                YtAffiliationCandidate.corroborated_token_channels,
            ),
        )
        .join(side_a, side_a.channel_id == YtAffiliationOffer.channel_a)
        .join(side_b, side_b.channel_id == YtAffiliationOffer.channel_b)
        .outerjoin(raw_a, raw_a.channel_id == YtAffiliationOffer.channel_a)
        .outerjoin(raw_b, raw_b.channel_id == YtAffiliationOffer.channel_b)
        .join(
            YtAffiliationCandidate,
            and_(
                YtAffiliationCandidate.channel_a
                == YtAffiliationOffer.channel_a,
                YtAffiliationCandidate.channel_b
                == YtAffiliationOffer.channel_b,
            ),
        )
        .outerjoin(
            family_a, family_a.c.channel_id == YtAffiliationOffer.channel_a
        )
        .outerjoin(
            family_b, family_b.c.channel_id == YtAffiliationOffer.channel_b
        )
        .order_by(
            YtAffiliationOffer.score.desc(),
            YtAffiliationOffer.channel_a,
            YtAffiliationOffer.channel_b,
        )
    )
    for condition in due:
        statement = statement.where(condition)
    if route is not None:
        # On the joined aliases: a predicate of its own would join the
        # channels a second time.
        statement = statement.where(_of_topic(route, side_a, side_b))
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
        for offer_id, channel_a, channel_b, message_id, a, b, decision, key_a, key_b, evidence in rows
    ]


async def card(session: AsyncSession, offer_id: int) -> Card | None:
    """One offer with its pair as it stands now, or ``None`` for an id
    this database lacks."""
    cards = await _cards(session, YtAffiliationOffer.id == offer_id)
    return cards[0] if cards else None


async def claim_cards(
    session: AsyncSession, route: YtAlertRoute
) -> list[Card]:
    """This topic's cards that are due — raised, unsent and live — with no
    bound: there is no ceiling on a day. A pair goes to the Russian topic
    when a seed on a side is ``ru`` and to the English one otherwise, so
    each topic claims its own."""
    return await _cards(
        session,
        YtAffiliationOffer.delivered_at.is_(None),
        YtAffiliationOffer.withdrawn_at.is_(None),
        route=route,
    )


async def stale_cards(
    session: AsyncSession, route: YtAlertRoute
) -> list[Card]:
    """This topic's sent cards that lost their question: nothing decided
    on them, and their pair decided some other way or made one family
    through other pairs. Not a withdrawn pair's: its card stays as
    sent."""
    return await _cards(
        session,
        YtAffiliationOffer.delivered_at.is_not(None),
        YtAffiliationOffer.message_id.is_not(None),
        YtAffiliationOffer.decision.is_(None),
        YtAffiliationOffer.lost_at.is_(None),
        YtAffiliationOffer.withdrawn_at.is_(None),
        or_(
            YtAffiliationCandidate.decision != AffiliationDecision.PENDING,
            one_family(
                YtAffiliationOffer.channel_a, YtAffiliationOffer.channel_b
            ),
        ),
        route=route,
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
        update(YtAffiliationOffer)
        .where(YtAffiliationOffer.id == offer_id)
        .values(delivered_at=at, message_id=message_id, last_error=None)
    )


async def mark_card_failed(
    session: AsyncSession, offer_id: int, *, error: str
) -> None:
    """Record a failed send, leaving the card unsent."""
    await session.execute(
        update(YtAffiliationOffer)
        .where(YtAffiliationOffer.id == offer_id)
        .values(
            attempts=YtAffiliationOffer.attempts + 1, last_error=error[:500]
        )
    )


async def mark_card_lost(
    session: AsyncSession, offer_id: int, *, at: datetime
) -> None:
    """Record that a sent card lost its question, and was retired."""
    await session.execute(
        update(YtAffiliationOffer)
        .where(YtAffiliationOffer.id == offer_id)
        .values(lost_at=at)
    )


# --- a press --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OfferState:
    """Where a pressed offer stands: whether its card is one the bot sent,
    whether it was withdrawn, the decision on it — and the same of the
    candidate's card. ``known_language`` is the reviewed channel's
    payload language where it is one of the two a topic takes; it is what
    decides whether a seed press asks for the language, as a rising
    card's does."""

    sent: bool
    withdrawn: bool
    decision: AffiliationDecision | None
    review_sent: bool
    review_decision: ChannelStatus | None
    review_kind: YtChannelKind | None
    review_language: YtLang | None
    review_reason: YtRejectReason | None
    known_language: YtLang | None = None


async def offer_state(
    session: AsyncSession, offer_id: int
) -> OfferState | None:
    """The offer's state, or ``None`` for an id this database lacks."""
    row = (
        await session.execute(
            select(
                YtAffiliationOffer.delivered_at.is_not(None),
                YtAffiliationOffer.withdrawn_at.is_not(None),
                YtAffiliationOffer.decision,
                YtAffiliationOffer.review_delivered_at.is_not(None),
                YtAffiliationOffer.review_decision,
                YtAffiliationOffer.review_kind,
                YtAffiliationOffer.review_language,
                YtAffiliationOffer.review_reject_reason,
                default_language(),
            )
            .outerjoin(
                YtRawChannel,
                YtRawChannel.channel_id
                == YtAffiliationOffer.review_channel_id,
            )
            .where(YtAffiliationOffer.id == offer_id)
        )
    ).one_or_none()
    if row is None:
        return None
    (
        sent,
        withdrawn,
        decision,
        review_sent,
        review_decision,
        review_kind,
        review_language,
        review_reason,
        payload_language,
    ) = row
    known = (
        YtLang(payload_language) if payload_language in ("en", "ru") else None
    )
    return OfferState(
        sent,
        withdrawn,
        decision,
        review_sent,
        review_decision,
        review_kind,
        review_language,
        review_reason,
        known_language=known,
    )


async def record_decision(
    session: AsyncSession, offer_id: int, *, decision: AffiliationDecision
) -> bool:
    """Record a decision on a sent offer that has none; whether it did.

    One statement, so that of two presses at once one decision is
    recorded and the other finds it taken. Nothing about who pressed.
    """
    recorded = await session.execute(
        update(YtAffiliationOffer)
        .where(
            YtAffiliationOffer.id == offer_id,
            YtAffiliationOffer.decision.is_(None),
            YtAffiliationOffer.delivered_at.is_not(None),
            YtAffiliationOffer.withdrawn_at.is_(None),
        )
        .values(decision=decision, decided_at=func.now())
        .returning(YtAffiliationOffer.id)
    )
    return recorded.first() is not None


async def start_review(
    session: AsyncSession, offer_id: int, *, channel_id: str
) -> bool:
    """Say which channel of a confirmed pair is to be reviewed; whether
    it was said. Once: a second press, or a second run, finds it taken."""
    started = await session.execute(
        update(YtAffiliationOffer)
        .where(
            YtAffiliationOffer.id == offer_id,
            YtAffiliationOffer.decision == AffiliationDecision.CONFIRMED,
            YtAffiliationOffer.withdrawn_at.is_(None),
            YtAffiliationOffer.review_channel_id.is_(None),
        )
        .values(review_channel_id=channel_id)
        .returning(YtAffiliationOffer.id)
    )
    return started.first() is not None


@dataclass(frozen=True, slots=True)
class PendingReview:
    """A candidate's card to send, with its channel and the other of its
    pair as they stand now."""

    id: int
    review_channel_id: str
    # The other of the pair, the seed the channel is now a family with.
    other_channel_id: str
    # The pair's card, to go under as a reply where its message is known.
    message_id: int | None
    channel: Side
    other: Side

    @property
    def reviewed_elsewhere(self) -> bool:
        """Whether the channel's review was decided some other way since:
        the card has nothing left to ask."""
        return self.channel.status not in STILL_OPEN


async def claim_reviews(
    session: AsyncSession, route: YtAlertRoute
) -> list[PendingReview]:
    """This topic's candidate's cards not yet sent — of live offers,
    oldest first — under the rule the pair's own card went by."""
    side_a = aliased(YtChannel)
    side_b = aliased(YtChannel)
    raw_a = aliased(YtRawChannel)
    raw_b = aliased(YtRawChannel)
    statement: Select[Any] = (
        select(
            YtAffiliationOffer.id,
            YtAffiliationOffer.review_channel_id,
            YtAffiliationOffer.message_id,
            YtAffiliationOffer.channel_a,
            YtAffiliationOffer.channel_b,
            Bundle("a", side_a.status, side_a.lang, raw_a.payload),
            Bundle("b", side_b.status, side_b.lang, raw_b.payload),
        )
        .join(side_a, side_a.channel_id == YtAffiliationOffer.channel_a)
        .join(side_b, side_b.channel_id == YtAffiliationOffer.channel_b)
        .outerjoin(raw_a, raw_a.channel_id == YtAffiliationOffer.channel_a)
        .outerjoin(raw_b, raw_b.channel_id == YtAffiliationOffer.channel_b)
        .where(
            YtAffiliationOffer.review_channel_id.is_not(None),
            YtAffiliationOffer.review_delivered_at.is_(None),
            YtAffiliationOffer.withdrawn_at.is_(None),
        )
        .order_by(YtAffiliationOffer.decided_at, YtAffiliationOffer.id)
    )
    statement = statement.where(_of_topic(route, side_a, side_b))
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
        update(YtAffiliationOffer)
        .where(YtAffiliationOffer.id == offer_id)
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
        update(YtAffiliationOffer)
        .where(YtAffiliationOffer.id == offer_id)
        .values(
            review_attempts=YtAffiliationOffer.review_attempts + 1,
            review_last_error=error[:500],
        )
    )


async def record_review(
    session: AsyncSession,
    offer_id: int,
    *,
    status: ChannelStatus,
    kind: YtChannelKind | None = None,
    language: YtLang | None = None,
    reason: YtRejectReason | None = None,
) -> bool:
    """Record a review on a candidate's card that has none; whether it
    did. One statement, as ``record_decision``; nothing about who
    pressed."""
    recorded = await session.execute(
        update(YtAffiliationOffer)
        .where(
            YtAffiliationOffer.id == offer_id,
            YtAffiliationOffer.review_decision.is_(None),
            YtAffiliationOffer.review_delivered_at.is_not(None),
            YtAffiliationOffer.withdrawn_at.is_(None),
        )
        .values(
            review_decision=status,
            review_kind=kind,
            review_language=language,
            review_reject_reason=reason,
            review_decided_at=func.now(),
        )
        .returning(YtAffiliationOffer.id)
    )
    return recorded.first() is not None


# --- the decisions reach the inventory ------------------------------------


@dataclass(frozen=True, slots=True)
class DecidedPair:
    """A pair's decision taken in the bot and not yet applied."""

    id: int
    channel_a: str
    channel_b: str
    decision: AffiliationDecision
    # Whether a family command withdrew the pair's decision since the
    # press. The offer then no longer counts as an offer, and nothing of
    # it is applied.
    withdrawn: bool


async def decided_pairs_unapplied(
    session: AsyncSession,
) -> list[DecidedPair]:
    """Every pair's decision not yet applied, the oldest first."""
    rows = await session.execute(
        select(
            YtAffiliationOffer.id,
            YtAffiliationOffer.channel_a,
            YtAffiliationOffer.channel_b,
            YtAffiliationOffer.decision,
            YtAffiliationOffer.withdrawn_at.is_not(None),
        )
        .where(
            YtAffiliationOffer.decided_at.is_not(None),
            YtAffiliationOffer.applied_at.is_(None),
        )
        .order_by(YtAffiliationOffer.decided_at, YtAffiliationOffer.id)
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
    ``confirm_affiliation`` or ``reject_affiliation`` as `itgraph yt
    family` records it; otherwise it is recorded as not applied. Either
    way the offer is applied once.
    """
    landed = False
    if not decided.withdrawn:
        candidate = await session.get(
            YtAffiliationCandidate,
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
        update(YtAffiliationOffer)
        .where(YtAffiliationOffer.id == decided.id)
        .values(applied_at=func.now(), applied=landed)
    )
    return landed


@dataclass(frozen=True, slots=True)
class DecidedReview:
    """A channel's review taken on a candidate's card and not yet
    applied."""

    id: int
    channel_id: str
    decision: ChannelStatus
    kind: YtChannelKind | None
    language: YtLang | None
    reason: YtRejectReason | None
    # Whether a family command withdrew the pair's decision since. The
    # review was asked by that decision, and goes with it.
    withdrawn: bool


async def decided_reviews_unapplied(
    session: AsyncSession,
) -> list[DecidedReview]:
    """Every review not yet applied, the oldest first."""
    rows = await session.execute(
        select(
            YtAffiliationOffer.id,
            YtAffiliationOffer.review_channel_id,
            YtAffiliationOffer.review_decision,
            YtAffiliationOffer.review_kind,
            YtAffiliationOffer.review_language,
            YtAffiliationOffer.review_reject_reason,
            YtAffiliationOffer.withdrawn_at.is_not(None),
        )
        .where(
            YtAffiliationOffer.review_decided_at.is_not(None),
            YtAffiliationOffer.review_applied_at.is_(None),
        )
        .order_by(YtAffiliationOffer.review_decided_at, YtAffiliationOffer.id)
    )
    # The check on the table holds a review wherever `review_decided_at`
    # is set, and names the channel it is of.
    return [
        DecidedReview(
            offer_id, channel_id, review, kind, language, reason, withdrawn
        )
        for offer_id, channel_id, review, kind, language, reason, withdrawn in rows
        if review is not None and channel_id is not None
    ]


async def apply_review_decision(
    session: AsyncSession, decided: DecidedReview
) -> bool:
    """Apply one review to its channel, in the caller's transaction;
    whether it landed.

    By ``land_decision``'s rule, a rising offer's: under the channel's
    row lock, and only while the channel is still a candidate or a maybe
    — through ``mark_channel`` as `itgraph yt mark` would — and only on
    an offer that was not withdrawn. Either way the review is applied
    once.
    """
    landed = not decided.withdrawn and await land_decision(
        session,
        decided.channel_id,
        Review(
            status=decided.decision,
            kind=decided.kind,
            lang=decided.language,
            reason=decided.reason,
        ),
    )
    await session.execute(
        update(YtAffiliationOffer)
        .where(YtAffiliationOffer.id == decided.id)
        .values(review_applied_at=func.now(), review_applied=landed)
    )
    return landed
