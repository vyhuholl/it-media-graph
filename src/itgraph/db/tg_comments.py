"""The comments schedule: which posts are due, and what a read recorded.

Timing only, like ``db/tg_poll.py`` beside which it sits. The posts enter the
schedule where the poll loop learns they have comments — a reading with a
comment count above zero upserts a row — and an idle turn reads this one
indexed table rather than the raw layer. A read records itself on the same
row in the same transaction as the comments it stored, so a post is never
asked for twice at one age and a read that stored nothing is still
recorded.

Nothing here decodes a payload: the count and the publication time arrive
from the caller, who has just read them. The one payload expression the
backfill's seeding page needs lives at the bottom of this module, in one
place.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import (
    DateTime,
    Integer,
    Text,
    and_,
    cast,
    exists,
    func,
    or_,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.config import settings
from itgraph.db.models import (
    Channel,
    CommentThread,
    RawComment,
    RawMessage,
    UnreadableChat,
)
from itgraph.derive.comments import reaction_total, telegram_order, top_count

__all__ = [
    "CommentLine",
    "DuePost",
    "PostTop",
    "SeedPost",
    "backfill_reads_today",
    "due_posts",
    "load_post_comments",
    "mark_unreadable",
    "note_readings",
    "record_attempt",
    "record_read",
    "seed_into_schedule",
    "seeding_page",
]


@dataclass(frozen=True, slots=True)
class CommentLine:
    """One comment as a reader sees it: date, reactions, text."""

    comment_id: int
    date: str | None
    reactions: int
    text: str


@dataclass(frozen=True, slots=True)
class PostTop:
    """A post's newest reading, with its top comments in order."""

    channel: str
    published_at: datetime | None
    total: int
    read_at: datetime | None
    comments: list[CommentLine]


@dataclass(frozen=True, slots=True)
class DuePost:
    """One post whose comments have fallen due, newest first."""

    channel_id: int
    username: str | None
    msg_id: int
    published_at: datetime
    newest_comments: int


@dataclass(frozen=True, slots=True)
class SeedPost:
    """One old post the backfill's seeding page found, newest first."""

    channel_id: int
    msg_id: int
    published_at: datetime
    comments: int


async def note_readings(
    session: AsyncSession,
    *,
    channel_id: int,
    readings: Mapping[int, tuple[datetime, int]],
) -> int:
    """Put every post a reading showed with comments into the schedule.

    A count at zero upserts nothing: a post that has never had comments
    has no row, and one that has keeps its row — the next read answers
    the question of whether anything is still there. The newest count
    wins, so a post whose thread grows is due with its grown count.

    Returns how many rows were new.
    """
    rows = [
        {
            "channel_id": channel_id,
            "msg_id": msg_id,
            "published_at": published_at,
            "newest_comments": comments,
        }
        for msg_id, (published_at, comments) in readings.items()
        if comments > 0
    ]
    if not rows:
        return 0
    statement = (
        insert(CommentThread)
        .values(rows)
        .on_conflict_do_update(
            index_elements=[CommentThread.channel_id, CommentThread.msg_id],
            set_={
                "published_at": insert(CommentThread).excluded.published_at,
                "newest_comments": insert(
                    CommentThread
                ).excluded.newest_comments,
            },
        )
        .returning(CommentThread.msg_id)
    )
    return len((await session.execute(statement)).all())


async def due_posts(
    session: AsyncSession, *, now: datetime, limit: int
) -> Sequence[DuePost]:
    """Posts whose comments have fallen due, the newest first.

    Newest first, always: it is also the backfill's order, so a backfill
    that runs out of patience has covered the recent past. A failed
    attempt holds the post for an hour, as a walk is held; a channel
    whose discussion chat refused is never asked again; and past the
    late horizon nothing is due unless the backfill is on.
    """
    first_age = timedelta(hours=settings.comments_first_age_hours)
    second_age = timedelta(days=settings.comments_second_age_days)
    horizon = timedelta(days=settings.watch_late_horizon_days)
    retry = timedelta(hours=1)

    unreadable = exists(
        select(UnreadableChat.channel_id).where(
            UnreadableChat.channel_id == CommentThread.channel_id
        )
    )
    statement = (
        select(
            CommentThread.channel_id,
            CommentThread.msg_id,
            CommentThread.published_at,
            CommentThread.newest_comments,
            Channel.username,
        )
        .select_from(CommentThread)
        .join(Channel, Channel.tg_id == CommentThread.channel_id)
        .where(Channel.status == "seed")
        .where(CommentThread.newest_comments > 0)
        .where(~unreadable)
        .where(
            true()
            if settings.comments_backfill_enabled
            else CommentThread.published_at >= now - horizon
        )
        .where(
            or_(
                CommentThread.last_attempt_at.is_(None),
                CommentThread.last_attempt_at <= now - retry,
            )
        )
        .where(
            or_(
                and_(
                    CommentThread.first_read_at.is_(None),
                    CommentThread.published_at <= now - first_age,
                ),
                and_(
                    CommentThread.first_read_at.is_not(None),
                    CommentThread.second_read_at.is_(None),
                    CommentThread.published_at <= now - second_age,
                ),
            )
        )
        .order_by(CommentThread.published_at.desc())
        .limit(limit)
    )
    return [
        DuePost(
            channel_id=row.channel_id,
            username=row.username,
            msg_id=row.msg_id,
            published_at=row.published_at,
            newest_comments=row.newest_comments,
        )
        for row in (await session.execute(statement)).all()
    ]


async def record_read(
    session: AsyncSession,
    *,
    channel_id: int,
    msg_id: int,
    published_at: datetime,
    read_at: datetime,
    stored: int,
) -> None:
    """Write one reading onto the schedule row, in the read's transaction.

    A reading at or past the second age fills both stages at once — the
    post the loop finds late is read once, and never asked for again —
    and a reading that stored nothing is recorded like any other, so an
    emptied thread is not asked for twice at one age.
    """
    thread = await session.get(
        CommentThread, {"channel_id": channel_id, "msg_id": msg_id}
    )
    if thread is None:  # pragma: no cover - the schedule row is written first
        return
    late = read_at - published_at >= timedelta(
        days=settings.comments_second_age_days
    )
    if thread.first_read_at is None:
        thread.first_read_at = read_at
        thread.first_stored = stored
        if late:
            thread.second_read_at = read_at
            thread.second_stored = stored
    else:
        thread.second_read_at = read_at
        thread.second_stored = stored
    thread.last_attempt_at = read_at


async def record_attempt(
    session: AsyncSession, *, channel_id: int, msg_id: int, at: datetime
) -> None:
    """Hold a post whose read failed otherwise than by refusal for an hour."""
    thread = await session.get(
        CommentThread, {"channel_id": channel_id, "msg_id": msg_id}
    )
    if thread is not None:
        thread.last_attempt_at = at


async def backfill_reads_today(
    session: AsyncSession, *, older_than: datetime, now: datetime
) -> int:
    """How many backfill readings were taken today on posts this old.

    The backfill's daily budget is spent by readings, not by turns: a
    long thread and a short one are one reading each, and the count is
    what the loop's ceiling in ``comments_backfill_daily_reads``
    names.
    """
    today = now.date()
    statement = (
        select(func.count())
        .select_from(CommentThread)
        .where(CommentThread.published_at < older_than)
        .where(
            or_(
                func.date(CommentThread.first_read_at) == today,
                func.date(CommentThread.second_read_at) == today,
            )
        )
    )
    return int((await session.execute(statement)).scalar_one())


async def mark_unreadable(
    session: AsyncSession, *, channel_id: int, reason: str, at: datetime
) -> bool:
    """Record a discussion chat that refused to be read.

    The first refusal wins: whatever answered first is what the table
    says. Returns whether this call wrote the row, so a caller counts
    refusals it recorded rather than ones already there.
    """
    statement = (
        insert(UnreadableChat)
        .values(channel_id=channel_id, reason=reason, refused_at=at)
        .on_conflict_do_nothing(index_elements=[UnreadableChat.channel_id])
        .returning(UnreadableChat.channel_id)
    )
    return bool((await session.execute(statement)).scalar_one_or_none())


async def seeding_page(
    session: AsyncSession, *, limit: int
) -> Sequence[SeedPost]:
    """Posts with comments that have no schedule row yet, newest first.

    One bounded page an idle turn, and only while the backfill is on:
    the scan it needs of the raw layer is paid in slices rather than all
    at once. Any age, not only past the horizon: a recent post of a busy
    channel can lie outside every poll window, and the backfill is the
    one turn that would ever reach it. A thread header whose count is
    not a number is not a count, and says nothing about the thread.
    """
    published_at = (
        RawMessage.payload["date"]
        .astext.cast(DateTime(timezone=True))
        .label("published_at")
    )
    count = cast(
        RawMessage.payload["replies"]["replies"].astext, Integer
    ).label("comments")
    statement = (
        select(
            RawMessage.channel_id,
            RawMessage.msg_id,
            published_at,
            count,
        )
        .select_from(RawMessage)
        .join(Channel, Channel.tg_id == RawMessage.channel_id)
        .where(Channel.status == "seed")
        .where(count > 0)
        .where(
            func.jsonb_typeof(RawMessage.payload["replies"]["replies"])
            == "number"
        )
        .where(
            ~exists(
                select(CommentThread.msg_id).where(
                    CommentThread.channel_id == RawMessage.channel_id,
                    CommentThread.msg_id == RawMessage.msg_id,
                )
            )
        )
        .order_by(published_at.desc())
        .limit(limit)
    )
    return [
        SeedPost(
            channel_id=row.channel_id,
            msg_id=row.msg_id,
            published_at=row.published_at,
            comments=row.comments,
        )
        for row in (await session.execute(statement)).all()
    ]


async def seed_into_schedule(
    session: AsyncSession, page: Sequence[SeedPost]
) -> int:
    """Put a seeding page into the schedule, leaving the read stages empty."""
    if not page:
        return 0
    statement = (
        insert(CommentThread)
        .values(
            [
                {
                    "channel_id": post.channel_id,
                    "msg_id": post.msg_id,
                    "published_at": post.published_at,
                    "newest_comments": post.comments,
                }
                for post in page
            ]
        )
        .on_conflict_do_nothing(
            index_elements=[CommentThread.channel_id, CommentThread.msg_id]
        )
        .returning(CommentThread.msg_id)
    )
    return len((await session.execute(statement)).all())


async def load_post_comments(
    session: AsyncSession,
    *,
    channel_id: int,
    msg_id: int,
    limit: int | None = None,
) -> PostTop | None:
    """A post's newest reading, its top comments in order.

    The whole rule at work: the newest reading's rows, ordered by the
    Telegram order, cut to the worked-out number or to ``limit``,
    whichever is shorter. ``None`` where nothing has been read — a clean
    state the caller says rather than an error. No request is made of
    Telegram, and no lease is taken: the database is the whole reach.
    """
    row = (
        await session.execute(
            select(
                Channel.tg_id,
                func.coalesce(
                    Channel.title, Channel.username, cast(Channel.tg_id, Text)
                ),
                CommentThread.published_at,
                CommentThread.newest_comments,
                func.greatest(
                    func.coalesce(
                        CommentThread.first_read_at,
                        CommentThread.second_read_at,
                    ),
                    func.coalesce(
                        CommentThread.second_read_at,
                        CommentThread.first_read_at,
                    ),
                ),
            )
            .select_from(CommentThread)
            .join(Channel, Channel.tg_id == CommentThread.channel_id)
            .where(
                CommentThread.channel_id == channel_id,
                CommentThread.msg_id == msg_id,
            )
        )
    ).first()
    if row is None:
        return None
    read_at = row[4]
    if read_at is None:
        return PostTop(
            channel=row[1],
            published_at=row[2],
            total=row[3],
            read_at=None,
            comments=[],
        )

    comments = (
        await session.execute(
            select(RawComment.comment_id, RawComment.payload).where(
                RawComment.channel_id == channel_id,
                RawComment.msg_id == msg_id,
                RawComment.read_at == read_at,
            )
        )
    ).all()
    payloads = {comment_id: payload for comment_id, payload in comments}
    top = telegram_order(payloads)
    count = top_count(row[3])
    if limit is not None:
        count = min(count, limit)
    lines = []
    for comment_id in top[:count]:
        payload = payloads[comment_id]
        text = payload.get("message")
        lines.append(
            CommentLine(
                comment_id=comment_id,
                date=payload.get("date"),
                reactions=reaction_total(payload),
                text=str(text) if text is not None else "",
            )
        )
    return PostTop(
        channel=row[1],
        published_at=row[2],
        total=row[3],
        read_at=read_at,
        comments=lines,
    )
