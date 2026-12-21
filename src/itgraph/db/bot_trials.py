"""A private chat's trial searches, and its one early-access application.

The bot's own table, written by the bot alone. A chat not listed as a
subscriber searches ten times in its life, and asks for early access once;
a listed one searches without a count and writes no row here.

Nothing of a stranger is stored but a count: ``account`` is a hash of the
chat's id made with a secret the bot alone holds (``trial_key``), where
``bot_subscribers`` keeps the same hash unkeyed. A query's text, an
``@username`` and the id itself reach no column. The secret is not in the
database either — lost, it costs the counts and the markers alone.
"""

import hashlib
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.config import settings
from itgraph.db.models import BotSearchTrial

__all__ = [
    "mark_requested",
    "remaining",
    "reset_non_subscriber_trials",
    "spend",
    "trial_key",
    "was_requested",
]


def trial_key(chat_id: int, secret: str | None = None) -> str:
    """A stranger's key: blake2b of the chat id, keyed with a secret.

    Sixteen bytes as hex — the shape of ``bot.radar.subscriber_key``,
    which is the same hash unkeyed. Keyed, the count of one chat can be
    matched to nothing without the secret: not to ``bot_subscribers``,
    and not to a chat id guessed one by one. ``secret`` is the bot's own
    setting where none is given; unset, it is refused rather than hashed
    without, which would be ``subscriber_key`` under another name.
    """
    if secret is None:
        key = settings.bot_search_hash_key
        if key is None:  # `itgraph bot` refuses to start without it
            raise RuntimeError("BOT_SEARCH_HASH_KEY is not set")
        secret = key.get_secret_value()
    return hashlib.blake2b(
        str(chat_id).encode(), key=secret.encode(), digest_size=16
    ).hexdigest()


async def remaining(session: AsyncSession, account: str, *, limit: int) -> int:
    """How many queries the account has left: the limit less what it
    spent, and the whole limit where it has no row — as a listed chat
    would not. Never under zero, for a limit lowered under a count."""
    used = await session.scalar(
        select(BotSearchTrial.used).where(BotSearchTrial.account == account)
    )
    if used is None:
        return limit
    return max(limit - used, 0)


async def spend(
    session: AsyncSession, account: str, *, limit: int, at: datetime
) -> int | None:
    """Count one spent query, and return the new count.

    ``None`` where it is refused: the account has spent the limit already.
    One statement, so that two devices spending the last query at once are
    settled by the row itself — the second waits for the first, reads the
    count at the limit and is refused — and no read-then-write can count
    one query twice or let the eleventh through.
    """
    return await session.scalar(
        pg_insert(BotSearchTrial)
        .values(account=account, used=1, first_used_at=at, last_used_at=at)
        .on_conflict_do_update(
            index_elements=[BotSearchTrial.account],
            set_={"used": BotSearchTrial.used + 1, "last_used_at": at},
            where=BotSearchTrial.used < limit,
        )
        .returning(BotSearchTrial.used)
    )


async def was_requested(session: AsyncSession, account: str) -> bool:
    """Whether the account's early-access application has gone out."""
    requested = await session.scalar(
        select(BotSearchTrial.access_requested_at).where(
            BotSearchTrial.account == account
        )
    )
    return requested is not None


async def mark_requested(
    session: AsyncSession, account: str, *, at: datetime
) -> bool:
    """Record that the account's application went out; whether it did.

    Once an account: where a marker is there already, the row is left as
    it is and this says so. An account that never searched gets its row
    here, with no query spent.
    """
    marked = await session.scalar(
        pg_insert(BotSearchTrial)
        .values(account=account, used=0, access_requested_at=at)
        .on_conflict_do_update(
            index_elements=[BotSearchTrial.account],
            set_={"access_requested_at": at},
            where=BotSearchTrial.access_requested_at.is_(None),
        )
        .returning(BotSearchTrial.access_requested_at)
    )
    return marked is not None


async def reset_non_subscriber_trials(
    session: AsyncSession, *, exclude_accounts: Sequence[str] = ()
) -> int:
    """Reset ``used`` to ``0`` for non-subscribers without wiping markers.

    Preserves ``access_requested_at`` so users who already applied cannot
    spam repeat requests, and leaves active subscribers' historical counts
    untouched. Returns how many rows had ``used > 0`` reset.
    """
    stmt = update(BotSearchTrial).where(BotSearchTrial.used > 0)
    if exclude_accounts:
        stmt = stmt.where(BotSearchTrial.account.not_in(exclude_accounts))
    reset = await session.execute(
        stmt.values(used=0).returning(BotSearchTrial.account)
    )
    return len(reset.all())
