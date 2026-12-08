"""The unattended detection that offers pairs to the bot, and the applying
of what the bot decided on their cards.

Each platform's affiliation detection on its documented defaults — what
`itgraph tg affiliates` and `itgraph yt affiliates` run with no
parameters — and then the raising: every pair the review list shows and
no earlier run offered (`db/tg_affiliation_offers.py`,
`db/yt_affiliation_offers.py`). `itgraph offer-families` runs it for the
sources asked, and the `offer-families` job runs it every fifteen
minutes. A run says counts alone — how many pairs each platform
proposed, how many it raised — because a job's output is kept.

On YouTube a run buys, under its own command, a payload for each channel
the pairs it is about to raise name that has none, and stores it in the
same transaction as the offers: the bot never claims a card whose payload
could have been there. Where no key is configured — a test
environment's — no request is made, and a refusal loses only the titles.

What the operator decided on the cards reaches the inventory by
`itgraph apply-reviews`, the `reviews` container of `itgraph-detect`:
each platform's pairs first — a confirmed pair is the family its
candidate is reviewed into — then the candidates' reviews, then the
rising offers' decisions (`derive/tg_offers.py`, `derive/yt_offers.py`).
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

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
    "apply_telegram",
    "apply_youtube",
    "run_telegram",
    "run_youtube",
]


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
    async with database.session() as session:
        waiting = await youtube.payload_less(session)
    # Bought before the pairs are raised: the payloads land in the same
    # transaction as the offers.
    payloads = await buy(database, waiting, command=YtCommand.OFFER_FAMILIES)
    fetched_at = datetime.now(UTC)
    async with database.session() as session:
        raised = await youtube.raise_offers(session)
        await store_payloads(session, payloads, fetched_at=fetched_at)
    return RunSummary(proposed=detection.proposed, raised=len(raised))


@dataclass(frozen=True, slots=True)
class ApplySummary:
    """What one platform's applying of the decisions taken on family cards
    did, of each kind: how many landed in the inventory, and how many did
    not. Counts alone: a job's output is kept."""

    pairs_applied: int
    pairs_not_applied: int
    reviews_applied: int
    reviews_not_applied: int

    def line(self, platform: str) -> str:
        return (
            f"{platform}: {self.pairs_applied} pair decision(s) applied, "
            f"{self.pairs_not_applied} not applied: the pair was decided "
            "some other way first; "
            f"{self.reviews_applied} review decision(s) applied, "
            f"{self.reviews_not_applied} not applied: the channel was "
            "reviewed some other way first"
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
