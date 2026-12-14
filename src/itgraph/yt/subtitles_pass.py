"""The subtitles pass: what the timer runs, and what a run by hand runs.

A run reads the videos whose subtitles have fallen due, one at a time,
each committed before the next, and records itself at its end. Three
things stop it before the list is done, each saying why:

- a ceiling or the budget is spent — complete, and what is left stays
  due;
- a failure that is not YouTube's answer — failed, the video still due,
  and nothing marked by it;
- a halt — YouTube's bot check, a 429 or a 403, or videos in a row that
  YouTube would not serve, each of another channel — halted, and no later
  run makes a request until ``itgraph yt subtitles --resume``.

A failure of the pass's own. The first time it cannot say which track
is the video's own ends the run like any failure; from the second the
video is shelved — asked again only at the second age, after everything
else due — the failure is counted, and the run reads on. Whatever ends a
run on a video, its error names the video.

While a run is halted and not resumed, every run records itself as
halted having made no request, and ends well: the schedule raises
nothing, and the monitoring says it.

``fetch_video_subtitles`` reads one stored video, named by its id: the
same reading out of turn, for ``--fetch``. It asks whatever the video's
age, the day's ceiling and the run's bound, and is held only by what
holds every run — an open halt and the month's budget. Its reading is an
urgent one and spends no age, and its run is recorded like any other: a
halt it meets holds every later one.

A video of the urgent queue — ``db/yt_subtitles.py`` says which are due,
and first — is read the same way, and leaves the queue when nothing is
left for a pass to do for it: YouTube gave no track, or will not serve
the video. With a track stored it stays, for the summaries pass to
summarize out of turn; so it does when a run ends on it, a failure or a
halt leaving it due like any video.

Logs carry ids and counts, never the proxy's password and never a title.
"""

import asyncio
import logging
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from itgraph.config import settings
from itgraph.db.models import (
    YtSubtitleReading,
    YtSubtitleRunOutcome,
)
from itgraph.db.session import Database
from itgraph.db.yt_subtitles import (
    DueVideo,
    asked_in_last_day,
    better,
    bytes_in_last_month,
    dequeue_urgent,
    due_videos,
    one_video,
    open_halt,
    record_failure,
    record_reading,
    record_run,
    store_track,
    stored_kinds,
)
from itgraph.yt import subtitles
from itgraph.yt.backfill import Clock
from itgraph.yt.client import Sleep
from itgraph.yt.subtitles import (
    REFUSING_CHANNELS,
    Failure,
    Halt,
    Line,
    NoRoute,
    Refusal,
    RefusedChannels,
    Spent,
    SubtitlesError,
    Verdict,
    budget_bytes,
)

__all__ = ["SubtitlesSummary", "fetch_video_subtitles", "run_subtitles"]

logger = logging.getLogger(__name__)

# How much of an error is kept with a run.
ERROR_CHARS = 200


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(slots=True)
class SubtitlesSummary:
    """What one run did, how it ended, and what else there is to say.

    ``shelved`` names the videos the run shelved: ones it has now failed
    twice or more to say which track is the video's own — counted, and
    read past.
    """

    due: int = 0
    read: int = 0
    found: int = 0
    none: int = 0
    unreadable: int = 0
    shelved: list[str] = field(default_factory=list)
    spent: Spent | None = None
    outcome: YtSubtitleRunOutcome = YtSubtitleRunOutcome.COMPLETE
    error: str | None = None
    note: str | None = None

    @property
    def requests(self) -> int:
        return self.spent.requests if self.spent else 0

    @property
    def bytes(self) -> int:
        return self.spent.bytes if self.spent else 0

    def line(self) -> str:
        line = (
            f"due {self.due}, read {self.read}, found {self.found}, "
            f"none {self.none}, unreadable {self.unreadable}, "
            f"requests {self.requests}, bytes {self.bytes}, "
            f"{self.outcome.value}"
        )
        if self.shelved:
            line += f"; shelved {', '.join(self.shelved)}"
        if self.note:
            line += f"; {self.note}"
        return line


def _count(summary: SubtitlesSummary, outcome: YtSubtitleReading) -> None:
    if outcome is YtSubtitleReading.FOUND:
        summary.found += 1
    elif outcome is YtSubtitleReading.NONE:
        summary.none += 1
    else:
        summary.unreadable += 1


def _lines_of(lines: Sequence[Line]) -> list[dict[str, object]]:
    return [
        {"start": line.start, "duration": line.duration, "text": line.text}
        for line in lines
    ]


async def _day_left(database: Database, *, now: datetime) -> int:
    """What the day has left of its ceiling: the ceiling less the videos
    YouTube was asked for in the last 24 hours."""
    async with database.session() as session:
        asked = await asked_in_last_day(session, now=now)
    return settings.youtube_subtitles_daily_videos - asked


async def _day_spent(database: Database, *, now: datetime, read: int) -> bool:
    """Whether the day's ceiling is reached, read afresh as the run goes.

    The day's count already holds the videos this run has read, so they
    are added back before it is compared: the run ends when what the day
    had is spent, not half of it.
    """
    return await _day_left(database, now=now) + read <= 0


async def _read_video(
    database: Database,
    video: DueVideo,
    *,
    engine: Any,
    client: httpx.AsyncClient,
    spent: Spent,
    sleep: Sleep,
    clock: Clock,
) -> YtSubtitleReading:
    """One video's reading, committed before the pass goes on.

    The listing is read once; then every track the rule wants and the
    video lacks, or is offered a better one of — the English first — each
    after the gap. Both are stored in one transaction with the reading,
    so a failure or a halt on a later request leaves the video due with
    nothing stored.

    A refusal is recorded and returned. Everything else the engine or
    the track's request ended with is raised for the run to answer, of
    the class it came as and naming the video: a person reading the
    run's error has the id to skip it by.
    """
    try:
        listing = await asyncio.to_thread(
            subtitles.extract, engine, video.video_id
        )
        kept = subtitles.keep(listing, channel_language=video.channel_language)
        async with database.session() as session:
            stored = await stored_kinds(session, video.video_id)
        wanted = [
            track
            for track in kept
            if track.lang not in stored
            or better(track.kind, stored[track.lang])
        ]
        read: list[tuple[subtitles.Kept, list[Line]]] = []
        for track in wanted:
            # The gap before each track, as before every other request.
            await sleep(settings.youtube_subtitles_gap_seconds)
            lines = await subtitles.fetch_track(client, track, spent)
            if lines:
                read.append((track, lines))
    except (Failure, Halt) as error:
        raise type(error)(f"{video.video_id}: {error}") from error
    at = clock()
    async with database.session() as session:
        for track, lines in read:
            await store_track(
                session,
                video_id=video.video_id,
                lang=track.lang,
                language=track.language,
                kind=track.kind,
                lines=_lines_of(lines),
                at=at,
            )
        # Found where a track of the video is stored after the reading,
        # none where none is.
        outcome = (
            YtSubtitleReading.FOUND
            if stored or read
            else YtSubtitleReading.NONE
        )
        await record_reading(session, video=video, outcome=outcome, at=at)
    logger.debug("subtitles of %s: %s", video.video_id, outcome.value)
    return outcome


async def _one_run(
    database: Database,
    summary: SubtitlesSummary,
    *,
    limit: int | None,
    clock: Clock,
    sleep: Sleep,
) -> None:
    spent = summary.spent
    assert spent is not None
    started = clock()
    if await _halted(database, summary):
        return

    engine = subtitles.build_engine(logger, spent)
    client = subtitles.track_client(str(subtitles.proxy_url()))
    try:
        # A run by hand is bounded by its limit alone. The schedule's run
        # is bounded by its own size and by what the day has left.
        left = await _day_left(database, now=started)
        allowed = (
            limit
            if limit is not None
            else max(min(settings.youtube_subtitles_run_videos, left), 0)
        )
        async with database.session() as session:
            budget_spent = await bytes_in_last_month(session, now=started)
            summary.due, due = await due_videos(
                session, now=started, limit=allowed
            )
        if limit is None and left <= 0 and summary.due:
            summary.note = "the day's ceiling is spent"
            return
        refusals: list[DueVideo] = []
        for video in due:
            now = clock()
            if limit is None and await _day_spent(
                database, now=now, read=summary.read
            ):
                summary.note = "the day's ceiling is spent"
                break
            if budget_spent + spent.bytes >= budget_bytes():
                summary.note = "the month's budget is spent"
                break
            if summary.read:
                # The gap before the next video, as between its requests.
                await sleep(settings.youtube_subtitles_gap_seconds)
            shelved = False
            try:
                outcome = await _read_video(
                    database,
                    video,
                    engine=engine,
                    client=client,
                    spent=spent,
                    sleep=sleep,
                    clock=clock,
                )
            except Refusal as refusal:
                async with database.session() as session:
                    await record_reading(
                        session,
                        video=video,
                        outcome=YtSubtitleReading.UNREADABLE,
                        at=clock(),
                        reason=refusal.reason,
                    )
                outcome = YtSubtitleReading.UNREADABLE
            except Failure as error:
                verdict = isinstance(error, Verdict)
                async with database.session() as session:
                    shelved = await record_failure(
                        session,
                        video_id=video.video_id,
                        at=clock(),
                        verdict=verdict,
                    )
                # From the second verdict the video is shelved, and the
                # run reads past it. Any other failure ends the run, on a
                # shelved video as on any other.
                if not (verdict and shelved):
                    raise
                summary.shelved.append(video.video_id)
            if shelved:
                # Its page was served, as any read video's: the row of
                # refusals is broken, and the run reads on.
                refusals.clear()
                continue
            summary.read += 1
            _count(summary, outcome)
            if video.urgent:
                await _leave_queue_unless_tracked(
                    database, video.video_id, outcome
                )
            if outcome is not YtSubtitleReading.UNREADABLE:
                refusals.clear()
            else:
                # Each stays recorded with YouTube's reason, so that a
                # resumed run moves past it.
                refusals.append(video)
                channels = {refused.channel_id for refused in refusals}
                if len(channels) >= REFUSING_CHANNELS:
                    raise RefusedChannels(
                        [refused.video_id for refused in refusals],
                        REFUSING_CHANNELS,
                    )
    finally:
        await client.aclose()
        engine.close()


async def _halted(database: Database, summary: SubtitlesSummary) -> bool:
    """Say in ``summary`` that an open halt stops the reading, where one
    does: the run records itself halted, having made no request. Whether
    one did."""
    async with database.session() as session:
        halt = await open_halt(session)
    if halt is None:
        return False
    summary.outcome = YtSubtitleRunOutcome.HALTED
    summary.error = (
        "halted since "
        f"{halt.finished_at.isoformat(timespec='seconds')}: not resumed"
    )
    return True


async def _leave_queue_unless_tracked(
    database: Database, video_id: str, outcome: YtSubtitleReading
) -> None:
    """Take the video out of the urgent queue where YouTube gave no track:
    there is nothing left for a pass to do for it out of turn. With a
    track it stays, for the summaries pass."""
    if outcome is not YtSubtitleReading.FOUND:
        async with database.session() as session:
            await dequeue_urgent(session, video_id=video_id)


async def _fetch_one(
    database: Database,
    summary: SubtitlesSummary,
    video_id: str,
    *,
    started: datetime,
    clock: Clock,
    sleep: Sleep,
) -> None:
    """One video's reading by hand, for ``summary`` to record.

    The video is looked up first, and nothing is built where it is not
    stored. An open halt and the month's budget are what hold it. What
    YouTube answered is handled as a run handles it, on the one video: a
    refusal is recorded, and any other failure ends the reading.
    """
    spent = summary.spent
    assert spent is not None
    if await _halted(database, summary):
        return
    async with database.session() as session:
        video = await one_video(session, video_id=video_id)
        budget_spent = await bytes_in_last_month(session, now=started)
    if budget_spent >= budget_bytes():
        summary.note = "the month's budget is spent"
        return

    engine = subtitles.build_engine(logger, spent)
    client = subtitles.track_client(str(subtitles.proxy_url()))
    try:
        try:
            outcome = await _read_video(
                database,
                video,
                engine=engine,
                client=client,
                spent=spent,
                sleep=sleep,
                clock=clock,
            )
        except Refusal as refusal:
            async with database.session() as session:
                await record_reading(
                    session,
                    video=video,
                    outcome=YtSubtitleReading.UNREADABLE,
                    at=clock(),
                    reason=refusal.reason,
                )
                await dequeue_urgent(session, video_id=video_id)
            outcome = YtSubtitleReading.UNREADABLE
        except Failure as error:
            async with database.session() as session:
                await record_failure(
                    session,
                    video_id=video_id,
                    at=clock(),
                    verdict=isinstance(error, Verdict),
                )
            raise
    finally:
        await client.aclose()
        engine.close()
    summary.read = 1
    _count(summary, outcome)
    await _leave_queue_unless_tracked(database, video_id, outcome)


async def _record(
    database: Database,
    summary: SubtitlesSummary,
    reading: Awaitable[None],
    *,
    started: datetime,
    clock: Clock,
) -> SubtitlesSummary:
    """Answer whatever the reading ended with, as a run's outcome, and
    record the run.

    A halt is recorded as halted and anything else the engine ended with
    as failed, the error naming the video. ``NoRoute`` is raised and
    nothing recorded: with no proxy configured there is nothing to pace,
    and the command says so before any request.
    """
    try:
        await reading
    except NoRoute:
        raise
    except Halt as error:
        summary.outcome = YtSubtitleRunOutcome.HALTED
        summary.error = subtitles.scrub(str(error))[:ERROR_CHARS]
    except SubtitlesError as error:
        summary.outcome = YtSubtitleRunOutcome.FAILED
        summary.error = subtitles.scrub(str(error))[:ERROR_CHARS]

    async with database.session() as session:
        await record_run(
            session,
            started_at=started,
            finished_at=clock(),
            outcome=summary.outcome,
            videos_due=summary.due,
            videos_read=summary.read,
            found=summary.found,
            none=summary.none,
            unreadable=summary.unreadable,
            requests=summary.requests,
            bytes=summary.bytes,
            error=summary.error,
        )
    logger.info("subtitles run: %s", summary.line())
    if summary.error:
        logger.error("subtitles run: %s", summary.error)
    return summary


async def run_subtitles(
    database: Database,
    *,
    limit: int | None = None,
    clock: Clock = _now,
    sleep: Sleep = asyncio.sleep,
) -> SubtitlesSummary:
    """One run, recorded. What the timer runs, and ``--limit`` by hand.

    The open halt is read first: with one, the run records itself as
    halted and asks for nothing. Otherwise the videos due are read one at
    a time under the run's bound, the day's ceiling and the month's
    budget, each checked again before a video is asked for.

    ``NoRoute`` is raised and nothing recorded: with no proxy configured
    there is nothing to pace, and the command says so before any request.
    """
    started = clock()
    summary = SubtitlesSummary(spent=Spent())
    return await _record(
        database,
        summary,
        _one_run(database, summary, limit=limit, clock=clock, sleep=sleep),
        started=started,
        clock=clock,
    )


async def fetch_video_subtitles(
    database: Database,
    video_id: str,
    *,
    clock: Clock = _now,
    sleep: Sleep = asyncio.sleep,
) -> SubtitlesSummary:
    """One stored video's subtitles, read out of turn and recorded.

    What ``yt subtitles --fetch`` runs. The video is asked for whatever
    its age, the day's ceiling and the run's bound; an open halt and the
    month's budget hold it as they hold every run. Its reading is an
    urgent one — kept as that, and spending no age — and a video of the
    urgent queue leaves it where YouTube gave no track.

    The run is recorded like any other, so its requests and bytes are the
    budget's and a halt it meets holds every later run.

    ``NoRoute`` is raised and nothing recorded, as by a run.
    ``YtVideoLookupError`` too: a video that is not stored, or whose
    broadcast has not ended, has nothing to read.
    """
    started = clock()
    summary = SubtitlesSummary(due=1, spent=Spent())
    return await _record(
        database,
        summary,
        _fetch_one(
            database,
            summary,
            video_id,
            started=started,
            clock=clock,
            sleep=sleep,
        ),
        started=started,
        clock=clock,
    )
