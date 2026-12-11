"""Which videos' subtitles are due, what a reading stored, and what a run recorded.

The YouTube counterpart of ``db/yt_comments.py``: the reading row is
``YtSubtitleRead``, a track a ``YtRawSubtitle`` — the English one of a
video, and its Russian one where the video is Russian — and a run a
``YtSubtitleRun``. A video's ages count from when a broadcast ended,
where it had one, and from its publication otherwise; a broadcast
without an end is never due.

Due videos are read in one order — a shelved video after everything
else; with the backfill on, those the poll loop still tracks before any
past its horizon; in each group those that have never failed before any
that has, then longest first, then the newest — and one list serves the
schedule and the backfill: the backfill's switch only widens the age. A
video the pass has twice failed to say which track is the video's own is
shelved: due again only at the second age from its last attempt.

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
    YtRawChannelLink,
    YtRawSubtitle,
    YtRawVideo,
    YtSubtitleKind,
    YtSubtitleLang,
    YtSubtitleRead,
    YtSubtitleReading,
    YtSubtitleRun,
    YtSubtitleRunOutcome,
)

__all__ = [
    "REFERENCE",
    "SECONDS",
    "DueVideo",
    "StoredSubtitles",
    "asked_in_last_day",
    "better",
    "bytes_in_last_month",
    "due_videos",
    "inside_horizon",
    "load_subtitles",
    "open_halt",
    "record_failure",
    "record_reading",
    "record_run",
    "resume",
    "skip",
    "store_track",
    "stored_kinds",
]

# The kinds in the order a reading prefers them: written by hand over any
# other, the original's generated over an English dub's captions.
PREFERRED = (
    YtSubtitleKind.MANUAL,
    YtSubtitleKind.ASR,
    YtSubtitleKind.DUB,
)


def better(kind: YtSubtitleKind, than: YtSubtitleKind) -> bool:
    """Whether ``kind`` is the better track.

    A stored track is replaced only by a better one, and a reading asks
    for one only where the video lacks the track or is offered a better
    one than is stored.
    """
    return PREFERRED.index(kind) < PREFERRED.index(than)


# A video's moments and length, read from its payload. The moment its ages
# count from is when its broadcast ended, where it had one; the length is
# its ISO 8601 duration, each part the count before its letter.
_PUBLISHED = YtRawVideo.payload["snippet"]["publishedAt"].astext.cast(
    DateTime(timezone=True)
)
_ENDED = YtRawVideo.payload["liveStreamingDetails"][
    "actualEndTime"
].astext.cast(DateTime(timezone=True))
REFERENCE = func.coalesce(_ENDED, _PUBLISHED).label("reference")
_LIVE = YtRawVideo.payload["liveStreamingDetails"].astext
_DURATION = YtRawVideo.payload["contentDetails"]["duration"].astext


def _units(letter: str) -> Any:
    """The count before ``letter`` in a duration, 0 where there is none."""
    return func.coalesce(
        cast(func.substring(_DURATION, rf"(\d+){letter}"), BigInteger), 0
    )


SECONDS = _units("H") * 3600 + _units("M") * 60 + _units("S")

# Whether a video has ever failed for a reason that is not YouTube's answer.
_FAILED = func.coalesce(YtSubtitleRead.failures, 0) > 0

# Verdict failures that shelve a video. The operator's decision, a number
# like the channels that halt the pass, and not a setting.
SHELVED_AT = 2

# Whether a video is shelved: the pass has failed to say which of its
# tracks is the video's own as many times as this.
_SHELVED = func.coalesce(YtSubtitleRead.verdict_failures, 0) >= SHELVED_AT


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
    lang: YtSubtitleLang
    language: str
    kind: YtSubtitleKind
    fetched_at: datetime
    lines: list[dict[str, Any]]


def _second_age(moment: datetime) -> datetime:
    return moment - timedelta(days=settings.youtube_subtitles_second_age_days)


def _late(reference: datetime, at: datetime) -> bool:
    """Whether a reading at ``at`` is at or past the video's second age."""
    return reference <= _second_age(at)


def inside_horizon(now: datetime) -> Any:
    """Whether a video is young enough for the poll loop still to track it."""
    return REFERENCE >= now - timedelta(
        days=settings.youtube_watch_horizon_days
    )


def _due(now: datetime) -> Any:
    first = YtSubtitleRead.first_read_at
    conditions = [
        YtChannel.status == ChannelStatus.SEED,
        REFERENCE.is_not(None),
        # A broadcast is due once it has ended, and not before.
        or_(_LIVE.is_(None), _ENDED.is_not(None)),
        or_(
            and_(
                first.is_(None),
                REFERENCE
                <= now
                - timedelta(hours=settings.youtube_subtitles_first_age_hours),
            ),
            and_(
                first.is_not(None),
                YtSubtitleRead.first_outcome != YtSubtitleReading.UNREADABLE,
                YtSubtitleRead.second_read_at.is_(None),
                REFERENCE <= _second_age(now),
            ),
        ),
        # A shelved video waits the second age from its last attempt,
        # whatever came of it.
        or_(~_SHELVED, YtSubtitleRead.last_attempt_at <= _second_age(now)),
    ]
    if not settings.youtube_subtitles_backfill_enabled:
        conditions.append(inside_horizon(now))
    return (
        select(
            YtRawVideo.video_id,
            REFERENCE,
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

    A shelved video comes after everything else due. With the backfill
    on, those the poll loop still tracks come before any past its
    horizon, whatever their lengths: a new video is read at its first
    age while the backfill runs. In each group, those that have never
    failed come before any that has, the longest first, and among one
    length the newest.
    """
    statement = _due(now)
    total = (
        await session.scalar(
            select(func.count()).select_from(statement.subquery())
        )
        or 0
    )
    backfill_first = (
        [case((inside_horizon(now), 0), else_=1).asc()]
        if settings.youtube_subtitles_backfill_enabled
        else []
    )
    rows = (
        await session.execute(
            statement.order_by(
                case((_SHELVED, 1), else_=0).asc(),
                *backfill_first,
                # Those that have never failed, before any that has: a
                # row with no failure and no row at all are both "never".
                case((_FAILED, 1), else_=0).asc(),
                SECONDS.desc(),
                REFERENCE.desc(),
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
    """The bytes the exit transferred in the last 30 days: the runs of
    the pass, and the readings of channel links beside them — one budget
    for the exit, whichever of its two readers spent it."""
    since = now - timedelta(days=30)
    of_runs = await session.scalar(
        select(func.coalesce(func.sum(YtSubtitleRun.bytes), 0)).where(
            YtSubtitleRun.started_at >= since
        )
    )
    of_readings = await session.scalar(
        select(func.coalesce(func.sum(YtRawChannelLink.bytes), 0)).where(
            YtRawChannelLink.fetched_at >= since
        )
    )
    return int(of_runs or 0) + int(of_readings or 0)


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
    session: AsyncSession,
    *,
    video_id: str,
    at: datetime,
    verdict: bool = False,
) -> bool:
    """Count a failure that is not YouTube's answer against the video,
    and say whether the video is now shelved.

    Nothing is marked: a video that has failed is only read after those
    that have not. A ``verdict`` — the pass could not say which track is
    the video's own — is counted as one too, and from ``SHELVED_AT`` of
    those the video is shelved. Whether it is, is read off the row as it
    is written.
    """
    shelved = await session.scalar(
        insert(YtSubtitleRead)
        .values(
            video_id=video_id,
            failures=1,
            verdict_failures=int(verdict),
            last_attempt_at=at,
        )
        .on_conflict_do_update(
            index_elements=[YtSubtitleRead.video_id],
            set_={
                "failures": YtSubtitleRead.failures + 1,
                "verdict_failures": YtSubtitleRead.verdict_failures
                + int(verdict),
                "last_attempt_at": at,
            },
        )
        .returning(_SHELVED)
    )
    return bool(shelved)


async def stored_kinds(
    session: AsyncSession, video_id: str
) -> dict[YtSubtitleLang, YtSubtitleKind]:
    """What is stored of a video, by which track it is: the kind of each
    track it has, and nothing for the one it lacks."""
    rows = (
        await session.execute(
            select(YtRawSubtitle.lang, YtRawSubtitle.kind).where(
                YtRawSubtitle.video_id == video_id
            )
        )
    ).all()
    return {row.lang: row.kind for row in rows}


async def store_track(
    session: AsyncSession,
    *,
    video_id: str,
    lang: YtSubtitleLang,
    language: str,
    kind: YtSubtitleKind,
    lines: Sequence[dict[str, Any]],
    at: datetime,
) -> bool:
    """Write the track onto the video's row of that language, and say
    whether it was written: nothing keeps it out but a better track
    stored there, which stays as it was with its time."""
    stored = await session.get(YtRawSubtitle, (video_id, lang))
    if stored is not None and not better(kind, stored.kind):
        return False
    await session.execute(
        insert(YtRawSubtitle)
        .values(
            video_id=video_id,
            lang=lang,
            language=language,
            kind=kind,
            lines=list(lines),
            fetched_at=at,
        )
        .on_conflict_do_update(
            index_elements=[YtRawSubtitle.video_id, YtRawSubtitle.lang],
            set_={
                "language": language,
                "kind": kind,
                "lines": list(lines),
                "fetched_at": at,
            },
        )
    )
    return True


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
) -> Sequence[StoredSubtitles]:
    """A video's stored tracks, the English one first: none where none is."""
    rows = (
        await session.execute(
            select(
                YtRawSubtitle.video_id,
                YtRawSubtitle.lang,
                YtRawSubtitle.language,
                YtRawSubtitle.kind,
                YtRawSubtitle.fetched_at,
                YtRawSubtitle.lines,
            )
            .where(YtRawSubtitle.video_id == video_id)
            .order_by(
                case((YtRawSubtitle.lang == YtSubtitleLang.EN, 0), else_=1)
            )
        )
    ).all()
    return [
        StoredSubtitles(
            video_id=row.video_id,
            lang=row.lang,
            language=row.language,
            kind=row.kind,
            fetched_at=row.fetched_at,
            lines=list(row.lines or []),
        )
        for row in rows
    ]
