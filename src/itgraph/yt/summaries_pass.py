"""The summaries pass: what the timer runs, and what a run by hand runs.

A run asks for the videos due, one at a time, each written before the
next, and records itself at its end. Five ways a run ends before the
list is done, each saying why:

- a ceiling or the budget is spent — complete, and what is left stays
  due;
- the run's minutes are spent — complete, as a ceiling's, and the video
  in hand finished: a run cut off by its Job's deadline would record
  nothing. The schedule's run asks for no video past them; a run by
  hand is not bounded by them;
- the provider's 429 — rate-limited, and no run asks again before the
  moment it records. An overload that is outlasted is not that: its
  video stays due and the run reads on, until three in a row are;
- a halt — a key the provider refuses, a forbidden one, or a code that
  names what waiting cannot mend: the account, its plan or its key — and
  no later run makes a request until ``itgraph yt summarize --resume``;
- a failure — the route's, on a video that has never failed on it,
  once a 5xx is outlasted; or three refusals in a row, which are the
  pass's own fault.

A video refused — by the provider, by an answer that cannot be stored,
by a track too long or with nothing to say — is recorded and not asked
for again while its track and the model stay, and the run reads on. A
failure of the route is counted, and from the second on one video the
video is refused and the run reads on. Whatever ends a run on a video,
its error names the video.

An English track's answer holds the summary and its Russian. The Russian
is stored where the answer gave one that could be stored, and nothing is
marked where it did not: the video is summarized all the same, and the
run counts it among those stored in English alone, which its line says
where there are any — how a wording the model stops following shows.

While a run is halted and not resumed, every run records itself as
halted having made no request, and ends well: the schedule raises
nothing, and the monitoring says it. So does a run that starts inside
the wait a 429 left.

A video of the urgent queue — ``db/yt_summaries.py`` says which are due,
and first — is asked for before its age like any other, and leaves the
queue as its summary or its refusal is written. A failure, a 429 or a
halt leaves it queued, and so does a spent ceiling: the next run with
room takes it. Each run also clears what an earlier one left in the
queue for a video already done.

``summarize_video`` asks for one stored video, named by its id: the same
out of turn, for ``--fetch``. It asks whatever the video's age, the
ceilings, the budget and the run's minutes, and is held by the key, an
open halt, a 429's wait, and by a summary or a refusal the video already
has under its track and the model. Its run is recorded like any other,
so its tokens are the budget's and a halt it meets holds every later one.

Logs carry ids and counts, never the key and never a title.
"""

import asyncio
import logging
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from itgraph.config import settings
from itgraph.db.models import YtSubtitleLang, YtSummaryRunOutcome
from itgraph.db.session import Database
from itgraph.db.yt_subtitles import dequeue_urgent
from itgraph.db.yt_summaries import (
    REFUSED_AT,
    DueVideo,
    asked_in_last_day,
    dequeue_settled,
    due_videos,
    load_track,
    one_video,
    open_halt,
    record_attempt,
    record_failure,
    record_refusal,
    record_run,
    settled,
    store_summary,
    tokens_in_last_month,
    waiting_until,
)
from itgraph.yt import summaries
from itgraph.yt.backfill import Clock
from itgraph.yt.summaries import (
    Failure,
    Halt,
    RateLimited,
    Refusal,
    RefusedInRow,
    Sleep,
    Spent,
    SummariesError,
)

__all__ = ["RunSummary", "run_summaries", "summarize_video"]

logger = logging.getLogger(__name__)

# Refusals in a row that fail the run: what is refused whatever the video
# is a request or an answer the pass has wrong, which a release mends.
REFUSALS_IN_A_ROW = 3

# Videos in a row whose overload outlasted its tries that end the run:
# the provider is then refusing whatever the video is. The operator's
# decision, a number like the channels that halt the pass, and not a
# setting. On the pass's first day 78 % of one run's requests were so
# refused, and one video in twelve outlasted nine retries.
OVERLOADED_IN_A_ROW = 3

# How much of an error is kept with a run.
ERROR_CHARS = 200


def _now() -> datetime:
    return datetime.now(UTC)


def _outlasted_in_a_row(videos: Sequence[DueVideo], said: RateLimited) -> str:
    """The error of a run ended by videos in a row that outlasted the
    overload: how many, their ids, and what the provider last said."""
    return (
        f"{len(videos)} videos in a row outlasted the overload "
        f"({', '.join(one.video_id for one in videos)}): {said}"
    )


@dataclass(slots=True)
class RunSummary:
    """What one run did, and how it ended.

    ``note`` says why a run that completed asked for less than was due.
    ``english_only`` counts the videos it summarized from an English track
    by an answer that gave no Russian text.
    """

    due: int = 0
    summarized: int = 0
    refused: int = 0
    english_only: int = 0
    spent: Spent | None = None
    outcome: YtSummaryRunOutcome = YtSummaryRunOutcome.COMPLETE
    error: str | None = None
    note: str | None = None
    wait_until: datetime | None = None

    @property
    def requests(self) -> int:
        return self.spent.requests if self.spent else 0

    @property
    def tokens(self) -> int:
        spent = self.spent
        return spent.input_tokens + spent.output_tokens if spent else 0

    def line(self) -> str:
        line = (
            f"due {self.due}, summarized {self.summarized}, "
            f"refused {self.refused}, requests {self.requests}, "
            f"tokens {self.tokens}, {self.outcome.value}"
        )
        if self.english_only:
            line += f"; {self.english_only} in english only"
        if self.wait_until is not None:
            line += "; waiting until "
            line += f"{self.wait_until.isoformat(timespec='seconds')}"
        if self.note:
            line += f"; {self.note}"
        return line


def _budget() -> int:
    return settings.youtube_summaries_monthly_tokens


def _minutes() -> timedelta:
    return timedelta(minutes=settings.youtube_summaries_run_minutes)


async def _day_left(database: Database, *, now: datetime) -> int:
    """What the day has left of its ceiling: the ceiling less the videos
    the provider was asked for in the last 24 hours.

    Read at a run's start for its bound, and again before every video:
    the count holds each video the run has asked for as its verdict is
    written, and holds a video asked again once.
    """
    async with database.session() as session:
        asked = await asked_in_last_day(session, now=now)
    return settings.youtube_summaries_daily_videos - asked


async def _summarize(
    database: Database,
    video: DueVideo,
    *,
    client: httpx.AsyncClient,
    spent: Spent,
    clock: Clock,
    sleep: Sleep,
) -> summaries.Answer | None:
    """One video's summary, committed before the pass goes on.

    ``None`` where its track is no longer stored: nothing was sent and
    nothing recorded. A track too long, or with nothing to say, is
    refused without a request. Everything else the request ended with is
    raised for the run to answer, of the class it came as.
    """
    async with database.session() as session:
        track = await load_track(session, video)
    if track is None:
        logger.debug("summaries: the track of %s is gone", video.video_id)
        return None
    sent = summaries.transcript(track.lines)
    if not sent:
        raise Refusal("the track has nothing to say", asked=False)
    limit = settings.youtube_summaries_max_chars
    if len(sent) > limit:
        raise Refusal(
            f"the track is {len(sent)} characters, over the limit of {limit}",
            asked=False,
        )
    answer = await summaries.ask(
        client,
        summaries.Video(
            title=track.title,
            description=track.description,
            lang=track.lang,
            lines=track.lines,
        ),
        settings,
        spent,
        clock=clock,
        sleep=sleep,
    )
    async with database.session() as session:
        await store_summary(
            session,
            track=track,
            text=answer.text,
            input_tokens=answer.input_tokens,
            output_tokens=answer.output_tokens,
            at=clock(),
            text_ru=answer.text_ru,
        )
        # A summary is the last the queue wanted of the video.
        await dequeue_urgent(session, video_id=video.video_id)
    russian = (
        f" and {len(answer.text_ru.split())} in Russian"
        if answer.text_ru is not None
        else ""
    )
    logger.debug(
        "summaries of %s: %d words%s, %d tokens",
        video.video_id,
        len(answer.text.split()),
        russian,
        answer.input_tokens + answer.output_tokens,
    )
    return answer


async def _refuse(
    database: Database,
    video: DueVideo,
    *,
    reason: str,
    asked: bool,
    clock: Clock,
) -> None:
    async with database.session() as session:
        await record_refusal(
            session, video=video, at=clock(), reason=reason, asked=asked
        )
        # Nothing is left to ask for the video out of turn.
        await dequeue_urgent(session, video_id=video.video_id)


async def _one_run(
    database: Database,
    summary: RunSummary,
    *,
    client: httpx.AsyncClient,
    limit: int | None,
    clock: Clock,
    sleep: Sleep,
    fetch: str | None = None,
) -> None:
    """One run: the videos due, or — with ``fetch`` — the one video named.

    A reading by hand is bounded by its limit alone, or by nothing where
    it is one video by name; what it asks for counts towards the ceilings
    all the same.
    """
    spent = summary.spent
    assert spent is not None
    by_hand = limit is not None or fetch is not None
    started = clock()
    async with database.session() as session:
        halt = await open_halt(session)
        wait_until = (
            None
            if halt is not None
            else await waiting_until(session, now=started)
        )
    if halt is not None:
        summary.outcome = YtSummaryRunOutcome.HALTED
        summary.error = (
            "halted since "
            f"{halt.finished_at.isoformat(timespec='seconds')}: not resumed"
        )
        return
    if wait_until is not None:
        summary.outcome = YtSummaryRunOutcome.RATE_LIMITED
        summary.wait_until = wait_until
        summary.error = (
            "rate-limited before: waiting until "
            f"{wait_until.isoformat(timespec='seconds')}"
        )
        return

    due: Sequence[DueVideo]
    month_spent = 0
    if fetch is not None:
        async with database.session() as session:
            video = await one_video(session, video_id=fetch)
            # What an earlier run left in the queue for a video already done.
            await dequeue_settled(session)
            already = await settled(session, video)
        if already is not None:
            summary.note = already
            return
        # One video, and it is due.
        summary.due = 1
        due = [video]
    else:
        # A run by hand is bounded by its limit alone, and what it asks
        # for counts towards the ceilings all the same. The schedule's
        # run is bounded by its own size, its minutes and what the day
        # has left.
        left = await _day_left(database, now=started)
        async with database.session() as session:
            await dequeue_settled(session)
            month_spent = await tokens_in_last_month(session, now=started)
            summary.due, found = await due_videos(
                session, now=started, limit=_allowed(limit, left)
            )
        due = found
        if not by_hand and summary.due:
            notes = []
            if left <= 0:
                notes.append("the day's ceiling is spent")
            if month_spent >= _budget():
                notes.append("the month's budget is spent")
            if notes:
                summary.note = "; ".join(notes)
                return
    refused: list[DueVideo] = []
    overloaded: list[DueVideo] = []
    for video in due:
        now = clock()
        # Checked before a video and never in the middle of one: the video
        # in hand is finished, whatever the clock says by then. The role
        # ends the Job this run's minutes and fifteen more after it.
        if not by_hand and now - started >= _minutes():
            summary.note = "the run's minutes are spent"
            break
        if not by_hand and await _day_left(database, now=now) <= 0:
            summary.note = "the day's ceiling is spent"
            break
        if (
            not by_hand
            and month_spent + spent.input_tokens + spent.output_tokens
            >= (_budget())
        ):
            summary.note = "the month's budget is spent"
            break
        if spent.requests:
            # The gap before the next video: between the end of one
            # request and the start of the next.
            await sleep(settings.youtube_summaries_gap_seconds)
        try:
            answer = await _summarize(
                database,
                video,
                client=client,
                spent=spent,
                clock=clock,
                sleep=sleep,
            )
        except Refusal as refusal:
            await _refuse(
                database,
                video,
                reason=refusal.reason,
                asked=refusal.asked,
                clock=clock,
            )
            summary.refused += 1
            refused.append(video)
            if len(refused) >= REFUSALS_IN_A_ROW:
                raise RefusedInRow(
                    [one.video_id for one in refused], REFUSALS_IN_A_ROW
                )
            continue
        except RateLimited as error:
            # The video stays due, and counts as asked.
            async with database.session() as session:
                await record_attempt(session, video=video, at=clock())
            if error.outlasted:
                overloaded.append(video)
                if len(overloaded) < OVERLOADED_IN_A_ROW:
                    # One video's bad luck: the next is no more likely to
                    # be refused. The pause once more, so that no request
                    # leaves after a 429 sooner than after a pause.
                    await sleep(settings.youtube_summaries_overload_seconds)
                    continue
                summary.error = _outlasted_in_a_row(overloaded, error)[
                    :ERROR_CHARS
                ]
            else:
                summary.error = f"{video.video_id}: {error}"
            summary.outcome = YtSummaryRunOutcome.RATE_LIMITED
            ended = clock()
            summary.wait_until = max(
                ended
                + timedelta(minutes=settings.youtube_summaries_retry_minutes),
                error.retry_after or ended,
            )
            return
        except Halt as error:
            async with database.session() as session:
                await record_attempt(session, video=video, at=clock())
            raise Halt(f"{video.video_id}: {error}") from error
        except Failure as error:
            async with database.session() as session:
                count = await record_failure(session, video=video, at=clock())
            if count < REFUSED_AT:
                raise Failure(f"{video.video_id}: {error}") from error
            # From the second the video is refused, and the run reads on.
            await _refuse(
                database, video, reason=str(error), asked=True, clock=clock
            )
            summary.refused += 1
            refused.clear()
            continue
        if answer is not None:
            summary.summarized += 1
            if answer.text_ru is None and video.lang is YtSubtitleLang.EN:
                # An English track answered without a Russian text: stored
                # all the same, and counted for the run's line.
                summary.english_only += 1
            refused.clear()
            overloaded.clear()


def _allowed(limit: int | None, left: int) -> int:
    """How many videos a run may ask for: one by hand by its limit alone,
    and the schedule's by its own size and by what the day has left."""
    if limit is not None:
        return limit
    return max(min(settings.youtube_summaries_run_videos, left), 0)


async def _recorded(
    database: Database,
    summary: RunSummary,
    asking: Awaitable[None],
    client: httpx.AsyncClient,
    *,
    started: datetime,
    clock: Clock,
) -> RunSummary:
    """Answer whatever the asking ended with, as a run's outcome, and
    record the run.

    A halt is recorded as halted and every other ending of the engine's
    as failed, the error naming the video. ``NoKey`` and a video that is
    not stored are raised past here, and nothing is recorded: the first
    before a client exists, the second before a request could be made.
    """
    try:
        await asking
    except Halt as error:
        summary.outcome = YtSummaryRunOutcome.HALTED
        summary.error = str(error)[:ERROR_CHARS]
    except SummariesError as error:
        summary.outcome = YtSummaryRunOutcome.FAILED
        summary.error = str(error)[:ERROR_CHARS]
    finally:
        await client.aclose()

    spent = summary.spent
    async with database.session() as session:
        await record_run(
            session,
            started_at=started,
            finished_at=clock(),
            outcome=summary.outcome,
            videos_due=summary.due,
            videos_summarized=summary.summarized,
            videos_refused=summary.refused,
            requests=summary.requests,
            input_tokens=spent.input_tokens if spent else 0,
            output_tokens=spent.output_tokens if spent else 0,
            error=summary.error,
            wait_until=summary.wait_until,
        )
    logger.info("summaries run: %s", summary.line())
    if summary.error:
        logger.error("summaries run: %s", summary.error)
    return summary


async def _run_pass(
    database: Database,
    *,
    limit: int | None = None,
    fetch: str | None = None,
    clock: Clock = _now,
    sleep: Sleep = asyncio.sleep,
) -> RunSummary:
    client = summaries.client()
    started = clock()
    summary = RunSummary(spent=Spent())
    return await _recorded(
        database,
        summary,
        _one_run(
            database,
            summary,
            client=client,
            limit=limit,
            clock=clock,
            sleep=sleep,
            fetch=fetch,
        ),
        client,
        started=started,
        clock=clock,
    )


async def run_summaries(
    database: Database,
    *,
    limit: int | None = None,
    clock: Clock = _now,
    sleep: Sleep = asyncio.sleep,
) -> RunSummary:
    """One run, recorded. What the timer runs, and ``--limit`` by hand.

    The key is read first: with none configured ``NoKey`` is raised and
    nothing is recorded. Then the open halt and the wait — with either,
    the run records itself as halted or rate-limited and asks for
    nothing. Otherwise the videos due — the urgent queue's first — are
    asked for one at a time under the run's bound, its minutes, the day's
    ceiling and the month's budget — a run by hand by its limit alone —
    each checked again before a video is asked for.
    """
    return await _run_pass(database, limit=limit, clock=clock, sleep=sleep)


async def summarize_video(
    database: Database,
    video_id: str,
    *,
    clock: Clock = _now,
    sleep: Sleep = asyncio.sleep,
) -> RunSummary:
    """One stored video's summary, asked for out of turn and recorded.

    What ``yt summarize --fetch`` runs. The video is asked for whatever
    its age, the ceilings, the budget and the run's minutes. The key, an
    open halt and a 429's wait hold it as they hold every run, and so
    does a summary or a refusal the video already has under its track and
    the model: then nothing is asked and ``note`` says why. A video of
    the urgent queue leaves it with its summary or its refusal.

    The run is recorded like any other, so its tokens are the budget's
    and a halt it meets holds every later run.

    ``NoKey`` is raised and nothing recorded, as by a run. So is
    ``YtVideoLookupError``: a video that is not stored, or has no track
    to summarize, has nothing to be asked.
    """
    return await _run_pass(database, fetch=video_id, clock=clock, sleep=sleep)
