"""Which videos' subtitles are due, what a reading stored, and what a run recorded.

The YouTube counterpart of ``db/yt_comments.py``: the reading row is
``YtSubtitleRead``, a track a ``YtRawSubtitle`` — the English one of a
video, and its Russian one where the video is Russian — and a run a
``YtSubtitleRun``. A video's ages count from when a broadcast ended,
where it had one, and from its publication otherwise; a broadcast
without an end is never due.

Due videos are read in one order — those of the urgent queue first,
oldest first; then a shelved video after everything else; with the
backfill on, those the poll loop still tracks before any past its
horizon; in each group those that have never failed before any that has,
then longest first, then the newest — and one list serves the schedule,
the backfill and the queue: the backfill's switch only widens the age,
and the queue only brings a video forward. A video the pass has twice
failed to say which track is the video's own is shelved: due again only
at the second age from its last attempt.

The urgent queue is ``YtUrgentVideo``: a video put there by whoever
wants it read before its age — one just alerted about — is read while it
has no track, whatever its age, whether or not the backfill is on and
however it has failed. Such a reading, like one by ``--fetch``, is kept
in the urgent columns and spends no age: the scheduled reading still runs
when its age comes, and catches a track upgraded late. Unless YouTube
will not serve the video, which no later reading mend.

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
    delete,
    exists,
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
    YtUrgentVideo,
)
from itgraph.db.yt_videos import YtVideoLookupError

__all__ = [
    "REFERENCE",
    "SECONDS",
    "DueVideo",
    "Reading",
    "StoredSubtitles",
    "asked_in_last_day",
    "better",
    "bytes_in_last_month",
    "dequeue_urgent",
    "due_videos",
    "enqueue_urgent",
    "inside_horizon",
    "load_subtitles",
    "newest_reading",
    "one_video",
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

# Whether a video is in the urgent queue: the outer join found it a row.
_QUEUED = YtUrgentVideo.video_id.is_not(None)

# Whether a video has a track stored, of either language.
_TRACKED = exists(
    select(YtRawSubtitle.video_id).where(
        YtRawSubtitle.video_id == YtRawVideo.video_id
    )
)

# Whether the queue is to read a video: it is queued, has no track yet,
# and the queue has not read it. A video queued with a track stored is
# left to its scheduled readings, and to the summaries pass.
_URGENT = and_(_QUEUED, YtSubtitleRead.urgent_read_at.is_(None), ~_TRACKED)

# A broadcast can be read once it has ended, and a video that had none
# from its publication.
_BROADCAST_ENDED = or_(_LIVE.is_(None), _ENDED.is_not(None))


@dataclass(frozen=True, slots=True)
class DueVideo:
    """One video whose subtitles have fallen due.

    ``reference`` is the moment its ages count from, and ``stage`` the
    reading that is due: 1 the first, 2 the second. ``channel_id`` is the
    video's channel and ``channel_language`` the reviewer's judgement of
    the language it speaks: what decides a track where nothing else does.
    ``urgent`` says the reading is out of turn — the video's from the
    queue, or one asked for by ``--fetch`` — and is kept in the urgent
    columns.
    """

    video_id: str
    reference: datetime
    stage: int
    channel_id: str
    channel_language: YtLang | None
    urgent: bool = False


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


def _selected() -> Any:
    """A stored video that can be read, as the due list reads it: its
    moments, its readings and whether the queue holds it."""
    return (
        select(
            YtRawVideo.video_id,
            REFERENCE,
            YtSubtitleRead.first_read_at.label("first_read_at"),
            YtSubtitleRead.failures,
            YtRawVideo.channel_id,
            YtChannel.lang,
            _URGENT.label("urgent"),
        )
        .outerjoin(YtChannel, YtChannel.channel_id == YtRawVideo.channel_id)
        .outerjoin(
            YtSubtitleRead, YtSubtitleRead.video_id == YtRawVideo.video_id
        )
        .outerjoin(
            YtUrgentVideo, YtUrgentVideo.video_id == YtRawVideo.video_id
        )
        .where(REFERENCE.is_not(None), _BROADCAST_ENDED)
    )


def _due(now: datetime) -> Any:
    """What is due: a video of the urgent queue that the queue has not
    read, with no track stored; or one whose scheduled reading has come
    round — past its first age and never read, or past its second and
    read once — and that is not waiting out a shelving. The queue's
    bypass the ages, the horizon and the shelving.

    A video YouTube would not serve is asked for no more, wherever it
    refused it: a first reading's refusal and an urgent one are both
    final.
    """
    first = YtSubtitleRead.first_read_at
    scheduled = and_(
        or_(
            and_(
                first.is_(None),
                REFERENCE
                <= now
                - timedelta(hours=settings.youtube_subtitles_first_age_hours),
                # An urgent reading that found the video unplayable is
                # as final as a first reading's.
                YtSubtitleRead.urgent_outcome.is_distinct_from(
                    YtSubtitleReading.UNREADABLE
                ),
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
    )
    if not settings.youtube_subtitles_backfill_enabled:
        scheduled = and_(scheduled, inside_horizon(now))
    return _selected().where(
        YtChannel.status == ChannelStatus.SEED, or_(_URGENT, scheduled)
    )


async def due_videos(
    session: AsyncSession, *, now: datetime, limit: int
) -> tuple[int, Sequence[DueVideo]]:
    """How many videos are due, and the first ``limit`` of them.

    Those of the urgent queue come first, oldest first. Then a shelved
    video comes after everything else due. With the backfill on, those the
    poll loop still tracks come before any past its horizon, whatever
    their lengths: a new video is read at its first age while the backfill
    runs. In each group, those that have never failed come before any that
    has, the longest first, and among one length the newest.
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
                # The queue's, oldest queued first; then everything else
                # as it was. A video the queue is not to read has no
                # moment here, whatever else is queued.
                case((_URGENT, 0), else_=1).asc(),
                case((_URGENT, YtUrgentVideo.queued_at)).asc().nulls_last(),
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
            urgent=row.urgent,
        )
        for row in rows
    ]


async def one_video(session: AsyncSession, *, video_id: str) -> DueVideo:
    """One stored video as the due list hands it to the pass, whatever its
    age and its channel's status: for a reading out of turn by ``--fetch``,
    which is an urgent one.

    Raises ``YtVideoLookupError`` where no such video is stored, and where
    its broadcast has not ended: there is nothing to read of it until it
    does.
    """
    row = (
        await session.execute(
            _selected().where(YtRawVideo.video_id == video_id)
        )
    ).first()
    if row is None:
        if await session.get(YtRawVideo, video_id) is None:
            raise YtVideoLookupError(f"no video {video_id} is stored")
        raise YtVideoLookupError(
            f"{video_id}: its broadcast has not ended; there is nothing to "
            "read of it until it does"
        )
    return DueVideo(
        video_id=row.video_id,
        reference=row.reference,
        stage=1,
        channel_id=row.channel_id,
        channel_language=row.lang,
        urgent=True,
    )


async def enqueue_urgent(
    session: AsyncSession, *, video_id: str, at: datetime
) -> bool:
    """Queue a stored video to be read out of turn.

    False where it was queued already: one entry a video, under the
    moment it was first queued, which is the order the passes take them
    in. Raises ``YtVideoLookupError`` where no such video is stored, and
    nothing is queued.
    """
    if await session.get(YtRawVideo, video_id) is None:
        raise YtVideoLookupError(f"no video {video_id} is stored")
    queued = await session.scalar(
        insert(YtUrgentVideo)
        .values(video_id=video_id, queued_at=at)
        .on_conflict_do_nothing(index_elements=[YtUrgentVideo.video_id])
        .returning(YtUrgentVideo.video_id)
    )
    return queued is not None


async def dequeue_urgent(session: AsyncSession, *, video_id: str) -> bool:
    """Take a video out of the urgent queue. False where it was not in it."""
    gone = await session.scalar(
        delete(YtUrgentVideo)
        .where(YtUrgentVideo.video_id == video_id)
        .returning(YtUrgentVideo.video_id)
    )
    return gone is not None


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

    An urgent reading is kept as that, and spends no age: the video's
    scheduled readings still come. It fills a scheduled one only where
    that age has come round already and nothing has filled it, so that the
    next run does not ask for the same video again at once.
    """
    row = await _row(session, video.video_id)
    late = _late(video.reference, at)
    if not video.urgent:
        if video.stage == 1:
            row.first_read_at = at
            row.first_outcome = outcome
            if late:
                row.second_read_at = at
                row.second_outcome = outcome
        else:
            row.second_read_at = at
            row.second_outcome = outcome
    else:
        row.urgent_read_at = at
        row.urgent_outcome = outcome
        first_come_round = video.reference <= at - timedelta(
            hours=settings.youtube_subtitles_first_age_hours
        )
        if row.first_read_at is None and first_come_round:
            row.first_read_at = at
            row.first_outcome = outcome
            if late:
                row.second_read_at = at
                row.second_outcome = outcome
        elif late and row.second_read_at is None:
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
    no later run may ask for it; a track already stored stays. A queued
    video leaves the queue: nothing is left for a pass to do for it.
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
    await dequeue_urgent(session, video_id=video_id)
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


@dataclass(frozen=True, slots=True)
class Reading:
    """One reading of a video's subtitles, as a person reads what became
    of a video that has no track stored."""

    outcome: YtSubtitleReading
    at: datetime
    reason: str | None


async def newest_reading(
    session: AsyncSession, *, video_id: str
) -> Reading | None:
    """The reading that says what became of a video that has no track
    stored: the newest of its urgent, first and second readings — save
    that one which found the video unplayable is shown over any newer,
    since no later reading mends that. ``None`` where nothing has been
    read or no such video is stored.
    """
    row = await session.get(YtSubtitleRead, video_id)
    if row is None:
        return None
    readings = [
        Reading(
            outcome,
            at,
            row.reason if outcome is YtSubtitleReading.UNREADABLE else None,
        )
        for at, outcome in (
            (row.urgent_read_at, row.urgent_outcome),
            (row.first_read_at, row.first_outcome),
            (row.second_read_at, row.second_outcome),
        )
        if at is not None and outcome is not None
    ]
    if not readings:
        return None
    return max(
        readings,
        key=lambda reading: (
            reading.outcome is YtSubtitleReading.UNREADABLE,
            reading.at,
        ),
    )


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
