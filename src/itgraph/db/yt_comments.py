"""Which videos' comments are due, and what a read stored.

The YouTube counterpart of ``db/tg_comments.py``: the state row is
``YtCommentRead``, the raw rows are ``YtRawCommentThread``, and a read
replaces what was stored rather than accumulating. The count a video is
due on is its newest reading's comment count — the number the poll loop
keeps current — or the payload's, where no reading is held yet.

Nothing here asks YouTube; the request lives in ``yt/comments.py`` and
the step that drives it in ``yt/refresh.py``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import (
    BigInteger,
    ColumnElement,
    DateTime,
    and_,
    case,
    cast,
    delete,
    func,
    or_,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from itgraph.config import settings
from itgraph.db.models import (
    ChannelStatus,
    YtChannel,
    YtCommentRead,
    YtRawChannel,
    YtRawCommentThread,
    YtRawVideo,
    YtRawVideoStat,
)
from itgraph.derive.comments import top_count

__all__ = [
    "DueVideo",
    "ReplyLine",
    "ThreadLine",
    "VideoTop",
    "due_videos",
    "load_video_comments",
    "newest_video_reading",
    "record_video_read",
    "store_threads",
]


@dataclass(frozen=True, slots=True)
class DueVideo:
    """One video whose comments have fallen due, newest first."""

    video_id: str
    published_at: datetime
    comments: int


async def due_videos(
    session: AsyncSession, *, now: datetime, limit: int
) -> Sequence[DueVideo]:
    """Videos whose comments have fallen due, the newest first.

    Newest first, like Telegram's: a run that stops at its ceiling has
    covered the recent past. Past the tracking horizon nothing is due
    until the comments backfill is switched on — the same switch as
    Telegram's — and then every stored video of a seed is, whatever its
    age: the walk's own switch keeps uploads fresh, and is not this one.
    """
    published_at = (
        YtRawVideo.payload["snippet"]["publishedAt"]
        .astext.cast(DateTime(timezone=True))
        .label("published_at")
    )
    payload_count = cast(
        YtRawVideo.payload["statistics"]["commentCount"].astext, BigInteger
    )
    newest = (
        select(YtRawVideoStat.comments)
        .where(YtRawVideoStat.video_id == YtRawVideo.video_id)
        .order_by(YtRawVideoStat.observed_at.desc())
        .limit(1)
        .correlate(YtRawVideo)
        .scalar_subquery()
    )
    comments = func.coalesce(newest, payload_count, 0)

    first_age = timedelta(days=settings.youtube_comments_first_age_days)
    second_age = timedelta(days=settings.youtube_comments_second_age_days)

    statement = (
        select(
            YtRawVideo.video_id,
            published_at,
            comments,
        )
        .join(YtChannel, YtChannel.channel_id == YtRawVideo.channel_id)
        .outerjoin(
            YtCommentRead, YtCommentRead.video_id == YtRawVideo.video_id
        )
        .where(YtChannel.status == ChannelStatus.SEED)
        .where(published_at.is_not(None))
        .where(
            true()
            if settings.comments_backfill_enabled
            else published_at
            >= now - timedelta(days=settings.youtube_watch_horizon_days)
        )
        .where(comments > 0)
        .where(
            or_(
                and_(
                    YtCommentRead.first_read_at.is_(None),
                    published_at <= now - first_age,
                ),
                and_(
                    YtCommentRead.first_read_at.is_not(None),
                    YtCommentRead.second_read_at.is_(None),
                    published_at <= now - second_age,
                ),
            )
        )
        .order_by(published_at.desc())
        .limit(limit)
    )
    return [
        DueVideo(
            video_id=row.video_id,
            published_at=row.published_at,
            comments=int(row[2] or 0),
        )
        for row in (await session.execute(statement)).all()
    ]


async def store_threads(
    session: AsyncSession,
    *,
    video_id: str,
    threads: Sequence[dict[str, Any]],
    read_at: datetime,
) -> int:
    """Replace a video's stored threads with what this read returned.

    YouTube's raw layer is refreshed, not frozen: one row per thread,
    its place in YouTube's order beside it, and a thread the page no
    longer carries is gone. Returns how many rows were stored.
    """
    await session.execute(
        delete(YtRawCommentThread).where(
            YtRawCommentThread.video_id == video_id
        )
    )
    rows = [
        {
            "video_id": video_id,
            "thread_id": thread["id"],
            "position": position,
            "read_at": read_at,
            "payload": thread,
        }
        for position, thread in enumerate(threads)
    ]
    if rows:
        await session.execute(
            insert(YtRawCommentThread).values(rows).on_conflict_do_nothing()
        )
    return len(rows)


async def record_video_read(
    session: AsyncSession,
    *,
    video_id: str,
    published_at: datetime,
    read_at: datetime,
    stored: int,
    total: int,
    urgent: bool = False,
) -> None:
    """Write one reading onto the video's row, in the read's transaction.

    A reading at or past the second age fills both stages at once, and a
    reading that stored nothing is recorded like any other — a video
    whose comments are off is not asked for twice at one age.

    An urgent reading writes ``urgent_*`` and preserves ``first_*`` /
    ``second_*`` as ``NULL`` before the first age so both scheduled reads
    still run; once an age has passed without a reading, it fills that
    elapsed stage too.
    """
    row = await session.get(YtCommentRead, video_id)
    if row is None:
        row = YtCommentRead(video_id=video_id)
        session.add(row)
    age = read_at - published_at
    first_come_round = age >= timedelta(
        days=settings.youtube_comments_first_age_days
    )
    late = age >= timedelta(days=settings.youtube_comments_second_age_days)
    if not urgent:
        if row.first_read_at is None:
            row.first_read_at = read_at
            row.first_stored = stored
            row.first_total = total
            if late:
                row.second_read_at = read_at
                row.second_stored = stored
                row.second_total = total
        else:
            row.second_read_at = read_at
            row.second_stored = stored
            row.second_total = total
    else:
        row.urgent_read_at = read_at
        row.urgent_stored = stored
        row.urgent_total = total
        if row.first_read_at is None and first_come_round:
            row.first_read_at = read_at
            row.first_stored = stored
            row.first_total = total
            if late:
                row.second_read_at = read_at
                row.second_stored = stored
                row.second_total = total
        elif late and row.second_read_at is None:
            row.second_read_at = read_at
            row.second_stored = stored
            row.second_total = total


@dataclass(frozen=True, slots=True)
class ReplyLine:
    """One reply as a reader sees it."""

    date: str | None
    likes: int
    text: str
    by_video_owner: bool


@dataclass(frozen=True, slots=True)
class ThreadLine:
    """One thread: its top comment, and the replies the page carried."""

    thread_id: str
    date: str | None
    likes: int
    text: str
    by_video_owner: bool
    replies: list[ReplyLine]


@dataclass(frozen=True, slots=True)
class VideoTop:
    """A video's newest reading, its threads in YouTube's order."""

    channel: str
    published_at: datetime | None
    total: int
    read_at: datetime | None
    threads: list[ThreadLine]


def _comment_line(
    snippet: dict[str, Any],
) -> tuple[str | None, int, str, bool]:
    date = snippet.get("publishedAt")
    likes = snippet.get("likeCount")
    text = snippet.get("textDisplay") or ""
    owner = bool(snippet.get("by_video_owner"))
    return date, int(likes or 0), str(text), owner


def newest_video_reading(
    *,
    urgent_at: InstrumentedAttribute[datetime | None],
    urgent_value: InstrumentedAttribute[int | None],
    first_at: InstrumentedAttribute[datetime | None],
    first_value: InstrumentedAttribute[int | None],
    second_at: InstrumentedAttribute[datetime | None],
    second_value: InstrumentedAttribute[int | None],
) -> tuple[ColumnElement[int | None], ColumnElement[datetime | None]]:
    """Value and timestamp of the newest non-null reading across urgent,
    first, and second reads on ``YtCommentRead``."""
    latest: ColumnElement[datetime | None] = func.greatest(
        second_at, first_at, urgent_at
    )
    value: ColumnElement[int | None] = case(
        (second_at.is_not(None) & (second_at == latest), second_value),
        (first_at.is_not(None) & (first_at == latest), first_value),
        (urgent_at.is_not(None) & (urgent_at == latest), urgent_value),
        else_=None,
    )
    return value, latest


async def load_video_comments(
    session: AsyncSession,
    *,
    video_id: str,
    limit: int | None = None,
) -> VideoTop | None:
    """A video's newest reading, its threads in YouTube's order.

    The count the worked-out top is a share of is the reading's own
    ``total`` — YouTube's thread count at that reading, which no other
    table holds. ``None`` where nothing has been read. No unit is booked
    and no key is touched: the database is the whole reach.
    """
    stored_col, read_at_col = newest_video_reading(
        urgent_at=YtCommentRead.urgent_read_at,
        urgent_value=YtCommentRead.urgent_stored,
        first_at=YtCommentRead.first_read_at,
        first_value=YtCommentRead.first_stored,
        second_at=YtCommentRead.second_read_at,
        second_value=YtCommentRead.second_stored,
    )
    total_col, _ = newest_video_reading(
        urgent_at=YtCommentRead.urgent_read_at,
        urgent_value=YtCommentRead.urgent_total,
        first_at=YtCommentRead.first_read_at,
        first_value=YtCommentRead.first_total,
        second_at=YtCommentRead.second_read_at,
        second_value=YtCommentRead.second_total,
    )
    row = (
        await session.execute(
            select(
                func.coalesce(
                    YtRawChannel.payload["snippet"]["title"].astext,
                    YtRawVideo.channel_id,
                ),
                YtRawVideo.payload["snippet"]["publishedAt"].astext,
                stored_col,
                total_col,
                read_at_col,
            )
            .select_from(YtRawVideo)
            .outerjoin(
                YtRawChannel,
                YtRawChannel.channel_id == YtRawVideo.channel_id,
            )
            .outerjoin(
                YtCommentRead, YtCommentRead.video_id == YtRawVideo.video_id
            )
            .where(YtRawVideo.video_id == video_id)
        )
    ).first()
    if row is None:
        return None
    newest_stored, total, read_at = row[2], row[3], row[4]
    if read_at is None or total is None:
        return VideoTop(
            channel=row[0],
            published_at=row[1],
            total=int(total or 0),
            read_at=None,
            threads=[],
        )
    if not newest_stored:
        return VideoTop(
            channel=row[0],
            published_at=row[1],
            total=int(total),
            read_at=read_at,
            threads=[],
        )

    stored = (
        (
            await session.execute(
                select(YtRawCommentThread)
                .where(YtRawCommentThread.video_id == video_id)
                .order_by(YtRawCommentThread.position)
            )
        )
        .scalars()
        .all()
    )
    count = top_count(total)
    if limit is not None:
        count = min(count, limit)
    lines: list[ThreadLine] = []
    for thread_row in stored[:count]:
        thread = thread_row.payload
        snippet = thread.get("snippet") or {}
        top = (snippet.get("topLevelComment") or {}).get("snippet") or {}
        date, likes, text, owner = _comment_line(top)
        replies = []
        for reply in (thread.get("replies") or {}).get("comments") or []:
            reply_snippet = reply.get("snippet") or {}
            r_date, r_likes, r_text, r_owner = _comment_line(reply_snippet)
            replies.append(
                ReplyLine(
                    date=r_date,
                    likes=r_likes,
                    text=r_text,
                    by_video_owner=r_owner,
                )
            )
        lines.append(
            ThreadLine(
                thread_id=thread_row.thread_id,
                date=date,
                likes=likes,
                text=text,
                by_video_owner=owner,
                replies=replies,
            )
        )
    return VideoTop(
        channel=row[0],
        published_at=row[1],
        total=int(total),
        read_at=read_at,
        threads=lines,
    )
