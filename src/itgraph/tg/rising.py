"""The poll loop's turn at resolution: a pair's channel, then the head of
the rising ranking.

When no poll is due and no walk has a page, the loop asks here for one
resolution. It asks Telegram nothing when any of these holds:

- fewer than ``rising_resolve_gap_minutes`` since the journal's newest
  ``watch`` row — read from the journal, so a restart does not reset it;
- ``resolution_cap`` resolutions or more in the last 24 hours, by any
  command, the operator's included;
- a recorded wait on ``ResolveUsernameRequest`` or ``GetChannelsRequest``
  that has not ended, whichever command met it;
- neither a pair awaiting its card nor anything rising awaits an
  identity.

Otherwise it resolves, ahead of the ranking, a channel of a raised pair
— Telegram's or one across the platforms — that has no identity yet and
was never tried: the strongest pair's first, and Telegram's pairs before
those across the platforms. Failing that, the first candidate of the
ranking awaiting one, with the resolution pass's own steps — a channel by
id, a pending name by name — paced as that pass is, journaled under
``watch``. A wait Telegram names is recorded and ends the turn at once,
never slept off: polls and walks go on, and the record holds resolution
until the wait is over. A failure is recorded where the resolution pass
records it, and is not tried again; a pair's card then goes naming its
channel by id.

A pending name is never logged here: the loop's log is kept, and the name
may be a person's.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient

from itgraph.config import settings
from itgraph.db import affiliation_offers as cross_families
from itgraph.db import tg_affiliation_offers as tg_families
from itgraph.db.models import CollectionCommand
from itgraph.db.session import Database
from itgraph.db.tg_floods import held_until
from itgraph.db.tg_link_sources import linked_name_to_resolve
from itgraph.db.tg_rising import (
    load_rising_rows,
    newest_resolution,
    resolutions_since,
)
from itgraph.derive.tg_rising import rank_rising
from itgraph.tg.backfill import FloodWaitTooLong
from itgraph.tg.floods import FloodRecorder
from itgraph.tg.pacing import pace
from itgraph.tg.resolve import (
    ResolveSummary,
    resolve_channel,
    resolve_pending,
)

__all__ = [
    "RESOLUTION_METHODS",
    "ResolutionTurn",
    "resolve_rising_once",
]

logger = logging.getLogger(__name__)

# The methods a resolution spends, as the flood record names them: a
# username's lookup, and a channel's by id.
RESOLUTION_METHODS = ("ResolveUsernameRequest", "GetChannelsRequest")


@dataclass(slots=True)
class ResolutionTurn:
    """What one turn at resolution amounted to.

    ``asked`` is true when a request was made. ``timed_out`` when it never
    answered — the loop then drops its connection, as after a poll.
    ``halt`` carries a recorded wait, which holds resolution alone.
    ``nothing_awaits`` when the ranking was read and had no head: the
    loop need not read it again for a while.
    """

    asked: bool = False
    nothing_awaits: bool = False
    timed_out: bool = False
    halt: FloodWaitTooLong | None = None


async def _pair_awaiting_identity(session: AsyncSession) -> int | None:
    """The Telegram channel a live, unsent card waits for: the strongest
    pair of Telegram's, and where none waits, the strongest pair across
    the platforms. Their scores are two detections', and are not
    compared."""
    waiting = await tg_families.channel_awaiting_identity(session)
    if waiting is None:
        waiting = await cross_families.channel_awaiting_identity(session)
    return waiting


async def resolve_rising_once(
    client: TelegramClient,
    database: Database,
    *,
    recorder: FloodRecorder,
    now: datetime,
) -> ResolutionTurn:
    """Resolve the channel a pair's card waits for, or else a name a
    YouTube channel's link parked, or else the head of the ranking, if
    the gap, the cap and every recorded wait allow it and anything
    awaits."""
    async with database.session() as session:
        if not await _may_resolve(session, now):
            return ResolutionTurn()
        # A pair's channel goes ahead of the ranking's head: its card is
        # waiting for it.
        pair_channel = await _pair_awaiting_identity(session)
    if pair_channel is not None:
        logger.info(
            "resolving channel %d of a pair awaiting its card", pair_channel
        )
        return await _resolve_by_id(client, database, pair_channel, recorder)

    # A name a YouTube channel's link parked goes ahead of the ranking's
    # head too: the link is a channel of the inventory saying where to
    # look. Its own transaction, as the ranking's is.
    async with database.session() as session:
        linked = await linked_name_to_resolve(session)
    if linked is not None:
        logger.info("resolving a name a YouTube channel's link parked")
        return await _resolve_a_name(client, database, linked, recorder)

    # Its own transaction: the ranking is read from one snapshot, whose
    # isolation level `load_rising_rows` sets on it.
    async with database.session() as session:
        rows = await load_rising_rows(session)
    ranking = rank_rising(
        rows,
        now,
        window_days=settings.rising_window_days,
        min_families=settings.rising_min_families,
    )
    if not ranking.awaiting:
        return ResolutionTurn(nothing_awaits=True)
    head = ranking.awaiting[0]

    if head.tg_id is not None:
        logger.info(
            "resolving rising channel %d (%d families)",
            head.tg_id,
            head.families,
        )
        return await _resolve_by_id(client, database, head.tg_id, recorder)
    if head.username is None:
        # A rising candidate is an id or a name; a row with neither is no
        # candidate to resolve.
        return ResolutionTurn(nothing_awaits=True)
    logger.info("resolving a rising name (%d families)", head.families)
    return await _resolve_a_name(client, database, head.username, recorder)


async def _resolve_a_name(
    client: TelegramClient,
    database: Database,
    username: str,
    recorder: FloodRecorder,
) -> ResolutionTurn:
    """Resolve one pending username by public lookup with the resolution
    pass's steps, paced as that pass is; what the request amounted to. The
    name reaches no log: the loop's is kept, and it may be a person's."""
    await pace(settings.backfill_request_delay)
    summary = ResolveSummary()
    async with database.session() as session:
        try:
            await resolve_pending(
                client,
                session,
                username,
                summary,
                recorder,
                halt_after=0,
                log_name=False,
            )
        except FloodWaitTooLong as exc:
            return _halted(exc)
    return _done(summary)


async def _resolve_by_id(
    client: TelegramClient,
    database: Database,
    tg_id: int,
    recorder: FloodRecorder,
) -> ResolutionTurn:
    """Resolve one channel by its id with the resolution pass's steps,
    paced as that pass is; what the request amounted to."""
    await pace(settings.backfill_request_delay)
    summary = ResolveSummary()
    async with database.session() as session:
        try:
            await resolve_channel(
                client, session, tg_id, summary, recorder, halt_after=0
            )
        except FloodWaitTooLong as exc:
            return _halted(exc)
    return _done(summary)


def _halted(exc: FloodWaitTooLong) -> ResolutionTurn:
    """A wait Telegram named, recorded: it holds resolution alone."""
    logger.warning(
        "resolution held until %s UTC: Telegram asked for %.0fs",
        f"{exc.resume_after:%Y-%m-%d %H:%M}",
        exc.seconds,
    )
    return ResolutionTurn(asked=True, halt=exc)


def _done(summary: ResolveSummary) -> ResolutionTurn:
    logger.info("resolution: %s", summary.line())
    return ResolutionTurn(asked=True, timed_out=bool(summary.timed_out))


async def _may_resolve(session: AsyncSession, now: datetime) -> bool:
    """Whether the gap, the cap and every recorded wait allow a request,
    read in the caller's transaction."""
    newest = await newest_resolution(session, CollectionCommand.WATCH)
    gap = timedelta(minutes=settings.rising_resolve_gap_minutes)
    if newest is not None and now - newest < gap:
        return False
    spent = await resolutions_since(session, now - timedelta(hours=24))
    if sum(spent.values()) >= settings.resolution_cap:
        return False
    held = await held_until(session, methods=RESOLUTION_METHODS, now=now)
    return held is None
