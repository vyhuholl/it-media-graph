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

While a run is halted and not resumed, every run records itself as
halted having made no request, and ends well: the schedule raises
nothing, and the monitoring says it. So does a run that starts inside
the wait a 429 left.

Logs carry ids and counts, never the key and never a title.
"""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from itgraph.config import settings
from itgraph.db.models import YtSummaryRunOutcome
from itgraph.db.session import Database
from itgraph.db.yt_summaries import (
    REFUSED_AT,
    DueVideo,
    asked_in_last_day,
    due_videos,
    load_track,
    open_halt,
    record_attempt,
    record_failure,
    record_refusal,
    record_run,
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

__all__ = ["RunSummary", "run_summaries"]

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
    """

    due: int = 0
    summarized: int = 0
    refused: int = 0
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
) -> bool:
    """One video's summary, committed before the pass goes on.

    False where its track is no longer stored: nothing was sent and
    nothing recorded. A track too long, or with nothing to say, is
    refused without a request. Everything else the request ended with is
    raised for the run to answer, of the class it came as.
    """
    async with database.session() as session:
        track = await load_track(session, video)
    if track is None:
        logger.debug("summaries: the track of %s is gone", video.video_id)
        return False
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
        )
    logger.debug(
        "summaries of %s: %d words, %d tokens",
        video.video_id,
        len(answer.text.split()),
        answer.input_tokens + answer.output_tokens,
    )
    return True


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


async def _one_run(
    database: Database,
    summary: RunSummary,
    *,
    client: httpx.AsyncClient,
    limit: int | None,
    clock: Clock,
    sleep: Sleep,
) -> None:
    spent = summary.spent
    assert spent is not None
    by_hand = limit is not None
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

    # A run by hand is bounded by its limit alone, and what it asks for
    # counts towards the ceilings all the same. The schedule's run is
    # bounded by its own size, its minutes and what the day has left.
    left = await _day_left(database, now=started)
    async with database.session() as session:
        month_spent = await tokens_in_last_month(session, now=started)
    allowed = (
        limit
        if limit is not None
        else max(min(settings.youtube_summaries_run_videos, left), 0)
    )
    async with database.session() as session:
        summary.due, due = await due_videos(
            session, now=started, limit=allowed
        )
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
            done = await _summarize(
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
        if done:
            summary.summarized += 1
            refused.clear()
            overloaded.clear()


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
    nothing. Otherwise the videos due are asked for one at a time under
    the run's bound, its minutes, the day's ceiling and the month's
    budget — a run by hand by its limit alone — each checked again
    before a video is asked for.
    """
    client = summaries.client()
    started = clock()
    summary = RunSummary(spent=Spent())
    try:
        await _one_run(
            database,
            summary,
            client=client,
            limit=limit,
            clock=clock,
            sleep=sleep,
        )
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
