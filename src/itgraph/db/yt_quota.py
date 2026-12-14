"""The YouTube quota ledger: booking units, and what came of them.

Every YouTube request is booked here before it is sent, in a transaction
of its own that commits first. That ordering is the whole design: a
request can never have been paid for without a row saying so, and the
conditional ``UPDATE`` that books it is what keeps two processes inside a
cap without a lock — the second one's ``WHERE`` is re-read against the
first one's committed count.

Units are never returned. YouTube charges invalid requests too, and a
request that timed out may or may not have been counted, so the ledger
counts it. Overcounting costs headroom; undercounting costs the day.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.config import settings
from itgraph.db.models import (
    YtCommand,
    YtQuotaBucket,
    YtQuotaDay,
    YtQuotaExhausted,
    YtQuotaPool,
    YtRequest,
    YtRequestOutcome,
)
from itgraph.db.session import Database
from itgraph.yt_quota import general_cap, next_reset, quota_day, search_cap

__all__ = [
    "BUCKET_OF",
    "POOL_OF",
    "Booking",
    "FloorReachedError",
    "MethodUse",
    "PoolSpentError",
    "PoolUse",
    "QuotaError",
    "QuotaExhaustedError",
    "QuotaReport",
    "book",
    "bucket_of",
    "check_not_exhausted",
    "describe_reset",
    "pool_cap",
    "pool_spent",
    "quota_report",
    "record_exhaustion",
    "record_outcome",
    "units_to_leave",
]


def describe_reset(reset: datetime) -> str:
    """A reset moment as the operator reads it: in UTC, and on this clock."""
    local = reset.astimezone()
    return f"{reset:%Y-%m-%d %H:%M} UTC ({local:%H:%M %Z} here)"


class QuotaError(RuntimeError):
    """A request the ledger will not let through.

    The message is the operator's sentence, not a diagnosis: it says
    what is spent and when spending can resume.
    """


class PoolSpentError(QuotaError):
    """The pool's own cap for the day is reached."""

    def __init__(self, pool: YtQuotaPool, cap: int, reset: datetime) -> None:
        super().__init__(
            f"the {pool.value} YouTube quota pool is spent for today "
            f"({cap} units); the next quota day begins "
            f"{describe_reset(reset)}"
        )
        self.pool = pool
        self.reset = reset


class FloorReachedError(QuotaError):
    """What is left of the pool is what this command must leave the others."""

    def __init__(self, pool: YtQuotaPool, floor: int, reset: datetime) -> None:
        super().__init__(
            f"the history walk leaves {floor} units of the {pool.value} "
            "YouTube quota pool to the other commands, and no more than "
            "that is left today; the next quota day begins "
            f"{describe_reset(reset)}"
        )
        self.pool = pool
        self.reset = reset


class QuotaExhaustedError(QuotaError):
    """YouTube itself answered ``quotaExceeded`` today, for one bucket.

    Whatever our counts say: they decide who may spend what, Google's
    decides whether anyone can.
    """

    def __init__(
        self, reset: datetime, bucket: YtQuotaBucket = YtQuotaBucket.MAIN
    ) -> None:
        what = (
            "no search is sent"
            if bucket is YtQuotaBucket.SEARCH
            else "nothing but a search is sent"
        )
        super().__init__(
            f"YouTube answered quotaExceeded today for the {bucket.value} "
            f"quota bucket, so {what} until the next quota day begins "
            f"{describe_reset(reset)}"
        )
        self.reset = reset
        self.bucket = bucket


# Which pool each command spends from. A table rather than a parameter a
# caller passes, so no call site can book the poll loop's work against
# the general pool, or anything else against the loop's reserve. Neither
# borrows from the other: the caps are settings, and borrowing would turn
# a misjudged setting into an invisible one.
POOL_OF: Mapping[YtCommand, YtQuotaPool] = {
    YtCommand.ADD: YtQuotaPool.GENERAL,
    YtCommand.REFRESH: YtQuotaPool.GENERAL,
    YtCommand.WATCH: YtQuotaPool.WATCH,
    YtCommand.BACKFILL: YtQuotaPool.GENERAL,
    YtCommand.TG_LOOKUP: YtQuotaPool.GENERAL,
    YtCommand.MENTION_LOOKUP: YtQuotaPool.GENERAL,
    YtCommand.SEARCH: YtQuotaPool.SEARCH,
    # One call a day at most: whatever it costs comes out of the same
    # pool the refresh draws from, not the loop's reserve.
    YtCommand.OFFER: YtQuotaPool.GENERAL,
    # The unattended affiliation detection's call, every fifteen minutes
    # at most: the payloads of the channels its pairs name. The refresh's
    # pool too, and never the reserve.
    YtCommand.OFFER_FAMILIES: YtQuotaPool.GENERAL,
    # One video's top comment threads read out of turn by `yt comments --fetch`:
    # spends the general pool, never the poll loop's reserve.
    YtCommand.COMMENTS: YtQuotaPool.GENERAL,
}

# Which of Google's buckets each pool is carved out of. Pools are
# itgraph's way of sharing a bucket; a `quotaExceeded` is Google's word
# about a bucket, and ends the day for every pool in it and for no other.
BUCKET_OF: Mapping[YtQuotaPool, YtQuotaBucket] = {
    YtQuotaPool.GENERAL: YtQuotaBucket.MAIN,
    YtQuotaPool.WATCH: YtQuotaBucket.MAIN,
    YtQuotaPool.SEARCH: YtQuotaBucket.SEARCH,
}


def bucket_of(command: YtCommand) -> YtQuotaBucket:
    """The bucket a command's requests are charged to, by its pool."""
    return BUCKET_OF[POOL_OF[command]]


def units_to_leave(command: YtCommand) -> int:
    """What a command must leave unspent of its pool for the others.

    The history walk's floor, and nothing for every other command — the
    lookups of Telegram's links included, since leaving room for such
    commands is what the floor is for. By command, like the pool itself,
    so no caller can walk past the floor by forgetting to pass it.
    """
    if command is YtCommand.BACKFILL:
        return settings.youtube_backfill_general_floor
    return 0


def pool_cap(pool: YtQuotaPool) -> int:
    """What a pool may book in one quota day.

    The poll loop's is exactly the reserve the general cap leaves out;
    search's is its own bucket less the margin.
    """
    match pool:
        case YtQuotaPool.GENERAL:
            return general_cap(
                settings.youtube_daily_quota,
                settings.youtube_quota_margin,
                settings.youtube_watch_reserve,
            )
        case YtQuotaPool.WATCH:
            return settings.youtube_watch_reserve
        case YtQuotaPool.SEARCH:
            return search_cap(
                settings.youtube_search_daily_quota,
                settings.youtube_quota_margin,
            )


async def pool_spent(
    database: Database, pool: YtQuotaPool, *, now: datetime | None = None
) -> int:
    """What a pool has booked so far in the current quota day."""
    moment = now or datetime.now(UTC)
    async with database.session() as session:
        spent = await session.scalar(
            select(YtQuotaDay.spent).where(
                YtQuotaDay.day == quota_day(moment), YtQuotaDay.pool == pool
            )
        )
    return spent or 0


async def method_units_booked(
    session: AsyncSession, *, method: str, day: date
) -> int:
    """What one method has booked this quota day, retries included.

    A ceiling that counted only completed requests would let a method
    whose requests keep failing spend without end: the ledger's booked
    units are what the pool runs out of, and what a ceiling measures.
    """
    return (
        await session.scalar(
            select(func.coalesce(func.sum(YtRequest.units), 0)).where(
                YtRequest.day == day,
                YtRequest.method == method,
                YtRequest.pool == YtQuotaPool.GENERAL,
            )
        )
        or 0
    )


@dataclass(frozen=True, slots=True)
class Booking:
    """Units booked for one request, and the journal row that says so."""

    request_id: int
    day: date
    pool: YtQuotaPool
    units: int


async def check_not_exhausted(
    database: Database,
    *,
    bucket: YtQuotaBucket = YtQuotaBucket.MAIN,
    now: datetime | None = None,
) -> None:
    """Refuse to start while YouTube has declared today over for a bucket.

    The same check a booking makes, asked before a command begins, so a
    command started after exhaustion says so before it reads its input
    rather than at its first request. The main bucket unless told: every
    command but search spends from it.
    """
    moment = now or datetime.now(UTC)
    async with database.session() as session:
        if await session.get(YtQuotaExhausted, (quota_day(moment), bucket)):
            raise QuotaExhaustedError(next_reset(moment), bucket)


async def book(
    database: Database,
    *,
    command: YtCommand,
    method: str,
    units: int,
    now: datetime | None = None,
) -> Booking:
    """Book a request's units, or refuse it. Commits before returning.

    The pool is the command's, from ``POOL_OF``. Raises
    ``QuotaExhaustedError`` on a day YouTube declared over for the
    pool's bucket,
    ``FloorReachedError`` when the units would leave the pool less than
    the command must leave the others, and ``PoolSpentError`` when they
    would carry it past its cap. Either way nothing is written and the
    request must not be sent.
    """
    moment = now or datetime.now(UTC)
    day = quota_day(moment)
    pool = POOL_OF[command]
    bucket = BUCKET_OF[pool]
    leave = units_to_leave(command)
    cap = pool_cap(pool) - leave
    async with database.session() as session:
        if await session.get(YtQuotaExhausted, (day, bucket)) is not None:
            raise QuotaExhaustedError(next_reset(moment), bucket)

        await session.execute(
            insert(YtQuotaDay)
            .values(day=day, pool=pool)
            .on_conflict_do_nothing()
        )
        spent = await session.scalar(
            update(YtQuotaDay)
            .where(
                YtQuotaDay.day == day,
                YtQuotaDay.pool == pool,
                YtQuotaDay.spent + units <= cap,
            )
            .values(spent=YtQuotaDay.spent + units)
            .returning(YtQuotaDay.spent)
            .execution_options(synchronize_session=False)
        )
        if spent is None:
            if leave:
                raise FloorReachedError(pool, leave, next_reset(moment))
            raise PoolSpentError(pool, cap, next_reset(moment))

        request_id = await session.scalar(
            insert(YtRequest)
            .values(
                day=day,
                pool=pool,
                command=command,
                method=method,
                units=units,
            )
            .returning(YtRequest.id)
        )
    assert request_id is not None
    return Booking(request_id=request_id, day=day, pool=pool, units=units)


async def record_outcome(
    database: Database, booking: Booking, outcome: YtRequestOutcome
) -> None:
    """Say what came of a booked request. The units stay booked."""
    async with database.session() as session:
        await session.execute(
            update(YtRequest)
            .where(YtRequest.id == booking.request_id)
            .values(outcome=outcome)
            .execution_options(synchronize_session=False)
        )


async def record_exhaustion(
    database: Database, *, command: YtCommand, now: datetime | None = None
) -> None:
    """End the quota day for the command's bucket, as YouTube just did.

    Every pool in that bucket stops; the other bucket's do not. The
    first command to hear it is the one recorded; a second hearing the
    same day changes nothing.
    """
    moment = now or datetime.now(UTC)
    async with database.session() as session:
        await session.execute(
            insert(YtQuotaExhausted)
            .values(
                day=quota_day(moment),
                bucket=bucket_of(command),
                observed_at=moment,
                command=command,
            )
            .on_conflict_do_nothing()
        )


@dataclass(frozen=True, slots=True)
class PoolUse:
    """One pool's day: booked against its cap."""

    pool: YtQuotaPool
    spent: int
    cap: int


@dataclass(frozen=True, slots=True)
class MethodUse:
    """What one command spent on one method in a day.

    ``unknown`` counts requests whose outcome was never learned — a
    process killed between booking and answer — so a reader can tell a
    quiet day from one that kept dying.
    """

    command: YtCommand
    method: str
    requests: int
    units: int
    unknown: int


@dataclass(frozen=True, slots=True)
class QuotaReport:
    """One quota day, as the operator asks about it."""

    day: date
    reset: datetime
    pools: Sequence[PoolUse]
    # Each bucket YouTube declared over today, with who heard it first.
    exhausted: Mapping[YtQuotaBucket, YtQuotaExhausted]
    methods: Sequence[MethodUse]


async def quota_report(
    session: AsyncSession, *, now: datetime | None = None
) -> QuotaReport:
    """The current quota day: per pool, per command and method."""
    moment = now or datetime.now(UTC)
    day = quota_day(moment)

    booked = await session.execute(
        select(YtQuotaDay.pool, YtQuotaDay.spent).where(YtQuotaDay.day == day)
    )
    spent = {pool: units for pool, units in booked.tuples()}
    pools = [
        PoolUse(pool=pool, spent=spent.get(pool, 0), cap=pool_cap(pool))
        for pool in YtQuotaPool
    ]

    unknown = func.sum(case((YtRequest.outcome.is_(None), 1), else_=0))
    rows = await session.execute(
        select(
            YtRequest.command,
            YtRequest.method,
            func.count(),
            func.sum(YtRequest.units),
            unknown,
        )
        .where(YtRequest.day == day)
        .group_by(YtRequest.command, YtRequest.method)
        .order_by(YtRequest.command, YtRequest.method)
    )
    methods = [
        MethodUse(
            command=command,
            method=method,
            requests=requests,
            units=units,
            unknown=lost,
        )
        for command, method, requests, units, lost in rows.tuples()
    ]

    exhausted = await session.scalars(
        select(YtQuotaExhausted).where(YtQuotaExhausted.day == day)
    )
    return QuotaReport(
        day=day,
        reset=next_reset(moment),
        pools=pools,
        exhausted={row.bucket: row for row in exhausted},
        methods=methods,
    )
