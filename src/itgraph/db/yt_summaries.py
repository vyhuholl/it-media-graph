"""Which videos' subtitles are to be summarized, what was written, and what a run recorded.

The summaries' counterpart of ``db/yt_subtitles.py``: the summary a
``YtVideoSummary`` — one a video, of its searchable track, and beside an
English one the same in Russian, written by the same request — the record
of a video's attempts a ``YtSummaryRead``, and a run a ``YtSummaryRun``. A
video's ages count as the subtitles pass counts them: from when a
broadcast ended, where it had one, and from its publication otherwise.

Due is a seed channel's video whose searchable track — its English one
where one is stored, otherwise its Russian one — has no summary row of
its language, its reading's time and the configured model, and no
refusal under the same three. A record of another track or model counts
as no record. While the backfill is off, only a video the poll loop
still tracks is due — unless it is in the urgent queue, which is due
whatever its age. The order: the queue's first, oldest queued first;
then inside the horizon before past it, never failed on the route before
failed, longest first, and among one length the newest.

The urgent queue is ``YtUrgentVideo``, shared with the subtitles pass: a
video put there to be summarized before its age — one just alerted about
— leaves it as its summary or its refusal is written, and a run clears
what an earlier one left behind.

Nothing here asks a provider. The client lives in ``yt/summaries.py``
and the pass that drives it in ``yt/summaries_pass.py``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import (
    and_,
    case,
    delete,
    exists,
    func,
    literal,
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
    YtRawSubtitle,
    YtRawVideo,
    YtSubtitleLang,
    YtSubtitleRead,
    YtSummaryRead,
    YtSummaryRun,
    YtSummaryRunOutcome,
    YtUrgentVideo,
    YtVideoSummary,
)
from itgraph.db.yt_subtitles import REFERENCE, SECONDS, inside_horizon
from itgraph.db.yt_videos import YtVideoLookupError

__all__ = [
    "DueVideo",
    "Stored",
    "Track",
    "asked_in_last_day",
    "dequeue_settled",
    "due_videos",
    "load_track",
    "one_video",
    "open_halt",
    "record_attempt",
    "record_failure",
    "record_refusal",
    "record_run",
    "resume",
    "retry",
    "settled",
    "store_summary",
    "stored",
    "tokens_in_last_month",
    "waiting_until",
]

# How much of a reason is kept with a refusal.
REASON_CHARS = 200

# Failures of the route on one video, under one track and model, after
# which the video is refused.
REFUSED_AT = 2


def summarizer() -> str:
    """The name a summary is recorded under: the model asked."""
    return settings.youtube_summaries_model


# A video's searchable track: its English one where one is stored, and
# otherwise its Russian one — English sorted first, one row kept a video.
# Given conditions, they narrow it: one video's track, for a summary by
# hand.
def _searchable(*conditions: Any) -> Any:
    statement = (
        select(
            YtRawSubtitle.video_id.label("video_id"),
            YtRawSubtitle.lang.label("lang"),
            YtRawSubtitle.fetched_at.label("track_read_at"),
        )
        .distinct(YtRawSubtitle.video_id)
        .order_by(
            YtRawSubtitle.video_id,
            (YtRawSubtitle.lang == YtSubtitleLang.EN).desc(),
        )
    )
    return statement.where(*conditions) if conditions else statement


_SEARCHABLE = _searchable().subquery("searchable")

# Whether a video is in the urgent queue: the outer join found it a row.
_QUEUED = YtUrgentVideo.video_id.is_not(None)

# Whether a video has ever failed on the route, under its track and model.
_FAILED = func.coalesce(YtSummaryRead.failures, 0) > 0

_TITLE = YtRawVideo.payload["snippet"]["title"].astext
_DESCRIPTION = YtRawVideo.payload["snippet"]["description"].astext


def _about(
    model: type[YtVideoSummary | YtSummaryRead],
    track: Any = _SEARCHABLE,
) -> Any:
    """A row that is about the searchable track and the configured model:
    another track's or another model's row counts as no row."""
    return and_(
        model.video_id == track.c.video_id,
        model.lang == track.c.lang,
        model.track_read_at == track.c.track_read_at,
        model.summarizer_key == summarizer(),
    )


def summary_stored(video_id: Any) -> Any:
    """An EXISTS: this video has a summary of its searchable track under
    the configured model.

    The summaries pass's own rule, written once here so that a caller
    deciding whether a video is summarized reads it rather than spelling
    it again.

    The track's select is correlated by hand: it sits two levels down, under
    the EXISTS, and a select is correlated only against the one directly
    enclosing it. Left to that, the outer table joined the track's FROM, and
    the EXISTS asked whether any row of it had a summary.
    """
    track = (
        _searchable(YtRawSubtitle.video_id == video_id)
        .correlate_except(YtRawSubtitle)
        .subquery("track")
    )
    return exists(select(1).where(_about(YtVideoSummary, track)))


async def stored_summary_vectors(
    session: AsyncSession, *, video_ids: Sequence[str], model_key: str
) -> dict[str, bytes]:
    """Those videos' stored summary vectors, of one model.

    A summary about another track or another model is not the video's, by
    the same rule that decides whether one is stored, and is left out.
    The vector is the summary's own, in the language of its track: the
    Russian text's beside it is the search's, and never comes from here.
    """
    if not video_ids:
        return {}
    rows = await session.execute(
        select(YtVideoSummary.video_id, YtVideoSummary.vec).where(
            YtVideoSummary.video_id.in_(video_ids),
            YtVideoSummary.model_key == model_key,
            YtVideoSummary.vec.is_not(None),
            _about(YtVideoSummary),
        )
    )
    return {video: vec for video, vec in rows.tuples() if vec is not None}


async def stored_summary_texts(
    session: AsyncSession, *, video_ids: Sequence[str]
) -> dict[str, str]:
    """Those videos' stored summaries' texts, under the same rule.

    Of any model: a text is the video's once it is about its track, and the
    vector made from it is the model's business.
    """
    if not video_ids:
        return {}
    rows = await session.execute(
        select(YtVideoSummary.video_id, YtVideoSummary.text).where(
            YtVideoSummary.video_id.in_(video_ids),
            _about(YtVideoSummary),
        )
    )
    return {video: text for video, text in rows.tuples()}


def _due(now: datetime) -> Any:
    """What is due: a seed's video whose searchable track has neither a
    summary nor a refusal under the configured model — the urgent queue's
    whatever their age, and the rest while the backfill is off only while
    the poll loop still tracks them."""
    track = _SEARCHABLE.c
    conditions: list[Any] = [
        YtChannel.status == ChannelStatus.SEED,
        REFERENCE.is_not(None),
        YtVideoSummary.video_id.is_(None),
        or_(
            YtSummaryRead.video_id.is_(None),
            YtSummaryRead.refused_at.is_(None),
        ),
    ]
    if not settings.youtube_summaries_backfill_enabled:
        conditions.append(or_(_QUEUED, inside_horizon(now)))
    return (
        select(
            track.video_id,
            track.lang,
            track.track_read_at,
            func.coalesce(YtSummaryRead.failures, 0).label("failures"),
            _QUEUED.label("urgent"),
        )
        .join(YtRawVideo, YtRawVideo.video_id == track.video_id)
        .join(YtChannel, YtChannel.channel_id == YtRawVideo.channel_id)
        .outerjoin(YtVideoSummary, _about(YtVideoSummary))
        .outerjoin(YtSummaryRead, _about(YtSummaryRead))
        .outerjoin(YtUrgentVideo, YtUrgentVideo.video_id == track.video_id)
        .where(*conditions)
    )


@dataclass(frozen=True, slots=True)
class DueVideo:
    """One video whose track is to be summarized, and the track.

    ``failures`` is how many times the route has failed on the video
    under this track and model. ``urgent`` says the video is in the
    urgent queue: to be summarized before its age.
    """

    video_id: str
    lang: YtSubtitleLang
    track_read_at: datetime
    failures: int = 0
    urgent: bool = False


@dataclass(frozen=True, slots=True)
class Track:
    """A video's track as it is sent: the video's title and description,
    and the track's lines with their reading's time."""

    video_id: str
    lang: YtSubtitleLang
    track_read_at: datetime
    title: str
    description: str
    lines: Sequence[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class Stored:
    """What is stored of a video: its summary and its record, either
    possibly absent."""

    summary: YtVideoSummary | None
    read: YtSummaryRead | None


async def due_videos(
    session: AsyncSession, *, now: datetime, limit: int
) -> tuple[int, Sequence[DueVideo]]:
    """How many videos are due, and the first ``limit`` of them.

    Those of the urgent queue come first, oldest queued first. With the
    backfill on, those the poll loop still tracks come before any past its
    horizon, whatever their lengths. In each group, those that have never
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
    order: list[Any] = [
        case((_QUEUED, 0), else_=1).asc(),
        case((_QUEUED, YtUrgentVideo.queued_at)).asc().nulls_last(),
    ]
    if settings.youtube_summaries_backfill_enabled:
        order.append(case((inside_horizon(now), 0), else_=1).asc())
    order += [
        # Those that have never failed, before any that has: a row with
        # no failure and no row at all are both "never".
        case((_FAILED, 1), else_=0).asc(),
        SECONDS.desc(),
        REFERENCE.desc(),
    ]
    rows = (
        await session.execute(statement.order_by(*order).limit(max(limit, 0)))
    ).all()
    return total, [
        DueVideo(
            video_id=row.video_id,
            lang=row.lang,
            track_read_at=row.track_read_at,
            failures=row.failures,
            urgent=row.urgent,
        )
        for row in rows
    ]


async def one_video(session: AsyncSession, *, video_id: str) -> DueVideo:
    """One stored video's searchable track, as the due list hands it to
    the pass — whatever the video's age and whether it is summarized: for
    a summary by hand.

    Raises ``YtVideoLookupError`` where no such video is stored, and
    where it has no track to summarize.
    """
    if await session.get(YtRawVideo, video_id) is None:
        raise YtVideoLookupError(f"no video {video_id} is stored")
    row = (
        await session.execute(_searchable(YtRawSubtitle.video_id == video_id))
    ).first()
    if row is None:
        raise YtVideoLookupError(f"{video_id}: no searchable track is stored")
    return DueVideo(
        video_id=row.video_id, lang=row.lang, track_read_at=row.track_read_at
    )


async def settled(session: AsyncSession, video: DueVideo) -> str | None:
    """Why a video needs no summary, where it needs none: it has one under
    its current track and the configured model, or was refused under
    them. ``None`` where it is to be asked."""
    found = await stored(session, video_id=video.video_id)
    assert found is not None, "one_video stored it"

    def about(row: YtVideoSummary | YtSummaryRead) -> bool:
        return (row.lang, row.track_read_at, row.summarizer_key) == (
            video.lang,
            video.track_read_at,
            summarizer(),
        )

    if found.summary is not None and about(found.summary):
        return "already summarized under its current track and model"
    if (
        found.read is not None
        and found.read.refused_at is not None
        and about(found.read)
    ):
        return "refused already under its current track and model"
    return None


async def dequeue_settled(session: AsyncSession) -> int:
    """Take out of the urgent queue every video with nothing left for the
    passes to do for it out of turn: its summary or its refusal is
    recorded under its current track and the configured model, or the
    subtitles pass read it and YouTube gave no track. Returns how many
    left.

    A summary and a refusal take their own video out as they are
    written; this clears what a run that died before that left, and what
    was queued for a video already done.
    """
    track = _SEARCHABLE.c
    queued = YtUrgentVideo.video_id

    def recorded(
        model: type[YtVideoSummary | YtSummaryRead], *conditions: Any
    ) -> Any:
        return exists(
            select(literal(1))
            .select_from(
                _SEARCHABLE.join(model, and_(_about(model), *conditions))
            )
            .where(track.video_id == queued)
        )

    read_trackless = and_(
        ~exists(
            select(YtRawSubtitle.video_id).where(
                YtRawSubtitle.video_id == queued
            )
        ),
        exists(
            select(YtSubtitleRead.video_id).where(
                YtSubtitleRead.video_id == queued,
                YtSubtitleRead.urgent_read_at.is_not(None),
            )
        ),
    )
    gone = await session.scalars(
        delete(YtUrgentVideo)
        .where(
            or_(
                read_trackless,
                recorded(YtVideoSummary),
                recorded(YtSummaryRead, YtSummaryRead.refused_at.is_not(None)),
            )
        )
        .returning(YtUrgentVideo.video_id)
    )
    return len(gone.all())


async def load_track(session: AsyncSession, video: DueVideo) -> Track | None:
    """The video's title, its description and its track's lines, as they
    are sent: ``None`` where the track is no longer stored."""
    row = (
        await session.execute(
            select(
                YtRawVideo.video_id,
                _TITLE.label("title"),
                _DESCRIPTION.label("description"),
                YtRawSubtitle.lang.label("lang"),
                YtRawSubtitle.fetched_at.label("track_read_at"),
                YtRawSubtitle.lines.label("lines"),
            )
            .join(
                YtRawSubtitle,
                and_(
                    YtRawSubtitle.video_id == YtRawVideo.video_id,
                    YtRawSubtitle.lang == video.lang,
                ),
            )
            .where(YtRawVideo.video_id == video.video_id)
        )
    ).first()
    if row is None:
        return None
    return Track(
        video_id=row.video_id,
        lang=row.lang,
        track_read_at=row.track_read_at,
        title=row.title or "",
        description=row.description or "",
        lines=list(row.lines or []),
    )


async def asked_in_last_day(session: AsyncSession, *, now: datetime) -> int:
    """Videos the provider was asked for in the last 24 hours, whatever
    came of it."""
    since = now - timedelta(hours=24)
    return int(
        await session.scalar(
            select(func.count())
            .select_from(YtSummaryRead)
            .where(YtSummaryRead.last_attempt_at >= since)
        )
        or 0
    )


async def tokens_in_last_month(session: AsyncSession, *, now: datetime) -> int:
    """The input and output tokens the runs of the last 30 days spent."""
    since = now - timedelta(days=30)
    return int(
        await session.scalar(
            select(
                func.coalesce(
                    func.sum(
                        YtSummaryRun.input_tokens + YtSummaryRun.output_tokens
                    ),
                    0,
                )
            ).where(YtSummaryRun.started_at >= since)
        )
        or 0
    )


def _same() -> Any:
    """Whether the row stored and the row offered are about one track and
    one model. A record of another track or model starts over."""
    offered = insert(YtSummaryRead).excluded
    return and_(
        YtSummaryRead.lang == offered.lang,
        YtSummaryRead.track_read_at == offered.track_read_at,
        YtSummaryRead.summarizer_key == offered.summarizer_key,
    )


def _upsert(
    video: DueVideo | Track,
    *,
    at: datetime,
    failures: Literal["clear", "count", "keep"],
    reason: str | None,
    asked: bool,
) -> Any:
    """The statement that writes the video's record, over what it holds.

    ``failures`` says what the stored count becomes where the row is
    about this track and model: cleared, one more, or as it was. A
    ``reason`` marks the video refused at ``at``; none clears a refusal.
    A request was made where ``asked`` is, and the moment is what the
    day's ceiling counts — kept as it was otherwise.
    """
    offered = insert(YtSummaryRead).excluded
    count = failures == "count"
    kept: Any = {
        "clear": 0,
        "count": YtSummaryRead.failures + 1,
        "keep": YtSummaryRead.failures,
    }[failures]
    return (
        insert(YtSummaryRead)
        .values(
            video_id=video.video_id,
            lang=video.lang,
            track_read_at=video.track_read_at,
            summarizer_key=summarizer(),
            failures=int(count),
            refused_at=at if reason is not None else None,
            reason=reason[:REASON_CHARS] if reason is not None else None,
            last_attempt_at=at if asked else None,
        )
        .on_conflict_do_update(
            index_elements=[YtSummaryRead.video_id],
            set_={
                "lang": offered.lang,
                "track_read_at": offered.track_read_at,
                "summarizer_key": offered.summarizer_key,
                "failures": case((_same(), kept), else_=int(count)),
                "refused_at": offered.refused_at,
                "reason": offered.reason,
                "last_attempt_at": (
                    at
                    if asked
                    else case(
                        (_same(), YtSummaryRead.last_attempt_at), else_=None
                    )
                ),
            },
        )
    )


async def store_summary(
    session: AsyncSession,
    *,
    track: Track,
    text: str,
    input_tokens: int,
    output_tokens: int,
    at: datetime,
    text_ru: str | None = None,
) -> None:
    """Write the summary over the video's row, and the video's record
    beside it, in one transaction.

    ``text_ru`` is the same in Russian, where an English track's answer
    held one that could be stored: written with the summary and replaced
    with it, so that no Russian text stays beside a summary it does not
    say. A summary made from a Russian track carries none.

    The vectors go with the row they were made from — both written as
    absent, with the model's name and the moment — so the embedding job
    selects the summary again and embeds it whole. The record is left
    with neither a failure nor a refusal, and with the moment of the
    request.
    """
    written = {
        "video_id": track.video_id,
        "lang": track.lang,
        "track_read_at": track.track_read_at,
        "summarizer_key": summarizer(),
        "text": text,
        "text_ru": text_ru,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "summarized_at": at,
        "vec": None,
        "vec_ru": None,
        "model_key": None,
        "embedded_at": None,
    }
    await session.execute(
        insert(YtVideoSummary)
        .values(**written)
        .on_conflict_do_update(
            index_elements=[YtVideoSummary.video_id], set_=written
        )
    )
    await session.execute(
        _upsert(track, at=at, failures="clear", reason=None, asked=True)
    )


async def record_refusal(
    session: AsyncSession,
    *,
    video: DueVideo,
    at: datetime,
    reason: str,
    asked: bool,
) -> None:
    """Mark the video refused under its track and model, with the reason.

    ``asked`` says whether a request was made for it: a track too long,
    or with nothing to say, is refused without one and does not count
    towards the day's ceiling.
    """
    await session.execute(
        _upsert(video, at=at, failures="keep", reason=reason, asked=asked)
    )


async def record_attempt(
    session: AsyncSession, *, video: DueVideo, at: datetime
) -> None:
    """Count a request that ended the run without a verdict on the video
    — the provider's 429, or a halt. The video stays due: only the
    moment is written, for the day's ceiling.
    """
    await session.execute(
        _upsert(video, at=at, failures="keep", reason=None, asked=True)
    )


async def record_failure(
    session: AsyncSession, *, video: DueVideo, at: datetime
) -> int:
    """Count a failure of the route against the video, and say how many
    it has now under this track and model.

    Nothing else is marked: a video that has failed is only asked for
    after those that have not.
    """
    count = await session.scalar(
        _upsert(
            video, at=at, failures="count", reason=None, asked=True
        ).returning(YtSummaryRead.failures)
    )
    return int(count or 0)


async def record_run(
    session: AsyncSession,
    *,
    started_at: datetime,
    finished_at: datetime,
    outcome: YtSummaryRunOutcome,
    videos_due: int,
    videos_summarized: int,
    videos_refused: int,
    requests: int,
    input_tokens: int,
    output_tokens: int,
    error: str | None,
    wait_until: datetime | None,
) -> None:
    session.add(
        YtSummaryRun(
            started_at=started_at,
            finished_at=finished_at,
            outcome=outcome,
            videos_due=videos_due,
            videos_summarized=videos_summarized,
            videos_refused=videos_refused,
            requests=requests,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            error=error,
            wait_until=wait_until,
        )
    )


async def open_halt(session: AsyncSession) -> YtSummaryRun | None:
    """The run that ended halted and that nobody has resumed.

    While there is one, no run makes a request.
    """
    found = await session.scalars(
        select(YtSummaryRun)
        .where(*_open())
        .order_by(YtSummaryRun.finished_at.desc())
        .limit(1)
    )
    return found.first()


def _open() -> tuple[Any, Any]:
    return (
        YtSummaryRun.outcome == YtSummaryRunOutcome.HALTED,
        YtSummaryRun.resumed_at.is_(None),
    )


async def resume(session: AsyncSession, *, at: datetime) -> int:
    """Mark every halted run resumed. Returns how many were open."""
    count = int(
        await session.scalar(
            select(func.count()).select_from(YtSummaryRun).where(*_open())
        )
        or 0
    )
    await session.execute(
        update(YtSummaryRun).where(*_open()).values(resumed_at=at)
    )
    return count


async def waiting_until(
    session: AsyncSession, *, now: datetime
) -> datetime | None:
    """The moment a rate-limited run said to wait until, where it lies
    ahead of ``now``; ``None`` where none does."""
    return await session.scalar(
        select(func.max(YtSummaryRun.wait_until)).where(
            YtSummaryRun.wait_until > now
        )
    )


async def retry(session: AsyncSession, *, video_id: str, at: datetime) -> bool:
    """Clear a video's refusal and its failures, so that it is due again.

    False where no such video is stored, and nothing is changed.
    """
    if await session.get(YtRawVideo, video_id) is None:
        return False
    await session.execute(
        update(YtSummaryRead)
        .where(YtSummaryRead.video_id == video_id)
        .values(failures=0, refused_at=None, reason=None)
    )
    return True


async def stored(session: AsyncSession, *, video_id: str) -> Stored | None:
    """A video's summary and its record, as they are stored; ``None``
    where no such video is."""
    if await session.get(YtRawVideo, video_id) is None:
        return None
    return Stored(
        summary=await session.get(YtVideoSummary, video_id),
        read=await session.get(YtSummaryRead, video_id),
    )
