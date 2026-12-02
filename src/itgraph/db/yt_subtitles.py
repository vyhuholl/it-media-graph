"""Which videos' subtitles are due, what a reading stored, and what a run recorded.

The YouTube counterpart of ``db/yt_comments.py``: the reading row is
``YtSubtitleRead``, the track ``YtRawSubtitle``, a run ``YtSubtitleRun``.
A video's ages count from when a broadcast ended, where it had one, and
from its publication otherwise; a broadcast without an end is never due.

Due videos are read in one order — with the backfill on, those the poll
loop still tracks before any past its horizon; in each group those that
have never failed before any that has, then longest first, then the
newest — and one list serves the schedule and the backfill: the
backfill's switch only widens the age.

Nothing here asks YouTube. The engine lives in ``yt/subtitles.py`` and
the pass that drives it in ``yt/subtitles_pass.py``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    and_,
    case,
    cast,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.config import settings
from itgraph.db.models import (
    ChannelStatus,
    YtChannel,
    YtLang,
    YtRawSubtitle,
    YtRawVideo,
    YtSubtitleKind,
    YtSubtitleRead,
    YtSubtitleReading,
    YtSubtitleRun,
    YtSubtitleRunOutcome,
)

__all__ = [
    "DueVideo",
    "StoredSubtitles",
    "asked_in_last_day",
    "bytes_in_last_month",
    "due_videos",
    "load_subtitles",
    "open_halt",
    "record_failure",
    "record_reading",
    "record_run",
    "resume",
    "skip",
    "store_track",
    "stored_kind",
]

# A video's moments and length, read from its payload. The moment its ages
# count from is when its broadcast ended, where it had one; the length is
# its ISO 8601 duration, each part the count before its letter.
_PUBLISHED = YtRawVideo.payload["snippet"]["publishedAt"].astext.cast(
    DateTime(timezone=True)
)
_ENDED = YtRawVideo.payload["liveStreamingDetails"][
    "actualEndTime"
].astext.cast(DateTime(timezone=True))
_REFERENCE = func.coalesce(_ENDED, _PUBLISHED).label("reference")
_LIVE = YtRawVideo.payload["liveStreamingDetails"].astext
_DURATION = YtRawVideo.payload["contentDetails"]["duration"].astext


def _units(letter: str) -> Any:
    """The count before ``letter`` in a duration, 0 where there is none."""
    return func.coalesce(
        cast(func.substring(_DURATION, rf"(\d+){letter}"), BigInteger), 0
    )


_SECONDS = _units("H") * 3600 + _units("M") * 60 + _units("S")

# Whether a video has ever failed for a reason that is not YouTube's answer.
_FAILED = func.coalesce(YtSubtitleRead.failures, 0) > 0


@dataclass(frozen=True, slots=True)
class DueVideo:
    """One video whose subtitles have fallen due.

    ``reference`` is the moment its ages count from, and ``stage`` the
    reading that is due: 1 the first, 2 the second. ``channel_id`` is the
    video's channel and ``channel_language`` the reviewer's judgement of
    the language it speaks: what decides a track where nothing else does.
    """

    video_id: str
    reference: datetime
    stage: int
    channel_id: str
    channel_language: YtLang | None


@dataclass(frozen=True, slots=True)
class StoredSubtitles:
    """A video's stored track, as it was read."""

    video_id: str
    language: str
    kind: YtSubtitleKind
    fetched_at: datetime
    lines: list[dict[str, Any]]


def _second_age(moment: datetime) -> datetime:
    return moment - timedelta(days=settings.youtube_subtitles_second_age_days)


def _late(reference: datetime, at: datetime) -> bool:
    """Whether a reading at ``at`` is at or past the video's second age."""
    return reference <= _second_age(at)


def _inside_horizon(now: datetime) -> Any:
    """Whether a video is young enough for the poll loop still to track it."""
    return _REFERENCE >= now - timedelta(
        days=settings.youtube_watch_horizon_days
    )


def _due(now: datetime) -> Any:
    first = YtSubtitleRead.first_read_at
    conditions = [
        YtChannel.status == ChannelStatus.SEED,
        _REFERENCE.is_not(None),
        # A broadcast is due once it has ended, and not before.
        or_(_LIVE.is_(None), _ENDED.is_not(None)),
        or_(
            and_(
                first.is_(None),
                _REFERENCE
                <= now
                - timedelta(hours=settings.youtube_subtitles_first_age_hours),
            ),
            and_(
                first.is_not(None),
                YtSubtitleRead.first_outcome != YtSubtitleReading.UNREADABLE,
                YtSubtitleRead.second_read_at.is_(None),
                _REFERENCE <= _second_age(now),
            ),
        ),
    ]
    if not settings.youtube_subtitles_backfill_enabled:
        conditions.append(_inside_horizon(now))
    return (
        select(
            YtRawVideo.video_id,
            _REFERENCE,
            first.label("first_read_at"),
            YtSubtitleRead.failures,
            YtRawVideo.channel_id,
            YtChannel.lang,
        )
        .join(YtChannel, YtChannel.channel_id == YtRawVideo.channel_id)
        .outerjoin(
            YtSubtitleRead, YtSubtitleRead.video_id == YtRawVideo.video_id
        )
        .where(*conditions)
    )


async def due_videos(
    session: AsyncSession, *, now: datetime, limit: int
) -> tuple[int, Sequence[DueVideo]]:
    """How many videos are due, and the first ``limit`` of them.

    With the backfill on, those the poll loop still tracks come before
    any past its horizon, whatever their lengths: a new video is read at
    its first age while the backfill runs. In each group, those that have
    never failed come before any that has, the longest first, and among
    one length the newest.
    """
    statement = _due(now)
    total = (
        await session.scalar(
            select(func.count()).select_from(statement.subquery())
        )
        or 0
    )
    backfill_first = (
        [case((_inside_horizon(now), 0), else_=1).asc()]
        if settings.youtube_subtitles_backfill_enabled
        else []
    )
    rows = (
        await session.execute(
            statement.order_by(
                *backfill_first,
                # Those that have never failed, before any that has: a
                # row with no failure and no row at all are both "never".
                case((_FAILED, 1), else_=0).asc(),
                _SECONDS.desc(),
                _REFERENCE.desc(),
            ).limit(max(limit, 0))
        )
    ).all()
    return total, [
        DueVideo(
            video_id=row.video_id,
            reference=row.reference,
            stage=1 if row.first_read_at is None else 2,
            channel_id=row.channel_id,
            channel_language=row.lang,
        )
        for row in rows
    ]


async def asked_in_last_day(session: AsyncSession, *, now: datetime) -> int:
    """Videos YouTube was asked for in the last 24 hours, whatever came of it."""
    since = now - timedelta(hours=24)
    return int(
        await session.scalar(
            select(func.count())
            .select_from(YtSubtitleRead)
            .where(YtSubtitleRead.last_attempt_at >= since)
        )
        or 0
    )


async def bytes_in_last_month(session: AsyncSession, *, now: datetime) -> int:
    """The bytes the runs of the last 30 days transferred."""
    since = now - timedelta(days=30)
    return int(
        await session.scalar(
            select(func.coalesce(func.sum(YtSubtitleRun.bytes), 0)).where(
                YtSubtitleRun.started_at >= since
            )
        )
        or 0
    )


async def _row(session: AsyncSession, video_id: str) -> YtSubtitleRead:
    row = await session.get(YtSubtitleRead, video_id)
    if row is None:
        row = YtSubtitleRead(video_id=video_id, failures=0)
        session.add(row)
    return row


async def record_reading(
    session: AsyncSession,
    *,
    video: DueVideo,
    outcome: YtSubtitleReading,
    at: datetime,
    reason: str | None = None,
) -> None:
    """Write one reading onto the video's row, in the read's transaction.

    A reading at or past the second age fills both stages at once, and
    one that stores nothing is recorded like any other — a video with no
    track is not asked for twice at one age.
    """
    row = await _row(session, video.video_id)
    late = _late(video.reference, at)
    if video.stage == 1:
        row.first_read_at = at
        row.first_outcome = outcome
        if late:
            row.second_read_at = at
            row.second_outcome = outcome
    else:
        row.second_read_at = at
        row.second_outcome = outcome
    row.last_attempt_at = at
    if outcome is YtSubtitleReading.UNREADABLE:
        row.reason = reason


async def record_failure(
    session: AsyncSession, *, video_id: str, at: datetime
) -> None:
    """Count a failure that is not YouTube's answer against the video.

    Nothing is marked: a video that has failed is only read after those
    that have not.
    """
    await session.execute(
        insert(YtSubtitleRead)
        .values(video_id=video_id, failures=1, last_attempt_at=at)
        .on_conflict_do_update(
            index_elements=[YtSubtitleRead.video_id],
            set_={
                "failures": YtSubtitleRead.failures + 1,
                "last_attempt_at": at,
            },
        )
    )


async def stored_kind(
    session: AsyncSession, video_id: str
) -> YtSubtitleKind | None:
    """How the video's stored track came to be, or ``None`` where none is."""
    kind = await session.scalar(
        select(YtRawSubtitle.kind).where(YtRawSubtitle.video_id == video_id)
    )
    return None if kind is None else YtSubtitleKind(kind)


async def store_track(
    session: AsyncSession,
    *,
    video_id: str,
    language: str,
    kind: YtSubtitleKind,
    lines: Sequence[dict[str, Any]],
    at: datetime,
) -> None:
    """Write the track onto the video's row, replacing what was there."""
    await session.execute(
        insert(YtRawSubtitle)
        .values(
            video_id=video_id,
            language=language,
            kind=kind,
            lines=list(lines),
            fetched_at=at,
        )
        .on_conflict_do_update(
            index_elements=[YtRawSubtitle.video_id],
            set_={
                "language": language,
                "kind": kind,
                "lines": list(lines),
                "fetched_at": at,
            },
        )
    )


async def skip(
    session: AsyncSession, *, video_id: str, at: datetime, reason: str
) -> bool:
    """Record a video as unplayable by hand.

    False where there is no such video. Both readings are filled, since
    no later run may ask for it; a track already stored stays.
    """
    row = await session.get(YtSubtitleRead, video_id)
    if row is None:
        if await session.get(YtRawVideo, video_id) is None:
            return False
        row = YtSubtitleRead(video_id=video_id, failures=0)
        session.add(row)
    if row.first_read_at is None:
        row.first_read_at = at
        row.first_outcome = YtSubtitleReading.UNREADABLE
    row.second_read_at = at
    row.second_outcome = YtSubtitleReading.UNREADABLE
    row.reason = reason
    return True


async def record_run(
    session: AsyncSession,
    *,
    started_at: datetime,
    finished_at: datetime,
    outcome: YtSubtitleRunOutcome,
    videos_due: int,
    videos_read: int,
    found: int,
    none: int,
    unreadable: int,
    requests: int,
    bytes: int,
    error: str | None,
) -> None:
    session.add(
        YtSubtitleRun(
            started_at=started_at,
            finished_at=finished_at,
            outcome=outcome,
            videos_due=videos_due,
            videos_read=videos_read,
            found=found,
            none=none,
            unreadable=unreadable,
            requests=requests,
            bytes=bytes,
            error=error,
        )
    )


async def open_halt(session: AsyncSession) -> YtSubtitleRun | None:
    """The run that ended on a bot check and that nobody has resumed.

    While there is one, no run makes a request.
    """
    found = await session.scalars(
        select(YtSubtitleRun)
        .where(
            YtSubtitleRun.outcome == YtSubtitleRunOutcome.HALTED,
            YtSubtitleRun.resumed_at.is_(None),
        )
        .order_by(YtSubtitleRun.finished_at.desc())
        .limit(1)
    )
    return found.first()


def _open() -> Any:
    return (
        YtSubtitleRun.outcome == YtSubtitleRunOutcome.HALTED,
        YtSubtitleRun.resumed_at.is_(None),
    )


async def resume(session: AsyncSession, *, at: datetime) -> int:
    """Mark every halted run resumed. Returns how many were open."""
    open_ = _open()
    count = int(
        await session.scalar(
            select(func.count()).select_from(YtSubtitleRun).where(*open_)
        )
        or 0
    )
    await session.execute(
        update(YtSubtitleRun).where(*open_).values(resumed_at=at)
    )
    return count


async def load_subtitles(
    session: AsyncSession, *, video_id: str
) -> StoredSubtitles | None:
    """A video's stored track, or ``None`` where none is."""
    row = (
        await session.execute(
            select(
                YtRawSubtitle.video_id,
                YtRawSubtitle.language,
                YtRawSubtitle.kind,
                YtRawSubtitle.fetched_at,
                YtRawSubtitle.lines,
            ).where(YtRawSubtitle.video_id == video_id)
        )
    ).first()
    if row is None:
        return None
    return StoredSubtitles(
        video_id=row.video_id,
        language=row.language,
        kind=row.kind,
        fetched_at=row.fetched_at,
        lines=list(row.lines or []),
    )
