"""The unattended detection that offers pairs to the bot, and the applying
of what the bot decided on their cards.

Each platform's affiliation detection on its documented defaults — what
`itgraph affiliates --source tg` and `itgraph affiliates --source yt`
run with no parameters — and then the raising: every pair the review
list shows and no earlier run offered (`db/tg_affiliation_offers.py`,
`db/yt_affiliation_offers.py`). `itgraph offer-families` runs it for the
sources asked, and the `offer-families` job runs it every fifteen
minutes. A run says counts alone — how many pairs each platform
proposed, how many it raised — because a job's output is kept.

On YouTube a run buys, under its own command, a payload for each channel
the pairs it is about to raise name that has none, and stores it in the
same transaction as the offers: the bot never claims a card whose payload
could have been there. Where no key is configured — a test
environment's — no request is made, and a refusal loses only the titles.
The pairs across the platforms are detected and raised the same way
(`affiliation/run.py`, `db/affiliation_offers.py`), with the same buy for
a channel that has a record and no payload; one the inventory does not
hold is bought nothing, its record being a confirmation's to make.

What the operator decided on the cards reaches the inventory by
`itgraph apply-reviews`, the `reviews` container of `itgraph-detect`:
each platform's pairs first — a confirmed pair is the family its
candidate is reviewed into — then the candidates' reviews, then the
rising offers' decisions (`derive/tg_offers.py`, `derive/yt_offers.py`).
The pairs across the platforms are applied the same way, their own pairs
before their reviews.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.affiliation.run import run_detection as detect_cross
from itgraph.affiliation.signals import (
    DEFAULT_THRESHOLDS as CROSS_DEFAULT_THRESHOLDS,
)
from itgraph.affiliation.signals import (
    DEFAULT_WEIGHTS as CROSS_DEFAULT_WEIGHTS,
)
from itgraph.db import affiliation_offers as cross
from itgraph.db import tg_affiliation_offers as telegram
from itgraph.db import yt_affiliation_offers as youtube
from itgraph.db.models import EdgeKind, YtCommand
from itgraph.db.session import Database
from itgraph.db.yt_channels import store_payloads
from itgraph.tg.affiliation.run import run_detection as detect_telegram
from itgraph.tg.affiliation.signals import DEFAULT_THRESHOLDS, DEFAULT_WEIGHTS
from itgraph.yt.affiliation.run import run_detection as detect_youtube
from itgraph.yt.affiliation.signals import (
    DEFAULT_THRESHOLDS as YT_DEFAULT_THRESHOLDS,
)
from itgraph.yt.affiliation.signals import (
    DEFAULT_WEIGHTS as YT_DEFAULT_WEIGHTS,
)
from itgraph.yt.channels import buy

__all__ = [
    "ApplySummary",
    "RunSummary",
    "apply_cross",
    "apply_telegram",
    "apply_youtube",
    "run_cross",
    "run_telegram",
    "run_youtube",
]

# Why a review taken in the bot did not land, as a line says it. A
# channel's review is not landed where the channel was reviewed some other
# way first; a review of a pair across the platforms also where the pair's
# own decision did not land — the review was asked by that decision, and
# only it makes the record of a channel the inventory does not hold.
REVIEWED_ELSEWHERE = (
    "not applied: the channel was reviewed some other way first"
)
CROSS_REVIEW_NOT_LANDED = (
    f"{REVIEWED_ELSEWHERE}, or its pair's decision did not land"
)


@dataclass(frozen=True, slots=True)
class RunSummary:
    """What one platform's run did. Counts alone: a job's output is
    kept."""

    proposed: int
    raised: int

    def line(self, platform: str) -> str:
        return (
            f"{platform}: {self.proposed} pair(s) proposed, "
            f"{self.raised} raised for the bot"
        )


async def run_telegram(database: Database) -> RunSummary:
    """Detect over the stored edges and descriptions — no Telegram
    request and no session — and raise the pairs awaiting review."""
    detection = await detect_telegram(
        database,
        thresholds=DEFAULT_THRESHOLDS,
        weights=DEFAULT_WEIGHTS,
        edge_kinds=list(EdgeKind),
    )
    async with database.session() as session:
        raised = await telegram.raise_offers(session)
    return RunSummary(proposed=detection.proposed, raised=len(raised))


async def run_youtube(database: Database) -> RunSummary:
    """Detect over the stored payloads, buy what the raising needs
    titled, and raise the pairs awaiting review."""
    detection = await detect_youtube(
        database,
        thresholds=YT_DEFAULT_THRESHOLDS,
        weights=YT_DEFAULT_WEIGHTS,
    )
    return await _raise(database, youtube, detection.proposed)


async def run_cross(database: Database) -> RunSummary:
    """Detect over the stored channels, posts, payloads and videos — no
    request to either platform — buy what the raising needs titled, and
    raise the pairs across the platforms awaiting review."""
    detection = await detect_cross(
        database,
        thresholds=CROSS_DEFAULT_THRESHOLDS,
        weights=CROSS_DEFAULT_WEIGHTS,
    )
    return await _raise(database, cross, detection.proposed)


async def _raise(
    database: Database, offers: _Raising, proposed: int
) -> RunSummary:
    """The raising of a source whose pairs name YouTube channels: buy, under
    the command that raises, a payload for each channel about to be named
    on a card that has a record and none stored, then raise — the payloads
    landing in the same transaction as the offers.

    Bought before the pairs are raised, so that the bot never claims a
    card whose payload could have been there. A channel the inventory
    does not hold is not among them: a payload needs a record to hang on.
    Where no key is configured, no request is made, and a refusal loses
    only the titles.
    """
    async with database.session() as session:
        waiting = await offers.payload_less(session)
    payloads = await buy(database, waiting, command=YtCommand.OFFER_FAMILIES)
    fetched_at = datetime.now(UTC)
    async with database.session() as session:
        raised = await offers.raise_offers(session)
        await store_payloads(session, payloads, fetched_at=fetched_at)
    return RunSummary(proposed=proposed, raised=len(raised))


class _Raising(Protocol):
    """A source's offers as the raising reads them: the channels it is
    about to name on a card with a record and no payload, and the raising.
    YouTube's and the pairs across the platforms'; Telegram's names none."""

    async def payload_less(self, session: AsyncSession) -> list[str]: ...

    async def raise_offers(self, session: AsyncSession) -> Sequence[Any]: ...


@dataclass(frozen=True, slots=True)
class ApplySummary:
    """What one platform's applying of the decisions taken on family cards
    did, of each kind: how many landed in the inventory, and how many did
    not. Counts alone: a job's output is kept."""

    pairs_applied: int
    pairs_not_applied: int
    reviews_applied: int
    reviews_not_applied: int

    def line(
        self, platform: str, *, review_reason: str = REVIEWED_ELSEWHERE
    ) -> str:
        return (
            f"{platform}: {self.pairs_applied} pair decision(s) applied, "
            f"{self.pairs_not_applied} not applied: the pair was decided "
            "some other way first; "
            f"{self.reviews_applied} review decision(s) applied, "
            f"{self.reviews_not_applied} {review_reason}"
        )


async def _applied[T](
    database: Database,
    unapplied: Callable[[AsyncSession], Awaitable[Sequence[T]]],
    apply: Callable[[AsyncSession, T], Awaitable[bool]],
) -> tuple[int, int]:
    """Apply every decision not yet applied, the oldest first and a
    transaction each, as a rising offer's is: how many landed, and how
    many did not."""
    async with database.session() as session:
        pending = await unapplied(session)
    landed = 0
    for decided in pending:
        async with database.session() as session:
            if await apply(session, decided):
                landed += 1
    return landed, len(pending) - landed


async def apply_telegram(database: Database) -> ApplySummary:
    """Apply Telegram's decisions taken on family cards and not yet
    applied: the pairs' first, then the candidates' reviews."""
    pairs = await _applied(
        database,
        telegram.decided_pairs_unapplied,
        telegram.apply_pair_decision,
    )
    reviews = await _applied(
        database,
        telegram.decided_reviews_unapplied,
        telegram.apply_review_decision,
    )
    return ApplySummary(*pairs, *reviews)


async def apply_youtube(database: Database) -> ApplySummary:
    """Apply YouTube's decisions taken on family cards and not yet
    applied: the pairs' first, then the candidates' reviews."""
    pairs = await _applied(
        database,
        youtube.decided_pairs_unapplied,
        youtube.apply_pair_decision,
    )
    reviews = await _applied(
        database,
        youtube.decided_reviews_unapplied,
        youtube.apply_review_decision,
    )
    return ApplySummary(*pairs, *reviews)


async def apply_cross(database: Database) -> ApplySummary:
    """Apply the decisions taken on the cards of pairs across the
    platforms and not yet applied: the pairs' first — a confirmation
    makes the record of a YouTube channel the inventory does not hold —
    then the reviews, which land only under a pair's decision that did."""
    pairs = await _applied(
        database, cross.decided_pairs_unapplied, cross.apply_pair_decision
    )
    reviews = await _applied(
        database, cross.decided_reviews_unapplied, cross.apply_review_decision
    )
    return ApplySummary(*pairs, *reviews)
