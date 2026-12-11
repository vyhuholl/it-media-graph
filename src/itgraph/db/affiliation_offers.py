"""The offers of the pairs across the platforms: raised for the bot, their
cards, their decisions.

Both platforms' offers modules' design carried over whole: one live offer
per pair, the bot's claim, marks and records, the detection's raising and
application. What is the pairs' own is where the two differ from each
other, both at once. A card goes to Telegram's topic alone — a pair
across the platforms always has a Telegram channel — and names one side
as Telegram's cards do and the other as YouTube's do. The YouTube side
may be a channel the inventory does not hold: it has no record and no
payload until the pair's confirmation makes the record, its card names it
by its id, and nothing waits for it. And the review of a confirmed pair's
candidate is of either platform: it sits on the row in two groups of
columns, each with its own kinds and reasons.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from sqlalchemy import (
    ColumnElement,
    ColumnExpressionArgument,
    ScalarSelect,
    Select,
    Text,
    and_,
    exists,
    func,
    or_,
    select,
    update,
)
from sqlalchemy import (
    cast as sql_cast,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Bundle, InstrumentedAttribute, aliased

from itgraph.db.affiliation import (
    channel_families,
    confirm_affiliation,
    one_family,
    reject_affiliation,
    shown_pending,
)
from itgraph.db.models import (
    AffiliationDecision,
    Channel,
    ChannelKind,
    ChannelStatus,
    CrossAffiliationCandidate,
    CrossAffiliationOffer,
    DescriptionDirection,
    LinkPlace,
    RejectReason,
    TokenField,
    YtChannel,
    YtChannelKind,
    YtLang,
    YtRawChannel,
    YtRejectReason,
)
from itgraph.db.tg_offers import STILL_OPEN
from itgraph.db.tg_offers import land_decision as land_telegram
from itgraph.db.yt_channels import Payload, Review
from itgraph.db.yt_offers import default_language
from itgraph.db.yt_offers import land_decision as land_youtube

__all__ = [
    "Card",
    "DecidedPair",
    "DecidedReview",
    "Evidence",
    "Joins",
    "OfferState",
    "PendingReview",
    "Platform",
    "Raised",
    "TelegramSide",
    "YoutubeSide",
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
    "payload_less",
    "raise_offers",
    "record_decision",
    "record_telegram_review",
    "record_youtube_review",
    "stale_cards",
    "start_review",
]

# Which platform's channel a review is of: the review group it is written in.
Platform = Literal["tg", "yt"]


# --- raised ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Raised:
    """A pair this run raised, and the offer it became."""

    id: int
    tg_channel_id: int
    yt_channel_id: str


def _proposed() -> Select[Any]:
    """The pairs the raising takes, strongest first: the review list's,
    less a pair with a live offer and a pair whose channels are already
    one family. The raising's one source — and what says which channels
    a run buys a payload for."""
    live = exists().where(
        CrossAffiliationOffer.tg_channel_id
        == CrossAffiliationCandidate.tg_channel_id,
        CrossAffiliationOffer.yt_channel_id
        == CrossAffiliationCandidate.yt_channel_id,
        CrossAffiliationOffer.withdrawn_at.is_(None),
    )
    return (
        select(
            CrossAffiliationCandidate.tg_channel_id,
            CrossAffiliationCandidate.yt_channel_id,
            CrossAffiliationCandidate.score,
        )
        .where(
            shown_pending(),
            ~live,
            ~one_family(
                CrossAffiliationCandidate.tg_channel_id,
                CrossAffiliationCandidate.yt_channel_id,
            ),
        )
        # The order the pairs come back in, as the cards then go in.
        .order_by(
            CrossAffiliationCandidate.score.desc(),
            CrossAffiliationCandidate.tg_channel_id,
            CrossAffiliationCandidate.yt_channel_id,
        )
    )


async def raise_offers(session: AsyncSession) -> Sequence[Raised]:
    """Raise every pair the review list shows that has no live offer, in
    the caller's transaction; what this raised, strongest first.

    Both platforms' rule, pair for pair: the list is the bulk rejection's
    (``shown_pending``); a pair whose channels are already one family is
    left out, and so is one with a live offer, whatever came of its card.
    One statement, so that of two runs at once only the first raises a
    pair. A pair whose YouTube channel the inventory does not hold is
    raised like any other: its card names the channel by its id.
    """
    statement = (
        insert(CrossAffiliationOffer)
        .from_select(("tg_channel_id", "yt_channel_id", "score"), _proposed())
        .on_conflict_do_nothing()
        .returning(
            CrossAffiliationOffer.id,
            CrossAffiliationOffer.tg_channel_id,
            CrossAffiliationOffer.yt_channel_id,
        )
    )
    rows = await session.execute(statement)
    return [Raised(*row) for row in rows.tuples()]


async def payload_less(session: AsyncSession) -> list[str]:
    """The YouTube channels with a record and no stored payload among the
    pairs the raising is about to raise, by id.

    Read before a run buys, so that the payloads can land in the same
    transaction as the offers and the bot never claims a card whose
    payload could have been there. A channel with no record is not among
    them: a payload needs a record to hang on, and creating one is what a
    confirmation is for.
    """
    rows = await session.execute(_proposed())
    ids = sorted({yt_channel_id for _, yt_channel_id, _ in rows})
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


# --- the poll loop's turn -------------------------------------------------


def _untried(side: type[Channel]) -> ColumnElement[bool]:
    """A Telegram channel with no identity that nobody has tried to give
    one: the resolution queue's own predicate, as Telegram's offers read
    it. A failed attempt makes a card due — naming the channel by its id
    — and is not tried again. The YouTube side has no such wait: a card
    names it by its title or by its id, and goes."""
    return and_(side.resolved_at.is_(None), side.resolve_attempts == 0)


async def channel_awaiting_identity(session: AsyncSession) -> int | None:
    """The Telegram channel a live, unsent card waits for, the strongest
    pair first; ``None`` when no card waits."""
    waiting: int | None = await session.scalar(
        select(Channel.tg_id)
        .join(
            CrossAffiliationOffer,
            Channel.tg_id == CrossAffiliationOffer.tg_channel_id,
        )
        .where(
            CrossAffiliationOffer.delivered_at.is_(None),
            CrossAffiliationOffer.withdrawn_at.is_(None),
            _untried(Channel),
        )
        .order_by(
            CrossAffiliationOffer.score.desc(),
            CrossAffiliationOffer.tg_channel_id,
            CrossAffiliationOffer.yt_channel_id,
        )
        .limit(1)
    )
    return waiting


# --- what a card is drawn from and checked against -------------------------


@dataclass(frozen=True, slots=True)
class TelegramSide:
    """The Telegram channel of a pair as a card names and checks it."""

    status: ChannelStatus
    username: str | None
    title: str | None
    resolved_at: datetime | None
    resolve_attempts: int


@dataclass(frozen=True, slots=True)
class YoutubeSide:
    """The YouTube channel of a pair as a card names and checks it: its
    record and its stored payload, either absent.

    A channel the inventory does not hold has neither — no status, no
    title, no handle — until the pair's confirmation creates its record;
    its card names it by its id. A channel with a record and no payload
    has a status and no title.
    """

    status: ChannelStatus | None
    lang: YtLang | None
    payload: Payload | None


@dataclass(frozen=True, slots=True)
class Evidence:
    """The signals that proposed a pair, as the candidates table measured
    them; ``None`` for one that did not fire. A link comes with where the
    YouTube channel wrote it. The shared token comes with the name it sat
    in, how many rare tokens the two names share there, how much of each
    name the recorded one is, and its carriers on each platform apart."""

    description_direction: DescriptionDirection | None
    youtube_link_place: LinkPlace | None
    same_handle: bool | None
    same_title: bool | None
    shared_token: str | None
    shared_token_field: TokenField | None
    shared_token_shared: int | None
    shared_token_coverage: float | None
    shared_token_tg_channels: int | None
    shared_token_yt_channels: int | None
    link_posts: int | None
    link_days: int | None
    link_share: float | None
    video_count: int | None
    video_chat_count: int | None


@dataclass(frozen=True, slots=True)
class Joins:
    """What confirming a pair would join on a side: the channel alone, or
    the family it is in — with how many channels it holds on each
    platform. A channel in no family is counted alone, on its own
    platform."""

    telegram: int
    youtube: int


@dataclass(frozen=True, slots=True)
class Card:
    """A pair's offer with the pair as it stands now: what a card is drawn
    from, and what it is checked against before it goes."""

    id: int
    tg_channel_id: int
    yt_channel_id: str
    # The message that carried the card, once one did.
    message_id: int | None
    telegram: TelegramSide
    youtube: YoutubeSide
    # The pair's own review — what the family commands write.
    decision: AffiliationDecision
    # Each channel's family over both platforms, where it is in one.
    family_tg: str | None
    family_yt: str | None
    evidence: Evidence
    # What confirming the pair would join on each side.
    joins_tg: Joins
    joins_yt: Joins

    @property
    def one_family(self) -> bool:
        """Whether the two channels are already one family through other
        pairs: each one's key, or the channel itself where it is in none."""
        first = (
            self.family_tg
            if self.family_tg is not None
            else (f"tg:{self.tg_channel_id}")
        )
        second = (
            self.family_yt
            if self.family_yt is not None
            else (f"yt:{self.yt_channel_id}")
        )
        return first == second

    @property
    def has_seed(self) -> bool:
        """Whether a side is still a seed: what keeps the pair on the
        review list. A channel the inventory does not hold is no seed."""
        return (
            self.telegram.status is ChannelStatus.SEED
            or self.youtube.status is ChannelStatus.SEED
        )


def _families() -> tuple[Any, Any]:
    """The families view, aliased once for each side of a pair: what a
    card reads each channel's family over both platforms from. Made once,
    since an alias is a table of its own: one made again would be joined
    as another."""
    families = channel_families()
    return families.alias("family_tg"), families.alias("family_yt")


def _joins(
    statement: Select[Any],
    telegram: Any,
    youtube: Any,
    raw: Any,
    family_tg: Any,
    family_yt: Any,
) -> Select[Any]:
    """The offer joined to its pair's channels: the Telegram one, the
    YouTube one and its payload — both outer, for a channel the inventory
    does not hold — and to each one's family over both platforms."""
    return (
        statement.join(
            telegram, telegram.tg_id == CrossAffiliationOffer.tg_channel_id
        )
        .outerjoin(
            youtube, youtube.channel_id == CrossAffiliationOffer.yt_channel_id
        )
        .outerjoin(raw, raw.channel_id == CrossAffiliationOffer.yt_channel_id)
        .outerjoin(
            family_tg,
            and_(
                family_tg.c.platform == "tg",
                family_tg.c.channel_id
                == sql_cast(CrossAffiliationOffer.tg_channel_id, Text),
            ),
        )
        .outerjoin(
            family_yt,
            and_(
                family_yt.c.platform == "yt",
                family_yt.c.channel_id == CrossAffiliationOffer.yt_channel_id,
            ),
        )
    )


def _sides() -> tuple[Any, Any, Any]:
    """The pair's channels, aliased once for a query."""
    return aliased(Channel), aliased(YtChannel), aliased(YtRawChannel)


def _sizes(
    members: Any, family: Any
) -> tuple[ScalarSelect[Any], ScalarSelect[Any]]:
    """How many channels of each platform the family holds, counted under
    the key a card reads a channel's family by — zero where the channel
    is in none. A count of its own over the families view, for each
    platform."""

    def counted(platform: str) -> ScalarSelect[Any]:
        return (
            select(func.count())
            .select_from(members)
            .where(
                members.c.family_key == family.c.family_key,
                members.c.platform == platform,
            )
            .scalar_subquery()
        )

    return counted("tg"), counted("yt")


def _joined(telegram: int, youtube: int, *, of_telegram: bool) -> Joins:
    """A side's family as a card tells of it: the channel alone where it is
    in none."""
    if not telegram and not youtube:
        return Joins(1, 0) if of_telegram else Joins(0, 1)
    return Joins(telegram, youtube)


async def _cards(
    session: AsyncSession,
    *due: ColumnExpressionArgument[bool],
    identity_known: bool = False,
) -> list[Card]:
    """The offers that are due, each with its pair as it stands now,
    strongest first. With ``identity_known`` only those naming no Telegram
    channel that is still waiting for its identity."""
    telegram, youtube, raw = _sides()
    family_tg, family_yt = _families()
    members = channel_families().alias("members")
    statement = _joins(
        select(
            CrossAffiliationOffer.id,
            CrossAffiliationOffer.tg_channel_id,
            CrossAffiliationOffer.yt_channel_id,
            CrossAffiliationOffer.message_id,
            Bundle(
                "telegram",
                telegram.status,
                telegram.username,
                telegram.title,
                telegram.resolved_at,
                telegram.resolve_attempts,
            ),
            Bundle("youtube", youtube.status, youtube.lang, raw.payload),
            CrossAffiliationCandidate.decision,
            family_tg.c.family_key,
            family_yt.c.family_key,
            *_sizes(members, family_tg),
            *_sizes(members, family_yt),
            Bundle(
                "evidence",
                CrossAffiliationCandidate.description_direction,
                CrossAffiliationCandidate.youtube_link_place,
                CrossAffiliationCandidate.same_handle,
                CrossAffiliationCandidate.same_title,
                CrossAffiliationCandidate.shared_token,
                CrossAffiliationCandidate.shared_token_field,
                CrossAffiliationCandidate.shared_token_shared,
                CrossAffiliationCandidate.shared_token_coverage,
                CrossAffiliationCandidate.shared_token_tg_channels,
                CrossAffiliationCandidate.shared_token_yt_channels,
                CrossAffiliationCandidate.link_posts,
                CrossAffiliationCandidate.link_days,
                CrossAffiliationCandidate.link_share,
                CrossAffiliationCandidate.video_count,
                CrossAffiliationCandidate.video_chat_count,
            ),
        ).join(
            CrossAffiliationCandidate,
            and_(
                CrossAffiliationCandidate.tg_channel_id
                == CrossAffiliationOffer.tg_channel_id,
                CrossAffiliationCandidate.yt_channel_id
                == CrossAffiliationOffer.yt_channel_id,
            ),
        ),
        telegram,
        youtube,
        raw,
        family_tg,
        family_yt,
    ).order_by(
        CrossAffiliationOffer.score.desc(),
        CrossAffiliationOffer.tg_channel_id,
        CrossAffiliationOffer.yt_channel_id,
    )
    if identity_known:
        statement = statement.where(~_untried(telegram))
    for condition in due:
        statement = statement.where(condition)
    rows = await session.execute(statement)
    return [
        Card(
            id=offer_id,
            tg_channel_id=tg_channel_id,
            yt_channel_id=yt_channel_id,
            message_id=message_id,
            telegram=TelegramSide(*tg),
            youtube=YoutubeSide(*yt),
            decision=decision,
            family_tg=key_tg,
            family_yt=key_yt,
            joins_tg=_joined(tg_on_tg, tg_on_yt, of_telegram=True),
            joins_yt=_joined(yt_on_tg, yt_on_yt, of_telegram=False),
            evidence=Evidence(*evidence),
        )
        for (
            offer_id,
            tg_channel_id,
            yt_channel_id,
            message_id,
            tg,
            yt,
            decision,
            key_tg,
            key_yt,
            tg_on_tg,
            tg_on_yt,
            yt_on_tg,
            yt_on_yt,
            evidence,
        ) in rows
    ]


async def card(session: AsyncSession, offer_id: int) -> Card | None:
    """One offer with its pair as it stands now, or ``None`` for an id
    this database lacks."""
    cards = await _cards(session, CrossAffiliationOffer.id == offer_id)
    return cards[0] if cards else None


async def claim_cards(session: AsyncSession) -> list[Card]:
    """The cards that are due — raised, unsent, live, and naming no
    Telegram channel still waiting for its identity — with no bound:
    there is no ceiling on a day. All of them go to Telegram's topic."""
    return await _cards(
        session,
        CrossAffiliationOffer.delivered_at.is_(None),
        CrossAffiliationOffer.withdrawn_at.is_(None),
        identity_known=True,
    )


async def stale_cards(session: AsyncSession) -> list[Card]:
    """The sent cards that lost their question: nothing decided on them,
    and their pair decided some other way or made one family through
    other pairs. Not a withdrawn pair's: its card stays as sent."""
    return await _cards(
        session,
        CrossAffiliationOffer.delivered_at.is_not(None),
        CrossAffiliationOffer.message_id.is_not(None),
        CrossAffiliationOffer.decision.is_(None),
        CrossAffiliationOffer.lost_at.is_(None),
        CrossAffiliationOffer.withdrawn_at.is_(None),
        or_(
            CrossAffiliationCandidate.decision != AffiliationDecision.PENDING,
            one_family(
                CrossAffiliationOffer.tg_channel_id,
                CrossAffiliationOffer.yt_channel_id,
            ),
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
        update(CrossAffiliationOffer)
        .where(CrossAffiliationOffer.id == offer_id)
        .values(delivered_at=at, message_id=message_id, last_error=None)
    )


async def mark_card_failed(
    session: AsyncSession, offer_id: int, *, error: str
) -> None:
    """Record a failed send, leaving the card unsent."""
    await session.execute(
        update(CrossAffiliationOffer)
        .where(CrossAffiliationOffer.id == offer_id)
        .values(
            attempts=CrossAffiliationOffer.attempts + 1,
            last_error=error[:500],
        )
    )


async def mark_card_lost(
    session: AsyncSession, offer_id: int, *, at: datetime
) -> None:
    """Record that a sent card lost its question, and was retired."""
    await session.execute(
        update(CrossAffiliationOffer)
        .where(CrossAffiliationOffer.id == offer_id)
        .values(lost_at=at)
    )


# --- a press --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OfferState:
    """Where a pressed offer stands: whether its card is one the bot sent,
    whether it was withdrawn, the decision on it — and the same of the
    candidate's card, which is of either platform. ``review_platform`` is
    the one it is of, ``None`` where none is started; each platform's
    kind and reason are its own type, and set only for its own review.
    ``known_language`` is the reviewed YouTube channel's payload language
    where it is one of the two a topic takes: it is what decides whether
    a seed press asks for the language, as a rising card's does."""

    sent: bool
    withdrawn: bool
    decision: AffiliationDecision | None
    review_platform: Platform | None
    review_sent: bool
    review_decision: ChannelStatus | None
    review_kind: ChannelKind | None
    review_reason: RejectReason | None
    review_yt_kind: YtChannelKind | None
    review_language: YtLang | None
    review_yt_reason: YtRejectReason | None
    known_language: YtLang | None = None


async def offer_state(
    session: AsyncSession, offer_id: int
) -> OfferState | None:
    """The offer's state, or ``None`` for an id this database lacks."""
    row = (
        await session.execute(
            select(
                CrossAffiliationOffer.delivered_at.is_not(None),
                CrossAffiliationOffer.withdrawn_at.is_not(None),
                CrossAffiliationOffer.decision,
                CrossAffiliationOffer.review_tg_channel_id.is_not(None),
                CrossAffiliationOffer.review_yt_channel_id.is_not(None),
                func.coalesce(
                    CrossAffiliationOffer.review_tg_delivered_at,
                    CrossAffiliationOffer.review_yt_delivered_at,
                ).is_not(None),
                func.coalesce(
                    CrossAffiliationOffer.review_tg_decision,
                    CrossAffiliationOffer.review_yt_decision,
                ),
                CrossAffiliationOffer.review_tg_kind,
                CrossAffiliationOffer.review_tg_reject_reason,
                CrossAffiliationOffer.review_yt_kind,
                CrossAffiliationOffer.review_yt_language,
                CrossAffiliationOffer.review_yt_reject_reason,
                default_language(),
            )
            # The table itself, as ``default_language`` reads it: joined
            # under an alias, it would be a second copy of the table with
            # no condition, and a row for every payload stored.
            .outerjoin(
                YtRawChannel,
                YtRawChannel.channel_id
                == CrossAffiliationOffer.review_yt_channel_id,
            )
            .where(CrossAffiliationOffer.id == offer_id)
        )
    ).one_or_none()
    if row is None:
        return None
    (
        sent,
        withdrawn,
        decision,
        review_tg,
        review_yt,
        review_sent,
        review_decision,
        review_kind,
        review_reason,
        review_yt_kind,
        review_language,
        review_yt_reason,
        payload_language,
    ) = row
    known = (
        YtLang(payload_language) if payload_language in ("en", "ru") else None
    )
    return OfferState(
        sent,
        withdrawn,
        decision,
        # At most one review is started, by a check on the table.
        review_platform="tg" if review_tg else "yt" if review_yt else None,
        review_sent=review_sent,
        review_decision=review_decision,
        review_kind=review_kind,
        review_reason=review_reason,
        review_yt_kind=review_yt_kind,
        review_language=review_language,
        review_yt_reason=review_yt_reason,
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
        update(CrossAffiliationOffer)
        .where(
            CrossAffiliationOffer.id == offer_id,
            CrossAffiliationOffer.decision.is_(None),
            CrossAffiliationOffer.delivered_at.is_not(None),
            CrossAffiliationOffer.withdrawn_at.is_(None),
        )
        .values(decision=decision, decided_at=func.now())
        .returning(CrossAffiliationOffer.id)
    )
    return recorded.first() is not None


@dataclass(frozen=True, slots=True)
class _Group:
    """One review group's columns, as the bot and the detection reach
    them. ``language`` is YouTube's alone: a seed's review carries one, as
    ``itgraph yt mark`` records one."""

    channel: InstrumentedAttribute[Any]
    delivered_at: InstrumentedAttribute[Any]
    message_id: InstrumentedAttribute[Any]
    attempts: InstrumentedAttribute[Any]
    last_error: InstrumentedAttribute[Any]
    decision: InstrumentedAttribute[Any]
    kind: InstrumentedAttribute[Any]
    reason: InstrumentedAttribute[Any]
    decided_at: InstrumentedAttribute[Any]
    applied_at: InstrumentedAttribute[Any]
    applied: InstrumentedAttribute[Any]
    language: InstrumentedAttribute[Any] | None = None


_GROUPS: dict[Platform, _Group] = {
    "tg": _Group(
        channel=CrossAffiliationOffer.review_tg_channel_id,
        delivered_at=CrossAffiliationOffer.review_tg_delivered_at,
        message_id=CrossAffiliationOffer.review_tg_message_id,
        attempts=CrossAffiliationOffer.review_tg_attempts,
        last_error=CrossAffiliationOffer.review_tg_last_error,
        decision=CrossAffiliationOffer.review_tg_decision,
        kind=CrossAffiliationOffer.review_tg_kind,
        reason=CrossAffiliationOffer.review_tg_reject_reason,
        decided_at=CrossAffiliationOffer.review_tg_decided_at,
        applied_at=CrossAffiliationOffer.review_tg_applied_at,
        applied=CrossAffiliationOffer.review_tg_applied,
    ),
    "yt": _Group(
        channel=CrossAffiliationOffer.review_yt_channel_id,
        delivered_at=CrossAffiliationOffer.review_yt_delivered_at,
        message_id=CrossAffiliationOffer.review_yt_message_id,
        attempts=CrossAffiliationOffer.review_yt_attempts,
        last_error=CrossAffiliationOffer.review_yt_last_error,
        decision=CrossAffiliationOffer.review_yt_decision,
        kind=CrossAffiliationOffer.review_yt_kind,
        reason=CrossAffiliationOffer.review_yt_reject_reason,
        decided_at=CrossAffiliationOffer.review_yt_decided_at,
        applied_at=CrossAffiliationOffer.review_yt_applied_at,
        applied=CrossAffiliationOffer.review_yt_applied,
        language=CrossAffiliationOffer.review_yt_language,
    ),
}


async def start_review(
    session: AsyncSession,
    offer_id: int,
    *,
    platform: Platform,
    channel_id: int | str,
) -> bool:
    """Say which channel of a confirmed pair is to be reviewed, and of
    which platform it is; whether it was said. Once: a second press, or a
    second run, finds it taken, and no second group is ever started."""
    started = await session.execute(
        update(CrossAffiliationOffer)
        .where(
            CrossAffiliationOffer.id == offer_id,
            CrossAffiliationOffer.decision == AffiliationDecision.CONFIRMED,
            CrossAffiliationOffer.withdrawn_at.is_(None),
            CrossAffiliationOffer.review_tg_channel_id.is_(None),
            CrossAffiliationOffer.review_yt_channel_id.is_(None),
        )
        .values({_GROUPS[platform].channel: channel_id})
        .returning(CrossAffiliationOffer.id)
    )
    return started.first() is not None


@dataclass(frozen=True, slots=True)
class PendingReview:
    """A candidate's card to send, with its channel and the other of its
    pair as they stand now. The channel is of either platform, and may be
    one the inventory does not hold yet: the pair's confirmation makes
    its record, and the card names it by its id."""

    id: int
    platform: Platform
    review_channel_id: int | str
    # The other of the pair, the seed the channel is now a family with.
    other_channel_id: int | str
    # The pair's card, to go under as a reply where its message is known.
    message_id: int | None
    telegram: TelegramSide
    youtube: YoutubeSide

    @property
    def reviewed_elsewhere(self) -> bool:
        """Whether the channel's review was decided some other way since:
        the card has nothing left to ask. A channel with no record was
        reviewed nowhere."""
        status = (
            self.telegram.status
            if self.platform == "tg"
            else self.youtube.status
        )
        return status is not None and status not in STILL_OPEN


async def claim_reviews(session: AsyncSession) -> list[PendingReview]:
    """The candidates' cards not yet sent — of live offers, oldest first.
    All of them go to Telegram's topic, as replies to their pair's cards."""
    telegram, youtube, raw = _sides()
    statement = _joins(
        select(
            CrossAffiliationOffer.id,
            CrossAffiliationOffer.review_tg_channel_id,
            CrossAffiliationOffer.review_yt_channel_id,
            CrossAffiliationOffer.message_id,
            CrossAffiliationOffer.tg_channel_id,
            CrossAffiliationOffer.yt_channel_id,
            Bundle(
                "telegram",
                telegram.status,
                telegram.username,
                telegram.title,
                telegram.resolved_at,
                telegram.resolve_attempts,
            ),
            Bundle("youtube", youtube.status, youtube.lang, raw.payload),
        ),
        telegram,
        youtube,
        raw,
        *_families(),
    ).where(
        or_(
            CrossAffiliationOffer.review_tg_channel_id.is_not(None),
            CrossAffiliationOffer.review_yt_channel_id.is_not(None),
        ),
        CrossAffiliationOffer.review_tg_delivered_at.is_(None),
        CrossAffiliationOffer.review_yt_delivered_at.is_(None),
        CrossAffiliationOffer.withdrawn_at.is_(None),
    )
    rows = await session.execute(
        statement.order_by(
            CrossAffiliationOffer.decided_at, CrossAffiliationOffer.id
        )
    )
    reviews: list[PendingReview] = []
    for (
        offer_id,
        review_tg,
        review_yt,
        message_id,
        tg_channel_id,
        yt_channel_id,
        tg,
        yt,
    ) in rows:
        # At most one group is started, by a check on the table; the
        # filters only say which to the type checker. The reviewed
        # channel is one of the pair; the other is named as what it is
        # now a family with.
        if review_tg is not None:
            platform: Platform = "tg"
            reviewed, other = review_tg, yt_channel_id
        elif review_yt is not None:
            platform = "yt"
            reviewed, other = review_yt, tg_channel_id
        else:  # pragma: no cover - the claim asks for a review
            continue
        reviews.append(
            PendingReview(
                id=offer_id,
                platform=platform,
                review_channel_id=reviewed,
                other_channel_id=other,
                message_id=message_id,
                telegram=TelegramSide(*tg),
                youtube=YoutubeSide(*yt),
            )
        )
    return reviews


async def mark_review_sent(
    session: AsyncSession,
    offer_id: int,
    *,
    platform: Platform,
    at: datetime,
    message_id: int | None = None,
) -> None:
    """Record that the candidate's card went out and which message carried
    it — or that it was closed unsent, when no message did."""
    group = _GROUPS[platform]
    await session.execute(
        update(CrossAffiliationOffer)
        .where(CrossAffiliationOffer.id == offer_id)
        .values(
            {
                group.delivered_at: at,
                group.message_id: message_id,
                group.last_error: None,
            }
        )
    )


async def mark_review_failed(
    session: AsyncSession, offer_id: int, *, platform: Platform, error: str
) -> None:
    """Record a failed send, leaving the candidate's card unsent."""
    group = _GROUPS[platform]
    await session.execute(
        update(CrossAffiliationOffer)
        .where(CrossAffiliationOffer.id == offer_id)
        .values(
            {group.attempts: group.attempts + 1, group.last_error: error[:500]}
        )
    )


async def record_telegram_review(
    session: AsyncSession,
    offer_id: int,
    *,
    status: ChannelStatus,
    kind: ChannelKind | None = None,
    reason: RejectReason | None = None,
) -> bool:
    """Record a review of the pair's Telegram channel on a candidate's
    card that has none; whether it did. One statement, as
    ``record_decision``; nothing about who pressed."""
    group = _GROUPS["tg"]
    recorded = await session.execute(
        update(CrossAffiliationOffer)
        .where(
            CrossAffiliationOffer.id == offer_id,
            group.decision.is_(None),
            group.delivered_at.is_not(None),
            CrossAffiliationOffer.withdrawn_at.is_(None),
        )
        .values(
            {
                group.decision: status,
                group.kind: kind,
                group.reason: reason,
                group.decided_at: func.now(),
            }
        )
        .returning(CrossAffiliationOffer.id)
    )
    return recorded.first() is not None


async def record_youtube_review(
    session: AsyncSession,
    offer_id: int,
    *,
    status: ChannelStatus,
    kind: YtChannelKind | None = None,
    language: YtLang | None = None,
    reason: YtRejectReason | None = None,
) -> bool:
    """Record a review of the pair's YouTube channel on a candidate's card
    that has none; whether it did. As the Telegram one, with a seed's
    language."""
    group = _GROUPS["yt"]
    recorded = await session.execute(
        update(CrossAffiliationOffer)
        .where(
            CrossAffiliationOffer.id == offer_id,
            group.decision.is_(None),
            group.delivered_at.is_not(None),
            CrossAffiliationOffer.withdrawn_at.is_(None),
        )
        .values(
            {
                group.decision: status,
                group.kind: kind,
                group.language: language,
                group.reason: reason,
                group.decided_at: func.now(),
            }
        )
        .returning(CrossAffiliationOffer.id)
    )
    return recorded.first() is not None


# --- the decisions reach the inventory ------------------------------------


@dataclass(frozen=True, slots=True)
class DecidedPair:
    """A pair's decision taken in the bot and not yet applied."""

    id: int
    tg_channel_id: int
    yt_channel_id: str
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
            CrossAffiliationOffer.id,
            CrossAffiliationOffer.tg_channel_id,
            CrossAffiliationOffer.yt_channel_id,
            CrossAffiliationOffer.decision,
            CrossAffiliationOffer.withdrawn_at.is_not(None),
        )
        .where(
            CrossAffiliationOffer.decided_at.is_not(None),
            CrossAffiliationOffer.applied_at.is_(None),
        )
        .order_by(CrossAffiliationOffer.decided_at, CrossAffiliationOffer.id)
    )
    # The check on the table holds a decision wherever `decided_at` is
    # set; the filter only says so to the type checker.
    return [
        DecidedPair(offer_id, tg, yt, decision, withdrawn)
        for offer_id, tg, yt, decision, withdrawn in rows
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
    ``confirm_affiliation`` or ``reject_affiliation`` as a family command
    records it — and a confirmation whose YouTube channel has no record
    makes it, as every confirmation does; otherwise it is recorded as not
    applied. Either way the offer is applied once.
    """
    landed = False
    if not decided.withdrawn:
        candidate = await session.get(
            CrossAffiliationCandidate,
            (decided.tg_channel_id, decided.yt_channel_id),
            with_for_update=True,
            populate_existing=True,
        )
        landed = (
            candidate is not None
            and candidate.decision is AffiliationDecision.PENDING
        )
    if landed:
        pair = (decided.tg_channel_id, decided.yt_channel_id)
        if decided.decision is AffiliationDecision.CONFIRMED:
            await confirm_affiliation(session, pair)
        else:
            await reject_affiliation(session, pair)
    await session.execute(
        update(CrossAffiliationOffer)
        .where(CrossAffiliationOffer.id == decided.id)
        .values(applied_at=func.now(), applied=landed)
    )
    return landed


@dataclass(frozen=True, slots=True)
class DecidedReview:
    """A channel's review taken on a candidate's card and not yet
    applied. The channel is of either platform, and each one's choice of
    a seed and reason of a rejection are its own."""

    id: int
    platform: Platform
    channel_id: int | str
    decision: ChannelStatus
    kind: ChannelKind | None
    reason: RejectReason | None
    yt_kind: YtChannelKind | None
    language: YtLang | None
    yt_reason: YtRejectReason | None
    # Whether a family command withdrew the pair's decision since. The
    # review was asked by that decision, and goes with it.
    withdrawn: bool
    # Whether the pair's decision landed. A channel the inventory did not
    # hold has its record from that alone, so a review under a decision
    # that did not land is not applied either.
    pair_applied: bool


async def decided_reviews_unapplied(
    session: AsyncSession,
) -> list[DecidedReview]:
    """Every review not yet applied, of either group, the oldest first."""
    rows = await session.execute(
        select(
            CrossAffiliationOffer.id,
            CrossAffiliationOffer.applied,
            CrossAffiliationOffer.review_tg_channel_id,
            CrossAffiliationOffer.review_tg_decision,
            CrossAffiliationOffer.review_tg_kind,
            CrossAffiliationOffer.review_tg_reject_reason,
            CrossAffiliationOffer.review_yt_channel_id,
            CrossAffiliationOffer.review_yt_decision,
            CrossAffiliationOffer.review_yt_kind,
            CrossAffiliationOffer.review_yt_language,
            CrossAffiliationOffer.review_yt_reject_reason,
            CrossAffiliationOffer.withdrawn_at.is_not(None),
        )
        .where(
            or_(
                and_(
                    CrossAffiliationOffer.review_tg_decided_at.is_not(None),
                    CrossAffiliationOffer.review_tg_applied_at.is_(None),
                ),
                and_(
                    CrossAffiliationOffer.review_yt_decided_at.is_not(None),
                    CrossAffiliationOffer.review_yt_applied_at.is_(None),
                ),
            ),
        )
        .order_by(
            func.coalesce(
                CrossAffiliationOffer.review_tg_decided_at,
                CrossAffiliationOffer.review_yt_decided_at,
            ),
            CrossAffiliationOffer.id,
        )
    )
    # The checks on the table hold a review wherever its `decided_at` is
    # set, in one group at most and naming its channel; the filters only
    # say so to the type checker.
    decided: list[DecidedReview] = []
    for (
        offer_id,
        applied,
        tg_channel,
        tg_decision,
        tg_kind,
        tg_reason,
        yt_channel,
        yt_decision,
        yt_kind,
        yt_language,
        yt_reason,
        withdrawn,
    ) in rows:
        # The pair's decisions are applied first, by the pass that reads
        # this: `applied` is settled for every review it reaches.
        pair_applied = applied is True
        if tg_decision is not None and tg_channel is not None:
            decided.append(
                DecidedReview(
                    offer_id,
                    "tg",
                    tg_channel,
                    tg_decision,
                    tg_kind,
                    tg_reason,
                    None,
                    None,
                    None,
                    withdrawn,
                    pair_applied,
                )
            )
        if yt_decision is not None and yt_channel is not None:
            decided.append(
                DecidedReview(
                    offer_id,
                    "yt",
                    yt_channel,
                    yt_decision,
                    None,
                    None,
                    yt_kind,
                    yt_language,
                    yt_reason,
                    withdrawn,
                    pair_applied,
                )
            )
    return decided


async def apply_review_decision(
    session: AsyncSession, decided: DecidedReview
) -> bool:
    """Apply one review to its channel, in the caller's transaction;
    whether it landed.

    By ``land_decision``'s rule on its own platform, a rising offer's:
    under the channel's row lock, and only while the channel is still a
    candidate or a maybe — through ``mark_channel`` as `itgraph tg mark`
    or `itgraph yt mark` would — and only on an offer that was not
    withdrawn and whose pair's decision landed. Either way the review is
    applied once.
    """
    landed = False
    if not decided.withdrawn and decided.pair_applied:
        # A group's channel is of its own platform: a number on Telegram,
        # text on YouTube.
        if decided.platform == "tg":
            landed = await land_telegram(
                session,
                cast(int, decided.channel_id),
                status=decided.decision,
                kind=decided.kind,
                reason=decided.reason,
            )
        else:
            landed = await land_youtube(
                session,
                cast(str, decided.channel_id),
                Review(
                    status=decided.decision,
                    kind=decided.yt_kind,
                    lang=decided.language,
                    reason=decided.yt_reason,
                ),
            )
    group = _GROUPS[decided.platform]
    await session.execute(
        update(CrossAffiliationOffer)
        .where(CrossAffiliationOffer.id == decided.id)
        .values({group.applied_at: func.now(), group.applied: landed})
    )
    return landed
